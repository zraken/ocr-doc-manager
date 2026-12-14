# Document Manager

A self-hosted document management system built on OCR:

- Import documents by web upload, watched folder, or the Android client
  (capture, pick, or share images and PDFs into the app).
- OCR with docTR (PaddleOCR and Tesseract adapters included),
  classify into 11 categories, and extract structured fields with a pluggable
  rules extractor.
- Confirm every extraction through human review before it becomes the record;
  raw OCR output is always retained and originals are never modified.
- Search the library, browse vehicle service history, and export JSON/CSV.

The engine adapter contract and extraction interface are documented in
`docs/ARCHITECTURE.md` and `docs/ENGINES.md`. Engine choice was settled by
measurement during development (docTR was the most accurate on receipts);
the comparison tooling itself was internal analysis and has been removed.

## Requirements

- Docker Engine + Docker Compose v2
- Linux host recommended; ~10 GB free disk for images plus model caches
  (weights download on first use into `./models`)
- RAM: app is light (~150 MB idle); engines are capped individually and run
  one at a time (docTR 4g, PaddleOCR 5g, Tesseract 1g defaults).
  A host with swap is strongly recommended for very large page images.
- CPU: PaddleOCR/PaddlePaddle requires AVX/AVX2. On Proxmox, set the VM CPU
  type to `host` (not the `kvm64` baseline).

## Deployment (Docker Compose)

Everything runs from the project root. Only the web app publishes a port;
engine containers are created but started on demand by the controller.

### 1. Get the project

```bash
git clone <your-repo-url> ocr-test
cd ocr-test
# or copy an existing checkout (code + config; data/models/results are created
# on first run if absent, or copy them too to keep documents and weights)
```

### 2. Configure `.env`

```bash
cp .env.example .env
```

Set at least:

| Variable | Meaning |
|---|---|
| `DOCKER_GID` | Numeric GID of the host docker socket: `stat -c %g /var/run/docker.sock`. The app needs it to start/stop engine containers from inside. |
| `APP_USERNAME` / `APP_PASSWORD` | Web login. Generate a password with `python3 -c "import secrets; print(secrets.token_urlsafe(18))"`. Leave blank only for trusted LAN development. |
| `ANDROID_API_KEY` | Key the Android client sends as `X-API-Key` to `POST /api/documents`. Generate another token the same way. |
| `APP_PORT` | Host port for the web UI (default 8080). |
| `*_MEM_LIMIT` | Per-service memory caps (app, tesseract, doctr, paddle). |

Credentials live only in `.env` (gitignored, not included in backups).
Rotating the web password invalidates existing sessions: edit `.env`, then
recreate the app (`docker compose up -d --force-recreate app`).

### 3. Build and start

```bash
make bootstrap
# equivalent manual steps:
# docker compose build
# docker compose --profile engines create
# docker compose up -d
```

Then open `http://<host>:8080`, sign in, and check health:

```bash
curl http://localhost:8080/healthz
docker compose ps
docker compose logs -f app
```

`docker compose --profile engines create` creates the four engine containers
without starting them. The processing pipeline
starts one engine at a time and stops it when done, which is how the stack
stays within small-host memory limits.

### 4. First use

```bash
# Import documents (web UI /dataset works too; category "auto" classifies later)
docker compose exec app python -m ocrbench.cli import-folder \
  --path /data/tmp/inbox --category auto

# OCR + classify + extract everything pending (docTR by default)
docker compose exec app python -m ocrbench.cli process --pending --classify

# Review drafts, then browse/search verified documents
# UI: /inbox (import + queue), /library (search), /vehicles (service history)
```

### 5. Update a deployment

Application code is copied into the app image (only `config/`, `data/`,
`results/`, `models/` are bind-mounted), so code changes need a rebuild:

```bash
git pull            # or rsync new code in, excluding data/models/results/.env
docker compose build app
docker compose up -d --force-recreate app
docker compose --profile engines build   # only if engines/ changed
```

Stop everything without losing data:

```bash
docker compose down                       # app + network; data stays on host
docker compose --profile engines stop     # engines are usually already stopped
```

## Android client

Source in `android/` (see `android/README.md` for build details). The client
captures photos, picks images/PDFs, or receives shares from other apps, then
uploads automatically (foreground attempt plus a network-constrained
WorkManager pass with backoff) to `POST /api/documents` using the
`X-API-Key` from `.env`. Build with `./gradlew assembleDebug`; install the
resulting APK and set Server URL + API key in the app's Server settings card.

## Configuration files

- `.env` — deployment secrets and limits (not committed)
- `config/engines.yaml` — engine registry, licences, default options
- `config/processing.yaml` — processing engine/extractor selection

## Backup and restore

```bash
make backup                                          # timestamped archive in backups/
make restore ARGS=backups/ocrbench-backup-<stamp>.tar.gz
```

The database is copied with SQLite's online backup API, so backups are safe
while the app runs. Restore moves current data aside and asks for typed
confirmation. Verify an archive before trusting it: extract `db/ocrbench.sqlite3`
and run `PRAGMA integrity_check`. See `docs/OPERATIONS.md`.

## Development

```bash
# Full test suite in a throwaway container (host .env not loaded):
docker compose build app
docker run --rm -v "$PWD/config:/config:ro" ocrbench-app:dev \
  python -m pytest -q -p no:cacheprovider

# Or inside the running app (note: a configured APP_PASSWORD makes the UI
# require login there too, by design):
docker compose exec app python -m pytest -q -p no:cacheprovider
```

Layout:

```
app/ocrbench/     FastAPI app: routes, services (import, OCR processing,
                  classification, extraction), templates
engines/          one adapter container per OCR engine + shared contract
config/           YAML configuration (mounted read-only)
android/          Android upload client (Java, WorkManager)
data/             originals (byte-exact), processed derivatives, db (gitignored)
models/           downloaded weights cache (gitignored)
results/          raw engine payloads, metrics, reports (gitignored)
scripts/          bootstrap, backup, restore, smoke test, env report
docs/             architecture, operations, engine contract, original spec
```

## Known limitations

- Extraction is rules-based and conservative; category-specific fields cover
  common labels, and human review is the safety net.
- The web UI uses one shared password account; there are no per-user accounts.
