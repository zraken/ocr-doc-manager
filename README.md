# Document Manager

A self-hosted document management system built on OCR:

- Import documents by web upload, watched folder, or the Android client
  (capture, pick, or share images and PDFs into the app).
- OCR with docTR, classify into 11 categories, and extract structured fields
  with a pluggable rules extractor.
- Confirm every extraction through human review before it becomes the record;
  raw OCR output is always retained and originals are never modified.
- Search the library, browse vehicle service history, and export JSON/CSV.

## Quick start (Docker Compose)

Requirements: Docker Engine + Compose v2 on Linux. PaddleOCR (optional,
general compose file only) needs AVX/AVX2; docTR needs no special CPU flags.

```bash
git clone https://github.com/zraken/ocr-doc-manager.git
cd ocr-doc-manager
docker compose up -d --build
```

Open `http://localhost:8080`. That is the whole deployment: the web app plus
the docTR OCR engine, started together. On first use docTR downloads its
weights into `./models` and the app becomes healthy once they are cached;
watch progress with `docker compose logs -f`.

No `.env` file is required. Copy `.env.example` to `.env` only if you want
any of these optional settings:

| Variable | Meaning |
|---|---|
| `APP_PORT` | Host port for the web UI (default 8080) |
| `APP_USERNAME` / `APP_PASSWORD` | Web login. Unset = no login (trusted LAN only). Generate with `python3 -c "import secrets; print(secrets.token_urlsafe(18))"` |
| `ANDROID_API_KEY` | Key the Android client sends as `X-API-Key` to `POST /api/documents`. Unset = no key required |
| `DOCTR_MEM_LIMIT`, `APP_MEM_LIMIT` | Memory caps (defaults 4g / 2g) |

`.env` is read when containers are created. Editing it while the stack runs
changes nothing until `docker compose up -d --force-recreate app`; plain
`restart` keeps the old environment. Credentials live only in `.env`
(gitignored, excluded from backups).

Stop everything (data stays on the host):

```bash
docker compose down
```

## First use

```bash
# Import documents (web UI /dataset and /inbox work too; "Auto" classifies later)
docker compose exec ocr-app python -m ocrbench.cli import-folder \
  --path /data/tmp/inbox --category auto

# OCR + classify + extract everything pending
docker compose exec ocr-app python -m ocrbench.cli process --pending --classify
```

Then review drafts in `/inbox`, search in `/library`, and browse service
history in `/vehicles`.

## Updating

Application code is baked into the app image (only `config/`, `data/`,
`results/`, `models/` are bind-mounted), so code changes need a rebuild:

```bash
git pull
docker compose up -d --build
```

## Optional: multi-engine deployment

`docker-compose.general.yml` adds PaddleOCR and Tesseract adapters and lets
the app start/stop one engine at a time via the Docker socket (the setup to
use when RAM is tight and engines should not stay resident):

```bash
# requires DOCKER_GID in .env: stat -c %g /var/run/docker.sock
docker compose -f docker-compose.general.yml --profile engines create
docker compose -f docker-compose.general.yml up -d
```

The processing pipeline selects its engine in `config/processing.yaml`
(default `doctr`); the registry in `config/engines.yaml` defines service,
container, options, and licences per engine. See `docs/ENGINES.md`.

## Android client

Source in `android/` (see `android/README.md`). It captures photos, picks
images/PDFs, or receives shares from other apps, then uploads automatically
(foreground attempt plus a network-constrained WorkManager pass with backoff)
to `POST /api/documents` using the `X-API-Key` from `.env`. Build with
`./gradlew assembleDebug`, install the APK, and set Server URL + API key in
the app's Server settings card.

## Configuration files

- `.env` — optional overrides and secrets (not committed)
- `config/engines.yaml` — engine registry, licences, default options
- `config/processing.yaml` — processing engine/extractor selection

## Backup and restore

```bash
make backup
make restore ARGS=backups/ocrbench-backup-<stamp>.tar.gz
```

The database is copied with SQLite's online backup API, so backups are safe
while the app runs. Restore moves current data aside and asks for typed
confirmation. Verify an archive before trusting it: extract
`db/ocrbench.sqlite3` and run `PRAGMA integrity_check`. See
`docs/OPERATIONS.md` for the runbook.

## Development

```bash
docker compose build app
docker run --rm -v "$PWD/config:/config:ro" ocrbench-app:dev \
  python -m pytest -q -p no:cacheprovider
```

Layout:

```
app/ocrbench/     FastAPI app: routes, services (import, OCR processing,
                  classification, extraction), templates
engines/          one adapter container per OCR engine + shared contract
config/           YAML configuration (mounted read-only)
android/          Android upload client (Java, WorkManager)
data/             originals (byte-exact), processed files, db (gitignored)
models/           downloaded weights cache (gitignored)
results/          raw OCR payloads (gitignored)
scripts/          bootstrap, backup, restore, smoke test, env report
docs/             architecture, operations runbook, engine contract
```

## Known limitations

- Extraction is rules-based and conservative; category-specific fields cover
  common labels, and human review is the safety net.
- The web UI uses one shared password account; there are no per-user accounts.
