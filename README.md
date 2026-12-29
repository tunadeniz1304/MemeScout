<div align="center">

# MemeScout

**Describe a situation in everyday Turkish and get memes that fit it.**

[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![PR Checks](https://github.com/tunadeniz1304/MemeScout/actions/workflows/pr-checks.yml/badge.svg)](https://github.com/tunadeniz1304/MemeScout/actions/workflows/pr-checks.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![Status](https://img.shields.io/badge/status-working%20prototype-orange)

[How it works](#how-it-works) · [Features](#features) · [Getting Started](#getting-started) · [Status and limits](#status-and-limits) · [Documentation](#documentation)

</div>

---

## Overview

Search for *"yarın sunumum var, çok stresliyim"* ("I have a presentation tomorrow and I'm very stressed") with plain semantic search and you get memes about presentations. What you wanted was a meme about not being ready.

MemeScout is a Turkish meme search assistant that looks for the feeling behind a message, not only its topic. It accepts three kinds of input:

| Input | Example |
| ----- | ------- |
| A situation | "teslim tarihine iki saat kaldı daha başlamadım" (two hours to the deadline and I haven't started) |
| A pasted chat | It looks for a meme that answers the last message |
| A description of a meme | "beyaz tüylü ağlayan köpek" (crying white fluffy dog) |

The repository has two applications:

- **[search/](search/)**: the search pipeline, a command-line tool and a demo site.
- **[annotation-platform/](annotation-platform/)**: the web app the team built to label memes.

MemeScout was built by a four-person team for the **SENG 429** course. The code comments, the interface and most of the design documents are in Turkish.

## How it works

Every meme has a *card*: when it is used, example situations, when it does **not** fit, emotion and intent labels, cultural background and a description of the image. Search runs over these cards.

```mermaid
flowchart LR
    Query["User message"] --> U["Understanding step (LLM)"] --> Router{"Router"}
    Router -->|situation or chat| Hybrid["Hybrid search: bge-m3 + BM25"] --> RRF["RRF and label adjustments: ~30 candidates"] --> Rerank["LLM reranker"] --> Result["Memes that fit"]
    Router -->|description| Desc["Search on image descriptions"] --> RRF2["RRF and Qwen3 reranker"] --> Result
    Query --> Match["Template matcher"] --> Gen["Meme generator (LLM text + PIL)"] --> Made["New memes"]
    Cards[("Meme cards")] --> Hybrid
    Cards --> Desc
    Cards --> Match
```

1. **Understand.** One LLM call rewrites the message in plain Turkish, drops surface details (step-back), picks emotion and intent labels, and imagines the card of a fitting meme (HyDE).
2. **Route.** Situations and descriptions take different paths. If the router is less than 70% sure, both run.
3. **Search.** Vector search finds similar meanings and BM25 finds names, quotes and slang. Reciprocal Rank Fusion merges the lists. Matching labels move a meme up; a message close to a card's "does not fit" notes moves it down.
4. **Rerank.** An LLM picks the best memes from the candidates. It can only choose from the retrieved cards, so it cannot invent a meme.

For serious situations such as a death or a grave illness, the pipeline is instructed not to suggest joke memes.

## Features

**Search and demo site**

- Search by situation, chat or description, over images, templates and videos (including the spoken line)
- Meme generator: writes text for a matching template and draws it with correct Turkish capitals, without an image model
- Refine requests such as "daha alaycı olsun" (more sarcastic) or "daha az kaba" (less crude), in the command-line tool
- Rate limits, votes, meme uploads, a profanity guard and fallback between LLM providers

**Annotation platform**

- Blind labeling: annotators cannot see each other's answers
- Review step that produces the final "gold" records
- Leakage rule: whoever writes a test query for a meme cannot label that meme
- AI drafts, agreement statistics, audit log and JSONL export
- One API contract shared by both sides ([openapi.yaml](annotation-platform/openapi.yaml))

## Tech Stack

| Part | Technology |
| ---- | ---------- |
| Search pipeline | Python, bge-m3 (sentence-transformers), BM25, RRF |
| Models | Any of xAI Grok, DeepSeek (OpenCode Go), OpenAI or an OpenAI-compatible service; Qwen3 reranker for descriptions |
| Demo site | FastAPI, SQLite, plain HTML/CSS/JavaScript, Pillow |
| Annotation platform | React, Vite, FastAPI, SQLModel, PostgreSQL (SQLite locally and in tests) |
| Hosting | Vercel, Supabase, Cloudflare Tunnel |

## Getting Started

### Prerequisites

- Python 3.11+ and pip
- Node.js 20.19+ or 22.12+ and npm
- Git

```bash
git clone https://github.com/tunadeniz1304/MemeScout.git
cd MemeScout
```

### Annotation platform

This part runs from a fresh clone, starting with an empty database.

```bash
pip install -r annotation-platform/backend/requirements.txt
npm install --prefix annotation-platform/frontend
```

Create `annotation-platform/backend/.env`:

```bash
DATABASE_URL=sqlite:///./memescout.db
REGISTRATION_OPEN=1
```

and `annotation-platform/frontend/.env`:

```bash
VITE_REGISTRATION_OPEN=1
```

Sign-up is closed by default; the two `REGISTRATION_OPEN` settings open it for local use. Then start both sides in separate terminals:

```bash
uvicorn app.main:app --reload   # from annotation-platform/backend
npm run dev                     # from annotation-platform/frontend
```

Creating an admin, importing memes and the other settings are described in [annotation-platform/README.md](annotation-platform/README.md).

### Search

> [!IMPORTANT]
> The meme images and cards are **not** in this repository, so search does not run from a fresh clone. You need your own `MEMELER/` folder with cards in the same format, and an API key for at least one LLM provider.

Setup, data layout and settings are in [search/README.md](search/README.md). The card fields are defined in [docs/architecture.md](docs/architecture.md).

### Tests

```bash
pip install -r annotation-platform/backend/requirements-dev.txt
pytest                          # from annotation-platform/backend
```

The tests cover the annotation API. The search pipeline has no automated tests yet.

## Status and limits

The project is a working prototype.

- **Dataset:** 822 cards (286 ready-made memes, 289 templates, 247 videos). LLMs drafted the cards; the data file records a human reviewer for 553 of them.
- **Speed:** median search time fell from 6.6 to 4.0 seconds after two LLM calls were merged and the reranker stopped writing explanations. This was measured by replaying 40 real queries.
- **Accuracy is not measured yet.** A held-out set of 100 memes and 97 test queries are ready, but the planned comparison with keyword search, plain semantic search, an LLM-free pipeline and a single LLM call has not been run. We make no claim that the full pipeline beats these baselines.
- **Hosting:** the demo needs a running server, so there is no permanently available public instance.

| Phase | Goal | Status |
| ----- | ---- | ------ |
| P1 | Design: architecture, annotation guide, API contract | Done |
| P2 | Dataset: annotation platform and meme cards | Working, review incomplete |
| P3 | Search pipeline, demo site, meme generator | Working prototype |
| P4 | Evaluation against baselines | Not done |

## Documentation

| Document | Contents |
| -------- | -------- |
| [docs/architecture.md](docs/architecture.md) | Original design, card schema, query flow, evaluation plan (Turkish) |
| [docs/annotation.md](docs/annotation.md) | Labeling process and rules (Turkish) |
| [docs/adr/](docs/adr/) | Decision records (Turkish) |
| [search/README.md](search/README.md) | Running and configuring the search pipeline and demo |
| [search/arama/README.md](search/arama/README.md) | Each pipeline step in detail (Turkish) |
| [CHANGELOG.md](CHANGELOG.md) | Notable changes |

## Contributing

Changes reach `main` through pull requests. Branch names follow `P<phase>/<FeatureName>` and PR titles follow [Conventional Commits](https://www.conventionalcommits.org/). See [CONTRIBUTING.md](CONTRIBUTING.md) for the full workflow.

## Team

| Name            | GitHub                                             |
| --------------- | -------------------------------------------------- |
| Tuna Deniz      | [@tunadeniz1304](https://github.com/tunadeniz1304) |
| Sena Nur Pekgöz | [@senanurpekgoz](https://github.com/senanurpekgoz) |
| Ceren Kızılay   | [@cerenkizilay](https://github.com/cerenkizilay)   |
| Esma Çalış      | [@esmaesss](https://github.com/esmaesss)           |

## License

The code is distributed under the Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). The license does not cover memes, which belong to their respective owners. The dataset is not in this repository; the only meme media here is the demo's loading clip (`search/demo/sayfa/bekleme.*`).
