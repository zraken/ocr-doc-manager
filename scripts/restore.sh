#!/usr/bin/env bash
# Restore a backup produced by scripts/backup.sh.
#
# Existing data/results are moved to backups/pre-restore-<timestamp>/ first, so a
# restore never silently destroys current work. Requires typed confirmation.
set -euo pipefail

cd "$(dirname "$0")/.."

archive="${1:-}"
if [[ -z "$archive" || ! -f "$archive" ]]; then
  echo "Usage: scripts/restore.sh <backup.tar.gz>" >&2
  exit 1
fi

stamp=$(date -u +%Y%m%dT%H%M%SZ)
safety="backups/pre-restore-${stamp}"

echo "This will replace current data, results and configuration."
echo "Current state will be preserved in: $safety"
read -r -p "Type 'restore' to continue: " confirm
[[ "$confirm" == "restore" ]] || { echo "Aborted."; exit 1; }

echo "==> Stopping stack"
docker compose down

mkdir -p "$safety"
for d in data results config; do
  [[ -e "$d" ]] && mv "$d" "$safety/"
done

echo "==> Extracting $archive"
tar -xzf "$archive"

if [[ -f db/ocrbench.sqlite3 ]]; then
  mkdir -p data/db
  mv db/ocrbench.sqlite3 data/db/ocrbench.sqlite3
  rm -rf db
fi

echo "==> Starting stack"
docker compose up -d
echo "Restore complete. Previous state is in $safety"
