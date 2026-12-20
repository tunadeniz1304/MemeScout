"""Şablondan meme üretme: şablon seçimi vektörle (LLM yok), kutu yazıları tek LLM metin çağrısıyla, yazının görsele
basılması PIL ile. Görsel modeli kullanılmaz; şablon aynen kalır, Türkçe harfler bozulmaz.

Yalnızca kutuları görselin üstünde ya da altında olan şablonlar kullanılır; karakterlerin üstüne yazılan özel
yerleşimler kutu koordinatları belirlenene kadar dışarıda kalır."""
import io
import os
import textwrap
from pathlib import Path

import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageFont

from veri import KART_DOSYASI, MEMELER

ALT_SINIR = 0.60  # bu puanın altındaki şablon önerilmez: hiçbiri gerçekten uymuyordur
YAKINLIK = 0.06  # en iyi şablona bu kadar yakın olanlar da önerilir
EN_FAZLA = 3
YAZI_TIPI = os.environ.get("DEMO_YAZI_TIPI") or r"C:/Windows/Fonts/impact.ttf"
DAMGA_TIPI = os.environ.get("DEMO_DAMGA_TIPI") or r"C:/Windows/Fonts/arialbd.ttf"
OZEL_YER = ("karakter", "kişi", "kağıt", "işaret")


def tr_buyuk(metin: str) -> str:
    return metin.replace("i", "İ").replace("ı", "I").upper()


def ust_alt_mi(sablon: dict) -> bool:
    kutular = sablon.get("kutular") or []
    return bool(kutular) and all(("üst" in b["konum"] or "alt" in b["konum"]) and not any(o in b["konum"] for o in OZEL_YER)
                                 for b in kutular)


def sablonlari_oku(dosya: Path = KART_DOSYASI) -> dict[str, dict]:
    """Üretimde kullanılabilecek şablonların ham kayıtları (kutular, doldurma kuralı, örnekler)."""
    ham = yaml.safe_load(dosya.read_text(encoding="utf-8"))
    return {k["id"]: k for k in ham if k.get("koleksiyon") == "yabanci_sablon" and ust_alt_mi(k)}


