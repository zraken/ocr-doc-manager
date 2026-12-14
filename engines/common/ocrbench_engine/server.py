"""Shared OCR engine adapter framework.

Every engine container exposes the same tiny HTTP contract so the processing pipeline
controller never needs engine-specific knowledge:

  GET  /health  -> {"status": "ok", "engine": ..., "version": ..., "model": ...}
  POST /ocr     -> {"image": "/data/processed/<uid>/page-001.png", "options": {}}
                   returns {"text", "lines", "blocks", "meta", ...}

The engine only supplies text lines with bounding boxes and confidences; the
shared server assembles blocks, reading order and full text consistently so
metrics are comparable across engines.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel


@dataclass
class Line:
    text: str
    bbox: list[int] | None = None
    confidence: float | None = None
    page: int = 1


@dataclass
class EngineResult:
    lines: list[Line] = field(default_factory=list)
    tables: list = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)


class OcrRequest(BaseModel):
    image: str
    options: dict = {}


def _assemble(lines: list[Line]) -> tuple[str, list[dict], list[dict]]:
    ordered = sorted(lines, key=lambda line: (line.page, line.bbox[1] if line.bbox else 0, line.bbox[0] if line.bbox else 0))
    blocks = [
        {
            "text": line.text,
            "bbox": line.bbox,
            "confidence": line.confidence,
            "page": line.page,
            "index": index,
        }
        for index, line in enumerate(ordered)
    ]
    text = "\n".join(line.text for line in ordered)
    return text, blocks, [block["index"] for block in blocks]


def create_engine_app(
    *,
    engine: str,
    version: str,
    model: str,
    run_ocr: Callable[[str, dict], EngineResult],
) -> FastAPI:
    app = FastAPI(title=f"ocrbench engine: {engine}")
    started_at = time.time()
    loaded_at: float | None = None
    model_loaded = False

    @app.on_event("startup")
    def startup() -> None:
        nonlocal loaded_at, model_loaded
        # Import-time model loading happens in the engine module; reaching this
        # point means the model is resident.
        loaded_at = time.time()
        model_loaded = True

    @app.get("/health")
    def health() -> dict:
        if not model_loaded:
            raise HTTPException(status_code=503, detail="model not loaded")
        return {
            "status": "ok",
            "engine": engine,
            "version": version,
            "model": model,
            "uptime_s": round(time.time() - started_at, 1),
            "load_s": round((loaded_at - started_at) if loaded_at else 0, 2),
        }

    @app.post("/ocr")
    def ocr(request: OcrRequest) -> dict:
        if not model_loaded:
            raise HTTPException(status_code=503, detail="model not loaded")
        begin = time.perf_counter()
        try:
            result = run_ocr(request.image, request.options)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        elapsed_ms = (time.perf_counter() - begin) * 1000
        text, blocks, reading_order = _assemble(result.lines)
        return {
            "engine": engine,
            "engine_version": version,
            "model": model,
            "text": text,
            "blocks": blocks,
            "reading_order": reading_order,
            "tables": result.tables,
            "warnings": result.warnings,
            "processing_ms": round(elapsed_ms, 2),
            "meta": {"image": request.image, "options": request.options, **result.meta},
        }

    return app
