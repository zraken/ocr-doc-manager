"""Container health probe: exits 0 when the app and database are usable."""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request


def main() -> int:
    url = "http://127.0.0.1:8000/healthz"
    try:
        with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310
            payload = json.loads(response.read().decode())
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        print(f"unhealthy: {exc}", file=sys.stderr)
        return 1
    if payload.get("status") != "ok":
        print(f"unhealthy: {payload}", file=sys.stderr)
        return 1
    print("healthy")
    return 0


if __name__ == "__main__":
    sys.exit(main())
