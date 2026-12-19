"""Ziyaretçilerin bir sonraki sürüm için yüklediği meme görselleri: doğrulama, yeniden kaydetme ve benzerlik.

Gelen dosyanın uzantısına ve bildirdiği türe güvenilmez: Pillow görseli gerçekten açar, açılamayan reddedilir.
Kabul edilen görsel, en uzun kenarı 1600 piksel olacak şekilde baştan JPEG olarak kaydedilir. Bu, fotoğraftaki
konum ve cihaz bilgisini siler, görselin içine gizlenmiş başka bir dosyayı da yok eder. Dosyalar rastgele adla,
sitenin sunmadığı bir klasöre yazılır ve yalnızca bu bilgisayardaki raporda görünür.

Benzerlik, 64 bitlik fark özetiyle (dHash) bulunur: havuzdaki bir meme'e ya da önceki bir katkıya benzeyen görsel
yine kabul edilir, yalnızca raporda işaretlenir. Aynı şablonun farklı yazılısı ayrı bir meme olabilir.
"""

import io
import secrets
import shutil
import threading
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

TURLER = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
EN_BUYUK_DOSYA = 4 * 1024 * 1024  # bayt; sayfa görseli göndermeden önce küçülttüğü için tipik yükleme 1 MB altındadır
EN_BUYUK_PIKSEL = 25_000_000
EN_KUCUK_PIKSEL = 200 * 200
EN_KISA_KENAR = 100
EN_UZUN_KENAR = 1600
JPEG_KALITESI = 88
EN_AZ_BOS_DISK = 5 * 1024 ** 3
HAVUZDA_BENZER = 10  # 64 bitin en fazla bu kadarı farklıysa havuzdaki meme'e benziyor
ONCEKIYLE_AYNI = 5   # en fazla bu kadarı farklıysa daha önce yüklenmiş bir katkıyla neredeyse aynı

Image.MAX_IMAGE_PIXELS = EN_BUYUK_PIKSEL  # çok büyük piksel sayısı bildiren dosyayı Pillow açmadan durdurur
_isleme = threading.BoundedSemaphore(2)  # bilgisayarın belleği dar: aynı anda en fazla iki görsel çözülür
_havuz: list[tuple[str, str, int]] | None = None
_havuz_kilidi = threading.Lock()


class GecersizGorsel(Exception):
    def __init__(self, mesaj: str):
        super().__init__(mesaj)
        self.mesaj = mesaj


class Yogun(Exception):
    """Aynı anda çok fazla görsel işleniyor."""


def fark_ozeti(gorsel: Image.Image) -> int:
    """9×8'e küçültülmüş gri görselde her pikselin sağındakinden parlak olup olmadığı: 64 bit. Aynı görselin
    küçültülmüş ya da yeniden kaydedilmiş kopyası aynı ya da çok yakın özeti verir."""
    pikseller = gorsel.convert("L").resize((9, 8), Image.Resampling.LANCZOS).tobytes()
    bitler = 0
    for satir in range(8):
        for sutun in range(8):
            bitler = (bitler << 1) | (pikseller[satir * 9 + sutun] > pikseller[satir * 9 + sutun + 1])
    return bitler


def havuz_ozetleri(kartlar) -> list[tuple[str, str, int]]:
    """Arama havuzundaki meme'lerin (kimlik, ad, fark özeti) listesi; ilk kullanımda bir kez hesaplanır."""
    global _havuz
    with _havuz_kilidi:
        if _havuz is None:
            ozetler = []
            for kart in kartlar:
                try:
                    with Image.open(kart.gorsel) as gorsel:
                        ozetler.append((kart.id, kart.ad, fark_ozeti(gorsel)))
                except (AttributeError, OSError, ValueError):  # görseli açılamayan kart karşılaştırmaya girmez
                    continue
            _havuz = ozetler
        return _havuz


