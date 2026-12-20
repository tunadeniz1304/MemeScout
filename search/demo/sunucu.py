"""MemeScout arama denemesi: tanıdıklara geçici olarak açılan tek sayfalık arama sitesi.

Arama, search/arama'daki pipeline'dır (girdi iyileştirme, router, Context Agent, hibrit arama, reranker).
Burada yalnızca sınırlar, kayıtlar, küfür süzgeci (nezaket.py) ve sayfa var; annotation platformuna dokunmaz.
Giriş kodu yok: siteyi açan her tarayıcı rastgele bir kimlik alır ve sınırlar bu kimliğe, IP adresine ve günlük
toplama uygulanır.

Çalıştırma (search klasöründen): .venv\\Scripts\\python.exe demo\\sunucu.py
Ekran kartıyla: .venv-gpu\\Scripts\\python.exe demo\\sunucu.py (CUDA'lı PyTorch; kart yoksa işlemciye geçer)
Kayıtlar demo/veri/demo.db'ye yazılır: her aramanın cümlesi, ara adımları, çıkan meme'ler ve oyları. Rapor
http://127.0.0.1:8765/rapor adresindedir ve yalnızca bu bilgisayardan açılır.
"""

import csv
import hmac
import html
import io
import json
import os
import random
import re
import secrets
import sys
import tempfile
import threading
import time
import zipfile
from collections import OrderedDict
from concurrent.futures import Future
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlparse

DEMO = Path(__file__).resolve().parent
sys.path[:0] = [str(DEMO), str(DEMO.parent / "arama")]
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_OFFLINE", "1")  # bge-m3 diskte; açılışta Hugging Face'e bağlanılmaz

import anyio.to_thread  # noqa: E402
import torch  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from sentence_transformers import SentenceTransformer  # noqa: E402
from starlette.background import BackgroundTask  # noqa: E402
from starlette.concurrency import run_in_threadpool  # noqa: E402

import katki  # noqa: E402
import nezaket  # noqa: E402
from depo import KATKI_KAPANDI, TR, Depo, SinirAsildi  # noqa: E402
from dizin import MODEL_ADI, Dizin  # noqa: E402
from modeller import LLM, HizliReranker, KararModeli, YedekliLLM  # noqa: E402
from pipeline import Pipeline, kayit_sozlugu, tekil  # noqa: E402
from uretici import Uretici  # noqa: E402
from veri import kartlari_oku  # noqa: E402

