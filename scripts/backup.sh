#!/usr/bin/env bash
# Consistent, timestamped backup of document metadata, records, results and config.
#
# The SQLite database is copied with the online backup API (safe while the app is
# running). Original documents, processed derivatives, raw OCR payloads, metrics
# and reports are archived as-is.
set -euo pipefail

cd "$(dirname "$0")/.."

stamp=$(date -u +%Y%m%dT%H%M%SZ)
out="backups/ocrbench-backup-${stamp}.tar.gz"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT

mkdir -p backups "$stage/db"

if [[ -f data/db/ocrbench.sqlite3 ]]; then
  python3 - "$stage/db/ocrbench.sqlite3" <<'PY'
import sqlite3, sys
src = sqlite3.connect("data/db/ocrbench.sqlite3")
dst = sqlite3.connect(sys.argv[1])
with dst:
    src.backup(dst)
dst.close(); src.close()
PY
fi

echo "==> Archiving data, results and configuration"
tar -czf "$out" \
  -C "$stage" db \
  -C "$PWD" data/originals data/processed data/records data/manifests \
  results/raw results/metrics results/reports config docker-compose.yml .env.example

echo "==> Backup written to $out ($(du -h "$out" | cut -f1))"
echo "    Restore with: scripts/restore.sh $out"