def disk_yeterli(klasor: Path) -> bool:
    klasor.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(klasor).free >= EN_AZ_BOS_DISK


def _isle(veri: bytes) -> tuple[bytes, dict]:
    try:
        with Image.open(io.BytesIO(veri)) as acilan:
            if acilan.format not in TURLER.values():
                raise GecersizGorsel("Yalnızca JPEG, PNG ya da WebP görsel yükleyebilirsin.")
            genislik, yukseklik = acilan.size
            if genislik * yukseklik > EN_BUYUK_PIKSEL:
                raise GecersizGorsel("Görsel çok büyük; daha küçük bir hâlini yükle.")
            if min(genislik, yukseklik) < EN_KISA_KENAR or genislik * yukseklik < EN_KUCUK_PIKSEL:
                raise GecersizGorsel("Görsel çok küçük; en az 200×200 piksel olmalı.")
            kaynak_tur = acilan.format
            acilan.load()  # bütün görseli çöz: bozuk ya da yarım dosya burada yakalanır
            gorsel = ImageOps.exif_transpose(acilan)  # yan çekilmiş fotoğraf düz dursun
        if gorsel.mode in ("RGBA", "LA", "P", "PA"):  # şeffaf alanlar beyaz zemine oturur
            gorsel = gorsel.convert("RGBA")
            zemin = Image.new("RGB", gorsel.size, "white")
            zemin.paste(gorsel, mask=gorsel.getchannel("A"))
            gorsel = zemin
        else:
            gorsel = gorsel.convert("RGB")
        gorsel.thumbnail((EN_UZUN_KENAR, EN_UZUN_KENAR), Image.Resampling.LANCZOS)
        cikti = io.BytesIO()
        gorsel.save(cikti, "JPEG", quality=JPEG_KALITESI, optimize=True)  # meta veri yazılmaz
    except GecersizGorsel:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError, EOFError) as hata:
        raise GecersizGorsel("Bu dosya görsel olarak açılamadı; JPEG, PNG ya da WebP yükle.") from hata
    return cikti.getvalue(), {"kaynak_tur": kaynak_tur, "genislik": gorsel.width, "yukseklik": gorsel.height,
                              "ozet": fark_ozeti(gorsel)}


def kaydet(veri: bytes, klasor: Path, kartlar, oncekiler: list[tuple[int, str]]) -> dict:
    """Görseli doğrular, baştan kaydeder ve dosyaya yazar; depoya yazılacak alanları döndürür.
    Geçersizse GecersizGorsel, sunucu doluysa Yogun."""
    if not _isleme.acquire(timeout=30):
        raise Yogun
    try:
        jpeg, bilgi = _isle(veri)
    finally:
        _isleme.release()
    ozet = bilgi.pop("ozet")
    alanlar = {**bilgi, "bayt": len(jpeg), "ozet": f"{ozet:016x}"}
    havuz = havuz_ozetleri(kartlar)
    if havuz:
        kimlik, _ad, en_yakin = min(havuz, key=lambda h: (h[2] ^ ozet).bit_count())
        fark = (en_yakin ^ ozet).bit_count()
        if fark <= HAVUZDA_BENZER:
            alanlar.update(benzer_meme=kimlik, benzer_fark=fark)
    yakin = [(k, (int(o, 16) ^ ozet).bit_count()) for k, o in oncekiler]
    yakin = [k for k, fark in sorted(yakin, key=lambda x: x[1]) if fark <= ONCEKIYLE_AYNI]
    if yakin:
        alanlar["onceki_katki"] = yakin[0]
    klasor.mkdir(parents=True, exist_ok=True)
    dosya = f"{secrets.token_hex(12)}.jpg"
    gecici = klasor / f"{dosya}.yaziliyor"
    gecici.write_bytes(jpeg)
    gecici.replace(klasor / dosya)  # yarım yazılmış dosya hiçbir zaman asıl adıyla görünmez
    alanlar["dosya"] = dosya
    return alanlar
