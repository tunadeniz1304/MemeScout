"""Canlı siteye aynı anda N gerçek arama atar; sınıfın aynı anda aradığı anı taklit eder.

Her arama ayrı bir ziyaretçi gibi davranır: kendi çerezini alır, sonra arar. Tarayıcı adı
MemeScout-yuk ile başlar; rapor bunları test olarak ayırır. Gerçek LLM çağrısı yapar (arama başı ~0,2 sent).

Kullanım: python yuk_testi.py [kişi] [site]
"""
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

N = int(sys.argv[1]) if len(sys.argv) > 1 else 60
SITE = sys.argv[2] if len(sys.argv) > 2 else "https://memescout-arama.vercel.app"
SORULAR = json.loads((Path(__file__).parent / "yuk_sorulari.json").read_text(encoding="utf-8"))


def ziyaretci(i):
    s = requests.Session()
    s.headers["User-Agent"] = f"MemeScout-yuk/{i}"
    try:
        s.get(f"{SITE}/api/ben", timeout=30)
    except requests.RequestException as hata:
        return i, "ben-hata", 0.0, type(hata).__name__, None
    return i, s


def ara(hazir):
    i, s = hazir[0], hazir[1]
    if not isinstance(s, requests.Session):
        return hazir
    soru = SORULAR[i % len(SORULAR)]
    bas = time.perf_counter()
    try:
        r = s.post(f"{SITE}/api/ara", json={"sorgu": soru}, timeout=110)
        sure = time.perf_counter() - bas
        if r.status_code == 200:
            j = r.json()
            return i, 200, sure, len(j.get("sonuclar", [])), j.get("sorgu_id")
        return i, r.status_code, sure, r.text[:80], None
    except requests.RequestException as hata:
        return i, "istek-hata", time.perf_counter() - bas, type(hata).__name__, None


# önce herkes çerezini alır (siteye giriş), sonra hepsi aynı saniyede "Ara"ya basar
with ThreadPoolExecutor(N) as havuz:
    hazirlar = list(havuz.map(ziyaretci, range(N)))
bas = time.perf_counter()
with ThreadPoolExecutor(N) as havuz:
    sonuc = list(havuz.map(ara, hazirlar))
toplam = time.perf_counter() - bas

basarili = [r for r in sonuc if r[1] == 200]
sureler = sorted(r[2] for r in basarili)
print(f"{N} kişi aynı anda arama yaptı · toplam {toplam:.1f} sn")
print(f"başarılı {len(basarili)} / {N}")
if sureler:
    print(f"süre: en kısa {sureler[0]:.1f} · ortanca {statistics.median(sureler):.1f} · "
          f"%90 {sureler[int(len(sureler) * 0.9) - 1]:.1f} · en uzun {sureler[-1]:.1f} sn")
    print(f"sonuç sayısı: {sorted({r[3] for r in basarili})}")
hatalar = [r for r in sonuc if r[1] != 200]
for r in hatalar[:8]:
    print("HATA", r[1], f"{r[2]:.1f} sn", r[3])
print("sorgu_id:", ",".join(str(r[4]) for r in basarili if r[4]))
