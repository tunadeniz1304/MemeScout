"""Etiket kartlarını okur (MEMELER/labels/memescout_labels.yaml). Video meme'lerin hafif kopyası
MEMELER/video_hafif, kapağı MEMELER/video_kapak altında aynı adla durur."""
import json
from dataclasses import dataclass
from pathlib import Path

import yaml

PROJE = Path(__file__).resolve().parents[2]
MEMELER = PROJE / "MEMELER"
KART_DOSYASI = MEMELER / "labels" / "memescout_labels.yaml"
AILE_DOSYASI = MEMELER / "labels" / "kopya_aileleri.json"  # aynı meme'in kopyaları; aramada her aileden biri gösterilir


@dataclass
class Kart:
    id: str
    gorsel: Path
    tur: str
    ad: str
    kaynak: str
    vlm_aciklama: str
    durum: str
    ornek_durumlar: list[str]
    uygun_olmayan_durumlar: list[str]
    kulturel_bilgi: str
    anahtar_kelimeler: list[str]
    duygu: list[str]
    niyet: list[str]
    mekanizma: list[str]
    uyari: list[str]
    replik: str = ""
    kapak: Path | None = None  # video meme'lerin ilk karesi; görsel isteyen her yer bunu kullanır
    oynatma: Path | None = None  # video meme'lerin sayfada oynatılan hafif kopyası
    aile: str = ""  # aynı meme'in kopyaları aynı aileyi taşır; kopyası olmayan kartın ailesi kendi kimliğidir

    @property
    def video(self) -> bool:
        return self.tur == "video"

    @property
    def resim(self) -> Path:
        """Kartın resim olarak gösterilecek dosyası: görsel meme'de kendisi, video meme'de kapağı."""
        return self.kapak if self.video and self.kapak else self.gorsel


def _video_yollari(gorsel: str) -> tuple[Path | None, Path | None]:
    ad = Path(gorsel).stem
    kapak, hafif = MEMELER / "video_kapak" / f"{ad}.jpg", MEMELER / "video_hafif" / f"{ad}.mp4"
    return (kapak if kapak.exists() else None), (hafif if hafif.exists() else MEMELER / gorsel)


def kartlari_oku(dosya: Path = KART_DOSYASI) -> list[Kart]:
    ham = yaml.safe_load(dosya.read_text(encoding="utf-8"))
    aileler = {}
    if AILE_DOSYASI.exists():
        for grup in json.loads(AILE_DOSYASI.read_text(encoding="utf-8"))["aileler"]:
            for kimlik in grup:
                aileler[kimlik] = grup[0]
    return [
        Kart(
            id=k["id"],
            gorsel=MEMELER / k["gorsel"],
            tur=k["tur"],
            ad=k["ad"],
            kaynak=k.get("kaynak") or "",
            vlm_aciklama=k["vlm_aciklama"],
            durum=k["durum"],
            ornek_durumlar=list(k["ornek_durumlar"]),
            uygun_olmayan_durumlar=list(k["uygun_olmayan_durumlar"]),
            kulturel_bilgi=k["kulturel_bilgi"],
            anahtar_kelimeler=list(k["anahtar_kelimeler"]),
            duygu=list(k["duygu"]),
            niyet=list(k["niyet"]),
            mekanizma=list(k["mekanizma"]),
            uyari=list(k.get("uyari") or []),
            replik=k.get("replik") or "",
            aile=aileler.get(k["id"], k["id"]),
            **(dict(zip(("kapak", "oynatma"), _video_yollari(k["gorsel"]))) if k["tur"] == "video" else {}),
        )
        for k in ham
    ]
