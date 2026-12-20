"""search/.env'deki XAI_API_KEY'i dener; anahtarı hiçbir zaman yazdırmaz.

Kullanım (search klasöründen): .venv\\Scripts\\python.exe xai_testi.py
"""
import json
import re
import sys
import time
from pathlib import Path

import requests

sys.stdout.reconfigure(encoding="utf-8")
ENV = Path(__file__).resolve().parent / ".env"
BASE = "https://api.x.ai/v1"

anahtar = ""
for satir in ENV.read_text(encoding="utf-8").splitlines():
    m = re.match(r"^\s*XAI_API_KEY\s*=\s*(.*)$", satir)
    if m:
        anahtar = m.group(1).strip().strip("\"'")
if not anahtar:
    sys.exit("XAI_API_KEY boş")


def maskele(metin: str) -> str:
    return metin.replace(anahtar, "***")


def istek(yontem: str, yol: str, govde: dict | None = None):
    bas = time.perf_counter()
    r = requests.request(yontem, BASE + yol, headers={"Authorization": f"Bearer {anahtar}"}, json=govde, timeout=120)
    sure = time.perf_counter() - bas
    try:
        return r.status_code, r.json(), sure
    except ValueError:
        return r.status_code, maskele(r.text[:200]), sure


def hata(cevap) -> str:
    if isinstance(cevap, dict):
        h = cevap.get("error", cevap)
        return maskele(json.dumps(h, ensure_ascii=False)[:300])
    return maskele(str(cevap)[:300])


kod, cevap, sure = istek("GET", "/models")
if kod != 200:
    sys.exit(f"modeller: {kod}, {hata(cevap)}")
idler = sorted(m["id"] for m in cevap.get("data", []))
print(f"modeller: 200, {sure:.1f} sn, {len(idler)} model: {idler}")

sema = {"type": "object", "properties": {"mod": {"type": "string", "enum": ["durum", "tarif"]}, "neden": {"type": "string"}},
        "required": ["mod", "neden"], "additionalProperties": False}
adaylar = [m for m in idler if "fast" in m] + [m for m in idler if "mini" in m] + [m for m in idler if re.fullmatch(r"grok-4[\w.-]*", m)]
for model in list(dict.fromkeys(adaylar))[:3]:
    govde = {"model": model, "max_tokens": 200,
             "messages": [{"role": "user", "content": "Is this message a situation or a meme description? Answer in JSON. Message: 'yarın sunumum var çok stresliyim'"}],
             "response_format": {"type": "json_schema", "json_schema": {"name": "karar", "schema": sema, "strict": True}}}
    kod, cevap, sure = istek("POST", "/chat/completions", govde)
    if kod == 200:
        icerik = cevap["choices"][0]["message"].get("content") or ""
        kullanim = cevap.get("usage", {})
        print(f"{model}: 200, {sure:.1f} sn, giriş/çıkış token {kullanim.get('prompt_tokens')}/{kullanim.get('completion_tokens')}, cevap: {maskele(icerik)[:160]}")
    else:
        print(f"{model}: {kod}, {hata(cevap)}")
