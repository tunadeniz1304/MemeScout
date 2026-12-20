"""2. aşama: tam arama pipeline'ı (docs/architecture.md, sunum/MemeScout_Pipeline_Aciklama.md).

Girdi iyileştirme (LLM): kullanıcının yazdığı açık ve düz bir Türkçeye çevrilir. Router ve durum yolu bu metni,
            tarif yolu kullanıcının kendi yazdığını kullanır.
Durum yolu: Router (clef) → Context Agent (LLM) → hibrit arama → etiket artırma, uygun olmayan cezası,
            ton ayarı → RRF ile ilk 30 aday ve her tepkinin en iyi 3 memi → LLM reranker → 5 mem ve her biri için neden
Tarif yolu: vlm_aciklama vektörleri ve BM25 → RRF → ilk 5 (LLM yok)
Router emin değilse (güven < eşik) iki yol da çalışır; tarif yolunun adayları da reranker'a gider ve reranker
ikisini birlikte değerlendirir.
"""
import re
import time
import uuid
from dataclasses import asdict, dataclass, field

import numpy as np

from ajanlar import PUAN_ESIGI, anla, context_agent, girdi_iyilestir, rerank
from dizin import Dizin, rrf_birlestir, tr_kucuk
from modeller import LLM, OTURUM, HizliReranker, KararModeli, ModelHatasi, RouterKarari

ESIK = 0.7


def llm_karari(iyilestirme: dict | None) -> RouterKarari:
    """Girdi iyileştirmenin çıktısından router kararı; iyileştirme yoksa ModelHatasi (iki yol da çalışır)."""
    if not iyilestirme or "tarif_olasiligi" not in iyilestirme:
        raise ModelHatasi("Router: girdi iyileştirmeden tarif olasılığı gelmedi")
    p = min(max(float(iyilestirme["tarif_olasiligi"]), 0.0), 1.0)
    mod = "tarif" if p >= 0.5 else "durum"
    return RouterKarari(mod, max(p, 1 - p), {"durum": 1 - p, "tarif": p}, 0.0)
ADAY_SAYISI = 30
ETIKET_ARTIRMA = 0.15  # Context Agent'ın seçtiği etiketlerden kartta bulunan her biri için puan çarpanına eklenir
YEDEK_ETIKETLER = {"tepki_gosterme"}  # talimatta "daha belirgin bir niyet uymuyorsa" diye tanımlı; artırmaya katılmaz
CEZA_CARPANI = 0.5     # sorgu kartın uygun olmayan durumuna kendi durumlarından daha çok benziyorsa
TON_CARPANI = 1.5      # refine: istenen tondaki memler yukarı, istenmeyenler aşağı
ALTERNATIF_AGIRLIK = 0.5  # ilk tepkiden sonraki tepkilerin HyDE listeleri RRF'de yarım ağırlıkla sayılır
TEPKI_GARANTISI = 3       # her tepkinin HyDE listesindeki ilk 3 mem, ortak sıralamada geride kalsa da aday olur
TARIF_ON_ADAY = 20        # tarif yolunda RRF'nin ilk 20'si qwen reranker'la görsel tarifine göre yeniden sıralanır
EN_AZ_SONUC = 3           # gerçek puan ayarında reranker azını seçerse liste yalnızca buna kadar tamamlanır
ISIM_GARANTISI = 8  # uzun sorguda isim eşleşmesiyle reranker'a mutlaka giden en fazla kart
TAMAMLAMA_NEDENI = "(reranker seçmedi; arama sırasıyla eklendi)"

# Ton için şemada alan yok; architecture.md §4.1'deki eşleme kullanılır.
TON_ESLEME = {"alaycı": ("niyet", "alay_etme"), "kaba": ("uyari", "kaba_argo"), "sevimli": ("duygu", "sevimlilik")}


def ton_cozumle(metin: str) -> dict[str, int] | None:
    """'daha alaycı olsun' -> {'alaycı': 1}, 'daha az kaba' -> {'kaba': -1}; refine isteği değilse None."""
    t = tr_kucuk(metin)
    ton = {}
    for ad in TON_ESLEME:
        for m in re.finditer(rf"daha\s+(az\s+)?{ad}", t):
            ton[ad] = -1 if m.group(1) else 1
    return ton or None


