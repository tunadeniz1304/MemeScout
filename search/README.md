# Search pipeline and demo

This folder holds the MemeScout search pipeline described in [docs/architecture.md](../docs/architecture.md) and the public search demo built on it. The code comments and the detailed guide in [arama/README.md](arama/README.md) are in Turkish.

| Path | Purpose |
| ---- | ------- |
| `arama/` | The pipeline: input rewrite, Router, Context Agent, hybrid search (BM25 + bge-m3, RRF), LLM reranker, refine loop |
| `arama/ara.py` | Stage 1: LLM-free hybrid search (the B2 baseline) |
| `arama/ara2.py` | Stage 2: the full pipeline, interactive or batch (`--toplu`) |
| `arama/yuk_testi.py` | Load test against a running demo |
| `demo/` | FastAPI server (`sunucu.py`) and the single-page site (`sayfa/`), with rate limits, logs, votes, uploads and a profanity guard |
| `demo/vercel/` | Vercel config: every path (pages, `/sayfa`, `/api`, `/gorsel`, `/meme/<id>`) is forwarded to the server's tunnel, so the pages always come from the running server |
| `anahtar_testi.py`, `xai_testi.py` | Check the API keys without printing them |

## Data

The pipeline reads the meme cards from `MEMELER/labels/memescout_labels.yaml` and the images from `MEMELER/` at the repository root. That folder is not in git. Get it from the team before running.

Video memes have `tur: video`. Their original file is the card's `gorsel`. The demo plays a light 480p copy from `MEMELER/video_hafif/<name>.mp4` and shows the cover `MEMELER/video_kapak/<name>.jpg` wherever an image is needed. `<name>` is the file name of `gorsel`. If the light copy is missing, the demo serves the original. A video card's `replik` (its spoken line) is indexed, so a search for the line finds the video.

## Meme generator

`arama/uretici.py` makes a meme from a template. Only templates whose text boxes sit at the top or bottom of the image are used; templates with boxes on characters wait until their box positions are marked.

1. Picking templates needs no LLM: the user's sentence is compared with each template's situations by bge-m3. Up to 3 templates within 0.06 of the best are offered, and none below 0.60.
2. One LLM text call writes the text for every box (`doldur`), using the template's box meanings, rule and examples. The model may decline a template that would make a forced meme.
3. The text is drawn on the template with PIL (`bas`): white text with a black outline, sized to fit, Turkish capitals done right. No image model is used, so the template stays as it is. The output is WebP with a small MemeScout stamp and a note in the file's description.

The demo uses it in two places: a template's own page (`/meme/<id>`) has a "make your own" form (`POST /api/uret`; editing the text redraws it without the LLM), and during a search `POST /api/sana_ozel` offers ready memes next to the results when a template passes 0.60. `GET /api/sablonlar` lists the usable templates for the home page strip.

## Setup

From this folder:

```bash
python -m venv .venv
.venv\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cpu
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env   # then fill in the keys
```

bge-m3 (about 2.2 GB) is downloaded on the first run. Card vectors are cached in `arama/onbellek/` and rebuilt when the cards change.

> [!WARNING]
> Never commit `.env`. It holds the LLM API keys and is ignored by `.gitignore`. Run logs, result pages, the demo database and user uploads are ignored too (see `.gitignore` here).

## Running

```bash
.venv\Scripts\python.exe arama\ara.py "teslim tarihine iki saat kaldı daha başlamadım"
.venv\Scripts\python.exe arama\ara2.py
.venv\Scripts\python.exe demo\sunucu.py          # http://127.0.0.1:8765
```

`demo\baslat.ps1` starts the server and a Cloudflare quick tunnel, and prints the public link. The link changes on every start, so `demo/vercel/vercel.json` must be updated and redeployed each time.

## Demo settings

The server reads these optional environment variables:

| Variable | Default | Meaning |
| -------- | ------- | ------- |
| `DEMO_LLM` | `opencode-go,xai` | LLM providers, tried in order on failure |
| `DEMO_LLM_PAYLAR` | empty | Share searches between providers, e.g. `opencode-go:1,xai:1` |
| `DEMO_ROUTER` | `llm` | `clef` uses the external decision model instead of the rewrite step |
| `DEMO_ES_ZAMANLI_ARAMA` | `10` | Maximum concurrent searches |
| `DEMO_CIHAZ` | `cuda` if available | Device for bge-m3 |
| `DEMO_CPU_BF16` | off | `1` encodes queries in bf16 on CPUs that support it (2× faster) |
| `DEMO_AYAR` | off | `1` turns on vote-based tuning |
| `DEMO_VERI_DOSYASI` | `demo/veri/demo.db` | SQLite file for logs, limits and votes; generated memes go to `uretilen/` next to it |
| `DEMO_PORT` | `8765` | Server port (run a second, local test server on another port) |
| `DEMO_YARIM` | off | `1` loads bge-m3 in bf16 (~1.1 GB) for machines with little free memory; use with `DEMO_CPU_BF16=1` |
| `DEMO_YAZI_TIPI` | `C:/Windows/Fonts/impact.ttf` | Font for meme text drawn by the generator |
| `DEMO_DAMGA_TIPI` | `C:/Windows/Fonts/arialbd.ttf` | Font for the small MemeScout stamp |

The `/rapor` pages answer only requests from `127.0.0.1`.
