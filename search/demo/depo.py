"""Denemenin kayıtları ve sınırları: ziyaretçiler, sorgular, oylar, sayfa olayları ve yüklenen meme'ler (SQLite).

Kişi, siteyi açan tarayıcıya verilen rastgele kimliktir; adı yazılmaz. IP adresi kötüye kullanımı fark
etmek için açık olarak da kaydedilir (sayfadaki not bunu söyler); sınırlar tuzlanmış özetiyle sayılır.
Sınırlar sorgu başlarken tek kilit altında denetlenir; aynı anda gelen iki istek birlikte sınırı aşamaz.
Hata veren sorgu sınırdan düşer; küfür yüzünden durdurulan sorgu sayılır, çünkü denetimini Grok yapar.
"""

import hashlib
import json
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

TR = timezone(timedelta(hours=3))  # Türkiye 2016'dan beri yaz saatine geçmiyor; günlük sınır gece yarısı sıfırlanır

KISI_SAATLIK = 60
# Yurt, kampüs ya da mobil hatta birçok kişi aynı IP'yi kullanır; kişi sınırının üç katı. Sınıf provası ve sınıf
# günü için bu iki sınır da ortam değişkeniyle artırılır.
IP_SAATLIK = int(os.environ.get("DEMO_IP_SAATLIK", "180"))
GUNLUK_TOPLAM = int(os.environ.get("DEMO_GUNLUK_TOPLAM", "1000"))  # 5 Kasım'a kadar 300'dü
# Hata veren ya da yarım kalan sorgu sınırdan düşer. Küfür yüzünden durdurulan (kufur, admin) sayılır:
# küfrü Grok değerlendirdiği için aksi hâlde sınırsız Grok çağrısı yapılabilirdi.
SAYILAN = ("suruyor", "tamam", "kufur", "admin")

# Çerezini silip duran biri kişi sınırını yeni kimlikle aşamasın; sınıf provasında ortam değişkeniyle artırılır.
YENI_KIMLIK_IP_SAATLIK = int(os.environ.get("DEMO_YENI_KIMLIK_IP_SAATLIK", "30"))
# Sayfa olayları diski doldurmasın
OLAY_KISI_SAATLIK = 1500
OLAY_KIMLIKSIZ_SAATLIK = 2000  # sayfası açılamayanın gözcü kayıtları da kimliksiz gelir; birkaç dakikalık kesintiye yeter
# Raporun "Açılış sorunları" bölümü: bu türlerden biri olan açılışlar bütün olaylarıyla gösterilir
SORUN_TURLERI = ("acilis_hatasi", "js_hatasi", "kaynak_hatasi", "csp_ihlali", "konsol", "takildi", "arama_hatasi")

# Katkı: ziyaretçilerin bir sonraki sürüm için yüklediği meme görselleri. Kişi sınırları sayfada yazılıdır.
KATKI_TEK_SEFERDE = 50      # sayfa bir seferde en fazla bu kadar görsel seçtirir
KATKI_KISI_GUNLUK = 150
KATKI_IP_GUNLUK = 450       # çerezini silip yeni kimlik alan biri kişi sınırını aşmasın; yurt ve kampüs için üç katı
KATKI_GUNLUK_TOPLAM = 1500  # birçok ağdan gelinse de toplam tek günde dolmasın
KATKI_TOPLAM = 6000
KATKI_TOPLAM_BAYT = 5 * 1024 ** 3
# Günlük haklardan hata veren ve silinen yükleme de düşer: geçersiz dosya yağdırıp sunucuyu yormak, sildirip hak
# kazanmak işe yaramaz. Toplam sınıra yalnızca kabul edilen ve sürenler sayılır.
KATKI_GUNLUK_SAYILAN = ("suruyor", "tamam", "silindi", "hata")
KATKI_KAPANDI = "Şimdilik yeterince meme geldi, teşekkürler! Yükleme kapandı."