@dataclass
class Aday:
    indeks: int
    puan: float
    rrf: float
    carpan: float
    siralar: dict[str, int]
    benzerlik: dict[str, float]
    en_yakin_durum: str
    notlar: list[str]


@dataclass
class Secim:
    indeks: int
    yol: str
    neden: str
    uygunluk: int | None = None
    tepki: str | None = None


@dataclass
class Calisma:
    sorgu: str
    ton: dict[str, int] | None = None
    iyilestirme: dict | None = None  # girdi iyileştirmenin çıktısı: tür ve yeniden yazılmış metin
    router: dict | None = None
    yollar: list[str] = field(default_factory=list)
    context: dict | None = None
    uyari: str | None = None
    adaylar: list[Aday] = field(default_factory=list)
    tarif_adaylari: list[Aday] = field(default_factory=list)
    secimler: list[Secim] = field(default_factory=list)
    rerank_secimleri: list[Secim] = field(default_factory=list)  # reranker'ın kendi seçimleri, tamamlanmadan önce
    rerank_havuzu: list[int] = field(default_factory=list)  # reranker'a giden kartlar, gösterildiği sırayla
    qwen: dict | None = None  # ara2.py --qwen: aynı havuzun qwen reranker sıralaması, yalnızca karşılaştırma için
    sureler: dict[str, float] = field(default_factory=dict)
    llm: list[dict] = field(default_factory=list)
    hatalar: list[str] = field(default_factory=list)
    izle: int | None = None  # inceleme için: bu kartın her adımdaki yeri `izlenen` alanına yazılır
    izlenen: dict = field(default_factory=dict)
    haric: frozenset[int] = frozenset()  # hiç aday olmayacak kartlar (ör. küfürsüz aramada kaba_argo etiketliler)
    isim_adaylari: list[int] = field(default_factory=list)  # adında, kaynağında ya da anahtar kelimesinde sorgu geçenler

    @property
    def anlam(self) -> str:
        """Girdi iyileştirildiyse yeniden yazılmış metin, değilse kullanıcının yazdığı."""
        return self.iyilestirme["metin"] if self.iyilestirme else self.sorgu


def son_liste(secimler: list[Secim], havuz: list[int], k: int, yol, gercek_puan: bool = False) -> list[Secim]:
    """Gösterilecek liste. Reranker k'dan az seçtiyse ya da çalışmadıysa liste aday sırasıyla k'ya tamamlanır.
    Gerçek puan ayarında PUAN_ESIGI'nin altındaki seçimler atılır ve liste yalnızca EN_AZ_SONUC'a tamamlanır: önce
    reranker'ın atılan seçimleriyle, sonra aday sırasıyla. Az ama uyan sonuç, çok ama zorlama sonuçtan iyidir."""
    sonuc, hedef = list(secimler), k
    if gercek_puan:
        gecen = [s for s in sonuc if s.uygunluk is None or s.uygunluk >= PUAN_ESIGI]
        zayif = [s for s in sonuc if s.uygunluk is not None and s.uygunluk < PUAN_ESIGI]
        sonuc, hedef = gecen + zayif[:max(0, EN_AZ_SONUC - len(gecen))], min(k, EN_AZ_SONUC)
    secilen = {s.indeks for s in sonuc}
    for i in havuz:
        if len(sonuc) >= hedef:
            break
        if i not in secilen:
            sonuc.append(Secim(i, yol(i), TAMAMLAMA_NEDENI))
    return sonuc


def tekil(indeksler, kartlar) -> list[int]:
    """Aynı meme'in kopyalarından yalnızca ilk geleni (en iyi sıradakini) bırakır; sıra korunur."""
    gorulen, sonuc = set(), []
    for i in indeksler:
        if kartlar[i].aile not in gorulen:
            gorulen.add(kartlar[i].aile)
            sonuc.append(i)
    return sonuc


