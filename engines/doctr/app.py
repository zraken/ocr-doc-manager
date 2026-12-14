"""docTR adapter (python-doctr, PyTorch).

Accuracy-oriented defaults: ResNet-50 DBNet detection with the PARSeq
recogniser. Architecture pairs are built lazily and cached, so a run can
evaluate more than one pair without restarting the container; each pair is
still loaded only once and its weights stay in the persistent cache.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
from PIL import Image

from ocrbench_engine import EngineResult, Line, create_engine_app

DEFAULT_DET = os.environ.get("DOCTR_DET_ARCH", "db_resnet50")
# PARSeq is docTR's strongest text recogniser; CRNN is the fallback when a
# release does not ship PARSeq weights.
DEFAULT_RECO = os.environ.get("DOCTR_RECO_ARCH", "parseq")
FALLBACK_RECO = "crnn_vgg16_bn"

from doctr.models import ocr_predictor  # noqa: E402

_predictors: dict[tuple[str, str, bool], object] = {}
_active: dict[tuple[str, str, bool], str] = {}


def _version() -> str:
    try:
        import doctr

        return getattr(doctr, "__version__", "unknown")
    except Exception:  # noqa: BLE001
        return "unknown"


def _build(det_arch: str, reco_arch: str, straight: bool = True):
    predictor = ocr_predictor(
        det_arch=det_arch,
        reco_arch=reco_arch,
        pretrained=True,
        assume_straight_pages=straight,
        straighten_pages=False,
        preserve_aspect_ratio=True,
        symmetric_pad=True,
    )
    return predictor


def _predictor(det_arch: str, reco_arch: str, straight: bool = True):
    key = (det_arch, reco_arch, straight)
    if key not in _predictors:
        try:
            _predictors[key] = _build(det_arch, reco_arch, straight)
            _active[key] = reco_arch
        except Exception:  # noqa: BLE001 - fall back to the CRNN recogniser
            if reco_arch == FALLBACK_RECO:
                raise
            fallback_key = (det_arch, FALLBACK_RECO, straight)
            _predictors[fallback_key] = _build(det_arch, FALLBACK_RECO, straight)
            _active[fallback_key] = FALLBACK_RECO
            key = fallback_key
    return _predictors[key], _active[key], key


# Fail fast at container start rather than on the first request, so the health
# endpoint only reports ok when the default model pair is actually usable.
_DEFAULT_PREDICTOR, _DEFAULT_RECO, _ = _predictor(DEFAULT_DET, DEFAULT_RECO, True)


def _bbox(geometry) -> list[int] | None:
    """docTR returns two points for straight pages and four otherwise."""
    try:
        points = np.asarray(geometry, dtype=float).reshape(-1, 2)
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
    det_arch = str(options.get("det_arch") or DEFAULT_DET)
    reco_arch = str(options.get("reco_arch") or DEFAULT_RECO)
    straight = bool(options.get("assume_straight_pages", True))
    predictor, used_reco, _ = _predictor(det_arch, reco_arch, straight)

    image = np.array(Image.open(image_path).convert("RGB"))
    result = predictor([image])

    lines: list[Line] = []
    for page_number, page in enumerate(result.pages, start=1):
        height, width = page.dimensions
        for block in page.blocks:
            for line in block.lines:
                words = [word for word in line.words if (word.value or "").strip()]
                if not words:
                    continue
                text = " ".join(word.value.strip() for word in words)
                boxes = [box for box in (_bbox(word.geometry) for word in words) if box]
                bbox = None
                if boxes:
                    bbox = [
                        min(box[0] for box in boxes),
                        min(box[1] for box in boxes),
                        max(box[2] for box in boxes),
                        max(box[3] for box in boxes),
                    ]
                confidences = [
                    float(word.confidence) for word in words if word.confidence is not None
                ]
                lines.append(
                    Line(
                        text=text,
                        bbox=bbox,
                        confidence=round(sum(confidences) / len(confidences), 4) if confidences else None,
                        page=page_number,
                    )
                )

    return EngineResult(
        lines=lines,
        meta={
            "det_arch": det_arch,
            "reco_arch": used_reco,
            "assume_straight_pages": straight,
            "dimensions": [int(width), int(height)],
            "lines": len(lines),
        },
    )


app = create_engine_app(
    engine="doctr",
    version=_version(),
    model=f"det={DEFAULT_DET} reco={_DEFAULT_RECO}",
    run_ocr=run_ocr,
)
