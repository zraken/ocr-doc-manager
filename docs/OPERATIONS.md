# Operations runbook

## Start, stop, rebuild

```bash
docker compose up -d                                # app (engines stay stopped)
docker compose --profile engines create             # engine containers, once
docker compose --profile engines build              # after engines/ changes
docker compose build app && docker compose up -d --force-recreate app
docker compose down                                 # stop all; data preserved
docker compose logs -f app
curl http://localhost:8080/healthz
```

Application code is baked into the app image; `config/`, `data/`, `results/`,
and `models/` are bind-mounted. Config YAML changes need only a restart of
the affected flow (engines.yaml is read per processing run; the app
container restart is the safe default). `.env` changes need
`docker compose up -d --force-recreate app` (and engine recreate for engine
variables).

## Credentials

- Web login: `APP_USERNAME` + `APP_PASSWORD` (or `APP_PASSWORD_HASH`) in
  `.env`. Rotating the password invalidates sessions immediately on restart.
- Android/API: `ANDROID_API_KEY`, sent as `X-API-Key` to `/api/documents`.
  Rotating it requires updating the phone app's Server settings card.
- `.env` is gitignored and excluded from backups by design. Store these
  values in your password manager; after a restore you must re-create them.

## Backup and restore

```bash
make backup
# verify an archive without touching the live deployment:
mkdir -p /tmp/restore-check
tar -xzf backups/ocrbench-backup-<stamp>.tar.gz -C /tmp/restore-check db/ocrbench.sqlite3
python3 -c "import sqlite3; db=sqlite3.connect('/tmp/restore-check/db/ocrbench.sqlite3'); print(db.execute('pragma integrity_check').fetchone())"

make restore ARGS=backups/ocrbench-backup-<stamp>.tar.gz
```

Restore moves the current data aside (`backups/pre-restore-<timestamp>/`)
and requires typed confirmation. The archive includes the database (online
backup API, safe while running), originals, derivatives, raw results, and
config, but not `.env` or model weights (weights re-download on first use,
or copy `models/` separately).

Recommended cadence: backup before every upgrade or migration, plus a
periodic automated backup copied off-host. Disk usage lives mostly in
`models/` caches; the full backup is dominated by originals and derivatives.

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Items fail with "Temporary failure in name resolution" in bulk | An engine container died (usually OOM on a very large page image). Check `docker inspect` for `OOMKilled` and exit 137. Confirm swap exists and `memswap_limit: -1` in compose so containers may swap. |
| Engine "container does not exist" | Run `docker compose --profile engines create`. Containers are removed by `compose down`. |
| PaddleOCR exits 132 / SIGILL | CPU has no AVX. Set the VM CPU type to `host` (Proxmox: `qm set <vmid> --cpu host`, cold reboot). |
| PaddleOCR `ConvertPirAttribute2RuntimeAttribute` error | oneDNN run mode bug. `PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT=0` must be set (in the engine Dockerfile and adapter). |
| Login redirect loop | Cookie clock/expiry or password changed: clear cookies, confirm `APP_PASSWORD` in `.env` matches, restart app. `/healthz` stays open for monitoring. |
| Android uploads 401 | API key mismatch. Retrieve `ANDROID_API_KEY` from server `.env` and paste into the app's Server settings. |
| Disk filling | Check `data/processed` (derivatives), `models/` caches, and old `backups/*.tar.gz`. All are regenerable except originals and the database. |

## Updating the deployment

1. `make backup` and verify the archive (above).
2. Update code (`git pull` or rsync, excluding `data/`, `models/`, `results/`,
   `backups/`, `.env`).
3. `docker compose build app` (plus `--profile engines build` if `engines/`
   changed), `docker compose up -d --force-recreate app`.
4. Run the test suite in a throwaway container and smoke-test login, inbox,
   and processing one document.
