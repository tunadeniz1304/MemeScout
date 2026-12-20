"""Grok'un etiket kartlarını okur (MEMELER/labels/memescout_labels.yaml)."""
from dataclasses import dataclass
from pathlib import Path

import yaml

PROJE = Path(__file__).resolve().parents[2]
MEMELER = PROJE / "MEMELER"
KART_DOSYASI = MEMELER / "labels" / "memescout_labels.yaml"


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


def kartlari_oku(dosya: Path = KART_DOSYASI) -> list[Kart]:
    ham = yaml.safe_load(dosya.read_text(encoding="utf-8"))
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
        )
        for k in ham
    ]