PORT = int(os.environ.get("DEMO_PORT", "8765"))
CEREZ = "memescout_demo"
EN_UZUN_SORGU = 300
OLAY_SINIRI = 200      # kimliği olan tarayıcıdan tek istekte en fazla olay
KIMLIKSIZ_OLAY = 20    # kimlik almadan gelen olaylar; uç herkese açık olduğu için az tutulur
EN_BUYUK_GOVDE = 64_000  # bayt; daha büyük istek belleği şişirmeden reddedilir
# Sınıf provası gibi yük denemelerinde ortam değişkenleriyle artırılır.
ES_ZAMANLI_ARAMA = int(os.environ.get("DEMO_ES_ZAMANLI_ARAMA", "10"))  # bütün sitede aynı anda en fazla bu kadar arama; sınıf günü 60
IS_PARCACIGI = int(os.environ.get("DEMO_IS_PARCACIGI", "40"))  # süren her arama birini tutar; görsel ve sayfa istekleri de bunları kullanır
CIHAZ = os.environ.get("DEMO_CIHAZ") or ("cuda" if torch.cuda.is_available() else "cpu")  # bge-m3'ü kodlayan cihaz
# DEMO_CPU_BF16=1: sorguları bf16 kodlar; yalnızca avx512_bf16 olan işlemcide aç (eski işlemcide yavaşlatır)
CPU_BF16 = CIHAZ == "cpu" and os.environ.get("DEMO_CPU_BF16") == "1"
EKRAN_KARTI_PAYI = 0.75  # 4 GB'lık kartın en fazla 3 GB'ı; bge-m3 fp32'de yaklaşık 2,3 GB tutar
DENEME_ANAHTARI = os.environ.get("DEMO_DENEME_ANAHTARI", "")  # boşsa yük denemesi ucu kapalıdır
# Oylara göre geçici ayar (5 Kasım oy analizi). Açıkken reranker 30 yerine 20 aday görür; aramaların bir kısmında da
# sıradan bağımsız gerçek puan verir ve uymayanı seçmeyebilir. Kapalıyken arama eskisi gibi çalışır. Her aramanın
# hangi ayarla çalıştığı kaydına yazılır; rapor iki kolu karşılaştırır.
AYAR_ACIK = os.environ.get("DEMO_AYAR") == "1"
AYAR_PAYI = float(os.environ.get("DEMO_AYAR_PAYI", "0.5"))  # gerçek puan koluna düşen aramaların payı
AYAR_HAVUZU = 20
AYAR_ADLARI = {None: "Ayar öncesi (havuz 30)", "havuz20": "Havuz 20", "havuz20+puan": "Havuz 20 + gerçek puan"}
SAYFA = DEMO / "sayfa"
YENILE = "Sayfayı yenileyip yeniden dene."  # tarayıcının kimliği yoksa ya da çerezi silindiyse
# Tarayıcı sayfada yalnızca bu siteden gelen betik, stil ve görseli çalıştırır; sayfa başka sitede çerçevelenemez.
GUVENLIK_BASLIKLARI = {
    # blob: yalnızca katkı sayfasının, seçilen görselin tarayıcıda küçültülmüş önizlemesi için
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob:; media-src 'self'; script-src 'self'; style-src 'self'; "
                               "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
# Kartlarda karşılığı çok olan gündelik durumlar (sınav, pazartesi, iptal olan plan, maç) ve bir görsel tarifi
ORNEKLER = [
    "Sınava bir gün kala hiç çalışmadığımı fark ettim",
    "Pazartesi sabahı alarm beşinci kez çaldı",
    "Hafta sonu planımız son anda iptal oldu",
    "Takımım son dakikada gol yedi",
    "Şaşkın bakan kedi",
]

# Yerel denemeler gerçek kayıtlara karışmasın diye veritabanı yolu ortam değişkeniyle değiştirilebilir.
VERI_DOSYASI = Path(os.environ.get("DEMO_VERI_DOSYASI") or DEMO / "veri" / "demo.db")
KATKI_KLASORU = VERI_DOSYASI.parent / "katkilar"  # site bu klasörü sunmaz; görseller yalnızca raporda görünür
depo = Depo(VERI_DOSYASI)
durum: dict = {}
aktif: set[str] = set()  # araması süren kişiler; aynı kişi aynı anda tek arama yapar
katki_aktif: dict[str, int] = {}  # kişi başı süren yükleme; sayfa görselleri sırayla gönderir
aktif_kilit = threading.Lock()
arama_yeri = threading.BoundedSemaphore(ES_ZAMANLI_ARAMA)


class TopluDizin(Dizin):
    """Aynı anda süren aramaların metinlerini bge-m3'e birlikte verir. Ekran kartı boşsa metin hemen kodlanır;
    meşgulse gelenler sırada birikir ve bir sonraki turda tek çağrıda kodlanır (laptopta 60 aramanın 300 metni
    0,84 sn sürdü; tek tek kodlansa 6 sn). Aramaların Grok beklemeleri birbirini durdurmaz."""

    EN_BUYUK_TUR = 64

    def __init__(self, kartlar, model):
        super().__init__(kartlar, model)
        self._sira: list[tuple[str, Future]] = []
        self._kosul = threading.Condition()
        threading.Thread(target=self._kodlayici, name="bge-m3", daemon=True).start()

    def vektor(self, metin):
        return self.vektorler([metin])[0]

    def vektorler(self, metinler):
        isler = [Future() for _ in metinler]
        with self._kosul:
            self._sira.extend(zip(metinler, isler))
            self._kosul.notify()
        return [is_.result() for is_ in isler]

    def _kodla(self, metinler):
        if not CPU_BF16:
            return self.model.encode(metinler, batch_size=len(metinler), normalize_embeddings=True)
        # bf16 destekli işlemcide (Hetzner EPYC Genoa) 2 kat hızlı; sorgu vektörleri fp32 ile 0,9999+ aynı.
        # Kart vektörleri önbellekten fp32 gelir, yalnızca sorgular bf16 kodlanır.
        with torch.autocast("cpu", dtype=torch.bfloat16):
            vek = self.model.encode(metinler, batch_size=len(metinler), normalize_embeddings=True,
                                    convert_to_numpy=False)
        return torch.stack(vek).float().numpy()

    def _kodlayici(self):
        while True:
            with self._kosul:
                while not self._sira:
                    self._kosul.wait()
                tur, self._sira = self._sira[:self.EN_BUYUK_TUR], self._sira[self.EN_BUYUK_TUR:]
            try:
                vek = self._kodla([m for m, _ in tur])
            except Exception as hata:  # o turdaki aramalar düzgün bir hata mesajıyla düşer, kodlayıcı durmaz
                for _, is_ in tur:
                    is_.set_exception(hata)
                continue
            for (_, is_), v in zip(tur, vek):
                is_.set_result(v)


@asynccontextmanager
async def yasam(_):
    anyio.to_thread.current_default_thread_limiter().total_tokens = IS_PARCACIGI
    if CIHAZ == "cuda":
        torch.cuda.set_per_process_memory_fraction(EKRAN_KARTI_PAYI)
    # DEMO_YARIM=1: model bf16 yüklenir (~1,1 GB); belleği dar bilgisayarda deneme sunucusu için
    yarim = {"model_kwargs": {"torch_dtype": torch.bfloat16}} if os.environ.get("DEMO_YARIM") == "1" else {}
    model = SentenceTransformer(MODEL_ADI, device=CIHAZ, **yarim)
    model.max_seq_length = 256
    dizin = TopluDizin(kartlari_oku(), model)
    durum["dizin"] = dizin
    durum["kartlar"] = {kart.id: kart for kart in dizin.kartlar}
    # Havuzun fark özetleri arka planda hesaplanır; ilk yükleme bunu beklemez
    threading.Thread(target=katki.havuz_ozetleri, args=(list(dizin.kartlar),), daemon=True).start()
    # arama ve küfür denetimi aynı LLM bağlantısını kullanır; DEMO_LLM=xai|opencode-go|evren|openai
    # Virgüllü liste: ilki ana sağlayıcı, sonrakiler yedek (ör. "opencode-go,xai"). Anahtarı olmayan atlanır.
    # DEMO_LLM_PAYLAR ("opencode-go:1,xai:1") verilirse aramalar sağlayıcılara yüke göre bölünür; yoksa sıralı yedek.
    paylar = {k.strip(): float(v) for k, _, v in (p.partition(":") for p in os.environ.get("DEMO_LLM_PAYLAR", "").split(",")) if k.strip()}
    durum["llm"] = YedekliLLM([a.strip() for a in os.environ.get("DEMO_LLM", "opencode-go,xai").split(",") if a.strip()],
                              paylar=paylar or None)
    # Router varsayılan olarak girdi iyileştirmenin tarif olasılığını kullanır; DEMO_ROUTER=clef evren'deki clef'e döner.
    karar = KararModeli() if os.environ.get("DEMO_ROUTER", "llm") == "clef" else None
    durum["pipeline"] = Pipeline(dizin, karar, durum["llm"], tarif_siralayici=HizliReranker(), iyilestir=True)
    durum["uretici"] = Uretici(dizin)
    print(f"Hazır: {len(dizin.kartlar)} meme, bge-m3 {CIHAZ}, aynı anda {ES_ZAMANLI_ARAMA} arama. "
          f"Site http://127.0.0.1:{PORT}, rapor http://127.0.0.1:{PORT}/rapor", flush=True)
    yield


app = FastAPI(lifespan=yasam, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/sayfa", StaticFiles(directory=SAYFA), name="sayfa")


def hata_yaniti(kod: int, mesaj: str) -> JSONResponse:
    return JSONResponse({"hata": mesaj}, status_code=kod)


@app.middleware("http")
async def koruma(istek: Request, sonraki):
    istek.state.gelis = time.time()  # yoğunlukta isteğin sunucuya varışıyla aramanın başlaması arasını ölçmek için
    if istek.method not in ("GET", "HEAD", "POST"):
        yanit = hata_yaniti(405, "Bu işlem desteklenmiyor.")
    elif istek.method == "POST" and not _govde_uygun(istek):
        yanit = hata_yaniti(413, "Görsel çok büyük; en fazla 4 MB olabilir." if istek.url.path == "/api/katki"
                            else "İstek çok büyük ya da boyutu belirtilmemiş.")
    elif istek.method == "POST" and not _ayni_kaynak(istek):
        # Başka bir site, ziyaretçinin tarayıcısı üzerinden buraya istek gönderemesin.
        yanit = hata_yaniti(403, "Bu istek başka bir siteden geldi.")
    else:
        yanit = await sonraki(istek)
    for ad, deger in GUVENLIK_BASLIKLARI.items():
        yanit.headers.setdefault(ad, deger)
    return yanit


def _govde_uygun(istek: Request) -> bool:
    # Büyük gövde yalnızca görsel yükleme ucunda; diğer uçlar küçük JSON alır.
    uzunluk = istek.headers.get("content-length", "")
    sinir = katki.EN_BUYUK_DOSYA if istek.url.path == "/api/katki" else EN_BUYUK_GOVDE
    return uzunluk.isdigit() and int(uzunluk) <= sinir


def _ayni_kaynak(istek: Request) -> bool:
    # Vercel'den gelen istekte tarayıcının gördüğü adres X-Forwarded-Host'tadır. Başka bir sitedeki sayfa,
    # ziyaretçinin tarayıcısına bu başlığı koyduramaz.
    kaynak = istek.headers.get("origin")
    return kaynak is None or urlparse(kaynak).netloc in {istek.headers.get("host"), istek.headers.get("x-forwarded-host")}


def istemci_ip(istek: Request) -> str:
    # Vercel'den gelen istekte ziyaretçinin adresi Vercel'in başlıklarındadır; CF-Connecting-IP orada Vercel'in
    # kendi adresi olur. Doğrudan tünelden gelen istekte Cloudflare adresi CF-Connecting-IP'de iletir.
    # Sunucu yalnızca 127.0.0.1'i dinler; bu başlıkları dışarıdan yalnızca tünel koyabilir.
    if istek.headers.get("x-vercel-id"):
        vercel = istek.headers.get("x-vercel-forwarded-for") or istek.headers.get("x-real-ip") \
            or istek.headers.get("x-forwarded-for", "").split(",")[0]
        if vercel.strip():
            return vercel.split(",")[0].strip()
    return istek.headers.get("cf-connecting-ip") or (istek.client.host if istek.client else "")


def ziyaretci(istek: Request) -> str | None:
    kimlik = istek.cookies.get(CEREZ)
    return kimlik if depo.ziyaretci_var_mi(kimlik) else None


@app.get("/")
def ana_sayfa():
    return FileResponse(SAYFA / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/katki")
def katki_sayfasi():
    sayfa_dosyasi = SAYFA / "katki.html"
    if not sayfa_dosyasi.is_file():  # sayfa dosyaları sunucudan sonra kopyalanırsa arada 404 döner
        return hata_yaniti(404, "Bulunamadı.")
    return FileResponse(sayfa_dosyasi, headers={"Cache-Control": "no-cache"})


@app.get("/api/saglik")
def saglik():
    return {"hazir": "pipeline" in durum}


def _deneme_acik(istek: Request) -> bool:
    # Yük denemesi uçları yalnızca ortam değişkenindeki anahtarla açılır; yoksa yok gibidir (404).
    gelen = istek.headers.get("x-deneme-anahtari", "").encode()
    return bool(DENEME_ANAHTARI) and hmac.compare_digest(gelen, DENEME_ANAHTARI.encode())


@app.post("/api/deneme-bekle")
def deneme_bekle(istek: Request):
    """Yük denemesi: arama yapmadan bir aramanın süresi kadar bekler, Grok'a gitmez. Tünelin aynı anda gelen uzun
    istekleri ne hızla geçirdiğini ölçmek için."""
    if not _deneme_acik(istek):
        return hata_yaniti(404, "Bulunamadı.")
    baslama = time.time()
    time.sleep(11)
    return {"gelis": istek.state.gelis, "baslama": baslama}


@app.post("/api/deneme-kodla")
def deneme_kodla(istek: Request):
    """Yük denemesi: bir aramanın beş kodlamasını, aramadaki gibi iki çağrıda yapar (sorgu ve iyileştirilmiş hâli,
    sonra üç HyDE metni); Grok'a gitmez. Toplu kodlamanın yük altındaki süresini ölçmek için."""
    if not _deneme_acik(istek):
        return hata_yaniti(404, "Bulunamadı.")
    bas = time.perf_counter()
    durum["dizin"].vektorler(["Pazartesi sabahı alarm beşinci kez çaldı", "Pazartesi sabahı uyanamadım, geç kaldım"])
    durum["dizin"].vektorler([
        "Haftanın ilk günü alarmı defalarca erteleyen ve geç kaldığını fark edip panikle yataktan fırlayan bir öğrenci.",
        "Alarmın sesine rağmen yorganın altından çıkmak istemeyen, bir beş dakika daha diyerek sabahı kaçıran biri.",
        "Hafta sonunun bittiğini kabullenemeyen, derse zorla kalkan birinin isteksiz ve uykulu yüz ifadesi."])
    return {"kodlama_sn": time.perf_counter() - bas}


@app.get("/api/ben")
def ben(istek: Request):
    """Sayfa açılırken çağrılır; tarayıcının kimliği yoksa yenisi verilir."""
    ip = istemci_ip(istek)
    ip_ozeti = depo.ip_ozeti(ip)
    kimlik = ziyaretci(istek)
    yeni = kimlik is None
    if yeni:
        try:
            kimlik = depo.ziyaretci_olustur(ip_ozeti, istek.headers.get("user-agent", ""), ip)
        except SinirAsildi as sinir:
            return hata_yaniti(429, sinir.mesaj)
    yanit = JSONResponse({
        "kalan": depo.kalan(kimlik, ip_ozeti),
        "katki": katki_durumu(kimlik, ip_ozeti),
        "ornekler": ORNEKLER,
        "meme_sayisi": len(durum["kartlar"]),
        "onizleme": random.sample(list(durum["kartlar"]), min(18, len(durum["kartlar"]))),
    })
    if yeni:
        yanit.set_cookie(CEREZ, kimlik, max_age=60 * 60 * 24 * 30, httponly=True, samesite="lax",
                         secure=istek.url.scheme == "https")
    return yanit


class AramaIstegi(BaseModel):
    sorgu: str
    kufursuz: bool = True  # açıkken kaba_argo etiketli meme'ler hiç aday olmaz
    tur: Literal["hepsi", "resim", "video"] = "hepsi"


class DahaIstegi(BaseModel):
    sorgu_id: int


# "Daha fazla göster" için her aramanın gösterilmemiş adayları (LLM'siz, arama sırasıyla) bellekte tutulur.
ILK_SONUC = 10  # ilk listede gösterilen meme sayısı; "daha fazla" bundan sonra 5'er açar
DAHA_SAYFASI = 5
DAHA_EN_FAZLA = 15
daha_havuzu: OrderedDict[int, tuple[str, list[int]]] = OrderedDict()
daha_kilidi = threading.Lock()


def haric_kumesi(kufursuz: bool, tur: str) -> frozenset[int]:
    """Aramada hiç aday olmayacak kartlar: küfürsüz aramada kaba_argo etiketliler, tür seçiliyse öteki tür."""
    anahtar = ("haric", kufursuz, tur)
    if anahtar not in durum:
        durum[anahtar] = frozenset(
            i for i, k in enumerate(durum["dizin"].kartlar)
            if (kufursuz and "kaba_argo" in k.uyari) or (tur == "video" and not k.video) or (tur == "resim" and k.video))
    return durum[anahtar]


def ek_sonuc(kart) -> dict:
    return {"meme_id": kart.id, "ad": kart.ad, "video": kart.video, "neden": kart.durum, "tepki": None}


# Modelin yazdığı "mem", "memi", "memler"… ekranda "meme", "meme'i", "meme'ler" olarak görünür.
MEM_YAZIMI = re.compile(r"\b([Mm])em(lerinden|lerinde|lerine|lerini|lerin|leri|lere|lerde|lerden|ler|den|de|le|dir|in|i)?\b")


def meme_yaz(metin: str | None) -> str | None:
    if not metin:
        return metin
    return MEM_YAZIMI.sub(lambda m: f"{m.group(1)}eme" + ({"le": "'yle"}.get(m.group(2)) or (f"'{m.group(2)}" if m.group(2) else "")), metin)


def gorunen_ayrinti(c) -> dict:
    """'Nasıl bulundu?' bölümü: sistemin sorgudan ne anladığı ve hangi yoldan aradığı."""
    # Modelin yazdığı metinler; ekrana gitmeden süzülür.
    tepkiler = [t for t in (nezaket.guvenli_cikti(t["tepki"], sinir=40) for t in (c.context or {}).get("tepkiler", [])) if t]
    return {
        "anlasilan": nezaket.guvenli_cikti(meme_yaz(c.iyilestirme["metin"])) if c.iyilestirme else None,
        "router": {"mod": c.router["mod"], "guven": round(c.router["guven"], 2)} if c.router else None,
        "yollar": c.yollar,
        "tepkiler": tepkiler,
        "sure_sn": round(c.sureler.get("toplam", 0), 1),
    }


def kayit_ayrintisi(c) -> dict:
    return {
        "iyilestirme": c.iyilestirme, "router": c.router, "yollar": c.yollar,
        "context": c.context, "uyari": c.uyari, "sureler": c.sureler, "hatalar": c.hatalar, "llm": c.llm,
    }


def tam_kayit(c, denetim: dict | None) -> dict:
    """Aramanın bütün ara adımları: adaylar ve puanları, reranker sırası, model çağrıları, küfür denetimi.
    Döküm bir sebeple çıkarılamazsa kısa özet yazılır; kayıt hiçbir zaman aramayı bozmaz."""
    try:
        kayit = kayit_sozlugu(c, durum["dizin"])
    except Exception as hata:
        kayit = {**kayit_ayrintisi(c), "dokum_hatasi": type(hata).__name__}
    if denetim:
        kayit["nezaket"] = denetim
    return kayit


@app.post("/api/ara")
def ara(veri: AramaIstegi, istek: Request):
    zamanlama = {"gelis": round(istek.state.gelis, 3), "is_bekleme_sn": round(time.time() - istek.state.gelis, 3)}
    kimlik = ziyaretci(istek)
    if not kimlik:
        return hata_yaniti(401, YENILE)
    sorgu = " ".join(veri.sorgu.split())[:EN_UZUN_SORGU]
    if len(sorgu) < 2:
        return hata_yaniti(422, "Biraz daha uzun bir şey yaz.")
    with aktif_kilit:
        if kimlik in aktif:
            return hata_yaniti(409, "Önceki araman sürüyor; bitmesini bekle.")
        aktif.add(kimlik)
    if not arama_yeri.acquire(blocking=False):
        with aktif_kilit:
            aktif.discard(kimlik)
        return hata_yaniti(503, "Şu an çok yoğun; birkaç saniye sonra yeniden dene.")
    try:
        ip = istemci_ip(istek)
        ip_ozeti = depo.ip_ozeti(ip)
        try:
            sorgu_id = depo.sorgu_baslat(kimlik, ip_ozeti, sorgu, ip)
        except SinirAsildi as sinir:
            return hata_yaniti(429, sinir.mesaj)
        bas = time.perf_counter()
        # Talimat kokan girdi (prompt injection denemesi olabilir) engellenmez; kayıtta ve raporda işaretlenir.
        talimat = nezaket.talimat_denemesi(sorgu)
        isaret = {"talimat_denemesi": talimat} if talimat else {}
        # Küfürlü arama çalıştırılmaz; sayfa nazik bir rica ve küfürsüz hâlini, Tuna'ya hakarette admin cevabını gösterir.
        engel, denetim = nezaket.denetle(sorgu, durum["llm"])
        if engel:
            engel["oneri"] = nezaket.guvenli_cikti(meme_yaz(engel["oneri"]), sinir=nezaket.EN_UZUN_ONERI)
            depo.sorgu_bitir(sorgu_id, engel["tur"], time.perf_counter() - bas, [], {"nezaket": denetim, **isaret})
            return {"sorgu_id": sorgu_id, "sonuclar": [], "engel": engel, "kalan": depo.kalan(kimlik, ip_ozeti)}
        secenek, ayar = {}, {}
        if AYAR_ACIK:
            # Kol, deneme için yalnızca sunucunun kendi bilgisayarından zorlanabilir: X-MemeScout-Ayar: puan | havuz
            zorla = istek.headers.get("x-memescout-ayar") if _yerel(istek) else None
            puanli = zorla == "puan" if zorla in ("puan", "havuz") else random.random() < AYAR_PAYI
            secenek = {"aday_sayisi": AYAR_HAVUZU, "gercek_puan": puanli}
            ayar = {"ayar": f"havuz{AYAR_HAVUZU}" + ("+puan" if puanli else "")}
        try:
            haric = haric_kumesi(veri.kufursuz, veri.tur)
            c = durum["pipeline"].calistir(sorgu, k=ILK_SONUC, haric=haric, **secenek)
        except Exception as beklenmeyen:  # kullanıcıya düzgün bir mesaj gider, sorgu sınırdan düşer
            depo.sorgu_bitir(sorgu_id, "hata", time.perf_counter() - bas, None,
                             {"hata": type(beklenmeyen).__name__, "mesaj": str(beklenmeyen)[:300], "nezaket": denetim,
                              **isaret, **ayar})
            return hata_yaniti(502, "Arama şu an yapılamadı; biraz sonra yeniden dene.")
        kartlar = durum["dizin"].kartlar
        # Modelin yazdığı metinler ekrana gitmeden süzülür: kaba ya da talimat kalıntılı açıklama gösterilmez.
        sonuclar = [
            {"meme_id": kartlar[s.indeks].id, "ad": kartlar[s.indeks].ad, "video": kartlar[s.indeks].video,
             "neden": kartlar[s.indeks].durum,  # reranker gerekçe yazmaz; kartın kendi durumu gösterilir
             "tepki": nezaket.guvenli_cikti(s.tepki, sinir=40) if s.tepki and s.tepki != "diğer" else None}
            for s in c.secimler
        ]
        if not sonuclar and not c.uyari:
            # Sonuç model hatası yüzünden çıkmadıysa sorgu sınırdan düşer.
            depo.sorgu_bitir(sorgu_id, "hata", c.sureler.get("toplam", 0), [],
                             {**tam_kayit(c, denetim), **isaret, **ayar})
            return hata_yaniti(502, "Arama şu an yapılamadı; biraz sonra yeniden dene.")
        depo.sorgu_bitir(sorgu_id, "tamam", c.sureler.get("toplam", 0), sonuclar,
                         {**tam_kayit(c, denetim), **zamanlama, **isaret, **ayar, "kufursuz": veri.kufursuz, "tur": veri.tur})
        # Ağır bir durumda (uyarı varsa) şaka meme'i önerilmediği için "daha fazla" da yoktur.
        kartlar_ = durum["dizin"].kartlar
        gosterilen = {kartlar_[s.indeks].aile for s in c.secimler}
        kalan_adaylar = [] if c.uyari else [i for i in tekil(
            dict.fromkeys(c.rerank_havuzu + [a.indeks for a in c.tarif_adaylari]), kartlar_)
            if kartlar_[i].aile not in gosterilen and i not in haric]
        with daha_kilidi:
            daha_havuzu[sorgu_id] = (kimlik, kalan_adaylar[:DAHA_EN_FAZLA])
            while len(daha_havuzu) > 2000:
                daha_havuzu.popitem(last=False)
        return {"sorgu_id": sorgu_id, "sonuclar": sonuclar, "uyari": nezaket.guvenli_cikti(meme_yaz(c.uyari)),
                "ayrinti": gorunen_ayrinti(c), "kalan": depo.kalan(kimlik, ip_ozeti), "daha_var": bool(kalan_adaylar)}
    finally:
        arama_yeri.release()
        with aktif_kilit:
            aktif.discard(kimlik)


# --- şablondan meme üretme -------------------------------------------------------------------

URETILEN = VERI_DOSYASI.parent / "uretilen"
uretim_yeri = threading.BoundedSemaphore(4)  # aynı anda en fazla bu kadar üretim; her biri bir LLM çağrısı yapar


class UretIstegi(BaseModel):
    sablon_id: str
    durum: str = ""
    kutular: list[str] | None = None  # verilirse LLM'e gidilmez, yalnızca yazılar yeniden basılır
    kufursuz: bool = True


class SanaOzelIstegi(BaseModel):
    sorgu: str
    kufursuz: bool = True


def _kaydet_uretilen(veri: bytes) -> str:
    URETILEN.mkdir(parents=True, exist_ok=True)
    ad = f"{secrets.token_hex(10)}.webp"
    (URETILEN / ad).write_bytes(veri)
    return f"/uretilen/{ad}"


def _uretim(uretici, sablon_id: str, yazilar: list[str]) -> dict:
    return {**uretici.ozet(sablon_id), "yazilar": yazilar, "gorsel": _kaydet_uretilen(uretici.bas(sablon_id, yazilar))}


@app.get("/api/sablonlar")
def sablonlar(istek: Request):
    """Ana sayfadaki "Kendi meme'ini yarat" listesi: üretimde kullanılabilen şablonlar."""
    if not ziyaretci(istek):
        return hata_yaniti(401, YENILE)
    uretici = durum["uretici"]
    return {"sablonlar": [{"id": sid, "ad": uretici.sablonlar[sid]["ad"]} for sid in uretici.idler]}


@app.post("/api/uret")
def uret(veri: UretIstegi, istek: Request):
    """Kullanıcının seçtiği şablon ve durum: kutu yazıları LLM'le yazılır, görsele basılır. `kutular` verilirse
    kullanıcının düzelttiği yazılar LLM'siz yeniden basılır."""
    kimlik = ziyaretci(istek)
    if not kimlik:
        return hata_yaniti(401, YENILE)
    uretici = durum["uretici"]
    if veri.sablon_id not in uretici.sablonlar:
        return hata_yaniti(404, "Bu şablonla meme üretilemiyor.")
    if veri.kutular is not None:
        yazilar = [" ".join(str(k).split())[:120] for k in veri.kutular]
        if nezaket.tara(" ".join(yazilar))["kesin"]:
            return hata_yaniti(422, "Yazılarda küfür var; biraz daha nazik yazar mısın?")
        return _uretim(uretici, veri.sablon_id, yazilar)
    metin = " ".join(veri.durum.split())[:EN_UZUN_SORGU]
    if len(metin) < 3:
        return hata_yaniti(422, "Durumunu biraz daha anlat.")
    if not uretim_yeri.acquire(blocking=False):
        return hata_yaniti(503, "Şu an çok yoğun; birkaç saniye sonra yeniden dene.")
    try:
        yazilar, _ = uretici.doldur(durum["llm"], metin, [veri.sablon_id], kufursuz=veri.kufursuz)
    except Exception:
        return hata_yaniti(502, "Yazılar şu an yazılamadı; biraz sonra yeniden dene.")
    finally:
        uretim_yeri.release()
    if veri.sablon_id not in yazilar:
        return {"uymadi": True, **uretici.ozet(veri.sablon_id)}
    return _uretim(uretici, veri.sablon_id, yazilar[veri.sablon_id])


@app.post("/api/sana_ozel")
def sana_ozel(veri: SanaOzelIstegi, istek: Request):
    """Arama sürerken arkada çalışır: sorguya ALT_SINIR'ı geçen şablon varsa onlarla meme üretir, yoksa boş döner."""
    if not ziyaretci(istek):
        return hata_yaniti(401, YENILE)
    sorgu = " ".join(veri.sorgu.split())[:EN_UZUN_SORGU]
    bulgu = nezaket.tara(sorgu)
    if len(sorgu) < 3 or bulgu["kesin"] or bulgu["supheli"]:
        return {"memeler": []}
    uretici = durum["uretici"]
    secilen = uretici.sec(sorgu)
    if not secilen:
        return {"memeler": []}
    if not uretim_yeri.acquire(blocking=False):
        return {"memeler": []}
    try:
        yazilar, _ = uretici.doldur(durum["llm"], sorgu, [sid for sid, _ in secilen], kufursuz=veri.kufursuz)
    except Exception:
        return {"memeler": []}
    finally:
        uretim_yeri.release()
    return {"memeler": [{**_uretim(uretici, sid, yazilar[sid]), "puan": round(p, 3)} for sid, p in secilen if sid in yazilar]}


@app.get("/uretilen/{ad}")
def uretilen(ad: str):
    if not re.fullmatch(r"[0-9a-f]{20}\.webp", ad) or not (URETILEN / ad).is_file():
        return hata_yaniti(404, "Bulunamadı.")
    return FileResponse(URETILEN / ad, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/daha")
def daha(veri: DahaIstegi, istek: Request):
    """Aynı aramanın sıradaki adayları; LLM çağrısı yok, anında döner. Yalnızca aramayı yapan tarayıcı alabilir."""
    kimlik = ziyaretci(istek)
    if not kimlik:
        return hata_yaniti(401, YENILE)
    with daha_kilidi:
        kayit = daha_havuzu.get(veri.sorgu_id)
        if not kayit or kayit[0] != kimlik:
            return hata_yaniti(404, "Bu aramanın devamı yok; yeniden ara.")
        sayfa, kalan = kayit[1][:DAHA_SAYFASI], kayit[1][DAHA_SAYFASI:]
        daha_havuzu[veri.sorgu_id] = (kimlik, kalan)
    kartlar = durum["dizin"].kartlar
    return {"sonuclar": [ek_sonuc(kartlar[i]) for i in sayfa], "daha_var": bool(kalan)}


@app.get("/gorsel/{meme_id}/asil")
def asil_dosya(meme_id: str, istek: Request):
    """Meme'in asıl dosyası (videoda tam kalite); meme sayfası ve indirme için."""
    if not ziyaretci(istek):
        return hata_yaniti(401, YENILE)
    kart = durum["kartlar"].get(meme_id)
    if kart is None:
        return hata_yaniti(404, "Böyle bir meme yok.")
    return FileResponse(kart.gorsel, headers={"Cache-Control": "private, max-age=86400"})


@app.get("/gorsel/{meme_id}/onizleme")
def paylasim_onizlemesi(meme_id: str):
    """Bağlantı önizlemesi (WhatsApp, Telegram…) için kapak; bu botların çerezi olmadığı için kimlik istenmez."""
    kart = durum["kartlar"].get(meme_id)
    if kart is None:
        return hata_yaniti(404, "Böyle bir meme yok.")
    return FileResponse(kart.resim, headers={"Cache-Control": "public, max-age=86400"})


ETIKET_ADLARI = {
    "bikkinlik": "bıkkınlık", "caresizlik": "çaresizlik", "hayal_kirikligi": "hayal kırıklığı", "ofke": "öfke",
    "panik": "panik", "saskinlik": "şaşkınlık", "sevimlilik": "sevimlilik", "sevinc_zafer": "sevinç", "suphe": "şüphe",
    "umursamazlik": "umursamazlık", "ustunluk_kibir": "kibir", "utanc": "utanç",
    "alay_etme": "alay", "gecistirme": "geçiştirme", "kabullenme": "kabullenme", "kendiyle_dalga_gecme": "kendiyle dalga",
    "onaylama": "onaylama", "ovme": "övme", "reddetme": "reddetme", "sikayet_isyan": "isyan", "tepki_gosterme": "tepki",
    "uyarma": "uyarma", "abarti": "abartı", "absurt": "absürt", "bariz_olani_soyleme": "bariz olanı söyleme",
    "beklenti_gerceklik_zitligi": "beklenti ve gerçek", "ironi": "ironi", "karsilastirma": "karşılaştırma",
    "kendini_kucumseme": "kendini küçümseme", "kulturel_gonderme": "kültürel gönderme",
    "kaba_argo": "kaba dil", "hassas": "hassas konu", "politik": "politik",
}


def _etiket(ad: str) -> str:
    return ETIKET_ADLARI.get(ad, ad.replace("_", " "))


@app.get("/meme/{meme_id}", response_class=HTMLResponse)
def meme_sayfasi(meme_id: str, istek: Request):
    """Meme'in kendi sayfası: asıl kalite, durum, replik, etiketler ve paylaşma. Bağlantı önizlemesi için
    og etiketleri sunucuda yazılır; medya sayfa açılınca meme.js ile yüklenir."""
    kart = durum["kartlar"].get(meme_id)
    if kart is None:
        return HTMLResponse("<!doctype html><meta charset=utf-8><title>Bulunamadı</title><p>Böyle bir meme yok. "
                            "<a href='/'>Aramaya dön</a></p>", status_code=404)
    h = html.escape
    host = istek.headers.get("x-forwarded-host") or istek.headers.get("host") or ""
    sema = "http" if host.startswith(("127.0.0.1", "localhost")) else "https"
    kok = f"{sema}://{host}"
    kimlik = quote(kart.id, safe="")
    etiketler = "".join(f"<span class='etiket'>{h(_etiket(e))}</span>" for e in kart.duygu + kart.niyet + kart.mekanizma)
    uyari = "".join(f"<span class='etiket uyari'>{h(_etiket(e))}</span>" for e in kart.uyari)
    sablon = (SAYFA / "meme.html").read_text(encoding="utf-8")
    alanlar = {
        "AD": h(kart.ad), "KIMLIK": h(kart.id), "KIMLIK_URL": kimlik, "VIDEO": "1" if kart.video else "0", "SABLON": "1" if kart.id in durum["uretici"].sablonlar else "0",
        "OG_RESIM": h(f"{kok}/gorsel/{kimlik}/onizleme"), "OG_URL": h(f"{kok}/meme/{kimlik}"),
        "OG_ACIKLAMA": h(kart.durum), "DURUM": h(kart.durum),
        "KAYNAK": f"<p class='kaynak'>{h(kart.kaynak)}</p>" if kart.kaynak else "",
        "REPLIK": f"<section><h2>Replik</h2><blockquote>{h(kart.replik)}</blockquote></section>" if kart.replik else "",
        "ETIKETLER": etiketler + uyari,
    }
    for ad, deger in alanlar.items():
        sablon = sablon.replace("{{" + ad + "}}", deger)
    return HTMLResponse(sablon, headers={"Cache-Control": "no-cache"})


@app.get("/gorsel/{meme_id}")
def gorsel(meme_id: str, istek: Request):
    if not ziyaretci(istek):
        return hata_yaniti(401, YENILE)
    kart = durum["kartlar"].get(meme_id)
    if kart is None:
        return hata_yaniti(404, "Böyle bir meme yok.")
    return FileResponse(kart.resim, headers={"Cache-Control": "private, max-age=86400"})


@app.get("/gorsel/{meme_id}/video")
def video(meme_id: str, istek: Request):
    """Video meme'nin hafif kopyası. /gorsel altında durur ki Vercel'in mevcut yönlendirmesi bunu da tünele geçirsin;
    FileResponse Range isteklerini destekler, tarayıcı videoyu parça parça ve hemen oynatır."""
    if not ziyaretci(istek):
        return hata_yaniti(401, YENILE)
    kart = durum["kartlar"].get(meme_id)
    if kart is None or not kart.video:
        return hata_yaniti(404, "Böyle bir video yok.")
    return FileResponse(kart.oynatma, media_type="video/mp4", headers={"Cache-Control": "private, max-age=86400"})


class OyIstegi(BaseModel):
    sorgu_id: int
    meme_id: str
    deger: Literal[-1, 0, 1]


@app.post("/api/oy")
def oy(veri: OyIstegi, istek: Request):
    kimlik = ziyaretci(istek)
    if not kimlik:
        return hata_yaniti(401, YENILE)
    if not depo.oy_ver(kimlik, veri.sorgu_id, veri.meme_id, veri.deger):
        return hata_yaniti(404, "Bu sonuç bulunamadı.")
    return {"tamam": True}


def katki_durumu(kimlik: str, ip_ozeti: str) -> dict:
    """Sayfada yazan katkı sınırları ve kalan hak; disk dolmak üzereyse yükleme kapalı görünür."""
    bilgi = depo.katki_kalan(kimlik, ip_ozeti)
    if not katki.disk_yeterli(KATKI_KLASORU):
        bilgi.update(acik=False, kalan=0)
    return bilgi


@app.post("/api/katki")
async def katki_yukle(istek: Request):
    """Tek bir görsel yüklenir; gövde görselin kendisidir (form değil). Sınırlar depoda, doğrulama katki.py'de."""
    kimlik = ziyaretci(istek)
    if not kimlik:
        return hata_yaniti(401, YENILE)
    if istek.headers.get("content-type", "").split(";")[0].strip().lower() not in katki.TURLER:
        return hata_yaniti(415, "Yalnızca JPEG, PNG ya da WebP görsel yükleyebilirsin.")
    with aktif_kilit:
        if katki_aktif.get(kimlik, 0) >= 2:
            return hata_yaniti(409, "Önceki yüklemelerin sürüyor; bitmesini bekle.")
        katki_aktif[kimlik] = katki_aktif.get(kimlik, 0) + 1
    try:
        veri = await istek.body()
        ip = istemci_ip(istek)
        ip_ozeti = depo.ip_ozeti(ip)
        try:
            if not katki.disk_yeterli(KATKI_KLASORU):
                raise SinirAsildi(KATKI_KAPANDI)
            katki_id = depo.katki_baslat(kimlik, ip_ozeti, ip)
        except SinirAsildi as sinir:
            return JSONResponse({"hata": sinir.mesaj, "kalan": katki_durumu(kimlik, ip_ozeti)}, status_code=429)
        try:
            alanlar = await run_in_threadpool(katki.kaydet, veri, KATKI_KLASORU, list(durum["kartlar"].values()),
                                              depo.katki_ozetleri())
        except katki.GecersizGorsel as gecersiz:
            depo.katki_bitir(katki_id, "hata", hata=gecersiz.mesaj, kaynak_bayt=len(veri))
            return hata_yaniti(422, gecersiz.mesaj)
        except katki.Yogun:
            depo.katki_bitir(katki_id, "hata", hata="yoğun", kaynak_bayt=len(veri))
            return hata_yaniti(503, "Şu an çok yoğun; birkaç saniye sonra yeniden dene.")
        except Exception as beklenmeyen:  # disk hatası gibi; kayıt "sürüyor" diye kalmasın
            depo.katki_bitir(katki_id, "hata", hata=type(beklenmeyen).__name__, kaynak_bayt=len(veri))
            return hata_yaniti(500, "Görsel kaydedilemedi; biraz sonra yeniden dene.")
        depo.katki_bitir(katki_id, "tamam", kaynak_bayt=len(veri), **alanlar)
        return {"tamam": True, "kalan": katki_durumu(kimlik, ip_ozeti)}
    finally:
        with aktif_kilit:
            katki_aktif[kimlik] -= 1
            if not katki_aktif[kimlik]:
                del katki_aktif[kimlik]


@app.post("/api/olay")
async def olay(istek: Request):
    govde = await istek.body()
    try:
        olaylar = json.loads(govde)
    except (ValueError, RecursionError):
        return hata_yaniti(422, "Kayıt okunamadı.")
    if not isinstance(olaylar, list):
        return hata_yaniti(422, "Kayıt okunamadı.")
    kimlik = ziyaretci(istek)
    # IP'yi yalnızca sunucu yazar; tarayıcının gönderdiği "ip" alanı atılır.
    olaylar = [{k: v for k, v in o.items() if k != "ip"} for o in olaylar[:OLAY_SINIRI if kimlik else KIMLIKSIZ_OLAY]
               if isinstance(o, dict)]
    if not kimlik:
        # Kimlik alamayan (sayfası açılamayan) ziyaretçi raporda IP'sinden ve tarayıcısından tanınsın.
        ek = {"ip": istemci_ip(istek), "ua": istek.headers.get("user-agent", "")[:200]}
        olaylar = [{**o, **ek} for o in olaylar]
    depo.olaylar_ekle(kimlik, olaylar)
    return {"tamam": True}


# ------------------------------------------------------------------ rapor (yalnızca bu bilgisayardan)

# Tünelden ya da Vercel'den gelen her istekte bu başlıklardan biri bulunur; bu bilgisayardan açılan sayfada hiçbiri yoktur.
DISARIDAN = ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "x-forwarded-host", "x-vercel-id")
# Rapor betik çalıştırmaz; yalnızca kendi stilini ve meme görsellerini yükler.
RAPOR_BASLIKLARI = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; base-uri 'none'; "
                               "form-action 'none'; frame-ancestors 'none'",
    "Cache-Control": "no-store",
}
DURUM_ADLARI = {"tamam": "tamam", "hata": "hata", "suruyor": "sürüyor", "kufur": "küfür, durduruldu",
                "admin": "Tuna'ya hakaret, durduruldu"}
OZET_ADLARI = {
    "ziyaretci": "Ziyaretçi (farklı tarayıcı; telefon ve bilgisayar iki sayılır)",
    "ip": "Farklı IP adresi (yaklaşık kişi ya da ağ)", "acilis": "Sayfa açılışı", "arayan": "Arama yapan ziyaretçi",
    "sorgu": "Tamamlanan arama", "hatali_sorgu": "Hata veren arama",
    "kufur": "Küfür yüzünden durdurulan arama", "admin": "Tuna'ya hakaret (admin cevabı verildi)",
    "ortalama_sure": "Ortalama arama süresi (sn)", "begeni": "👍 Uydu oyu", "begenmeme": "👎 Uymadı oyu",
    "katki": "Yüklenen meme (kabul edilen katkı)", "sorunlu_acilis": "Sorunlu açılış (son 24 saat)",
    "aramadan_ayrilan": "Sonucu beklemeden ayrılma",
    "olu_tiklama": "Tıklanamayan yere tıklama", "sinirli_tiklama": "Art arda sinirli tıklama",
}
# Yük testlerinin kimlikleri (prova, kapasite testi) ve bu bilgisayardan yapılan denemeler gerçek kullanım sayılmaz.
TEST_TARAYICI_ONEKI = "MemeScout-"
YEREL_IPLER = ("127.0.0.1", "::1")
OY_ISARETLERI = {1: ("oy-iyi", "👍 uydu"), -1: ("oy-kotu", "👎 uymadı")}
# Uygulama içi tarayıcılar önce: Instagram'ın tarayıcısı da kendini Chrome ya da Safari diye tanıtır.
TARAYICILAR = [
    (r"Instagram", "Instagram içi"), (r"FBAN|FBAV|FB_IAB", "Facebook içi"), (r"musical_ly|BytedanceWebview", "TikTok içi"),
    (r"Snapchat", "Snapchat içi"), (r"Twitter", "X içi"), (r"LinkedInApp", "LinkedIn içi"),
    (r"SamsungBrowser/(\d+)", "Samsung Internet"), (r"YaBrowser/(\d+)", "Yandex"), (r"OPR/(\d+)", "Opera"),
    (r"Edg(?:A|iOS)?/(\d+)", "Edge"), (r"(?:Firefox|FxiOS)/(\d+)", "Firefox"), (r"CriOS/(\d+)", "Chrome"),
    (r"Chrome/(\d+)", "Chrome"), (r"Version/(\d+).*Safari", "Safari"),
]
# Eşleşen ürün adının tamamı raporda görünür (HeadlessChrome/141, curl/8.4, WhatsApp/2.24…)
BOT = re.compile(r"[\w.\-/]*(?:bot\b|crawl|spider|headless|curl|wget|python|httpx|node-fetch|go-http|vercel|"
                 r"facebookexternalhit|whatsapp)[\w.\-/]*", re.I)
RAPOR_STILI = """
body{font:15px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;background:#f7f8fa;color:#202534;margin:0;padding:24px}
h1{margin:0 0 4px;font-size:24px}h2{margin:30px 0 10px;font-size:19px}a{color:#4f42c4;font-weight:600}
.ust{color:#5b6172;margin:0 0 6px}.kaydir{overflow-x:auto}
table{border-collapse:collapse;background:#fff;margin:6px 0 10px;font-size:14px}
th,td{border:1px solid #e3e6ec;padding:6px 10px;text-align:left;vertical-align:top}th{background:#f1f0ff}
.arama{background:#fff;border:1px solid #e3e6ec;border-radius:12px;padding:12px 16px;margin:0 0 12px;max-width:1180px}
.arama header{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:13px;color:#5b6172}
.metin{font-size:17px;font-weight:650;margin:6px 0 2px;white-space:pre-wrap;overflow-wrap:anywhere}
.anlasilan,.not{font-size:14px;color:#5b6172;margin:2px 0 0}.not.hata{color:#b42318}.not.talimat{color:#9a5b00;font-weight:600}
.durum{font-weight:700}.durum.tamam{color:#1a7f4b}.durum.hata{color:#b42318}.durum.kufur,.durum.admin{color:#9a5b00}
.memeler{list-style:none;display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px;padding:0;margin:10px 0 0}
.memeler li{display:grid;grid-template-columns:72px 1fr;column-gap:10px;align-content:start;font-size:13.5px}
.memeler img{width:72px;height:72px;object-fit:cover;border-radius:8px;background:#eeeaff;grid-row:span 4}
.ad{font-weight:650}.kimlik{color:#868c9c;font-size:12px}
.neden{color:#5b6172;font-size:12.5px;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.oy-iyi{color:#1a7f4b;font-weight:700}.oy-kotu{color:#b42318;font-weight:700}.oy-yok{color:#868c9c}
"""


def _yerel(istek: Request) -> bool:
    return (not any(istek.headers.get(ad) for ad in DISARIDAN)
            and istek.client is not None and istek.client.host in ("127.0.0.1", "::1"))


def _tr_saati(deger: str | None) -> str:
    return datetime.fromisoformat(deger).astimezone(TR).strftime("%d.%m %H:%M:%S") if deger else "–"


def ziyaretci_turu(ip: str | None, ua: str | None) -> str:
    """Raporda ayrı sayılsın diye: "test" (yük testi kimliği ya da bu bilgisayar), "bot" ya da "gercek"."""
    if (ua or "").startswith(TEST_TARAYICI_ONEKI) or ip in YEREL_IPLER:
        return "test"
    return "bot" if ua and BOT.search(ua) else "gercek"


def cihaz_ozeti(ua: str | None) -> str:
    """Tarayıcının kendini tanıttığı satırdan cihaz türü, işletim sistemi ve tarayıcı. Kişinin adı bu satırda hiç
    yoktur; Android'de Chrome cihaz modelini ve sürümü de gizler ("Android 10; K")."""
    if not ua:
        return "bilinmiyor"
    if m := BOT.search(ua):
        return f"bot ya da otomatik araç ({m.group()[:40]})"
    tur = "telefon" if re.search(r"Mobile|iPhone", ua) else "tablet" if re.search(r"iPad|Tablet|Android", ua) else "masaüstü"
    if m := re.search(r"iPhone OS (\d+)_(\d+)", ua):
        sistem = f"iPhone, iOS {m[1]}.{m[2]}"
    elif m := re.search(r"iPad.*? OS (\d+)_(\d+)", ua):
        sistem = f"iPad, iPadOS {m[1]}.{m[2]}"
    elif m := re.search(r"Android ([\d.]+)(?:; ([^;)]+))?", ua):
        model = re.sub(r"\s*Build/.*", "", m[2] or "").strip()
        sistem = ("Android, model gizli" if model == "K"
                  else f"Android {m[1]}" + ("" if model in ("", "wv", "Mobile", "Tablet") else f", {model}"))
    else:
        sistem = next((ad for anahtar, ad in (("Windows", "Windows"), ("Macintosh", "Mac (iPad de olabilir)"),
                                               ("CrOS", "ChromeOS"), ("Linux", "Linux")) if anahtar in ua), "bilinmeyen sistem")
    tarayici = "bilinmeyen tarayıcı"
    for desen, ad in TARAYICILAR:
        if m := re.search(desen, ua):
            tarayici = f"{ad} {m[1]}" if m.groups() and m[1] else ad
            break
    return f"{tur} · {sistem} · {tarayici}"


def _ekran(ekran: dict | None) -> str:
    if not ekran or "genislik" not in ekran:
        return "–"
    return f"{ekran['genislik']}×{ekran.get('yukseklik', '?')}" + (", dokunmatik" if ekran.get("dokunmatik") else "")


def _h(deger) -> str:
    """Rapora yazılan her değer kaçışlanır: sorgular ve tarayıcı satırları ziyaretçiden gelir."""
    if deger is None or deger == "":
        return "–"
    if isinstance(deger, float):
        return f"{deger:.1f}"
    return html.escape(str(deger))


def _hucre(deger, ipucu: str | None = None, ham: str | None = None) -> str:
    """Tablo hücresi; ham verilirse önceden kaçışlanmış HTML olarak yazılır (bağlantı gibi)."""
    baslik = f' title="{html.escape(ipucu)}"' if ipucu else ""
    return f"<td{baslik}>{ham if ham is not None else _h(deger)}</td>"


def _tablo(basliklar: list[str], satirlar: list[str]) -> str:
    bas = "".join(f"<th>{html.escape(b)}</th>" for b in basliklar)
    govde = "".join(satirlar) or f"<tr><td colspan='{len(basliklar)}'>Henüz kayıt yok.</td></tr>"
    return f"<div class='kaydir'><table><thead><tr>{bas}</tr></thead><tbody>{govde}</tbody></table></div>"


SORUN_ADLARI = {
    "gozcu_basladi": "sayfa yüklenmeye başladı", "yukleme_suresi": "yükleme", "sayfa_acildi": "sayfa betiği çalıştı",
    "acilis_hatasi": "sunucuya ulaşılamadı", "acilis_duzeldi": "sunucuya bağlandı", "js_hatasi": "JavaScript hatası",
    "kaynak_hatasi": "dosya yüklenemedi", "csp_ihlali": "güvenlik kuralı engelledi", "konsol": "konsol",
    "takildi": "15 saniyede açılmadı", "arama_hatasi": "arama hatası", "sayfadan_ayrildi": "sayfadan çıktı",
}


def _olay_ozeti(tur: str, a: dict) -> str:
    """Açılış sorunları tablosunda bir olay: ne oldu ve ayrıntısı, düz metin (kaçışlama çağıranda)."""
    ayrinti = {
        "gozcu_basladi": f"{a.get('baglanti') or '?'} bağlantı, çerez {'açık' if a.get('cerez') else 'KAPALI'}, "
                         f"{'çevrimiçi' if a.get('cevrimici') else 'ÇEVRİMDIŞI'}, pencere {a.get('pencere')}",
        "yukleme_suresi": f"ilk bayt {a.get('ilk_bayt')} ms, sayfa {a.get('yuklendi')} ms",
        "acilis_hatasi": f"durum {a.get('durum')}, {a.get('deneme')}. deneme",
        "acilis_duzeldi": f"{a.get('deneme')}. denemede, {round((a.get('bekleme_ms') or 0) / 1000)} sn sonra",
        "js_hatasi": f"{a.get('mesaj')} ({a.get('dosya') or '?'}:{a.get('satir') or '?'})",
        "kaynak_hatasi": f"{a.get('etiket')} {a.get('dosya')}",
        "csp_ihlali": f"{a.get('yonerge')} {a.get('engellenen')}",
        "konsol": f"{a.get('seviye')}: {a.get('mesaj')}",
        "takildi": f"belge {a.get('hazir')}; ekranda: {a.get('durum_yazisi') or a.get('hata_yazisi') or 'boş'}; "
                   f"ortak dosya {'çalıştı' if a.get('ortak_calisti') else 'ÇALIŞMADI'}",
        "arama_hatasi": f"durum {a.get('durum')}",
        "sayfadan_ayrildi": f"{round((a.get('sayfada_ms') or 0) / 1000)} sn sonra",
    }.get(tur, "")
    return SORUN_ADLARI.get(tur, tur) + (f": {ayrinti}" if ayrinti else "")


def _acilis_sorunlari(oturumlar: list[dict]) -> str:
    satirlar = []
    for s in oturumlar:
        ilk = datetime.fromisoformat(s["ilk"])
        olaylar = "<br>".join(
            f"+{(datetime.fromisoformat(o['zaman']) - ilk).total_seconds():.0f} sn · {html.escape(_olay_ozeti(o['tur'], o['ayrinti']))}"
            for o in s["olaylar"] if o["tur"] not in ("tiklama", "sayfa_gizlendi", "sayfaya_donuldu"))
        kim = _kisi_baglantisi(s["ziyaretci_id"]) if s["ziyaretci_id"] else "kimlik alamadı"
        satirlar.append(f"<tr>{_hucre(_tr_saati(s['ilk']))}{_hucre(None, ham=kim)}{_hucre(s['ip'])}"
                        f"{_hucre(cihaz_ozeti(s['tarayici']), ipucu=s['tarayici'])}{_hucre(None, ham=olaylar)}</tr>")
    return _tablo(["Açılış", "Kişi", "IP", "Cihaz", "Olaylar (açılıştan sonra)"], satirlar)


def _kisi_baglantisi(kimlik: str | None) -> str:
    if not kimlik:
        return "–"
    return f"<a href='/rapor?kisi={quote(kimlik, safe='')}'>kişi {html.escape(kimlik[:8])}</a>"


def _arama_karti(a: dict) -> str:
    ayrinti = a["ayrinti"] or {}
    sure = f" · {a['sure_sn']:.1f} sn" if a["sure_sn"] is not None else ""
    ust = "".join(f"<span>{p}</span>" for p in (
        f"#{a['id']}", html.escape(_tr_saati(a["zaman"])), _kisi_baglantisi(a["ziyaretci_id"]), _h(a["ip"]),
        html.escape(cihaz_ozeti(a["tarayici"])),
    )) + f"<span class='durum {html.escape(a['durum'])}'>{html.escape(DURUM_ADLARI.get(a['durum'], a['durum']))}{sure}</span>"
    if ayrinti.get("ayar"):
        ust += f"<span>{html.escape(AYAR_ADLARI.get(ayrinti['ayar'], str(ayrinti['ayar'])))}</span>"
    parcalar = [f"<header>{ust}</header>", f"<p class='metin'>{html.escape(a['metin'])}</p>"]
    if ayrinti.get("talimat_denemesi"):
        parcalar.append("<p class='not talimat'>Talimat denemesi olabilir (arama yine yapıldı): "
                        + html.escape(" · ".join(map(str, ayrinti["talimat_denemesi"]))) + "</p>")
    # Modelin yazdığı metinler sayfadaki gibi "meme" yazımıyla gösterilir.
    anlasilan = meme_yaz((ayrinti.get("iyilestirme") or {}).get("metin"))
    if anlasilan and anlasilan != a["metin"]:
        parcalar.append(f"<p class='anlasilan'>Sistemin anladığı: {html.escape(anlasilan)}</p>")
    denetim = ayrinti.get("nezaket") or {}
    if a["durum"] == "admin":
        # Gösterilen metin kayıttadır; kaydında olmayan eski aramalarda "Admin senden daha akıllı" gösterilmişti.
        gosterilen = denetim.get("mesaj") or "Admin senden daha akıllı"
        parcalar.append(f"<p class='not'>Gösterilen: “{html.escape(gosterilen)}”</p>")
    elif a["durum"] == "kufur":
        oneri = meme_yaz(denetim.get("oneri"))
        parcalar.append("<p class='not'>Önerilen küfürsüz hâli: " + (f"“{html.escape(oneri)}”" if oneri else "yok") + "</p>")
    elif denetim.get("karar") == "temiz":
        parcalar.append(f"<p class='not'>Küfür denetimi: şüpheli kelime vardı, Grok temiz buldu ({_h(denetim.get('sure_sn'))} sn)</p>")
    if ayrinti.get("uyari"):
        parcalar.append(f"<p class='not'>Uyarı: {html.escape(meme_yaz(str(ayrinti['uyari'])))}</p>")
    hatalar = ayrinti.get("hatalar") or ([f"{ayrinti['hata']}: {ayrinti.get('mesaj', '')}"] if ayrinti.get("hata") else [])
    if hatalar:
        parcalar.append(f"<p class='not hata'>Hata: {html.escape('; '.join(map(str, hatalar))[:400])}</p>")
    memeler = []
    for sira, s in enumerate(a["sonuc"], 1):
        sinif, oy = OY_ISARETLERI.get(a["oylar"].get(s["meme_id"]), ("oy-yok", "oy yok"))
        neden = html.escape(s.get("neden") or "")
        memeler.append(
            f"<li><img src='/rapor/gorsel/{quote(s['meme_id'], safe='')}' alt='' loading='lazy'>"
            f"<span class='ad'>{sira}. {html.escape(s.get('ad') or '')}</span>"
            f"<span class='kimlik'>{html.escape(s['meme_id'])}</span><span class='{sinif}'>{oy}</span>"
            f"<span class='neden' title='{neden}'>{neden}</span></li>")
    if memeler:
        parcalar.append(f"<ol class='memeler'>{''.join(memeler)}</ol>")
    return f"<article class='arama'>{''.join(parcalar)}</article>"


@app.get("/rapor", response_class=HTMLResponse)
def rapor(istek: Request):
    if not _yerel(istek):
        return hata_yaniti(404, "Bulunamadı.")
    kisi = istek.query_params.get("kisi") or None
    hepsi = istek.query_params.get("hepsi") == "1"
    testler = istek.query_params.get("testler") == "1"  # yük testleri ve otomatik araçlar da listelensin mi
    veri = depo.rapor(ziyaretci_turu)
    aramalar = depo.aramalar(None if hepsi or kisi or not testler else 100, ziyaretci_id=kisi)
    ziyaretciler = depo.ziyaretciler(1000)
    sorunlar = depo.acilis_sorunlari()
    if not testler:
        aramalar = [a for a in aramalar if ziyaretci_turu(a["ip"], a["tarayici"]) == "gercek"][:None if hepsi or kisi else 100]
        ziyaretciler = [z for z in ziyaretciler if ziyaretci_turu(z["ip"], z["tarayici"]) == "gercek"]
        sorunlar = [s for s in sorunlar if ziyaretci_turu(s["ip"], s["tarayici"]) == "gercek"]
    veri["ozet"]["sorunlu_acilis"] = (len(sorunlar), None)

    ozet = _tablo(["Ölçü", "Toplam", "Bugün"], [f"<tr>{_hucre(OZET_ADLARI.get(k, k))}{_hucre(toplam)}{_hucre(bugun)}</tr>"
                                                for k, (toplam, bugun) in veri["ozet"].items()])
    ayri = veri["ayri"]
    ayri_notu = (f"<p class='ust'>Özet yalnızca gerçek ziyaretçileri sayar. Ayrı tutulanlar: yük testleri ve sunucunun "
                 f"kendi bilgisayarından yapılan denemeler ({ayri['test']['kimlik']} kimlik, {ayri['test']['arama']} arama) "
                 "ve otomatik araçlar "
                 f"({ayri['bot']['kimlik']} tarayıcı, {ayri['bot']['arama']} arama). "
                 + ("<a href='/rapor'>Listelerde yalnızca gerçek ziyaretçiler</a>" if testler
                    else "<a href='/rapor?testler=1'>Listelerde testleri ve botları da göster</a>") + "</p>")
    kisiler = _tablo(
        ["Kişi", "İlk geliş", "IP", "Cihaz", "Ekran", "Arama", "Durdurulan", "👍", "👎", "Son arama"],
        ["<tr>" + _hucre(None, ham=_kisi_baglantisi(z["id"])) + _hucre(_tr_saati(z["zaman"])) + _hucre(z["ip"])
         + _hucre(cihaz_ozeti(z["tarayici"]), ipucu=z["tarayici"]) + _hucre(_ekran(z["ekran"])) + _hucre(z["arama"])
         + _hucre(z["durdurulan"]) + _hucre(z["begeni"]) + _hucre(z["begenmeme"]) + _hucre(_tr_saati(z["son_arama"])) + "</tr>"
         for z in ziyaretciler])
    ipler = _tablo(["IP", "Kimlik", "Arama", "Son görülme"],
                   [f"<tr>{_hucre(r['ip'])}{_hucre(r['kimlik'])}{_hucre(r['arama'])}{_hucre(_tr_saati(r['son']))}</tr>"
                    for r in veri["ipler"]])
    siralar = _tablo(["Sıra", "👍", "👎"], [f"<tr>{_hucre(r['sira'])}{_hucre(r['begeni'])}{_hucre(r['begenmeme'])}</tr>"
                                         for r in veri["siralar"]])
    olu = _tablo(["Hedef", "Tıklama"], [f"<tr>{_hucre(r['hedef'])}{_hucre(r['sayi'])}</tr>" for r in veri["olu_hedefler"]])
    ayarlar = _tablo(
        ["Ayar", "Arama", "Oy", "👍", "👎", "👍 oranı", "Ortalama sonuç", "Ortalama süre (sn)",
         "Reranker girişi (token, medyan)"],
        [f"<tr>{_hucre(AYAR_ADLARI.get(r['ayar'], r['ayar']))}{_hucre(r['arama'])}{_hucre(r['oy'])}{_hucre(r['begeni'])}"
         f"{_hucre(r['begenmeme'])}{_hucre(r['oran'])}{_hucre(r['sonuc'])}{_hucre(r['sure'])}{_hucre(r['token'])}</tr>"
         for r in veri["ayarlar"]])
    ayar_notu = ("<p class='ust'>Gerçek ziyaretçilerin tamamlanan aramaları ve bu aramalara verdikleri oylar. Ayar şu an "
                 + (f"açık (reranker {AYAR_HAVUZU} aday görüyor; gerçek puan kolunun payı %{AYAR_PAYI * 100:.0f})."
                    if AYAR_ACIK else "kapalı.") + "</p>")

    ek = "testler=1" if testler else ""  # bağlantılar test görünümünü korusun
    if kisi:
        kapsam, gecis = f"kişi {html.escape(kisi[:8])}, hepsi", f"<a href='/rapor?{ek}'>Herkese dön</a>"
    elif hepsi:
        kapsam, gecis = "hepsi", f"<a href='/rapor?{ek}'>Yalnızca son 100</a>"
    else:
        kapsam, gecis = "son 100", f"<a href='/rapor?hepsi=1{'&' + ek if ek else ''}'>Bütün aramaları göster</a>"
    if not testler:
        kapsam += ", testler ve botlar hariç"
    icerik = (
        "<h1>MemeScout arama denemesi</h1>"
        f"<p class='ust'>{datetime.now(TR):%d.%m.%Y %H:%M} (Türkiye saati) · {gecis} · "
        "<a href='/rapor/aramalar.json'>Bütün kaydı indir (JSON)</a> · "
        f"<a href='/rapor/katkilar'>Yüklenen meme'ler ({veri['ozet']['katki'][0]})</a></p>"
        "<p class='ust'>Saatler Türkiye saatidir. Kişi, siteyi açan tarayıcıya verilen rastgele kimliktir; aynı insanın "
        "telefonu ve bilgisayarı iki kişi sayılır. \"Bugün\" Türkiye saatiyle gece yarısından beri demektir.</p>"
        "<h2>Özet</h2>" + ozet + ayri_notu
        + "<h2>Ayar karşılaştırması</h2>" + ayar_notu + ayarlar
        + "<h2>Açılış sorunları (son 24 saat)</h2>"
        "<p class='ust'>Sayfayı açarken ya da ararken sorun yaşanan açılışlar; her satır bir sayfa açılışıdır. Kayıtları "
        "sayfadaki gözcü gönderir. Ziyaretçi Vercel'e hiç ulaşamadıysa (ağı engelliyorsa) burada iz kalmaz.</p>"
        + _acilis_sorunlari(sorunlar)
        + f"<h2>Aramalar ({kapsam}, yeniden eskiye)</h2>"
        + ("".join(_arama_karti(a) for a in aramalar) or "<p>Henüz arama yok.</p>")
        + "<h2>Ziyaretçiler</h2>" + kisiler
        + "<h2>IP adresleri</h2>" + ipler
        + "<h2>Sıraya göre oylar</h2>" + siralar
        + "<h2>Tıklanamayan yerlere en çok tıklananlar</h2>" + olu
    )
    sayfa = (f"<!doctype html><html lang='tr'><meta charset='utf-8'><meta name='viewport' content='width=device-width, "
             f"initial-scale=1'><title>Arama denemesi raporu</title><style>{RAPOR_STILI}</style><body>{icerik}</body></html>")
    return HTMLResponse(sayfa, headers=RAPOR_BASLIKLARI)


CANLI_YENILEME_SN = 3
CANLI_STILI = """
.kutular{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:10px;margin:14px 0 18px;max-width:1180px}
.kutu{background:#fff;border:1px solid #e3e6ec;border-radius:12px;padding:12px 14px}
.kutu b{display:block;font-size:34px;line-height:1.1;color:#4f42c4}.kutu span{font-size:13px;color:#5b6172}
.kutu.sicak b{color:#1a7f4b}
.akis{list-style:none;padding:0;margin:0;max-width:1180px}
.akis li{display:grid;grid-template-columns:70px 1fr auto;gap:4px 12px;align-items:center;background:#fff;
 border:1px solid #e3e6ec;border-radius:10px;padding:8px 12px;margin:0 0 6px}
.akis li.suruyor{border-color:#1a7f4b;background:#effaf4}.akis li.yeni{border-left:5px solid #4f42c4}
.saat{color:#868c9c;font-size:13px}.soru{font-size:17px;font-weight:650;overflow-wrap:anywhere}
.alt{grid-column:2/4;font-size:13px;color:#5b6172;display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.alt img{width:34px;height:34px;object-fit:cover;border-radius:6px}
"""


@app.get("/rapor/canli", response_class=HTMLResponse)
def rapor_canli(istek: Request):
    """Ders sırasında izlemek için: kendini 3 saniyede bir yeniler (betik yok, meta refresh). Gerçek ziyaretçiler;
    ?testler=1 yük testlerini de gösterir."""
    if not _yerel(istek):
        return hata_yaniti(404, "Bulunamadı.")
    testler = istek.query_params.get("testler") == "1"
    v = depo.canli()

    def say(r) -> bool:
        return testler or ziyaretci_turu(r["ip"], r["tarayici"]) == "gercek"

    hareketli = [r for r in v["hareketli"] if say(r)]
    bugun = [r for r in v["bugun"] if say(r)]
    sorgular = [s for s in v["sorgular"] if say(s)]
    kimlikler = {r["id"] for r in bugun} | {r["id"] for r in hareketli}
    suren = [s for s in sorgular if s["durum"] == "suruyor"]
    biten = [s for s in sorgular if s["durum"] == "tamam"]
    oylar = [o for o in v["oylar"] if testler or o["ziyaretci_id"] in kimlikler
             or any(s["ziyaretci_id"] == o["ziyaretci_id"] for s in sorgular)]
    son_sureler = [s["sure_sn"] for s in biten[:10] if s["sure_sn"] is not None]
    simdi_an = datetime.now(TR)

    kutular = [
        ("sicak", len(hareketli), "şu an sitede (son 5 dk hareket)"),
        ("sicak", len(suren), "şu an arama yapıyor"),
        ("", len(bugun), "bugün siteye giren"),
        ("", len({s["ziyaretci_id"] for s in sorgular}), "bugün arama yapan kişi"),
        ("", len(biten), "bugün tamamlanan arama"),
        ("", f"{sum(son_sureler) / len(son_sureler):.1f} sn" if son_sureler else "–", "son 10 aramanın ort. süresi"),
        ("", f"{sum(o['deger'] > 0 for o in oylar)} / {sum(o['deger'] < 0 for o in oylar)}", "bugün 👍 / 👎"),
    ]
    sayac = getattr(durum.get("llm"), "sayac", None) or {}
    if sayac:
        kutular.append(("", " · ".join(f"{ad.replace('opencode-go', 'Go').replace('xai', 'Grok')} {s['cagri']}"
                                        for ad, s in sayac.items()), "model çağrısı (açılıştan beri)"))
    kutu_html = "".join(f"<div class='kutu {sinif}'><b>{_h(deger)}</b><span>{html.escape(ad)}</span></div>"
                        for sinif, deger, ad in kutular)

    satirlar = []
    for s in sorgular[:v["akis"]]:
        zaman = datetime.fromisoformat(s["zaman"])
        gecen = (simdi_an - zaman).total_seconds()
        sinif = "suruyor" if s["durum"] == "suruyor" else ("yeni" if gecen < 30 else "")
        if s["durum"] == "suruyor":
            durum_yazisi = f"arıyor… {gecen:.0f} sn"
        else:
            durum_yazisi = DURUM_ADLARI.get(s["durum"], s["durum"]) + (f" · {s['sure_sn']:.1f} sn" if s["sure_sn"] else "")
        memeler = "".join(f"<img src='/rapor/gorsel/{quote(m['meme_id'], safe='')}' alt='' title='{html.escape(m.get('ad') or '')}'>"
                          for m in s["sonuc"][:5])
        satirlar.append(
            f"<li class='{sinif}'><span class='saat'>{html.escape(zaman.astimezone(TR).strftime('%H:%M:%S'))}</span>"
            f"<span class='soru'>{html.escape(s['metin'])}</span><span class='durum {html.escape(s['durum'])}'>"
            f"{html.escape(durum_yazisi)}</span><div class='alt'>kişi {html.escape((s['ziyaretci_id'] or '')[:6])} · "
            f"{html.escape(cihaz_ozeti(s['tarayici']).split(' · ')[0])} {memeler}</div></li>")

    gecis = ("<a href='/rapor/canli'>Yalnızca gerçek ziyaretçiler</a>" if testler
             else "<a href='/rapor/canli?testler=1'>Testleri de göster</a>")
    icerik = (
        "<h1>MemeScout · canlı</h1>"
        f"<p class='ust'>{datetime.now(TR):%H:%M:%S} · {CANLI_YENILEME_SN} saniyede bir kendini yeniler · {gecis} · "
        "<a href='/rapor'>Ayrıntılı rapor</a></p>"
        f"<div class='kutular'>{kutu_html}</div>"
        f"<h2>Aramalar (bugün, yeniden eskiye, son {v['akis']})</h2>"
        + (f"<ol class='akis'>{''.join(satirlar)}</ol>" if satirlar else "<p>Henüz arama yok.</p>")
    )
    sayfa = (f"<!doctype html><html lang='tr'><meta charset='utf-8'><meta http-equiv='refresh' content='{CANLI_YENILEME_SN}'>"
             "<meta name='viewport' content='width=device-width, initial-scale=1'><title>MemeScout canlı</title>"
             f"<style>{RAPOR_STILI}{CANLI_STILI}</style><body>{icerik}</body></html>")
    return HTMLResponse(sayfa, headers=RAPOR_BASLIKLARI)


@app.get("/rapor/aramalar.json")
def rapor_dokumu(istek: Request):
    """Bütün kayıt tek dosyada: ziyaretçiler ve her aramanın bütün ara adımları, sonuçları, oyları."""
    if not _yerel(istek):
        return hata_yaniti(404, "Bulunamadı.")
    aramalar = depo.aramalar()
    for a in aramalar:
        a["cihaz"] = cihaz_ozeti(a["tarayici"])
    govde = {"olusturuldu": datetime.now(TR).isoformat(timespec="seconds"), "ziyaretciler": depo.ziyaretciler(1_000_000),
             "aramalar": aramalar}
    ad = f"memescout-aramalar-{datetime.now(TR):%Y%m%d-%H%M}.json"
    return Response(json.dumps(govde, ensure_ascii=False, indent=1, default=str), media_type="application/json",
                    headers={**RAPOR_BASLIKLARI, "Content-Disposition": f'attachment; filename="{ad}"'})


@app.get("/rapor/gorsel/{meme_id}")
def rapor_gorseli(meme_id: str, istek: Request):
    kart = durum["kartlar"].get(meme_id) if _yerel(istek) else None
    if kart is None:
        return hata_yaniti(404, "Bulunamadı.")
    return FileResponse(kart.resim, headers={"Cache-Control": "private, max-age=86400"})


# ------------------------------------------------------------------ katkı raporu (yalnızca bu bilgisayardan)

# Silme düğmeleri bu sayfaya form gönderir; başka bir site bu formu gönderemez (aynı site kontrolü).
KATKI_RAPOR_BASLIKLARI = {**RAPOR_BASLIKLARI, "Content-Security-Policy":
                          RAPOR_BASLIKLARI["Content-Security-Policy"].replace("form-action 'none'", "form-action 'self'")}
KATKI_DURUMLARI = {"tamam": "kabul edildi", "hata": "reddedildi", "silindi": "silindi", "suruyor": "sürüyor",
                   "yarim": "yarım kaldı"}
KATKI_RAPOR_STILI = """
.katkilar{list-style:none;display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px;padding:0;margin:10px 0}
.katki-karti{background:#fff;border:1px solid #e3e6ec;border-radius:12px;overflow:hidden;display:flex;flex-direction:column}
.katki-karti>a img{display:block;width:100%;aspect-ratio:1;object-fit:contain;background:#f1f2f6}
.katki-karti.silindi,.katki-karti.hata,.katki-karti.yarim{opacity:.6}
.gorselsiz{aspect-ratio:3/1;display:grid;place-items:center;background:#f1f2f6;color:#868c9c;font-size:13px}
.katki-bilgi{padding:8px 12px 12px;font-size:13px;color:#5b6172}.katki-bilgi p{margin:3px 0}
.isaret{color:#9a5b00;font-weight:650;display:flex;align-items:center;gap:6px}.isaret.hata{color:#b42318}
.isaret img{width:30px;height:30px;object-fit:cover;border-radius:5px;flex:none}
.katki-bilgi form{margin:8px 0 0}
.katki-bilgi button{font:inherit;font-weight:700;color:#b42318;background:#fff;border:1px solid #d9a4a0;border-radius:8px;padding:5px 12px;cursor:pointer}
"""


def _katki_yolu(k: dict) -> Path | None:
    """Katkının dosyası; silinmişse kenara taşındığı yerde. Dosya adını sunucu rastgele verir."""
    if not k.get("dosya"):
        return None
    for yol in (KATKI_KLASORU / k["dosya"], KATKI_KLASORU / "silinenler" / k["dosya"]):
        if yol.is_file():
            return yol
    return None


def _katki_karti(k: dict, havuz_adlari: dict[str, str]) -> str:
    ust = " · ".join((f"#{k['id']}", html.escape(_tr_saati(k["zaman"])), _kisi_baglantisi(k["ziyaretci_id"]), _h(k["ip"]),
                      html.escape(cihaz_ozeti(k["tarayici"]))))
    gorsel = (f"<a href='/rapor/katki/{k['id']}' target='_blank' rel='noopener'>"
              f"<img src='/rapor/katki/{k['id']}' alt='' loading='lazy'></a>" if _katki_yolu(k)
              else "<div class='gorselsiz'>görsel yok</div>")
    parcalar = [f"<p>{ust}</p>"]
    if k["genislik"]:
        parcalar.append(f"<p>{k['genislik']}×{k['yukseklik']} · {round((k['bayt'] or 0) / 1024)} KB · "
                        f"kaynak {_h(k['kaynak_tur'])}, {round((k['kaynak_bayt'] or 0) / 1024)} KB</p>")
    if k["benzer_meme"]:
        ad = havuz_adlari.get(k["benzer_meme"], k["benzer_meme"])
        parcalar.append(f"<p class='isaret'><img src='/rapor/gorsel/{quote(k['benzer_meme'], safe='')}' alt=''>"
                        f"Havuzda benzeri var: {html.escape(ad)} (fark {k['benzer_fark']}/64)</p>")
    if k["onceki_katki"]:
        parcalar.append(f"<p class='isaret'>Daha önce yüklenmiş: <a href='#katki-{k['onceki_katki']}'>#{k['onceki_katki']}</a></p>")
    if k["hata"]:
        parcalar.append(f"<p class='isaret hata'>{html.escape(k['hata'])}</p>")
    if k["durum"] == "tamam":
        parcalar.append(f"<form method='post' action='/rapor/katki/{k['id']}/sil'><button type='submit'>Sil</button></form>")
    else:
        parcalar.append(f"<p><b>{html.escape(KATKI_DURUMLARI.get(k['durum'], k['durum']))}</b></p>")
    return (f"<li class='katki-karti {html.escape(k['durum'])}' id='katki-{k['id']}'>{gorsel}"
            f"<div class='katki-bilgi'>{''.join(parcalar)}</div></li>")


@app.get("/rapor/katkilar", response_class=HTMLResponse)
def rapor_katkilar(istek: Request):
    if not _yerel(istek):
        return hata_yaniti(404, "Bulunamadı.")
    hepsi = istek.query_params.get("hepsi") == "1"
    katkilar = depo.katkilar(hepsi=hepsi)
    havuz_adlari = {kimlik: ad for kimlik, ad, _ in katki.havuz_ozetleri(list(durum["kartlar"].values()))}
    kabul = [k for k in katkilar if k["durum"] == "tamam"] if hepsi else katkilar
    gecis = ("<a href='/rapor/katkilar'>Yalnızca kabul edilenler</a>" if hepsi
             else "<a href='/rapor/katkilar?hepsi=1'>Reddedilen ve silinenleri de göster</a>")
    icerik = (
        "<h1>Yüklenen meme'ler</h1>"
        f"<p class='ust'><a href='/rapor'>Rapora dön</a> · {gecis} · "
        f"<a href='/rapor/katkilar.zip'>Kabul edilenlerin hepsini ZIP olarak indir ({len(kabul)} görsel)</a></p>"
        "<p class='ust'>Görseller yalnızca bu bilgisayardan görünür. Silinen görsel kalıcı olarak silinmez, "
        "katkilar/silinenler klasörüne taşınır. \"Benzeri var\" yalnızca bir işarettir: aynı şablonun farklı "
        "yazılısı ayrı bir meme olabilir.</p>"
        + (f"<ol class='katkilar'>{''.join(_katki_karti(k, havuz_adlari) for k in katkilar)}</ol>" if katkilar
           else "<p>Henüz yüklenen meme yok.</p>")
    )
    sayfa = (f"<!doctype html><html lang='tr'><meta charset='utf-8'><meta name='viewport' content='width=device-width, "
             f"initial-scale=1'><title>Yüklenen meme'ler</title><style>{RAPOR_STILI}{KATKI_RAPOR_STILI}</style>"
             f"<body>{icerik}</body></html>")
    return HTMLResponse(sayfa, headers=KATKI_RAPOR_BASLIKLARI)


@app.get("/rapor/katki/{katki_id}")
def rapor_katki_gorseli(katki_id: int, istek: Request):
    k = depo.katki(katki_id) if _yerel(istek) else None
    yol = _katki_yolu(k) if k else None
    if yol is None:
        return hata_yaniti(404, "Bulunamadı.")
    return FileResponse(yol, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/rapor/katki/{katki_id}/sil")
def rapor_katki_sil(katki_id: int, istek: Request):
    if not _yerel(istek):
        return hata_yaniti(404, "Bulunamadı.")
    dosya = depo.katki_sil(katki_id)
    if dosya and (KATKI_KLASORU / dosya).is_file():
        # Geri alınabilsin diye dosya silinmez, kenara taşınır.
        (KATKI_KLASORU / "silinenler").mkdir(exist_ok=True)
        (KATKI_KLASORU / dosya).replace(KATKI_KLASORU / "silinenler" / dosya)
    return RedirectResponse("/rapor/katkilar", status_code=303)


@app.get("/rapor/katkilar.zip")
def rapor_katki_zip(istek: Request):
    """Kabul edilen görseller ve kimden geldiklerini anlatan katkilar.csv tek dosyada."""
    if not _yerel(istek):
        return hata_yaniti(404, "Bulunamadı.")
    katkilar = [k for k in reversed(depo.katkilar()) if (KATKI_KLASORU / k["dosya"]).is_file()]
    tutucu, yol = tempfile.mkstemp(suffix=".zip", dir=KATKI_KLASORU.parent)
    os.close(tutucu)
    liste = io.StringIO()
    yazici = csv.writer(liste)
    yazici.writerow(["dosya", "katki_id", "zaman_tr", "kisi", "ip", "cihaz", "genislik", "yukseklik",
                     "havuzda_benzeri", "benzer_fark", "onceki_katki"])
    with zipfile.ZipFile(yol, "w", zipfile.ZIP_STORED) as arsiv:  # JPEG zaten sıkıştırılmış
        for k in katkilar:
            ad = f"katki-{k['id']:05d}.jpg"
            arsiv.write(KATKI_KLASORU / k["dosya"], ad)
            yazici.writerow([ad, k["id"], _tr_saati(k["zaman"]), k["ziyaretci_id"][:8], k["ip"], cihaz_ozeti(k["tarayici"]),
                             k["genislik"], k["yukseklik"], k["benzer_meme"] or "",
                             "" if k["benzer_fark"] is None else k["benzer_fark"], k["onceki_katki"] or ""])
        arsiv.writestr("katkilar.csv", "﻿" + liste.getvalue())  # Excel Türkçe karakterleri doğru açsın
    return FileResponse(yol, media_type="application/zip", filename=f"memescout-katkilar-{datetime.now(TR):%Y%m%d-%H%M}.zip",
                        headers=RAPOR_BASLIKLARI, background=BackgroundTask(os.remove, yol))


def main() -> None:
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
