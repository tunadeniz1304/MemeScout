"""search/.env'deki anahtarları dener; anahtarların kendisini hiçbir zaman yazdırmaz.

Kullanım (search klasöründen): .venv\\Scripts\\python.exe anahtar_testi.py
"""
import re
import sys
import time
from pathlib import Path

import requests

sys.stdout.reconfigure(encoding="utf-8")
ENV = Path(__file__).resolve().parent / ".env"


def env_oku() -> dict[str, str]:
    degerler = {}
    for satir in ENV.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", satir)
        if m and not satir.lstrip().startswith("#"):
            degerler[m.group(1)] = m.group(2).strip().strip("\"'")
    return degerler


E = env_oku()
GIZLI = [v for k, v in E.items() if re.search(r"KEY|TOKEN|SECRET", k) and v]


def maskele(metin: str) -> str:
    for g in GIZLI:
        metin = metin.replace(g, "***")
    return metin


def istek(yontem: str, url: str, anahtar: str, govde: dict | None = None) -> tuple[int, dict | str, float]:
    bas = time.perf_counter()
    try:
        r = requests.request(yontem, url, headers={"Authorization": f"Bearer {anahtar}"}, json=govde, timeout=60)
    except requests.RequestException as hata:
        return 0, maskele(type(hata).__name__), time.perf_counter() - bas
    sure = time.perf_counter() - bas
    try:
        return r.status_code, r.json(), sure
    except ValueError:
        return r.status_code, maskele(r.text[:150]), sure


def hata_ozeti(cevap) -> str:
    if isinstance(cevap, dict):
        h = cevap.get("error", cevap)
        if isinstance(h, dict):
            return maskele(f"{h.get('type') or ''} {h.get('code') or ''} {str(h.get('message') or '')[:120]}".strip())
        return maskele(str(h)[:150])
    return maskele(str(cevap)[:150])


def sohbet_dene(base: str, anahtar: str, model: str, mesaj: str) -> None:
    kod, cevap, sure = istek("POST", f"{base}/chat/completions", anahtar,
                             {"model": model, "messages": [{"role": "user", "content": mesaj}], "max_tokens": 20})
    if kod == 200:
        metin = cevap["choices"][0]["message"].get("content") or ""
        print(f"   sohbet {model}: 200, {sure:.1f} sn, cevap: {maskele(metin.strip())[:80]!r}")
    else:
        print(f"   sohbet {model}: {kod}, {hata_ozeti(cevap)}")


print("== OpenAI")
if E.get("OPENAI_API_KEY"):
    kod, cevap, sure = istek("GET", "https://api.openai.com/v1/models", E["OPENAI_API_KEY"])
    if kod == 200:
        idler = sorted(m["id"] for m in cevap["data"])
        sohbet = [i for i in idler if re.match(r"gpt-(4o|4\.1|5)", i)]
        print(f"   kimlik: 200, {len(idler)} model; örnek sohbet modelleri: {sohbet[:12]}")
        ucuz = next((m for m in ("gpt-4.1-mini", "gpt-4o-mini", "gpt-5-mini") if m in idler), None)
        if ucuz:
            sohbet_dene("https://api.openai.com/v1", E["OPENAI_API_KEY"], ucuz, "Sadece 'tamam' yaz.")
    else:
        print(f"   kimlik: {kod}, {hata_ozeti(cevap)}")
else:
    print("   OPENAI_API_KEY boş")

base = E.get("LLM_BASE_URL", "").rstrip("/")
print(f"\n== {base}")
anahtarlar = sorted((k for k in E if re.fullmatch(r"LLM_API_KEY\d*", k)), key=lambda k: int(k[11:] or 1))
modeller = {ad: E.get(ad) for ad in ("LLM_MODEL", "DECISION_MODEL", "EMBEDDING_MODEL", "RERANK_MODEL", "OCR_MODEL")}
liste = None
for ad in anahtarlar:
    kod, cevap, sure = istek("GET", f"{base}/models", E[ad])
    if kod == 200 and isinstance(cevap, dict):
        idler = [m.get("id") for m in cevap.get("data", [])]
        liste = liste or idler
        print(f"   {ad}: 200, {len(idler)} model, {sure:.1f} sn")
    else:
        print(f"   {ad}: {kod}, {hata_ozeti(cevap)}")
if liste is not None:
    print(f"   listede olan/olmayan ayar modelleri: { {ad: (m in liste) for ad, m in modeller.items()} }")
    print(f"   servisteki bütün modeller: {liste}")

if anahtarlar:
    a = E[anahtarlar[0]]
    print(f"\n== {anahtarlar[0]} ile model denemeleri")
    sohbet_dene(base, a, modeller["LLM_MODEL"], "Sadece 'tamam' yaz.")
    sohbet_dene(base, a, modeller["DECISION_MODEL"],
                "Bu girdi bir durum mu yoksa bir mem tarifi mi? Girdi: 'yarın sunumum var çok stresliyim'")
    kod, cevap, sure = istek("POST", f"{base}/embeddings", a, {"model": modeller["EMBEDDING_MODEL"], "input": ["deneme cümlesi"]})
    if kod == 200:
        print(f"   embedding {modeller['EMBEDDING_MODEL']}: 200, {sure:.1f} sn, boyut {len(cevap['data'][0]['embedding'])}")
    else:
        print(f"   embedding {modeller['EMBEDDING_MODEL']}: {kod}, {hata_ozeti(cevap)}")
    govde = {"model": modeller["RERANK_MODEL"], "query": "teslim tarihi yaklaştı", "documents": ["geç kalma telaşı", "tatilde dinlenmek"]}
    for yol in ("/rerank", "/reranking"):
        kod, cevap, sure = istek("POST", f"{base}{yol}", a, govde)
        print(f"   rerank {yol}: {kod}, {sure:.1f} sn, {maskele(str(cevap)[:160]) if kod == 200 else hata_ozeti(cevap)}")
        if kod == 200:
            break