class Pipeline:
    def __init__(self, dizin: Dizin, karar: KararModeli | None, llm: LLM, ca_model: str | None = None,
                 rerank_model: str | None = None, esik: float = ESIK, tarif_siralayici: HizliReranker | None = None,
                 iyilestir: bool = True, birlesik: bool = True):
        """`birlesik`: girdi iyileştirme ve Context Agent tek LLM çağrısında yapılır (bir gidiş-dönüş daha az)."""
        self.birlesik = birlesik
        self.dizin, self.karar, self.llm = dizin, karar, llm
        self.ca_model, self.rerank_model, self.esik = ca_model, rerank_model, esik
        self.tarif_siralayici, self.iyilestir = tarif_siralayici, iyilestir

    def calistir(self, sorgu: str, ton: dict[str, int] | None = None, k: int = 5, izle: int | None = None,
                 aday_sayisi: int = ADAY_SAYISI, gercek_puan: bool = False, haric: frozenset[int] = frozenset()) -> Calisma:
        """`aday_sayisi` ve `gercek_puan` demodaki oylara göre geçici ayar içindir (DEMO_AYAR); varsayılanlarla
        davranış değişmez."""
        c = Calisma(sorgu=sorgu, ton=ton, izle=izle, haric=frozenset(haric))
        OTURUM.set(uuid.uuid4().hex)  # bu aramanın bütün LLM çağrıları tek oturum
        bas = time.perf_counter()
        # İsim araması: kısa sorgu bir kartın adında ya da kaynağında aynen geçiyorsa ("ali koç") kullanıcı o kişiyi ya da
        # yapımı arıyordur; o kartlar LLM'siz, hemen döner. Uzun sorguda eşleşenler yalnızca aday havuzunun başına girer.
        isimde, kelimede = self.dizin.isim_eslesmeleri(sorgu)
        c.isim_adaylari = tekil([i for i in dict.fromkeys(isimde + kelimede + self.dizin.sorgudaki_isimler(sorgu))
                                 if i not in c.haric], self.dizin.kartlar)
        if len(sorgu.split()) <= 3 and [i for i in isimde if i not in c.haric]:
            kartlar = self.dizin.kartlar
            c.yollar = ["isim"]
            c.rerank_havuzu = c.isim_adaylari
            c.secimler = [Secim(i, "isim", kartlar[i].durum) for i in c.isim_adaylari[:k]]
            c.sureler["toplam"] = time.perf_counter() - bas
            return c
        if self.iyilestir and self.birlesik:
            try:
                c.iyilestirme, c.context, bilgi = anla(self.llm, sorgu, ton, model=self.ca_model)
                c.llm.append({"adim": "anlama", **bilgi})
            except ModelHatasi as hata:
                c.hatalar.append(str(hata))  # eski iki çağrıya dönülür
            c.sureler["iyilestirme"] = time.perf_counter() - bas
        if self.iyilestir and c.iyilestirme is None:
            try:
                c.iyilestirme, bilgi = girdi_iyilestir(self.llm, sorgu, model=self.ca_model)
                c.llm.append({"adim": "girdi_iyilestirme", **bilgi})
            except ModelHatasi as hata:
                c.hatalar.append(str(hata))
            c.sureler["iyilestirme"] = time.perf_counter() - bas

        adim = time.perf_counter()
        try:
            if self.karar is None:
                # Router ayrı bir modele gitmez: girdi iyileştirmenin verdiği tarif olasılığı kullanılır.
                karar = llm_karari(c.iyilestirme)
            else:
                karar = self.karar.mod_belirle(c.anlam)
            c.router = asdict(karar)
            c.yollar = [karar.mod] if karar.guven >= self.esik else ["durum", "tarif"]
        except ModelHatasi as hata:
            c.hatalar.append(str(hata))
            c.yollar = ["durum", "tarif"]
        c.sureler["router"] = time.perf_counter() - adim

        # Tarif yolu kullanıcının kendi kelimeleriyle arar, durum yolu iyileştirilmiş metinle; ikisi tek çağrıda kodlanır.
        if "durum" in c.yollar and c.anlam != sorgu:
            q, q_durum = self.dizin.vektorler([sorgu, c.anlam])
        else:
            q = q_durum = self.dizin.vektor(sorgu)
        tarif = self._tarif_yolu(c, q, k) if "tarif" in c.yollar else []
        if "durum" in c.yollar:
            # İki yol birlikte çalışıyorsa tarif adayları da reranker'a gider; sonuçlar sonradan karıştırılmaz.
            c.secimler = self._durum_yolu(c, q_durum, k, ek_adaylar=c.tarif_adaylari, aday_sayisi=aday_sayisi,
                                          gercek_puan=gercek_puan)
        else:
            c.secimler = tarif[:k]
        c.sureler["toplam"] = time.perf_counter() - bas
        return c

    def _durum_yolu(self, c: Calisma, q: np.ndarray, k: int, ek_adaylar: list[Aday], aday_sayisi: int = ADAY_SAYISI,
                    gercek_puan: bool = False) -> list[Secim]:
        kartlar = self.dizin.kartlar
        bas = time.perf_counter()
        ca = c.context  # birleşik anlama çağrısı geldiyse context zaten hazır
        if ca is None:
            try:
                ca, bilgi = context_agent(self.llm, c.sorgu, c.ton, model=self.ca_model, anlam=c.anlam)
                c.context = ca
                c.llm.append({"adim": "context_agent", **bilgi})
            except ModelHatasi as hata:
                c.hatalar.append(str(hata))
        c.sureler["context_agent"] = time.perf_counter() - bas

        bas = time.perf_counter()
        durum_ham, en_iyi = self.dizin.durum_puani(q)
        # BM25 iki metne de bakar: argo bir kelime bir kartın anahtar kelimesinde geçiyor olabilir.
        metinler = [c.sorgu] + ([c.anlam] if c.anlam != c.sorgu else [])
        anahtar_metni = " ".join(metinler + (ca["anahtar_kelimeler"] if ca else []))
        puanlar = {"durum": durum_ham, "anahtar kelime": self.dizin.anahtar_puani(anahtar_metni)}
        # Her tepki ayrı bir HyDE listesidir; ilk tepkininki tam, diğerlerininki yarım ağırlıkla sayılır.
        agirlik = {}
        tepkiler = ca["tepkiler"] if ca else []
        hyde_vek = self.dizin.vektorler([f"{ca['step_back']} {t['hyde']}" for t in tepkiler]) if tepkiler else []
        for no, vek in enumerate(hyde_vek, 1):
            ad = f"HyDE {no}"
            puanlar[ad], _ = self.dizin.durum_puani(vek)
            agirlik[ad] = 1.0 if no == 1 else ALTERNATIF_AGIRLIK
        rrf, siralar = rrf_birlestir(puanlar, gecersiz_sifir={"anahtar kelime"}, agirlik=agirlik)

        carpan = np.ones(len(kartlar))
        notlar: list[list[str]] = [[] for _ in kartlar]
        if ca:
            for i, kart in enumerate(kartlar):
                ortak = sorted(((set(ca["duygu"]) & set(kart.duygu)) | (set(ca["niyet"]) & set(kart.niyet)))
                               - YEDEK_ETIKETLER)
                if ortak:
                    carpan[i] *= 1 + ETIKET_ARTIRMA * len(ortak)
                    notlar[i].append(f"etiket uyumu: {', '.join(ortak)}")
        ceza = self.dizin.ceza_puani(q)
        for i in np.where(ceza > durum_ham)[0]:
            carpan[i] *= CEZA_CARPANI
            notlar[i].append(f"ceza: uygun olmayan duruma daha yakın ({ceza[i]:.2f} > {durum_ham[i]:.2f})")
        for ad, yon in (c.ton or {}).items():
            alan, etiket = TON_ESLEME[ad]
            for i, kart in enumerate(kartlar):
                if etiket in getattr(kart, alan):
                    carpan[i] *= TON_CARPANI if yon > 0 else 1 / TON_CARPANI
                    notlar[i].append(f"ton: {'daha' if yon > 0 else 'daha az'} {ad}")

        puan = rrf * carpan
        if c.haric:
            puan[list(c.haric)] = -np.inf
        if c.izle is not None:
            i = c.izle
            c.izlenen["durum"] = {
                "siralar": {ad: int(s[i]) for ad, s in siralar.items()},
                "benzerlik": {ad: round(float(p[i]), 3) for ad, p in puanlar.items()},
                "en_yakin_durum": self.dizin.durum_metinleri[en_iyi[i]],
                "ceza_benzerligi": round(float(ceza[i]), 3),
                "rrf": float(rrf[i]), "carpan": float(carpan[i]), "notlar": notlar[i],
                "rrf_sirasi": int((rrf > rrf[i]).sum()) + 1, "son_sira": int((puan > puan[i]).sum()) + 1,
            }
        secilen = [int(i) for i in np.argsort(-puan, kind="stable")[:aday_sayisi]]
        # Sorgudaki isim bir kartta aynen geçiyorsa o kart reranker'a mutlaka gider ("ali koç transfer yapmadı").
        for i in c.isim_adaylari[:ISIM_GARANTISI]:
            if i not in secilen:
                secilen.append(i)
                notlar[i].append("sorgudaki isim kartta geçtiği için eklendi")
        secilen = tekil(secilen, kartlar)
        # Her tepkinin en iyi memleri ortak sıralamada geride kalsa da reranker'a gider; reranker farklı tepkileri görebilsin.
        for ad in agirlik:
            for i in [j for j in np.argsort(-puanlar[ad], kind="stable") if int(j) not in c.haric][:TEPKI_GARANTISI]:
                if int(i) not in secilen:
                    secilen.append(int(i))
                    notlar[i].append(f"{ad} listesinin ilk {TEPKI_GARANTISI} meminden olduğu için eklendi")
        c.adaylar = [
            Aday(i, float(puan[i]), float(rrf[i]), float(carpan[i]),
                 {ad: int(s[i]) for ad, s in siralar.items()}, {ad: float(p[i]) for ad, p in puanlar.items()},
                 self.dizin.durum_metinleri[en_iyi[i]], notlar[i])
            for i in secilen
        ]
        c.sureler["arama"] = time.perf_counter() - bas

        bas = time.perf_counter()
        havuz = list(c.adaylar)
        iki_yol = bool(ek_adaylar) and not (ca and ca.get("ciddi"))  # ciddi durumda benzer görselli şaka memleri eklenmez
        ekler = []
        if iki_yol:
            gorulen = {a.indeks for a in havuz}
            ekler = [a for a in ek_adaylar if a.indeks not in gorulen]
            # Router tarif yönündeyse tarif adayları başa konur; reranker ve tamamlama onları önce görür.
            havuz = ekler + havuz if c.router and c.router["mod"] == "tarif" else havuz + ekler
        aday_of = {a.indeks: a for a in havuz}
        havuz = [aday_of[i] for i in tekil([a.indeks for a in havuz], kartlar)]  # tarif ekleriyle gelen kopyalar da düşer
        c.rerank_havuzu = [a.indeks for a in havuz]
        tarif_kaynakli = {a.indeks for a in ekler}
        sira = {kartlar[a.indeks].id: a.indeks for a in havuz}

        def yol(i: int) -> str:
            return "tarif" if i in tarif_kaynakli else "durum"

        calisti = True
        try:
            secimler, bilgi = rerank(self.llm, c.sorgu, ca, c.ton, [kartlar[a.indeks] for a in havuz],
                                     k=k, model=self.rerank_model, tarif_de=iki_yol, router=c.router, anlam=c.anlam,
                                     gercek_puan=gercek_puan,
                                     isim_idleri=frozenset(kartlar[i].id for i in c.isim_adaylari))
            c.llm.append({"adim": "reranker", **bilgi})
            sonuc = [Secim(sira[s["id"]], yol(sira[s["id"]]), s["neden"], s["uygunluk"], s.get("tepki"))
                     for s in secimler]
        except ModelHatasi as hata:
            c.hatalar.append(str(hata))
            sonuc, calisti = [], False
        c.rerank_secimleri = list(sonuc)
        if ca and ca.get("ciddi"):
            # Boşluklar arama sırasıyla doldurulmaz; destekleyici mem yoksa sonuç boş kalır.
            c.uyari = "Ağır bir durum gibi görünüyor; şaka memi önerilmedi" + (
                ", yalnızca destekleyici memler seçildi." if sonuc else ", uygun destekleyici mem bulunamadı.")
        else:
            # Reranker hiç çalışmadıysa gerçek puan ayarında da liste eskisi gibi k'ya tamamlanır.
            sonuc = son_liste(sonuc, [a.indeks for a in havuz], k, yol, gercek_puan=gercek_puan and calisti)
        c.sureler["reranker"] = time.perf_counter() - bas
        if c.izle is not None:
            c.izlenen["durum"]["aday_mi"] = any(a.indeks == c.izle for a in c.adaylar)
            c.izlenen["durum"]["reranker_sirasi"] = next(
                (no for no, s in enumerate(sonuc, 1) if s.indeks == c.izle and "seçmedi" not in s.neden), None)
        return sonuc

    def _tarif_yolu(self, c: Calisma, q: np.ndarray, k: int) -> list[Secim]:
        kartlar = self.dizin.kartlar
        bas = time.perf_counter()
        puanlar = {"tarif": self.dizin.tarif_puani(q), "tarif anahtar kelime": self.dizin.tarif_anahtar_puani(c.sorgu)}
        rrf, siralar = rrf_birlestir(puanlar, gecersiz_sifir={"tarif anahtar kelime"})
        if c.izle is not None:
            i = c.izle
            c.izlenen["tarif"] = {"siralar": {ad: int(s[i]) for ad, s in siralar.items()},
                                  "benzerlik": {ad: round(float(p[i]), 3) for ad, p in puanlar.items()},
                                  "son_sira": int((rrf > rrf[i]).sum()) + 1}
        on = [int(i) for i in np.argsort(-rrf, kind="stable") if int(i) not in c.haric][:TARIF_ON_ADAY]
        on = tekil(on, kartlar)
        sirali, qwen_puani = on, {}
        if self.tarif_siralayici:
            # Görsel eşleştirmede qwen reranker RRF'den iyi sıralıyor; ilk 20'yi görsel tarifine göre yeniden dizer.
            try:
                qwen_puani = dict(zip(on, self.tarif_siralayici.sirala(c.sorgu, [tarif_belgesi(kartlar[i]) for i in on])))
                sirali = sorted(on, key=lambda i: -qwen_puani[i])
            except ModelHatasi as hata:
                c.hatalar.append(str(hata))
        c.tarif_adaylari = []
        for no, i in enumerate(sirali[:max(k, 10)], 1):  # "daha fazla göster" için 10
            sira = {ad: int(s[i]) for ad, s in siralar.items()} | {"RRF": on.index(i) + 1}
            benzerlik = {ad: float(p[i]) for ad, p in puanlar.items()} | {"RRF": float(rrf[i])}
            if qwen_puani:
                sira["Qwen"], benzerlik["Qwen"] = no, qwen_puani[i]
            c.tarif_adaylari.append(Aday(i, float(rrf[i]), float(rrf[i]), 1.0, sira, benzerlik, "", []))
        c.sureler["tarif"] = time.perf_counter() - bas
        return [Secim(a.indeks, "tarif", f"Görsel tarifi aramana benziyor: {kartlar[a.indeks].vlm_aciklama}")
                for a in c.tarif_adaylari]


def tarif_belgesi(kart) -> str:
    """Tarif yolunda qwen reranker'a giden metin: memin adı ve görselde görünenler."""
    return f"{kart.ad}. {kart.vlm_aciklama}"


def kayit_sozlugu(c: Calisma, dizin: Dizin) -> dict:
    """Çalışmanın bütün ara adımlarını, kart indekslerini kimliklere çevirerek döndürür."""
    def kimlik(i: int) -> dict:
        k = dizin.kartlar[i]
        return {"id": k.id, "ad": k.ad}
    sozluk = asdict(c)
    for anahtar in ("adaylar", "tarif_adaylari", "secimler", "rerank_secimleri"):
        for oge in sozluk[anahtar]:
            oge.update(kimlik(oge.pop("indeks")))
    sozluk["rerank_havuzu"] = [dizin.kartlar[i].id for i in c.rerank_havuzu]
    for oge in (sozluk["qwen"] or {}).get("siralama", []):
        oge.update(kimlik(oge.pop("indeks")))
    return sozluk
