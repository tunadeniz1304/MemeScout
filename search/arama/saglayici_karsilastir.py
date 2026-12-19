"""Aynı soruları farklı LLM sağlayıcılarıyla tam pipeline'dan geçirir; süreleri ve seçilen meme'leri yazar.

Kullanım (search klasöründen): python arama/saglayici_karsilastir.py xai,opencode-go
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from sentence_transformers import SentenceTransformer  # noqa: E402

from dizin import MODEL_ADI, Dizin  # noqa: E402
from modeller import LLM  # noqa: E402
from pipeline import Pipeline  # noqa: E402
from veri import kartlari_oku  # noqa: E402

SAGLAYICILAR = (sys.argv[1] if len(sys.argv) > 1 else "xai,opencode-go").split(",")
SORULAR = ["Pazartesi sabahı alarm beşinci kez çaldı",
           "bitirme projesi kimse iş yapmıyor tek başıma çalışıyorum",
           "diyetteyim ama canım tatlı çekti"]

model = SentenceTransformer(MODEL_ADI)
model.max_seq_length = 256
dizin = Dizin(kartlari_oku(), model)
for tanim in SAGLAYICILAR:
    # "saglayici[:model[:efor]]", ör. opencode-go:gpt-6-luna:none
    ad, *ek = tanim.split(":")
    llm = LLM(ad)
    if ek:
        llm.model = ek[0]
    if len(ek) > 1:
        llm.efor = ek[1]
    pipeline = Pipeline(dizin, None, llm)
    ad = tanim
    for soru in SORULAR:
        bas = time.perf_counter()
        c = pipeline.calistir(soru)
        s = c.sureler
        secim = [dizin.kartlar[x.indeks].id for x in c.secimler][:3]
        print(f"{ad:34} {time.perf_counter() - bas:5.1f} sn | iyileştirme {s.get('iyilestirme', 0):.1f} "
              f"CA {s.get('context_agent', 0):.1f} RR {s.get('reranker', 0):.1f} | hata {c.hatalar[:1]} | {secim}", flush=True)
