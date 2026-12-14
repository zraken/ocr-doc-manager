#!/usr/bin/env bash
# Minimal smoke test for Stage 1 infrastructure.
set -euo pipefail

cd "$(dirname "$0")/.."
port=$(grep -E '^APP_PORT=' .env 2>/dev/null | cut -d= -f2 || true)
port=${port:-8080}
base="http://localhost:${port}"

fail=0
check() {
  local name=$1 url=$2 expect=$3
  code=$(curl -s -o /dev/null -w '%{http_code}' "$url" || true)
  if [[ "$code" == "$expect" ]]; then
    printf '  ok   %-28s %s\n' "$name" "$code"
  else
    printf '  FAIL %-28s got %s expected %s\n' "$name" "$code" "$expect"
    fail=1
  fi
}

echo "Smoke test against $base"
check "healthz" "$base/healthz" 200
check "dashboard" "$base/" 200
check "static css" "$base/static/app.css" 200
check "unknown route 404" "$base/does-not-exist" 404

echo
curl -s "$base/healthz" | python3 -m json.tool || true
exit $fail