TABLOLAR = """
CREATE TABLE IF NOT EXISTS ayar (ad TEXT PRIMARY KEY, deger TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ziyaretci (id TEXT PRIMARY KEY, zaman TEXT NOT NULL, ip_ozeti TEXT, tarayici TEXT, ip TEXT);
CREATE TABLE IF NOT EXISTS sorgu (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ziyaretci_id TEXT NOT NULL, ip_ozeti TEXT NOT NULL, zaman TEXT NOT NULL,
    metin TEXT NOT NULL, durum TEXT NOT NULL, sure_sn REAL, sonuc TEXT, ayrinti TEXT, ip TEXT
);
CREATE TABLE IF NOT EXISTS oy (
    sorgu_id INTEGER NOT NULL, meme_id TEXT NOT NULL, sira INTEGER NOT NULL, ziyaretci_id TEXT NOT NULL,
    deger INTEGER NOT NULL, zaman TEXT NOT NULL, PRIMARY KEY (sorgu_id, meme_id)
);
CREATE TABLE IF NOT EXISTS olay (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ziyaretci_id TEXT, zaman TEXT NOT NULL, istemci_zamani TEXT,
    tur TEXT NOT NULL, ayrinti TEXT
);
CREATE INDEX IF NOT EXISTS sorgu_ziyaretci ON sorgu (ziyaretci_id, zaman);
CREATE INDEX IF NOT EXISTS sorgu_ip ON sorgu (ip_ozeti, zaman);
CREATE INDEX IF NOT EXISTS sorgu_zaman ON sorgu (zaman);
CREATE INDEX IF NOT EXISTS olay_ziyaretci ON olay (ziyaretci_id, zaman);
CREATE INDEX IF NOT EXISTS ziyaretci_ip ON ziyaretci (ip_ozeti, zaman);
CREATE TABLE IF NOT EXISTS katki (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ziyaretci_id TEXT NOT NULL, ip_ozeti TEXT NOT NULL, ip TEXT, zaman TEXT NOT NULL,
    durum TEXT NOT NULL, dosya TEXT, bayt INTEGER, genislik INTEGER, yukseklik INTEGER, kaynak_tur TEXT,
    kaynak_bayt INTEGER, ozet TEXT, benzer_meme TEXT, benzer_fark INTEGER, onceki_katki INTEGER, hata TEXT
);
CREATE INDEX IF NOT EXISTS katki_ziyaretci ON katki (ziyaretci_id, zaman);
CREATE INDEX IF NOT EXISTS katki_ip ON katki (ip_ozeti, zaman);
CREATE INDEX IF NOT EXISTS katki_zaman ON katki (zaman);
"""


def simdi() -> datetime:
    return datetime.now(timezone.utc)


def _metin(an: datetime) -> str:
    return an.astimezone(timezone.utc).isoformat(timespec="seconds")


class SinirAsildi(Exception):
    def __init__(self, mesaj: str):
        super().__init__(mesaj)
        self.mesaj = mesaj


