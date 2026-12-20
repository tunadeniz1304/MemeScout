"""LLM sağlayıcısına kademeli paralel istek atar: her kademede başarı, 429 ve süre yazılır.

Her istek çok kısa (birkaç on token), maliyeti önemsiz. Ders öncesi sağlayıcının kaç paralel isteği
kaldırdığını görmek için.

Kullanım (search klasöründen): .venv\\Scripts\\python.exe arama\\paralel_test.py [sağlayıcı] [5,10,20,30]
"""
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from modeller import LLM  # noqa: E402

SAGLAYICI = sys.argv[1] if len(sys.argv) > 1 else "opencode-go"
KADEMELER = [int(x) for x in (sys.argv[2] if len(sys.argv) > 2 else "5,10,20,30").split(",")]
SEMA = {"type": "object", "properties": {"duygu": {"type": "string"}}, "required": ["duygu"], "additionalProperties": False}
ORNEK = ["Pazartesi sabahı alarm beşinci kez çaldı", "Sınava bir gün kala hiç çalışmadığımı fark ettim",
         "Takımım son dakikada gol yedi", "Hafta sonu planımız son anda iptal oldu", "Kahvemi klavyeye döktüm"]

llm = LLM(SAGLAYICI)
print(f"{SAGLAYICI} / {llm.model}")


def bir(i):
    bas = time.perf_counter()
    try:
        _, bilgi = llm.json_iste("Tek kelimeyle Türkçe cevap ver.", f"{ORNEK[i % len(ORNEK)]}. Baskın duygu ne?", SEMA, "duygu")
        return time.perf_counter() - bas, None, bilgi.get("cikis_token")
    except Exception as hata:  # noqa: BLE001 - her hata sayılır, test sürer
        return time.perf_counter() - bas, str(hata)[:90], None


for n in KADEMELER:
    bas = time.perf_counter()
    with ThreadPoolExecutor(n) as havuz:
        sonuc = list(havuz.map(bir, range(n)))
    iyi = [s for s, h, _ in sonuc if not h]
    hatalar = [h for _, h, _ in sonuc if h]
    print(f"{n:>3} paralel: {len(iyi)} başarılı, {len(hatalar)} hata | ortanca {statistics.median(iyi):.1f} sn, "
          f"en uzun {max(iyi):.1f} sn | toplam {time.perf_counter() - bas:.1f} sn" if iyi else f"{n:>3} paralel: hepsi hata")
    for h in sorted(set(hatalar))[:3]:
        print("     ", h)
    if len(hatalar) > n // 2:
        print("Yarıdan fazlası hata verdi; daha büyük kademeye geçilmedi.")
        break
    time.sleep(3)
