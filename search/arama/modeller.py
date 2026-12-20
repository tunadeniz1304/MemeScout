"""Dış modellere bağlantılar: Router (clef), LLM (xAI / evren / OpenAI / OpenCode Go) ve hızlı reranker (qwen3).

Anahtarlar search/.env'den okunur ve hiçbir zaman yazdırılmaz. Model değiştirmek için yalnızca
sağlayıcı ya da model adı değişir; pipeline aynı kalır.
"""
import contextvars
import json
import random
import re
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.util.retry import Retry

ENV_DOSYASI = Path(__file__).resolve().parents[1] / ".env"


def env_oku(dosya: Path = ENV_DOSYASI) -> dict[str, str]:
    degerler = {}
    if not dosya.exists():
        return degerler
    for satir in dosya.read_text(encoding="utf-8").splitlines():
        if satir.lstrip().startswith("#"):
            continue
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", satir)
        if m:
            degerler[m.group(1)] = m.group(2).strip().strip("\"'")
    return degerler


ENV = env_oku()


class ModelHatasi(RuntimeError):
    pass


class _Kova:
    """Yeni bağlantıları sıraya koyan sızdıran kova. Evdeki modem aynı anda ancak 4-5 yeni bağlantıyı geçiriyor,
    fazlasını düşürüyor ve Windows onları 1, 3, 7, 15 sn sonra yeniden deniyor; saniyede 20 bağlantı sorunsuz geçiyor.
    Az bağlantı gerektiğinde beklenmez; kova yalnızca aynı anda çok bağlantı açılacakken devreye girer."""

    def __init__(self, hiz: float = 20.0, kapasite: int = 4):
        self.hiz, self.kapasite = hiz, kapasite
        self.jeton, self.son = float(kapasite), time.monotonic()
        self.kilit = threading.Lock()

    def al(self) -> None:
        with self.kilit:
            simdi = time.monotonic()
            self.jeton = min(self.kapasite, self.jeton + (simdi - self.son) * self.hiz)
            self.son = simdi
            self.jeton -= 1  # eksiye düşerse sıradaki yer ayrılır; bekleme kilidin dışında
            bekleme = -self.jeton / self.hiz if self.jeton < 0 else 0.0
        if bekleme:
            time.sleep(bekleme)


_KOVA = _Kova()


class _SiraliHTTPSBaglanti(HTTPSConnection):
    def connect(self):
        _KOVA.al()
        super().connect()


class _SiraliHTTPBaglanti(HTTPConnection):
    def connect(self):
        _KOVA.al()
        super().connect()


class _SiraliHTTPSHavuz(HTTPSConnectionPool):
    ConnectionCls = _SiraliHTTPSBaglanti


class _SiraliHTTPHavuz(HTTPConnectionPool):
    ConnectionCls = _SiraliHTTPBaglanti


