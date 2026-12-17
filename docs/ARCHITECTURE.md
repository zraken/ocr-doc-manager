# Architecture

## Overview

```
                        ┌─────────────────────────────┐
  Web upload / folder ──┤  importer (byte-exact copy, │
  Android API           │  SHA-256 dedupe)            │
                        └──────────────┬──────────────┘
                                       v
                        ┌─────────────────────────────┐
                        │  Processing pipeline        │
                        │  OCR (docTR) → classify →   │
                        │  extract → draft annotation │
                        └──────────────┬──────────────┘
                                       v
                        human review (annotate form)
                                       v
                        verified record → library search / export

```

## Components

| Component | Location | Notes |
|---|---|---|
| Web app | `app/ocrbench/main.py`, `routes/` | FastAPI + Jinja2. Pages: dashboard, dataset, inbox, library, vehicles, runs, compare, reports, login. |
| Auth | `app/ocrbench/auth.py`, `routes/auth.py` | Shared-password login (env-driven), signed session cookie. API routes use `X-API-Key` instead. |
| Importer | `services/importer.py` | Images/PDF (300 DPI render)/HEIC, thumbnails, SHA-256 dedupe. Originals under `data/originals/<uid>/`, never modified. |
| Processing pipeline | `services/processing.py` | OCR per page, raw payload to `results/raw/processing/`, `ocr_results` rows, classification, extraction, draft `Annotation`. |
| Classification | `services/classification.py` | Transparent weighted keyword signals with decisive-signal overrides; score and signals surfaced in review. |
| Extraction | `services/extraction.py` | `Extractor` protocol + rules implementation. Category-specific labelled fields; alternative extractors plug in here. |
| Amount helpers | `metrics.py` | Amount parsing and keyword-anchored amounts shared by the extractor. |
| Engines | `engines/` | Isolated adapter containers behind one HTTP contract (`docs/ENGINES.md`). |
| Android client | `android/` | Capture/pick/share inbox with durable queue and WorkManager uploads. |

## Storage

Only metadata lives in SQLite (`data/db/ocrbench.sqlite3`, WAL mode);
binaries stay on disk and are referenced by path.

| Table | Contents |
|---|---|
| `documents`, `document_pages` | Byte-exact originals, rendering per page, category, OCR/review status |
| `annotations` | Versioned extraction drafts. Edits append versions; verified means human-approved. Provenance in `source` (`human`, `dataset:<name>`, `<engine>+<extractor>`, ...). |
| `ocr_results` | OCR passes per page (engine, text, blocks, raw payload path). Append-only. |
| `schema_meta` | Schema version (additive migrations only, see `db.py`). |

Raw payloads are retained before any extraction is derived from them.

## Invariants

- Originals are immutable; derivatives and raw payloads are derived data.
- OCR output is never used as the verified record. Extracted drafts require human
  approval (verified annotations) to become records.
- Default deployment: app plus docTR always resident. Optional general
  deployment: one engine at a time via the Docker socket. Either way engines
  have cgroup memory caps, run offline (cached weights under `models/`), and
  benefit from host swap as spike headroom. An OOM-killed engine container
  looks like a DNS failure to the pipeline (dead container hostname), so check
  container state first when items fail in bulk.
- Extraction never modifies raw OCR text; it is a projection over it.