class Uretici:
    def __init__(self, dizin, sablonlar: dict[str, dict] | None = None):
        self.dizin = dizin
        self.sablonlar = sablonlar if sablonlar is not None else sablonlari_oku()
        self.idler = list(self.sablonlar)
        metinler, sahip = [], []
        for no, sid in enumerate(self.idler):
            s = self.sablonlar[sid]
            for m in [s["durum"]] + list(s.get("ornek_durumlar") or []) + [o["durum"] for o in s.get("ornek_doldurmalar") or []]:
                metinler.append(m)
                sahip.append(no)
        self.vek = dizin._vektorler(metinler, "sablon")
        self.sahip = np.array(sahip)

    # --- seçim ----------------------------------------------------------------------------------

    def sec(self, sorgu: str, haric: set[str] = frozenset()) -> list[tuple[str, float]]:
        """En iyi şablona YAKINLIK kadar yakın ve ALT_SINIR'ı geçen en fazla EN_FAZLA şablon; yoksa boş liste."""
        q = self.dizin.vektor(sorgu)
        puan = np.full(len(self.idler), -1.0)
        np.maximum.at(puan, self.sahip, self.vek @ q)
        for no, sid in enumerate(self.idler):
            if sid in haric:
                puan[no] = -1.0
        sira = np.argsort(-puan)
        esik = max(float(puan[sira[0]]) - YAKINLIK, ALT_SINIR)
        return [(self.idler[i], float(puan[i])) for i in sira[:EN_FAZLA] if puan[i] >= esik]

    # --- yazılar --------------------------------------------------------------------------------

    SEMA = {"type": "object", "properties": {"memeler": {"type": "array", "items": {
        "type": "object", "properties": {"id": {"type": "string"}, "uygun": {"type": "boolean"},
                                         "kutular": {"type": "array", "items": {"type": "string"}}},
        "required": ["id", "uygun", "kutular"], "additionalProperties": False}}},
        "required": ["memeler"], "additionalProperties": False}

    def doldur(self, llm, durum: str, sablon_idleri: list[str], kufursuz: bool = True) -> tuple[dict[str, list[str]], dict]:
        """Tek LLM çağrısıyla her şablonun kutu yazıları. Uymayan şablon atlanır."""
        parcalar = []
        for sid in sablon_idleri:
            s = self.sablonlar[sid]
            kutular = "\n".join(f'   {b["no"]}. kutu ({b["konum"]}): {b["anlam"]}' for b in s["kutular"])
            ornekler = "\n".join(f'   - "{o["durum"]}" -> {o["kutular"]}' for o in s.get("ornek_doldurmalar") or [])
            parcalar.append(f'id: {sid}\nşablon: {s["ad"]}\nkutular:\n{kutular}\nkural: {s["doldurma_kurali"]}\nörnekler:\n{ornekler}')
        istem = (f'Kullanıcının durumu: "{durum.replace(chr(34), "”")}"\n\n'
                 "Aşağıdaki her meme şablonu için kutulara yazılacak Türkçe metni yaz.\n"
                 '- "uygun": Bu durum bu şablonla gerçekten komik bir meme olur mu? Zorlama olacaksa false yaz, kutuları boş bırak.\n'
                 "- Şablonun esprisi görseldeyse (ör. sessizce kaybolan biri) kutuya durumu kısaca yazmak yeterlidir; "
                 "esprisi yazıdaysa (sahte mantık, karşıtlık) şablonun mekanizmasıyla yeni bir espri kur.\n"
                 '- Başka dillerden düz çeviri yapma ("feels bad man" -> "kötü hissettiriyor" gibi); Türk internet dilinde yaz.\n'
                 "- Her kutu en fazla 60 karakter; kısa ve vurucu. Kutu sayısı şablondaki kadar."
                 + (" Küfür ve kaba dil kullanma." if kufursuz else "") + "\n\n" + "\n\n".join(parcalar))
        cevap, bilgi = llm.json_iste("Türkçe meme yazarısın. Yalnızca istenen JSON'u döndür.", istem, self.SEMA, "sablon_doldurma")
        yazilar = {}
        for m in cevap["memeler"]:
            s = self.sablonlar.get(m["id"])
            if s and m["id"] in sablon_idleri and m["uygun"] and any(k.strip() for k in m["kutular"]):
                yazilar[m["id"]] = [str(k)[:120] for k in m["kutular"][:len(s["kutular"])]]
        return yazilar, bilgi

    # --- görsele basma --------------------------------------------------------------------------

    @staticmethod
    def _yazi_bas(ciz, metin: str, kutu: tuple[int, int, int, int]):
        x0, y0, x1, y1 = kutu
        metin = tr_buyuk(metin.strip())
        if not metin:
            return
        for punto in range(int((y1 - y0) * 0.9), 11, -2):
            font = ImageFont.truetype(YAZI_TIPI, punto)
            ort = font.getlength("ABCÇDEĞ") / 7
            satirlar = textwrap.wrap(metin, max(4, int((x1 - x0) / ort))) or [""]
            yukseklik = len(satirlar) * punto * 1.1
            if yukseklik <= (y1 - y0) and all(font.getlength(s) <= (x1 - x0) for s in satirlar):
                break
        kenar = max(2, punto // 14)
        y = y0 + ((y1 - y0) - yukseklik) / 2
        for s in satirlar:
            ciz.text((x0 + ((x1 - x0) - font.getlength(s)) / 2, y), s, font=font, fill="white",
                     stroke_width=kenar, stroke_fill="black")
            y += punto * 1.1

    def bas(self, sablon_id: str, yazilar: list[str]) -> bytes:
        """Şablon görseline yazıları basar; sağ altta MemeScout damgası, dosya bilgisinde üretim notu. WebP döner."""
        s = self.sablonlar[sablon_id]
        im = Image.open(MEMELER / s["gorsel"]).convert("RGB")
        if max(im.size) < 700:
            o = 700 / max(im.size)
            im = im.resize((int(im.width * o), int(im.height * o)), Image.LANCZOS)
        g, y = im.size
        ciz = ImageDraw.Draw(im)
        pay, bant = int(g * 0.04), int(y * 0.24)
        taraf = ["üst" if "üst" in b["konum"] and not b["konum"].startswith("alt") else "alt" for b in s["kutular"]]
        for n, metin in enumerate(yazilar[:len(taraf)]):
            ayni = [i for i, t in enumerate(taraf) if t == taraf[n]]
            dilim, sira = bant // len(ayni), ayni.index(n)
            if taraf[n] == "üst":
                kutu = (pay, pay // 2 + sira * dilim, g - pay, pay // 2 + (sira + 1) * dilim)
            else:
                kutu = (pay, y - bant + sira * dilim, g - pay, y - bant + (sira + 1) * dilim - pay // 2)
            self._yazi_bas(ciz, metin, kutu)
        damga = ImageFont.truetype(DAMGA_TIPI, max(12, g // 45))
        ciz.text((g - damga.getlength("MemeScout") - 8, y - damga.size - 8), "MemeScout", font=damga, fill="white",
                 stroke_width=1, stroke_fill="black")
        exif = Image.Exif()
        exif[0x010E] = f"MemeScout ile oluşturuldu (yazılar yapay zekâ destekli). Şablon: {s['ad']}"
        cikti = io.BytesIO()
        im.save(cikti, "WEBP", quality=88, exif=exif)
        return cikti.getvalue()

    def ozet(self, sablon_id: str) -> dict:
        s = self.sablonlar[sablon_id]
        return {"id": sablon_id, "ad": s["ad"], "kutular": [{"no": b["no"], "konum": b["konum"], "anlam": b["anlam"]}
                                                           for b in s["kutular"]]}
