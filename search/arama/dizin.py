"""Arama dizini: BM25 (anahtar kelime) ve bge-m3 vektörleri (anlam).

1. aşamanın `ara()` fonksiyonu architecture.md'deki B2 baseline'ıdır. Üç ayrı sıralama yapılır ve
RRF ile birleştirilir, mod tespiti yoktur:
- anahtar kelime: BM25, alanlar ad, kaynak, kulturel_bilgi, anahtar_kelimeler
- durum: bge-m3 vektörleri, durum ve her örnek durum ayrı vektör; kartın puanı en benzer olanıdır
- tarif: bge-m3 vektörleri, vlm_aciklama

2. aşamanın pipeline'ı aynı dizinin puan fonksiyonlarını tek tek kullanır.
Hiçbir şey eğitilmez. Vektörler bir kez hesaplanıp onbellek/ klasörüne yazılır.
"""
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from rank_bm25 import BM25Okapi

from veri import Kart

MODEL_ADI = "BAAI/bge-m3"
ONBELLEK = Path(__file__).resolve().parent / "onbellek"
RRF_K = 60


def tr_kucuk(metin: str) -> str:
    # str.lower() Türkçede "I" ve "İ" harflerini yanlış küçültür.
    return metin.replace("I", "ı").replace("İ", "i").lower()


# BM25'in kendi durak kelime listesi yoktur. Bu kelimeler kartların az bir kısmında geçtiği için nadir sayılıp
# puanı şişirebilir ("uzun zaman sonra" sorgusundaki "sonra" gibi).
DURAK_KELIMELER = frozenset("""
ve veya ile ama fakat ancak çünkü ki de da mi mı mu mü ya ne bir bu şu ben sen biz siz onlar bana sana bize size
beni seni bizi sizi onu ona onun benim senin bizim sizin için gibi kadar daha çok en az her hiç bile diye yine hep
artık zaten sadece yani hem şey şimdi sonra sonrası sonrasında önce öncesi olarak olan olur oldu olunca
""".split())


def isim_bicimi(metin: str) -> str:
    """İsim eşleşmesi için: küçük harf, kesme işaretli ek atılır ("Ali Koç'un" -> "ali koç"), noktalama boşluk olur."""
    metin = re.sub(r"[’'`]\w*", "", tr_kucuk(metin))
    return " ".join(re.findall(r"\w+", metin))


def kokler(metin: str) -> list[str]:
    # Türkçe için basit kök: kelimenin ilk 5 harfi ("sınavdan" ve "sınavı" -> "sınav"). Durak kelimeler atlanır.
    return [k[:5] for k in re.findall(r"\w+", tr_kucuk(metin)) if len(k) > 1 and k not in DURAK_KELIMELER]


