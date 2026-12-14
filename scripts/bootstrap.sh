#!/usr/bin/env bash
# One-command bootstrap: create the project layout, .env, and start the stack.
set -euo pipefail

cd "$(dirname "$0")/.."

say() { printf '\033[36m==>\033[0m %s\n' "$*"; }

say "Creating persistent directories"
mkdir -p \
  data/originals data/processed data/records data/manifests data/db data/tmp \
  models \
  results/raw results/metrics results/reports \
  config backups

if [[ ! -f .env ]]; then
  say "Creating .env from .env.example"
  cp .env.example .env
else
  say ".env already exists, leaving it untouched"
fi

# Keep bind mounts writable by the non-root container user.
if [[ "$(id -u)" -eq 0 ]]; then
  APP_UID=$(grep -E '^APP_UID=' .env | cut -d= -f2 || echo 1000)
  APP_GID=$(grep -E '^APP_GID=' .env | cut -d= -f2 || echo 1000)
  chown -R "${APP_UID:-1000}:${APP_GID:-1000}" data results models config 2>/dev/null || true
fi

say "Validating compose configuration"
docker compose config -q

say "Building application image"
docker compose build

say "Starting stack"
docker compose up -d

say "Waiting for health check"
for _ in $(seq 1 60); do
  status=$(docker inspect --format '{{.State.Health.Status}}' ocrbench-app 2>/dev/null || echo starting)
  if [[ "$status" == "healthy" ]]; then
    port=$(grep -E '^APP_PORT=' .env | cut -d= -f2 || echo 8080)
    say "Healthy. Open http://localhost:${port:-8080}"
    exit 0
  fi
  sleep 2
done

echo "Container did not become healthy in time. Check: docker compose logs app" >&2
exit 1
