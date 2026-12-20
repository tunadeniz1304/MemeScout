"""MemeScout arama denemesi, 1. aşama (LLM'siz).

Kullanım (search klasöründen):
    .venv\\Scripts\\python.exe arama\\ara.py "teslim tarihine iki saat kaldı daha başlamadım"
    .venv\\Scripts\\python.exe arama\\ara.py            (etkileşimli; boş satır çıkar)

Her sorgunun sonuçları görselleriyle birlikte arama/sonuc.html dosyasına da yazılır.
"""
import argparse
import html
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
sys.stdout.reconfigure(encoding="utf-8")
sys.stdin.reconfigure(encoding="utf-8")

from sentence_transformers import SentenceTransformer  # noqa: E402

from dizin import MODEL_ADI, Dizin, Sonuc  # noqa: E402
from veri import MEMELER, kartlari_oku  # noqa: E402

SONUC_SAYFASI = Path(__file__).resolve().parent / "sonuc.html"


def yazdir(sorgu: str, sonuclar: list[Sonuc], sure_ms: float) -> None:
    print(f'\n"{sorgu}"  ({sure_ms:.0f} ms)')
    for no, s in enumerate(sonuclar, 1):
        siralar = " · ".join(f"{ad} #{sira}" for ad, sira in s.siralar.items())
        print(f"{no}. {s.kart.id}: {s.kart.ad}  (RRF {s.rrf:.4f})")
        print(f"   sıralar: {siralar}")
        print(f'   en yakın durum: "{s.en_yakin_durum}" ({s.benzerlik["durum"]:.2f})')
        print(f"   görsel: {s.kart.gorsel.relative_to(MEMELER.parent)}")


def sayfa_yaz(sorgu: str, sonuclar: list[Sonuc], sure_ms: float) -> None:
    e = html.escape
    kartlar = []
    for no, s in enumerate(sonuclar, 1):
        siralar = " · ".join(f"{e(ad)} #{sira}" for ad, sira in s.siralar.items())
        etiketler = ", ".join(s.kart.duygu + s.kart.niyet + s.kart.mekanizma)
        kartlar.append(f"""
      <article>
        <img src="{s.kart.gorsel.as_uri()}" alt="{e(s.kart.ad)}">
        <div>
          <h2>{no}. {e(s.kart.ad)}</h2>
          <p class="kimlik">{e(s.kart.id)} · RRF {s.rrf:.4f}</p>
          <p class="sira">{siralar}</p>
          <p><b>En yakın durum:</b> {e(s.en_yakin_durum)} <span class="puan">({s.benzerlik["durum"]:.2f})</span></p>
          <p><b>Durum:</b> {e(s.kart.durum)}</p>
          <p class="etiket">{e(etiketler)}</p>
        </div>
      </article>""")
    SONUC_SAYFASI.write_text(f"""<!doctype html>
<html lang="tr"><head><meta charset="utf-8"><title>MemeScout arama denemesi</title>
<style>
  body {{ font-family: system-ui, sans-serif; background: #f7f8fa; color: #1f2933; margin: 0; padding: 24px; }}
  h1 {{ font-size: 20px; margin: 0 0 4px; }}
  .ust {{ color: #616e7c; margin: 0 0 20px; }}
  article {{ display: flex; gap: 16px; background: #fff; border: 1px solid #e4e7eb; border-radius: 10px; padding: 14px; margin-bottom: 12px; }}
  img {{ width: 180px; height: 180px; object-fit: contain; background: #f0f2f5; border-radius: 6px; flex: none; }}
  h2 {{ font-size: 16px; margin: 0 0 4px; }}
  p {{ margin: 4px 0; font-size: 14px; }}
  .kimlik, .sira, .puan {{ color: #616e7c; font-size: 13px; }}
  .etiket {{ color: #3e4c59; font-size: 13px; }}
</style></head>
<body>
  <h1>"{e(sorgu)}"</h1>
  <p class="ust">LLM'siz hibrit arama (BM25 + bge-m3 + RRF) · {len(sonuclar)} sonuç · {sure_ms:.0f} ms</p>
  {"".join(kartlar)}
</body></html>
""", encoding="utf-8")


def main() -> None:
    p = argparse.ArgumentParser(description="MemeScout LLM'siz arama denemesi")
    p.add_argument("sorgu", nargs="*", help="arama metni; verilmezse etkileşimli mod")
    p.add_argument("-k", type=int, default=5, help="kaç sonuç gösterilsin (varsayılan 5)")
    args = p.parse_args()

    print(f"{MODEL_ADI} yükleniyor...")
    model = SentenceTransformer(MODEL_ADI)
    model.max_seq_length = 256  # kart metinleri kısa; uzun girdi sınırı yalnızca yavaşlatır
    kartlar = kartlari_oku()
    dizin = Dizin(kartlar, model)
    print(f"{len(kartlar)} kart hazır.")

    def calistir(sorgu: str) -> None:
        bas = time.perf_counter()
        sonuclar = dizin.ara(sorgu, k=args.k)
        sure_ms = (time.perf_counter() - bas) * 1000
        yazdir(sorgu, sonuclar, sure_ms)
        sayfa_yaz(sorgu, sonuclar, sure_ms)
        print(f"\nGörsellerle sonuç sayfası: {SONUC_SAYFASI}")

    if args.sorgu:
        calistir(" ".join(args.sorgu))
        return
    while True:
        try:
            sorgu = input("\nsorgu> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not sorgu:
            break
        calistir(sorgu)


if __name__ == "__main__":
    main()