class _SiraliAdaptor(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": _SiraliHTTPHavuz, "https": _SiraliHTTPSHavuz}


# Bağlantılar açık tutulup yeniden kullanılır: tek aramada her çağrının bağlantı kurma süresi kalkar, aynı anda
# çok arama başladığında modem bağlantı düşürmez. Yalnızca kurulamayan bağlantı yeniden denenir; gönderilmiş istek
# tekrarlanmaz (Grok iki kez çalışıp iki kez ücretlenmesin).
_ADAPTOR = _SiraliAdaptor(pool_connections=8, pool_maxsize=100,
                          max_retries=Retry(total=1, connect=1, read=0, status=0, redirect=0))
_yerel = threading.local()


def _oturum() -> requests.Session:
    # Oturum iş parçacığı başına; bağlantı havuzu (adaptör) hepsinde ortak.
    oturum = getattr(_yerel, "oturum", None)
    if oturum is None:
        oturum = requests.Session()
        oturum.mount("https://", _ADAPTOR)
        oturum.mount("http://", _ADAPTOR)
        _yerel.oturum = oturum
    return oturum


# Bir aramanın bütün LLM çağrıları aynı oturum kimliğini taşır (OpenCode Go x-opencode-session ister).
OTURUM = contextvars.ContextVar("llm_oturumu", default=None)
KULLANICI_AJANI = "MemeScout/1.0"
YOGUNLUK_DENEMESI = (1.0, 2.5, 5.0)  # 429/503'te bekleme süreleri; istek sunucuya ulaşmadan reddedildi


def _istek(url: str, anahtar: str, govde: dict, zaman_asimi: int = 120, basliklar: dict | None = None,
           yogunluk_denemesi: tuple = YOGUNLUK_DENEMESI) -> dict:
    baslik = {"Authorization": f"Bearer {anahtar}", "User-Agent": KULLANICI_AJANI, **(basliklar or {})}
    for deneme in range(len(yogunluk_denemesi) + 1):
        try:
            r = _oturum().post(url, headers=baslik, json=govde, timeout=zaman_asimi)
        except requests.RequestException as hata:
            raise ModelHatasi(f"{url}: {type(hata).__name__}") from None
        if r.status_code not in (429, 503) or deneme == len(yogunluk_denemesi):
            break
        # Yoğunluk ya da hız sınırı: istek işlenmedi, beklenip yeniden denenir (Retry-After varsa ona uyulur).
        try:
            bekle = float(r.headers.get("Retry-After", ""))
        except ValueError:
            bekle = yogunluk_denemesi[deneme]
        time.sleep(min(bekle, 10.0))
    if r.status_code != 200:
        # Hata mesajı anahtarı yansıtabilir; yalnızca durum kodu ve hata kodu aktarılır.
        try:
            h = r.json().get("error", {})
            kod = h.get("code") or h.get("type") if isinstance(h, dict) else ""
        except ValueError:
            kod = ""
        raise ModelHatasi(f"{url}: HTTP {r.status_code} {kod}".strip())
    return r.json()


# --- Router: clef karar modeli ------------------------------------------------------------

@dataclass
class RouterKarari:
    mod: str
    guven: float
    olasiliklar: dict[str, float]
    sure: float


class KararModeli:
    """evren /v1/systemone üzerindeki clef: tek çağrıda olasılıklı seçim yapar."""

    SORU = {"mod": {"type": "choice",
                    "instructions": "Bu mesaj kullanıcının yaşadığı bir durumu ya da bir konuşmayı mı anlatıyor, "
                                    "yoksa aradığı memin görselini mi tarif ediyor?",
                    "options": ["durum", "tarif"]}}

    def __init__(self, env: dict[str, str] = ENV):
        self.base = env.get("LLM_BASE_URL", "").rstrip("/")
        self.model = env.get("DECISION_MODEL", "clef")
        self.anahtarlar = [v for k, v in sorted(env.items()) if re.fullmatch(r"LLM_API_KEY\d*", k) and v]

    def mod_belirle(self, metin: str) -> RouterKarari:
        bas = time.perf_counter()
        son_hata = None
        for anahtar in self.anahtarlar:
            try:
                cevap = _istek(f"{self.base}/systemone", anahtar,
                               {"model": self.model, "state": metin, "questions": self.SORU, "lang": "tr"}, zaman_asimi=30)
            except ModelHatasi as hata:
                son_hata = hata
                continue
            cevap = cevap["answers"]["mod"]
            return RouterKarari(cevap["choice"], float(cevap["confidence"]),
                                {k: float(v) for k, v in cevap["probabilities"].items()}, time.perf_counter() - bas)
        raise ModelHatasi(f"Router çalışmadı: {son_hata}")


# --- LLM: OpenAI uyumlu sohbet, JSON şablonlu cevap ----------------------------------------

SAGLAYICILAR = {
    "xai": ("https://api.x.ai/v1", "XAI_API_KEY", "grok-4.20-0309-non-reasoning"),
    "evren": (None, "LLM_API_KEY", None),  # adres ve model .env'deki LLM_BASE_URL ve LLM_MODEL'den
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-4.1-mini"),
    # OpenCode Go aboneliği; model OPENCODE_MODEL ile değişir. Akıl yürütme düzeyi OPENCODE_EFFORT (low/high/max).
    "opencode-go": ("https://opencode.ai/inference/go/openai/v1", "OPENCODE_API_KEY", "deepseek-v4.1-flash"),
}


class LLM:
    def __init__(self, saglayici: str = "xai", model: str | None = None, env: dict[str, str] = ENV):
        base, anahtar_adi, varsayilan = SAGLAYICILAR[saglayici]
        self.saglayici = saglayici
        self.base = (base or env.get("LLM_BASE_URL", "")).rstrip("/")
        self.anahtar = env.get(anahtar_adi, "")
        self.model = model or (env.get("OPENCODE_MODEL") if saglayici == "opencode-go" else None) or varsayilan             or env.get("LLM_MODEL", "")
        self.efor = env.get("OPENCODE_EFFORT", "low") if saglayici == "opencode-go" else None
        if not self.anahtar:
            raise ModelHatasi(f"{anahtar_adi} boş; search/.env dosyasına ekle")

    def json_iste(self, sistem: str, kullanici: str, sema: dict, ad: str, model: str | None = None,
                  yogunluk_denemesi: tuple = YOGUNLUK_DENEMESI, zaman_asimi: int = 120) -> tuple[dict, dict]:
        """Cevabı şablona uyan bir sözlük olarak döndürür; ikinci değer süre ve token bilgisidir."""
        bas = time.perf_counter()
        govde = {"model": model or self.model, "temperature": 0.2, "max_tokens": 2000,
                 "messages": [{"role": "system", "content": sistem}, {"role": "user", "content": kullanici}],
                 "response_format": {"type": "json_schema", "json_schema": {"name": ad, "schema": sema, "strict": True}}}
        basliklar = None
        if self.saglayici == "opencode-go":
            if self.efor and self.efor != "yok":  # "yok": parametre hiç gönderilmez
                govde["reasoning_effort"] = self.efor
            govde["max_tokens"] = 8000  # akıl yürütme tokenları da bu sınırdan yer; cevap yarıda kesilmesin
            basliklar = {"x-opencode-session": OTURUM.get() or uuid.uuid4().hex}
        cevap = _istek(f"{self.base}/chat/completions", self.anahtar, govde, basliklar=basliklar,
                       yogunluk_denemesi=yogunluk_denemesi, zaman_asimi=zaman_asimi)
        secim = cevap["choices"][0]
        icerik = secim["message"].get("content") or ""
        bulunan = re.search(r"\{.*\}", icerik, re.S)
        if not bulunan:
            raise ModelHatasi(f"{ad}: cevapta JSON yok (bitiş: {secim.get('finish_reason')})")
        kullanim = cevap.get("usage", {})
        bilgi = {"model": govde["model"], "saglayici": self.saglayici, "sure": time.perf_counter() - bas,
                 "giris_token": kullanim.get("prompt_tokens"), "cikis_token": kullanim.get("completion_tokens")}
        try:
            return json.loads(bulunan.group(0)), bilgi
        except ValueError:
            raise ModelHatasi(f"{ad}: bozuk JSON (bitiş: {secim.get('finish_reason')}, {kullanim.get('completion_tokens')} token)") from None


# --- Hızlı reranker: qwen3-reranker (LLM'siz alternatif) -----------------------------------

class YedekliLLM:
    """Birden çok LLM sağlayıcısını birlikte kullanır.

    - `paylar` verilmezse sıralı yedek: ana sağlayıcı hata verirse çağrı beklemeden sıradakine geçer.
    - `paylar` verilirse ({"opencode-go": 1, "xai": 1}) yük dağıtımı: her arama, o an süren çağrı sayısı payına göre
      en az olan sağlayıcıya gider; bir aramanın bütün çağrıları (OTURUM) aynı sağlayıcıda kalır.
    Her iki durumda da hata veren sağlayıcı DINLENME_SN boyunca kullanılmaz ve çağrı diğerine geçer; son denenen
    kendi beklemeli denemelerini yapar. Hangi sağlayıcıdan geçildiği `bilgi["saglayici"]` ile kayda girer."""

    DINLENME_SN = 30.0           # ilk hatada dinlenme; üst üste hatalarda ikiye katlanır
    EN_UZUN_DINLENME_SN = 300.0
    ILK_ZAMAN_ASIMI = 25         # yedeği olan denemede bu kadar beklenir, sonra diğerine geçilir
    SON_ZAMAN_ASIMI = 60         # son denemede (Cloudflare 100 sn'de keser)
    OTURUM_HAFIZASI = 2000

    def __init__(self, saglayicilar: list[str], env: dict[str, str] = ENV, paylar: dict[str, float] | None = None):
        self.llmler = []
        for ad in saglayicilar:
            try:
                self.llmler.append(LLM(ad, env=env))
            except ModelHatasi:
                pass  # anahtarı olmayan sağlayıcı atlanır
        if not self.llmler:
            raise ModelHatasi(f"Hiçbir LLM sağlayıcısının anahtarı yok: {', '.join(saglayicilar)}")
        self.saglayici = self.llmler[0].saglayici
        self.model = self.llmler[0].model
        self._dinlen: dict[str, float] = {}
        self._kilit = threading.Lock()
        self.paylar = {l.saglayici: float((paylar or {}).get(l.saglayici, 0)) for l in self.llmler} if paylar else None
        self._suren = {l.saglayici: 0 for l in self.llmler}
        self._sure = {l.saglayici: 4.0 for l in self.llmler}  # çağrı süresinin hareketli ortalaması (sn)
        self._ust_uste_hata = {l.saglayici: 0 for l in self.llmler}
        self._oturum_secimi: dict[str, str] = {}
        self.sayac = {l.saglayici: {"cagri": 0, "hata": 0, "yedege": 0} for l in self.llmler}

    def _sira(self) -> list:
        simdi = time.monotonic()
        with self._kilit:
            hazir = [l for l in self.llmler if self._dinlen.get(l.saglayici, 0) <= simdi]
            if not self.paylar or len(hazir) < 2:
                return hazir or self.llmler  # hepsi dinleniyorsa yine de sırayla denenir
            adaylar = [l for l in hazir if self.paylar.get(l.saglayici, 0) > 0] or hazir
            oturum = OTURUM.get()
            secili = self._oturum_secimi.get(oturum) if oturum else None
            ilk = next((l for l in adaylar if l.saglayici == secili), None)
            if ilk is None:
                # beklenen bekleme = (süren çağrı + 1) x ortalama süre / pay; en kısası seçilir, eşitlikte rastgele
                ilk = min(adaylar, key=lambda l: ((self._suren[l.saglayici] + 1) * self._sure[l.saglayici]
                                                  / (self.paylar.get(l.saglayici) or 1), random.random()))
                if oturum:
                    self._oturum_secimi[oturum] = ilk.saglayici
                    if len(self._oturum_secimi) > self.OTURUM_HAFIZASI:
                        self._oturum_secimi.pop(next(iter(self._oturum_secimi)))
            return [ilk] + [l for l in hazir if l is not ilk]

    def json_iste(self, sistem: str, kullanici: str, sema: dict, ad: str, model: str | None = None) -> tuple[dict, dict]:
        sira = self._sira()
        hatalar = []
        for i, llm in enumerate(sira):
            son = i == len(sira) - 1
            with self._kilit:
                self._suren[llm.saglayici] += 1
                self.sayac[llm.saglayici]["cagri"] += 1
            bas = time.monotonic()
            try:
                # model adı yalnızca ana sağlayıcıya geçer; yedeklerin kendi varsayılanı kullanılır
                cevap, bilgi = llm.json_iste(sistem, kullanici, sema, ad, model=model if llm is self.llmler[0] else None,
                                             yogunluk_denemesi=YOGUNLUK_DENEMESI if son else (),
                                             zaman_asimi=self.SON_ZAMAN_ASIMI if son else self.ILK_ZAMAN_ASIMI)
                with self._kilit:
                    self._sure[llm.saglayici] = 0.8 * self._sure[llm.saglayici] + 0.2 * (time.monotonic() - bas)
                    self._ust_uste_hata[llm.saglayici] = 0
                if hatalar:
                    bilgi["yedek_nedeni"] = hatalar
                return cevap, bilgi
            except (ModelHatasi, ValueError, KeyError, IndexError) as hata:
                hatalar.append(f"{llm.saglayici}: {str(hata)[:120]}")
                with self._kilit:
                    self.sayac[llm.saglayici]["hata"] += 1
                    n = self._ust_uste_hata[llm.saglayici] = self._ust_uste_hata[llm.saglayici] + 1
                    dinlenme = min(self.DINLENME_SN * 2 ** (n - 1), self.EN_UZUN_DINLENME_SN)
                    if not son:
                        self._dinlen[llm.saglayici] = time.monotonic() + dinlenme
                        self.sayac[llm.saglayici]["yedege"] += 1
                print(f"[LLM] {llm.saglayici} hata ({ad}): {str(hata)[:100]}"
                      + ("" if son else f" -> diğerine geçildi, {dinlenme:.0f} sn dinlenecek"), flush=True)
            finally:
                with self._kilit:
                    self._suren[llm.saglayici] -= 1
        raise ModelHatasi(" | ".join(hatalar))


class HizliReranker:
    def __init__(self, env: dict[str, str] = ENV):
        self.base = env.get("LLM_BASE_URL", "").rstrip("/")
        self.model = env.get("RERANK_MODEL", "qwen3-reranker-8b")
        self.anahtarlar = [v for k, v in sorted(env.items()) if re.fullmatch(r"LLM_API_KEY\d*", k) and v]

    def sirala(self, sorgu: str, belgeler: list[str]) -> list[float]:
        son_hata = None
        for anahtar in self.anahtarlar:
            try:
                cevap = _istek(f"{self.base}/rerank", anahtar, {"model": self.model, "query": sorgu, "documents": belgeler})
            except ModelHatasi as hata:
                son_hata = hata
                continue
            puanlar = [0.0] * len(belgeler)
            for sonuc in cevap.get("results", []):
                puanlar[sonuc["index"]] = float(sonuc.get("relevance_score", 0.0))
            return puanlar
        raise ModelHatasi(f"Hızlı reranker çalışmadı: {son_hata}")