def rrf_birlestir(puanlar: dict[str, np.ndarray], gecersiz_sifir: set[str] = frozenset(),
                  agirlik: dict[str, float] | None = None) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Puan listelerini sıralamaya çevirip RRF ile toplar. `gecersiz_sifir` içindeki listelerde
    puanı 0 olan kartın sırası anlamsızdır (BM25'te hiç ortak kelime yok) ve toplama katılmaz.
    `agirlik` içinde olmayan liste 1 ağırlıkla sayılır."""
    n = len(next(iter(puanlar.values())))
    toplam = np.zeros(n)
    siralar = {}
    for ad, puan in puanlar.items():
        sira = np.empty(n, dtype=int)
        sira[np.argsort(-puan, kind="stable")] = np.arange(1, n + 1)
        siralar[ad] = sira
        gecerli = puan > 0 if ad in gecersiz_sifir else np.ones(n, dtype=bool)
        toplam += (agirlik or {}).get(ad, 1.0) * np.where(gecerli, 1.0 / (RRF_K + sira), 0.0)
    return toplam, siralar


@dataclass
class Sonuc:
    kart: Kart
    rrf: float
    siralar: dict[str, int]
    benzerlik: dict[str, float]
    en_yakin_durum: str


class Dizin:
    def __init__(self, kartlar: list[Kart], model):
        self.kartlar = kartlar
        self.model = model

        # Kartın adı, anahtar kelimeleri ve video repliği iki kez yazılarak biraz daha ağırlık kazanır.
        self.bm25 = BM25Okapi([
            kokler(" ".join([k.ad, k.ad, k.kaynak, k.kulturel_bilgi, k.replik, k.replik] + k.anahtar_kelimeler * 2)) for k in kartlar])
        # Tarif yolu için: görselde görünenler ve memin adı.
        self.bm25_tarif = BM25Okapi([kokler(" ".join([k.vlm_aciklama, k.ad] + k.anahtar_kelimeler)) for k in kartlar])

        # İsim araması: kartın adı, kaynağı ve anahtar kelimeleri ("ali koç", "sergen yalçın", "kurtlar vadisi").
        self.isim_alanlari = [(f" {isim_bicimi(k.ad)} ", f" {isim_bicimi(k.kaynak)} ",
                               f" {' | '.join(isim_bicimi(a) for a in k.anahtar_kelimeler)} ") for k in kartlar]
        # Uzun sorgularda ters yön: kartın kaynağındaki ve anahtar kelimelerindeki iki ya da daha çok kelimelik ifadeler
        # ("ali koç", "kurtlar vadisi") sorgunun içinde geçiyor mu?
        self.isim_ifadeleri = [
            {f" {i} " for i in (isim_bicimi(p) for p in re.split(r"[,/()|;]| - ", k.kaynak) + k.anahtar_kelimeler)
             if len(i.split()) >= 2 and len(i) >= 6}
            for k in kartlar]
        self.durum_metinleri, self.durum_sahibi = self._coklu([[k.durum] + k.ornek_durumlar + ([k.replik] if k.replik else []) for k in kartlar])
        self.ceza_metinleri, self.ceza_sahibi = self._coklu([k.uygun_olmayan_durumlar for k in kartlar])

        self.tarif_vek = self._vektorler([k.vlm_aciklama for k in kartlar], "tarif")
        self.durum_vek = self._vektorler(self.durum_metinleri, "durum")
        self.ceza_vek = self._vektorler(self.ceza_metinleri, "ceza")

    @staticmethod
    def _coklu(gruplar: list[list[str]]) -> tuple[list[str], np.ndarray]:
        metinler, sahipler = [], []
        for i, grup in enumerate(gruplar):
            for metin in grup:
                metinler.append(metin)
                sahipler.append(i)
        return metinler, np.array(sahipler)

    def _vektorler(self, metinler: list[str], ad: str) -> np.ndarray:
        ozet = hashlib.sha256("\n".join([MODEL_ADI, *metinler]).encode("utf-8")).hexdigest()[:16]
        yol = ONBELLEK / f"{ad}-{ozet}.npy"
        if yol.exists():
            return np.load(yol)
        ONBELLEK.mkdir(exist_ok=True)
        print(f"{ad}: {len(metinler)} metin vektöre çevriliyor (yalnızca ilk seferde)...")
        vek = self.model.encode(metinler, batch_size=16, normalize_embeddings=True, show_progress_bar=True,
                                convert_to_tensor=True).float().cpu().numpy()  # bf16 modelde de numpy float32
        np.save(yol, vek)
        return vek

    def isim_eslesmeleri(self, sorgu: str) -> tuple[list[int], list[int]]:
        """(adında ya da kaynağında geçenler, yalnızca anahtar kelimesinde geçenler). Sorgu kelime sınırıyla, aynen
        aranır; adında geçenler önce gelir."""
        aranan = isim_bicimi(sorgu)
        if len(aranan) < 3:
            return [], []
        aranan = f" {aranan} "
        adda = [i for i, (ad, _, _) in enumerate(self.isim_alanlari) if aranan in ad]
        kaynakta = [i for i, (ad, kaynak, _) in enumerate(self.isim_alanlari) if aranan not in ad and aranan in kaynak]
        kelimede = [i for i, (ad, kaynak, kelime) in enumerate(self.isim_alanlari)
                    if aranan not in ad and aranan not in kaynak and aranan in kelime]
        return adda + kaynakta, kelimede

    def sorgudaki_isimler(self, sorgu: str) -> list[int]:
        """Kaynağındaki ya da anahtar kelimelerindeki bir isim ifadesi sorgunun içinde geçen kartlar."""
        metin = f" {isim_bicimi(sorgu)} "
        return [i for i, ifadeler in enumerate(self.isim_ifadeleri) if any(f in metin for f in ifadeler)]

    def vektor(self, metin: str) -> np.ndarray:
        return self.model.encode([metin], normalize_embeddings=True)[0]

    def vektorler(self, metinler: list[str]) -> np.ndarray:
        """Birkaç metni tek çağrıda kodlar; ekran kartında tek tek kodlamaktan hızlıdır, sonuç aynıdır."""
        return self.model.encode(metinler, normalize_embeddings=True)

    def _kart_basina_en_iyi(self, benzerlik: np.ndarray, sahipler: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        en_iyi = np.full(len(self.kartlar), -1.0)
        hangi = np.full(len(self.kartlar), -1, dtype=int)
        for j, (puan, i) in enumerate(zip(benzerlik, sahipler)):
            if puan > en_iyi[i]:
                en_iyi[i], hangi[i] = puan, j
        return en_iyi, hangi

    def durum_puani(self, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Her kart için durum ve örnek durumları içinde sorguya en benzer olanın puanı ve indeksi."""
        return self._kart_basina_en_iyi(self.durum_vek @ q, self.durum_sahibi)

    def ceza_puani(self, q: np.ndarray) -> np.ndarray:
        """Her kart için uygun olmayan durumları içinde sorguya en benzer olanın puanı."""
        return self._kart_basina_en_iyi(self.ceza_vek @ q, self.ceza_sahibi)[0]

    def tarif_puani(self, q: np.ndarray) -> np.ndarray:
        return self.tarif_vek @ q

    def anahtar_puani(self, metin: str) -> np.ndarray:
        return self.bm25.get_scores(kokler(metin))

    def tarif_anahtar_puani(self, metin: str) -> np.ndarray:
        return self.bm25_tarif.get_scores(kokler(metin))

    def ara(self, sorgu: str, k: int = 5) -> list[Sonuc]:
        """1. aşama: B2 baseline."""
        q = self.vektor(sorgu)
        durum, en_iyi = self.durum_puani(q)
        puanlar = {"anahtar kelime": self.anahtar_puani(sorgu), "durum": durum, "tarif": self.tarif_puani(q)}
        rrf, siralar = rrf_birlestir(puanlar, gecersiz_sifir={"anahtar kelime"})
        return [
            Sonuc(
                kart=self.kartlar[i],
                rrf=float(rrf[i]),
                siralar={ad: int(s[i]) for ad, s in siralar.items()},
                benzerlik={ad: float(p[i]) for ad, p in puanlar.items()},
                en_yakin_durum=self.durum_metinleri[en_iyi[i]],
            )
            for i in np.argsort(-rrf)[:k]
        ]
