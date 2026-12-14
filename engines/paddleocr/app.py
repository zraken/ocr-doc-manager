"""PaddleOCR 3.x adapter.

Accuracy-oriented configuration: PP-OCRv6 models where the installed release
supports them (falling back to PP-OCRv5), document-orientation classification and
unwarping disabled so preprocessing is attributable to our own pipeline, and
text-line orientation enabled because receipts are often photographed sideways.

Models are cached under /models/model-cache/paddlex (set in the Dockerfile) so
restarts never re-download weights.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
from PIL import Image

from ocrbench_engine import EngineResult, Line, create_engine_app

os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
# Force run_mode=paddle. PaddleX defaults CPU models to oneDNN (mkldnn), which
# triggers a PIR/oneDNN conversion bug in PaddlePaddle 3.3.x. Must be set before
# paddleocr/paddlex is imported. Also set in the Dockerfile ENV.
os.environ.setdefault("PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT", "0")
# Inference must not depend on DNS/network; weights are pre-cached under /models.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

from paddleocr import PaddleOCR  # noqa: E402

OCR_VERSION = os.environ.get("PADDLE_OCR_VERSION", "PP-OCRv6")
FALLBACK_VERSION = "PP-OCRv5"
LANG = os.environ.get("PADDLE_OCR_LANG", "en")


def _build(ocr_version: str) -> PaddleOCR:
    return PaddleOCR(
        lang=LANG,
        ocr_version=ocr_version,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=True,
        text_rec_score_thresh=0.0,
    )


try:
    pipeline = _build(OCR_VERSION)
    ACTIVE_VERSION = OCR_VERSION
except Exception as primary_error:  # noqa: BLE001 - older release or missing model
    try:
        pipeline = _build(FALLBACK_VERSION)
        ACTIVE_VERSION = FALLBACK_VERSION
    except Exception as fallback_error:  # noqa: BLE001
        raise RuntimeError(
            f"PaddleOCR failed to initialise with {OCR_VERSION} ({primary_error}) "
            f"and {FALLBACK_VERSION} ({fallback_error})"
        ) from fallback_error

MODEL_NAME = os.environ.get("PADDLE_OCR_MODEL_NAME", f"PP-OCRv6/PP-OCRv5 ({LANG}) accuracy models")


def _engine_version() -> str:
    try:
        import paddleocr

        return getattr(paddleocr, "__version__", "unknown")
    except Exception:  # noqa: BLE001
        return "unknown"


def _to_bbox(polygon) -> list[int] | None:
    try:
        points = np.asarray(polygon, dtype=float).reshape(-1, 2)
    except Exception:  # noqa: BLE001
        return None
    if points.size == 0:
        return None
    return [
        int(points[:, 0].min()),
        int(points[:, 1].min()),
        int(points[:, 0].max()),
        int(points[:, 1].max()),
    ]


def run_ocr(image_path: str, options: dict) -> EngineResult:
    if not Path(image_path).is_file():
        raise FileNotFoundError(image_path)
    image = np.array(Image.open(image_path).convert("RGB"))
    results = pipeline.predict(image)

    lines: list[Line] = []
    for result in results or []:
        payload = getattr(result, "json", None)
        if callable(payload):
            payload = payload()
        if isinstance(payload, dict) and "res" in payload:
            payload = payload["res"]
        if not isinstance(payload, dict):
            continue
        texts = payload.get("rec_texts") or []
        scores = payload.get("rec_scores") or []
        polygons = payload.get("rec_polys") or payload.get("dt_polys") or []
        for index, text in enumerate(texts):
            if not (text or "").strip():
                continue
            bbox = _to_bbox(polygons[index]) if index < len(polygons) else None
            confidence = float(scores[index]) if index < len(scores) else None
            lines.append(Line(text=str(text), bbox=bbox, confidence=confidence, page=1))

    return EngineResult(
        lines=lines,
        meta={"ocr_version": ACTIVE_VERSION, "lang": LANG, "lines": len(lines)},
    )


app = create_engine_app(
    engine="paddleocr",
    version=_engine_version(),
    model=MODEL_NAME,
    run_ocr=run_ocr,
)
