from __future__ import annotations

import shutil
import sqlite3
import time

from fastapi import APIRouter, Response, status
from sqlalchemy import text

from ..config import APP_VERSION, get_settings
from ..db import SessionLocal

router = APIRouter(tags=["system"])


def _db_status() -> tuple[bool, str | None]:
    try:
        with SessionLocal() as session:
            session.execute(text("SELECT 1"))
            session.execute(text("SELECT count(*) FROM documents"))
        return True, None
    except Exception as exc:  # noqa: BLE001 - surfaced in the health payload
        return False, str(exc)


@router.get("/healthz")
def healthz(response: Response) -> dict:
    settings = get_settings()
    ok, error = _db_status()
    disk = shutil.disk_usage(settings.data_dir)
    payload = {
        "status": "ok" if ok else "degraded",
        "version": APP_VERSION,
        "database": {"ok": ok, "error": error, "sqlite": sqlite3.sqlite_version},
        "disk": {
            "free_gb": round(disk.free / 1e9, 2),
            "total_gb": round(disk.total / 1e9, 2),
        },
        "uptime_seconds": round(time.time() - _started_at(), 1),
    }
    if not ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return payload


def _started_at() -> float:
    from ..main import app

    return getattr(app.state, "started_at", time.time())