class Depo:
    def __init__(self, yol: Path):
        yol.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(yol, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.kilit = threading.Lock()
        with self.kilit:
            self.db.executescript(TABLOLAR)
            # IP sütunu sonradan eklendi; eski veritabanında yoksa eklenir.
            for tablo in ("ziyaretci", "sorgu"):
                if "ip" not in {s["name"] for s in self.db.execute(f"PRAGMA table_info({tablo})")}:
                    self.db.execute(f"ALTER TABLE {tablo} ADD COLUMN ip TEXT")
            # Sunucu kapanırken süren sorgular yarım kalmıştır; sınırdan düşerler.
            self.db.execute("UPDATE sorgu SET durum = 'yarim' WHERE durum = 'suruyor'")
            self.db.execute("UPDATE katki SET durum = 'yarim' WHERE durum = 'suruyor'")
            satir = self.db.execute("SELECT deger FROM ayar WHERE ad = 'tuz'").fetchone()
            if satir is None:
                self.db.execute("INSERT INTO ayar (ad, deger) VALUES ('tuz', ?)", (secrets.token_hex(16),))
                satir = self.db.execute("SELECT deger FROM ayar WHERE ad = 'tuz'").fetchone()
            self.tuz = satir["deger"]

    def ip_ozeti(self, ip: str) -> str:
        return hashlib.sha256(f"{self.tuz}:{ip}".encode()).hexdigest()[:16]

    def _say(self, sql: str, *degerler) -> int:
        return self.db.execute(sql, degerler).fetchone()[0]

    # ------------------------------------------------------------------ ziyaretçi

    def ziyaretci_olustur(self, ip_ozeti: str, tarayici: str, ip: str = "") -> str:
        """Siteyi ilk açan tarayıcıya kimlik verir; bir adres saatte en fazla YENI_KIMLIK_IP_SAATLIK kimlik alır."""
        kimlik = secrets.token_urlsafe(18)
        with self.kilit:
            yeni = self._say("SELECT COUNT(*) FROM ziyaretci WHERE ip_ozeti = ? AND zaman >= ?",
                             ip_ozeti, _metin(simdi() - timedelta(hours=1)))
            if yeni >= YENI_KIMLIK_IP_SAATLIK:
                raise SinirAsildi("Bu ağdan çok fazla yeni ziyaret geldi. Bir saat sonra yeniden dene.")
            self.db.execute("INSERT INTO ziyaretci (id, zaman, ip_ozeti, tarayici, ip) VALUES (?, ?, ?, ?, ?)",
                            (kimlik, _metin(simdi()), ip_ozeti, tarayici[:300], ip[:64]))
        return kimlik

    def ziyaretci_var_mi(self, kimlik: str | None) -> bool:
        if not kimlik:
            return False
        with self.kilit:
            return self.db.execute("SELECT 1 FROM ziyaretci WHERE id = ?", (kimlik,)).fetchone() is not None

    # ------------------------------------------------------------------ sınırlar

    def _sayaclar(self, kimlik: str, ip_ozeti: str) -> tuple[list[str], list[str], int]:
        saat_once = _metin(simdi() - timedelta(hours=1))
        gun_basi = _metin(simdi().astimezone(TR).replace(hour=0, minute=0, second=0, microsecond=0))
        yer = ", ".join("?" * len(SAYILAN))
        kisi = [r[0] for r in self.db.execute(
            f"SELECT zaman FROM sorgu WHERE ziyaretci_id = ? AND zaman >= ? AND durum IN ({yer}) ORDER BY zaman",
            (kimlik, saat_once, *SAYILAN))]
        ip = [r[0] for r in self.db.execute(
            f"SELECT zaman FROM sorgu WHERE ip_ozeti = ? AND zaman >= ? AND durum IN ({yer}) ORDER BY zaman",
            (ip_ozeti, saat_once, *SAYILAN))]
        gun = self._say(f"SELECT COUNT(*) FROM sorgu WHERE zaman >= ? AND durum IN ({yer})", gun_basi, *SAYILAN)
        return kisi, ip, gun

    @staticmethod
    def _bekleme_dk(zamanlar: list[str]) -> int:
        # Pencereden ilk düşecek sorgu bir saati doldurunca yer açılır.
        acilis = datetime.fromisoformat(zamanlar[0]) + timedelta(hours=1)
        return max(1, int((acilis - simdi()).total_seconds() // 60) + 1)

    def kalan(self, kimlik: str, ip_ozeti: str) -> dict:
        with self.kilit:
            kisi, _, gun = self._sayaclar(kimlik, ip_ozeti)
        return {"saatlik": max(0, KISI_SAATLIK - len(kisi)), "gunluk": max(0, GUNLUK_TOPLAM - gun)}

    def sorgu_baslat(self, kimlik: str, ip_ozeti: str, metin: str, ip: str = "") -> int:
        with self.kilit:
            kisi_zamanlari, ip_zamanlari, gun = self._sayaclar(kimlik, ip_ozeti)
            if gun >= GUNLUK_TOPLAM:
                raise SinirAsildi("Bugünkü deneme hakkı doldu. Yarın (Türkiye saatiyle gece yarısından sonra) yeniden açılır.")
            if len(kisi_zamanlari) >= KISI_SAATLIK:
                raise SinirAsildi(f"Bu saatlik arama sınırına ulaştın. {self._bekleme_dk(kisi_zamanlari)} dakika sonra yeniden deneyebilirsin.")
            if len(ip_zamanlari) >= IP_SAATLIK:
                raise SinirAsildi(f"Bu ağdan çok fazla arama yapıldı. {self._bekleme_dk(ip_zamanlari)} dakika sonra yeniden deneyebilirsin.")
            imlec = self.db.execute(
                "INSERT INTO sorgu (ziyaretci_id, ip_ozeti, zaman, metin, durum, ip) VALUES (?, ?, ?, ?, 'suruyor', ?)",
                (kimlik, ip_ozeti, _metin(simdi()), metin, ip[:64]),
            )
            return imlec.lastrowid

    def sorgu_bitir(self, sorgu_id: int, durum: str, sure_sn: float, sonuc: list | None, ayrinti: dict) -> None:
        with self.kilit:
            self.db.execute(
                "UPDATE sorgu SET durum = ?, sure_sn = ?, sonuc = ?, ayrinti = ? WHERE id = ?",
                (durum, round(sure_sn, 2), json.dumps(sonuc, ensure_ascii=False) if sonuc is not None else None,
                 json.dumps(ayrinti, ensure_ascii=False, default=str), sorgu_id),
            )

    # ------------------------------------------------------------------ oylar ve olaylar

    def oy_ver(self, kimlik: str, sorgu_id: int, meme_id: str, deger: int) -> bool:
        """deger: 1 beğendi, -1 beğenmedi, 0 oyunu geri aldı. Sorgu kişinin değilse ya da meme sonuçta yoksa False."""
        with self.kilit:
            satir = self.db.execute(
                "SELECT sonuc FROM sorgu WHERE id = ? AND ziyaretci_id = ? AND durum = 'tamam'", (sorgu_id, kimlik)
            ).fetchone()
            if satir is None:
                return False
            idler = [oge["meme_id"] for oge in json.loads(satir["sonuc"] or "[]")]
            if meme_id not in idler:
                return False
            self.db.execute(
                "INSERT INTO oy VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (sorgu_id, meme_id) "
                "DO UPDATE SET deger = excluded.deger, zaman = excluded.zaman",
                (sorgu_id, meme_id, idler.index(meme_id) + 1, kimlik, deger, _metin(simdi())),
            )
            return True

    def olaylar_ekle(self, kimlik: str | None, olaylar: list[dict]) -> int:
        saat_once = _metin(simdi() - timedelta(hours=1))
        with self.kilit:
            if kimlik:
                kalan = OLAY_KISI_SAATLIK - self._say("SELECT COUNT(*) FROM olay WHERE ziyaretci_id = ? AND zaman >= ?", kimlik, saat_once)
            else:
                kalan = OLAY_KIMLIKSIZ_SAATLIK - self._say("SELECT COUNT(*) FROM olay WHERE ziyaretci_id IS NULL AND zaman >= ?", saat_once)
        olaylar = olaylar[:max(0, kalan)]
        satirlar = []
        for olay in olaylar:
            if not isinstance(olay, dict) or not isinstance(olay.get("tur"), str):
                continue
            ayrinti = json.dumps({k: v for k, v in olay.items() if k not in ("tur", "zaman")}, ensure_ascii=False)
            if len(ayrinti) > 2000:
                # Yarıdan kesilen JSON rapordaki sorguları bozar; aşırı büyük olayın yalnızca türü kalır.
                ayrinti = json.dumps({"kesildi": True})
            satirlar.append((kimlik, _metin(simdi()), str(olay.get("zaman", ""))[:40], olay["tur"][:40], ayrinti))
        with self.kilit:
            self.db.executemany(
                "INSERT INTO olay (ziyaretci_id, zaman, istemci_zamani, tur, ayrinti) VALUES (?, ?, ?, ?, ?)", satirlar
            )
        return len(satirlar)

    # ------------------------------------------------------------------ katkılar

    def _katki_sayaclari(self, kimlik: str, ip_ozeti: str) -> tuple[int, int, int, int, int]:
        """Bugün kişinin, IP'nin ve herkesin yüklediği; toplam kabul edilen görsel sayısı ve boyutu."""
        gun_basi = _metin(simdi().astimezone(TR).replace(hour=0, minute=0, second=0, microsecond=0))
        yer = ", ".join("?" * len(KATKI_GUNLUK_SAYILAN))
        kisi = self._say(f"SELECT COUNT(*) FROM katki WHERE ziyaretci_id = ? AND zaman >= ? AND durum IN ({yer})",
                         kimlik, gun_basi, *KATKI_GUNLUK_SAYILAN)
        ip = self._say(f"SELECT COUNT(*) FROM katki WHERE ip_ozeti = ? AND zaman >= ? AND durum IN ({yer})",
                       ip_ozeti, gun_basi, *KATKI_GUNLUK_SAYILAN)
        gun = self._say(f"SELECT COUNT(*) FROM katki WHERE zaman >= ? AND durum IN ({yer})", gun_basi, *KATKI_GUNLUK_SAYILAN)
        toplam = self._say("SELECT COUNT(*) FROM katki WHERE durum IN ('suruyor', 'tamam')")
        bayt = self._say("SELECT COALESCE(SUM(bayt), 0) FROM katki WHERE durum = 'tamam'")
        return kisi, ip, gun, toplam, bayt

    def katki_kalan(self, kimlik: str, ip_ozeti: str) -> dict:
        """Sayfada yazan sınırlar ve kişinin bugün yükleyebileceği görsel sayısı (en dar sınıra göre)."""
        with self.kilit:
            kisi, ip, gun, toplam, bayt = self._katki_sayaclari(kimlik, ip_ozeti)
        acik = toplam < KATKI_TOPLAM and bayt < KATKI_TOPLAM_BAYT
        kalan = min(KATKI_KISI_GUNLUK - kisi, KATKI_IP_GUNLUK - ip, KATKI_GUNLUK_TOPLAM - gun, KATKI_TOPLAM - toplam)
        return {"tek_seferde": KATKI_TEK_SEFERDE, "gunluk": KATKI_KISI_GUNLUK, "kalan": max(0, kalan) if acik else 0,
                "acik": acik}

    def katki_baslat(self, kimlik: str, ip_ozeti: str, ip: str) -> int:
        """Sınırları tek kilit altında denetler, yüklemeyi 'suruyor' diye kaydeder; sınır aşılırsa SinirAsildi."""
        with self.kilit:
            kisi, ip_sayisi, gun, toplam, bayt = self._katki_sayaclari(kimlik, ip_ozeti)
            if toplam >= KATKI_TOPLAM or bayt >= KATKI_TOPLAM_BAYT:
                raise SinirAsildi(KATKI_KAPANDI)
            if kisi >= KATKI_KISI_GUNLUK:
                raise SinirAsildi(f"Bugünkü {KATKI_KISI_GUNLUK} görsellik yükleme hakkın doldu. "
                                  "Yarın (Türkiye saatiyle gece yarısından sonra) yeniden yükleyebilirsin.")
            if ip_sayisi >= KATKI_IP_GUNLUK:
                raise SinirAsildi("Bu ağdan bugün çok fazla görsel yüklendi. Yarın yeniden yükleyebilirsin.")
            if gun >= KATKI_GUNLUK_TOPLAM:
                raise SinirAsildi("Bugün herkes için yükleme sınırı doldu. Yarın yeniden açılır.")
            return self.db.execute(
                "INSERT INTO katki (ziyaretci_id, ip_ozeti, ip, zaman, durum) VALUES (?, ?, ?, ?, 'suruyor')",
                (kimlik, ip_ozeti, ip[:64], _metin(simdi())),
            ).lastrowid

    KATKI_ALANLARI = ("dosya", "bayt", "genislik", "yukseklik", "kaynak_tur", "kaynak_bayt", "ozet", "benzer_meme",
                      "benzer_fark", "onceki_katki", "hata")

    def katki_bitir(self, katki_id: int, durum: str, **alanlar) -> None:
        assert set(alanlar) <= set(self.KATKI_ALANLARI), alanlar  # sütun adları yalnızca bu listeden
        atamalar = "".join(f", {ad} = ?" for ad in alanlar)
        with self.kilit:
            self.db.execute(f"UPDATE katki SET durum = ?{atamalar} WHERE id = ?", (durum, *alanlar.values(), katki_id))

    def katki_ozetleri(self) -> list[tuple[int, str]]:
        """Kabul edilmiş katkıların fark özetleri: yeni görsel daha önce yüklenmiş mi diye bakmak için."""
        with self.kilit:
            return [(r["id"], r["ozet"]) for r in
                    self.db.execute("SELECT id, ozet FROM katki WHERE durum = 'tamam' AND ozet IS NOT NULL")]

    def katkilar(self, hepsi: bool = False) -> list[dict]:
        """En yeniden eskiye katkılar ve yükleyenin tarayıcısı; hepsi=False ise yalnızca kabul edilenler."""
        with self.kilit:
            return [dict(r) for r in self.db.execute(
                "SELECT k.*, z.tarayici FROM katki k LEFT JOIN ziyaretci z ON z.id = k.ziyaretci_id "
                + ("" if hepsi else "WHERE k.durum = 'tamam' ") + "ORDER BY k.id DESC"
            )]

    def katki(self, katki_id: int) -> dict | None:
        with self.kilit:
            satir = self.db.execute("SELECT * FROM katki WHERE id = ?", (katki_id,)).fetchone()
        return dict(satir) if satir else None

    def katki_sil(self, katki_id: int) -> str | None:
        """Kabul edilmiş katkıyı silindi diye işaretler ve dosya adını döndürür; dosyayı sunucu kenara taşır."""
        with self.kilit:
            satir = self.db.execute("SELECT dosya FROM katki WHERE id = ? AND durum = 'tamam'", (katki_id,)).fetchone()
            if satir is None:
                return None
            self.db.execute("UPDATE katki SET durum = 'silindi' WHERE id = ?", (katki_id,))
            return satir["dosya"]

    # ------------------------------------------------------------------ rapor

    def rapor(self, tur_bul) -> dict:
        """Özet ve tablolar. tur_bul(ip, tarayici) "gercek", "test" ya da "bot" döner; özet yalnızca gerçek
        ziyaretçileri sayar (toplam ve bugün), yük testleri ve otomatik araçlar "ayri" altında ayrıca sayılır."""
        gun_basi = _metin(simdi().astimezone(TR).replace(hour=0, minute=0, second=0, microsecond=0))
        with self.kilit:
            kisiler = {r["id"]: (tur_bul(r["ip"], r["tarayici"]), r["ip"], r["zaman"])
                       for r in self.db.execute("SELECT id, ip, tarayici, zaman FROM ziyaretci")}
            sorgular = self.db.execute("SELECT ziyaretci_id, zaman, durum, sure_sn FROM sorgu").fetchall()
            oylar = self.db.execute("SELECT ziyaretci_id, zaman, deger FROM oy").fetchall()
            olaylar = self.db.execute(
                "SELECT ziyaretci_id, zaman, tur, json_extract(ayrinti, '$.etkilesimli') AS etkilesimli FROM olay "
                "WHERE tur IN ('sayfa_acildi', 'aramadan_ayrildi', 'tiklama', 'sinirli_tiklama')").fetchall()
            katkilar = self.db.execute("SELECT ziyaretci_id, zaman FROM katki WHERE durum = 'tamam'").fetchall()
            siralar = self.db.execute(
                "SELECT sira, SUM(deger = 1) AS begeni, SUM(deger = -1) AS begenmeme FROM oy GROUP BY sira ORDER BY sira"
            ).fetchall()
            olu_hedefler = self.db.execute(
                "SELECT json_extract(ayrinti, '$.hedef') AS hedef, COUNT(*) AS sayi FROM olay "
                "WHERE tur IN ('tiklama', 'sinirli_tiklama') AND json_extract(ayrinti, '$.etkilesimli') = 0 "
                "GROUP BY hedef ORDER BY sayi DESC LIMIT 15"
            ).fetchall()
            # Kötüye kullanımı fark etmek için: hangi adresten kaç kimlik ve arama geldi
            ipler = self.db.execute(
                "SELECT ip, COUNT(*) AS kimlik, "
                "(SELECT COUNT(*) FROM sorgu s WHERE s.ip = z.ip) AS arama, "
                "MAX(MAX(z.zaman), COALESCE((SELECT MAX(zaman) FROM sorgu s WHERE s.ip = z.ip), '')) AS son "
                "FROM ziyaretci z WHERE ip IS NOT NULL AND ip != '' GROUP BY ip ORDER BY arama DESC, kimlik DESC LIMIT 50"
            ).fetchall()
            # Oylara göre geçici ayarın karşılaştırması: tamamlanan her aramanın ayarı, süresi, sonuç sayısı, reranker girişi
            ayar_sorgulari = self.db.execute(
                "SELECT id, ziyaretci_id, sure_sn, json_extract(ayrinti, '$.ayar') AS ayar, "
                "json_array_length(sonuc) AS sonuc_sayisi, "
                "(SELECT json_extract(l.value, '$.giris_token') FROM json_each(ayrinti, '$.llm') AS l "
                "WHERE json_extract(l.value, '$.adim') = 'reranker' LIMIT 1) AS rerank_token "
                "FROM sorgu WHERE durum = 'tamam'"
            ).fetchall()
            ayar_oylari = self.db.execute("SELECT ziyaretci_id, sorgu_id, deger FROM oy").fetchall()

        def gercek(kimlik) -> bool:
            return kimlik in kisiler and kisiler[kimlik][0] == "gercek"

        def iki(satirlar) -> tuple[int, int]:
            """(toplam, bugün) gerçek ziyaretçilerin satırları için."""
            secili = [r for r in satirlar if gercek(r["ziyaretci_id"])]
            return len(secili), sum(r["zaman"] >= gun_basi for r in secili)

        def ortalama(degerler):
            return round(sum(degerler) / len(degerler), 1) if degerler else None

        tamam = [r for r in sorgular if r["durum"] == "tamam" and gercek(r["ziyaretci_id"])]
        acilislar = [r for r in olaylar if r["tur"] == "sayfa_acildi" and gercek(r["ziyaretci_id"])]
        # Bugünkü ziyaretçi: bugün sayfayı açan, arayan ya da kimliğini bugün alan gerçek tarayıcı
        bugun = ({r["ziyaretci_id"] for r in acilislar + sorgular if r["zaman"] >= gun_basi and gercek(r["ziyaretci_id"])}
                 | {k for k, (tur, _, zaman) in kisiler.items() if tur == "gercek" and zaman >= gun_basi})
        gercekler = [k for k, (tur, _, _) in kisiler.items() if tur == "gercek"]
        arayanlar = [r for r in sorgular if gercek(r["ziyaretci_id"])]
        ozet = {
            "ziyaretci": (len(gercekler), len(bugun)),
            "ip": (len({kisiler[k][1] for k in gercekler if kisiler[k][1]}), len({kisiler[k][1] for k in bugun if kisiler[k][1]})),
            "acilis": iki(acilislar),
            "arayan": (len({r["ziyaretci_id"] for r in arayanlar}),
                       len({r["ziyaretci_id"] for r in arayanlar if r["zaman"] >= gun_basi})),
            "sorgu": iki(tamam),
            "hatali_sorgu": iki([r for r in sorgular if r["durum"] == "hata"]),
            "kufur": iki([r for r in sorgular if r["durum"] == "kufur"]),
            "admin": iki([r for r in sorgular if r["durum"] == "admin"]),
            "ortalama_sure": (ortalama([r["sure_sn"] for r in tamam if r["sure_sn"]]),
                              ortalama([r["sure_sn"] for r in tamam if r["sure_sn"] and r["zaman"] >= gun_basi])),
            "begeni": iki([r for r in oylar if r["deger"] == 1]),
            "begenmeme": iki([r for r in oylar if r["deger"] == -1]),
            "katki": iki(katkilar),
            "aramadan_ayrilan": iki([r for r in olaylar if r["tur"] == "aramadan_ayrildi"]),
            "olu_tiklama": iki([r for r in olaylar if r["tur"] == "tiklama" and r["etkilesimli"] == 0]),
            "sinirli_tiklama": iki([r for r in olaylar if r["tur"] == "sinirli_tiklama"]),
        }
        ayri = {tur: {"kimlik": sum(t == tur for t, _, _ in kisiler.values()),
                      "arama": sum(1 for r in sorgular if kisiler.get(r["ziyaretci_id"], ("gercek",))[0] == tur)}
                for tur in ("test", "bot")}
        # Gerçek ziyaretçilerin aramaları ayara göre; kaydında ayar olmayan arama, ayar açılmadan önce yapılmıştır.
        arama_ayari = {r["id"]: r["ayar"] for r in ayar_sorgulari}
        gruplar: dict = {}
        for r in ayar_sorgulari:
            if gercek(r["ziyaretci_id"]):
                g = gruplar.setdefault(r["ayar"], {"arama": 0, "begeni": 0, "begenmeme": 0, "sonuc": [], "token": [],
                                                   "sure": []})
                g["arama"] += 1
                if r["sure_sn"]:
                    g["sure"].append(r["sure_sn"])
                if r["sonuc_sayisi"] is not None:
                    g["sonuc"].append(r["sonuc_sayisi"])
                if r["rerank_token"] is not None:
                    g["token"].append(r["rerank_token"])
        for r in ayar_oylari:
            if gercek(r["ziyaretci_id"]) and r["sorgu_id"] in arama_ayari and arama_ayari[r["sorgu_id"]] in gruplar:
                g = gruplar[arama_ayari[r["sorgu_id"]]]
                g["begeni"] += r["deger"] == 1
                g["begenmeme"] += r["deger"] == -1
        ayarlar = [{"ayar": ad, "arama": g["arama"], "oy": g["begeni"] + g["begenmeme"], "begeni": g["begeni"],
                    "begenmeme": g["begenmeme"],
                    "oran": f"%{100 * g['begeni'] / (g['begeni'] + g['begenmeme']):.0f}" if g["begeni"] + g["begenmeme"] else None,
                    "sonuc": ortalama(g["sonuc"]), "sure": ortalama(g["sure"]),
                    "token": int(median(g["token"])) if g["token"] else None}
                   for ad, g in sorted(gruplar.items(), key=lambda x: (x[0] is not None, x[0] or ""))]
        return {"ozet": ozet, "ayri": ayri, "siralar": [dict(r) for r in siralar],
                "olu_hedefler": [dict(r) for r in olu_hedefler], "ipler": [dict(r) for r in ipler], "ayarlar": ayarlar}

    def acilis_sorunlari(self, saat: int = 24, sinir: int = 100) -> list[dict]:
        """Son saatlerde sorun yaşanan açılışlar, en yeniden eskiye. Gözcünün oturum numarasıyla gruplanır; her
        açılışın bütün olayları (sorunsuzları da) sırasıyla gelir."""
        bas = _metin(simdi() - timedelta(hours=saat))
        yer = ", ".join("?" * len(SORUN_TURLERI))
        with self.kilit:
            oturumlar = [r[0] for r in self.db.execute(
                f"SELECT json_extract(ayrinti, '$.oturum') AS oturum FROM olay WHERE zaman >= ? AND tur IN ({yer}) "
                "AND oturum IS NOT NULL GROUP BY oturum ORDER BY MAX(id) DESC LIMIT ?", (bas, *SORUN_TURLERI, sinir))]
            if not oturumlar:
                return []
            satirlar = self.db.execute(
                "SELECT o.zaman, o.ziyaretci_id, o.tur, o.ayrinti, z.ip AS kisi_ip, z.tarayici AS kisi_tarayici FROM olay o "
                "LEFT JOIN ziyaretci z ON z.id = o.ziyaretci_id WHERE o.zaman >= ? AND json_extract(o.ayrinti, '$.oturum') IN "
                f"({', '.join('?' * len(oturumlar))}) ORDER BY o.id", (bas, *oturumlar)).fetchall()
        gruplar: dict[str, dict] = {}
        for r in satirlar:
            ayrinti = json.loads(r["ayrinti"] or "{}")
            g = gruplar.setdefault(ayrinti.get("oturum"), {"oturum": ayrinti.get("oturum"), "ilk": r["zaman"],
                                                             "ziyaretci_id": None, "ip": None, "tarayici": None, "olaylar": []})
            # Kimlik sonradan alınmış olabilir: kişi, IP ve tarayıcı bulunan ilk kayıttan
            g["ziyaretci_id"] = g["ziyaretci_id"] or r["ziyaretci_id"]
            g["ip"] = g["ip"] or r["kisi_ip"] or ayrinti.get("ip")
            g["tarayici"] = g["tarayici"] or r["kisi_tarayici"] or ayrinti.get("ua")
            g["olaylar"].append({"zaman": r["zaman"], "tur": r["tur"], "ayrinti": ayrinti})
        return [gruplar[o] for o in oturumlar if o in gruplar]

    def canli(self, dakika: int = 5, akis: int = 40) -> dict:
        """Canlı panel için ham veri: son `dakika` içinde hareket eden kimlikler, bugünkü ziyaretçi ve aramalar, son
        `akis` arama. Test ve bot ayrımı çağıranda yapılır (tarayıcı ve IP birlikte döner)."""
        esik = _metin(simdi() - timedelta(minutes=dakika))
        gun = _metin(simdi().astimezone(TR).replace(hour=0, minute=0, second=0, microsecond=0))
        with self.kilit:
            hareketli = self.db.execute(
                "SELECT z.id, z.tarayici, z.ip FROM ziyaretci z WHERE z.zaman >= ?1 "
                "OR EXISTS (SELECT 1 FROM olay o WHERE o.ziyaretci_id = z.id AND o.zaman >= ?1) "
                "OR EXISTS (SELECT 1 FROM sorgu s WHERE s.ziyaretci_id = z.id AND s.zaman >= ?1)", (esik,)).fetchall()
            bugun = self.db.execute("SELECT id, tarayici, ip FROM ziyaretci WHERE zaman >= ?", (gun,)).fetchall()
            sorgular = self.db.execute(
                "SELECT s.id, s.ziyaretci_id, s.zaman, s.metin, s.durum, s.sure_sn, s.sonuc, s.ip, z.tarayici "
                "FROM sorgu s LEFT JOIN ziyaretci z ON z.id = s.ziyaretci_id WHERE s.zaman >= ? ORDER BY s.id DESC",
                (gun,)).fetchall()
            oylar = self.db.execute("SELECT o.ziyaretci_id, o.deger, s.zaman FROM oy o JOIN sorgu s ON s.id = o.sorgu_id "
                                    "WHERE s.zaman >= ?", (gun,)).fetchall()
        return {"hareketli": [dict(r) for r in hareketli], "bugun": [dict(r) for r in bugun],
                "sorgular": [dict(r) | {"sonuc": json.loads(r["sonuc"]) if r["sonuc"] else []} for r in sorgular],
                "oylar": [dict(r) for r in oylar], "esik": esik, "akis": akis}

    def aramalar(self, sinir: int | None = None, ziyaretci_id: str | None = None) -> list[dict]:
        """En yeniden eskiye aramalar: yazılan cümle, çıkan meme'ler, her birine verilen oy, ayrıntı ve cihaz.
        ziyaretci_id verilirse yalnızca o kişinin aramaları."""
        kosul, degerler = ("WHERE s.ziyaretci_id = ? ", [ziyaretci_id]) if ziyaretci_id else ("", [])
        if sinir:
            degerler.append(sinir)
        with self.kilit:
            satirlar = self.db.execute(
                "SELECT s.id, s.zaman, s.ip, s.ziyaretci_id, z.tarayici, s.metin, s.durum, s.sure_sn, s.sonuc, s.ayrinti "
                "FROM sorgu s LEFT JOIN ziyaretci z ON z.id = s.ziyaretci_id " + kosul + "ORDER BY s.id DESC"
                + (" LIMIT ?" if sinir else ""), degerler
            ).fetchall()
            oylar: dict[int, dict[str, int]] = {}
            for sorgu_id, meme_id, deger in self.db.execute("SELECT sorgu_id, meme_id, deger FROM oy"):
                oylar.setdefault(sorgu_id, {})[meme_id] = deger
        aramalar = []
        for r in satirlar:
            kayit = dict(r)
            kayit["sonuc"] = json.loads(r["sonuc"]) if r["sonuc"] else []
            kayit["ayrinti"] = json.loads(r["ayrinti"]) if r["ayrinti"] else {}
            kayit["oylar"] = oylar.get(r["id"], {})
            aramalar.append(kayit)
        return aramalar

    def ziyaretciler(self, sinir: int = 100) -> list[dict]:
        """Ziyaretçi başına: ilk geliş, IP, tarayıcı, ekran, arama, durdurulan arama ve oy sayıları."""
        with self.kilit:
            satirlar = self.db.execute(
                "SELECT z.id, z.zaman, z.ip, z.tarayici, "
                "(SELECT ayrinti FROM olay o WHERE o.ziyaretci_id = z.id AND o.tur = 'sayfa_acildi' ORDER BY o.id LIMIT 1) AS ekran, "
                "(SELECT COUNT(*) FROM sorgu s WHERE s.ziyaretci_id = z.id AND s.durum = 'tamam') AS arama, "
                "(SELECT COUNT(*) FROM sorgu s WHERE s.ziyaretci_id = z.id AND s.durum IN ('kufur', 'admin')) AS durdurulan, "
                "(SELECT COUNT(*) FROM oy o WHERE o.ziyaretci_id = z.id AND o.deger = 1) AS begeni, "
                "(SELECT COUNT(*) FROM oy o WHERE o.ziyaretci_id = z.id AND o.deger = -1) AS begenmeme, "
                "(SELECT MAX(zaman) FROM sorgu s WHERE s.ziyaretci_id = z.id) AS son_arama "
                "FROM ziyaretci z ORDER BY z.zaman DESC LIMIT ?", (sinir,)
            ).fetchall()
        kayitlar = []
        for r in satirlar:
            kayit = dict(r)
            kayit["ekran"] = json.loads(r["ekran"]) if r["ekran"] else None  # sayfanın açılışta gönderdiği ölçüler
            kayitlar.append(kayit)
        return kayitlar
