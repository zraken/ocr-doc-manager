# Engine adapters

Every OCR engine runs in its own container behind an identical HTTP contract. The
processing pipeline knows nothing about PaddleOCR, docTR, or Tesseract
internals: it starts a container, waits for `/health`, posts page images to `/ocr`
and stores the response. That is what makes the numbers comparable and what lets
an engine be added or replaced without touching the controller.

## Contract

```
GET  /health
  200 {"status": "ok", "engine": "doctr", "version": "1.2.0",
       "model": "det=db_resnet50 reco=parseq", "uptime_s": 12.3, "load_s": 8.1}
  503 while the model is still loading

POST /ocr
  {"image": "/data/processed/<uid>/page-001.png", "options": {"psm": 6}}
  200 {
        "engine": "doctr",
        "engine_version": "1.2.0",
        "model": "det=db_resnet50 reco=parseq",
        "text": "line one\nline two",
        "blocks": [{"text": "...", "bbox": [x0, y0, x1, y1],
                    "confidence": 0.98, "page": 1, "index": 0}],
        "reading_order": [0, 1, 2],
        "tables": [],
        "warnings": [],
        "processing_ms": 1820.4,
        "meta": {"image": "...", "options": {...}}
      }
```

Rules the adapters follow:

- `bbox` is `[x0, y0, x1, y1]` in the coordinate space of the image that was sent.
  When a preprocessing pipeline resizes the page (for example `upscale`), the
  derivative dimensions are recorded with the variant, so a box is never silently
  compared against the original page.
- `confidence` is the engine's own score, or `null`. Scores from different engines
  are not compared against each other in the report; only the text is.
- `text` is the reading-order text the engine produced, joined with newlines. The
  shared server assembles it once, from `blocks`, for every engine.
- Raw engine payloads are written by the controller to
  `results/raw/run-<uid>/<engine>/<document>-p<page>-<pipeline>.json` before any
  metric is computed. Metrics are always derived from the stored raw output.
- A missing image, a corrupted file or an engine crash is an item failure with a
  message, never an empty successful result.

## Containers

| Service | Model | CPU torch? | Memory limit | Notes |
|---|---|---|---|---|
| `engine-tesseract` | tessdata_best `eng` | n/a | 1 GB | PSM/OEM selectable per request |
| `engine-doctr` | `db_resnet50` + `parseq` | yes | 4 GB | `crnn_vgg16_bn` pair selectable per request (general file) |
| `engine-paddleocr` | PP-OCRv5/v6 | n/a | 5 GB | requires AVX (see below) |

In the default `docker-compose.yml` only docTR runs, always resident alongside
the app. In `docker-compose.general.yml` the alternative engines are declared
with `profiles: ["engines"]`, and the processing pipeline starts one container
at a time through the Docker socket and stops it when done, which keeps small
hosts from OOM-killing two resident models.

Create the containers once:

```bash
docker compose -f docker-compose.general.yml --profile engines create
```

## Model weights

Weights are downloaded on first start and cached under the bind-mounted
`./models` directory, never inside the container:

| Engine | Cache path |
|---|---|
| Tesseract | `models/tessdata` |
| docTR | `models/model-cache/doctr` |
| PaddleOCR | `models/model-cache/paddlex` |

## Known environment limits

- **PaddleOCR needs AVX.** PaddlePaddle 3.x ships no non-AVX build and dies with
  SIGILL on a CPU without it. The VM must expose the host CPU (`qm set <vmid>
  --cpu host` on Proxmox) rather than the `kvm64` baseline.
- **PaddleOCR needs oneDNN disabled.** PaddleX defaults CPU models to `mkldnn`
  run mode, which hits a PIR/oneDNN conversion bug in PaddlePaddle 3.3.x. Set
  `PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT=0` (done in the engine Dockerfile and
  `engines/paddleocr/app.py`).
- **Inference is offline.** PaddleOCR sets `HF_HUB_OFFLINE=1` and
  `TRANSFORMERS_OFFLINE=1` (and disables its model-source check) so
  inference never depends on DNS/network. Weights must be pre-cached under
  `/models`; a fresh provision downloads once.
- **Memory on small hosts.** Large receipts (up to 9.4 MP) can OOM-kill an engine
  at its RAM cap. The host needs swap, and `memswap_limit` must exceed
  `mem_limit` (we use `-1`) or the container cannot swap and is killed anyway.
  An OOM-killed engine looks like a DNS failure to the controller, because the
  dead container's hostname stops resolving.

## Adding an engine

1. Create `engines/<name>/Dockerfile`, `requirements.txt` and `app.py`.
2. In `app.py`, implement `run_ocr(image_path, options) -> EngineResult` and wrap
   it with `create_engine_app(...)` from `engines/common/ocrbench_engine`.
   Build the model at import time so a broken install fails the health check
   instead of the first document.
3. Cache weights under `/models` (bind mount) and pin them.
4. Add the service to `docker-compose.general.yml` with `profiles: ["engines"]`, a
   `mem_limit`, `memswap_limit`, `cpus` and a health check.
5. Register it in `config/engines.yaml` with display name, licences (software and
   model weights separately) and default options.
6. Verify manually against one page, then run a five-document smoke run before
   including it in regular processing.
