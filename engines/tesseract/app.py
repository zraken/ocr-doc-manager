"""Tesseract 5 adapter.

Uses the accuracy-oriented `tessdata_best` English model, cached under
/models/tessdata so it survives container restarts. Page segmentation mode and
OEM are configurable per request, which lets callers test PSM variants
without rebuilding the image.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import httpx
import pytesseract
from PIL import Image

from ocrbench_engine import EngineResult, Line, create_engine_app

TESSDATA_DIR = Path(os.environ.get("TESSDATA_PREFIX", "/models/tessdata"))
BEST_ENG_URL = "https://github.com/tesseract-ocr/tessdata_best/raw/main/eng.traineddata"


def _version() -> str:
    try:
        output = subprocess.run(
            ["tesseract", "--version"], capture_output=True, text=True, timeout=10
        ).stdout
        first = output.splitlines()[0] if output else "tesseract"
        return first.replace("tesseract ", "").strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def _ensure_best_model() -> str:
    TESSDATA_DIR.mkdir(parents=True, exist_ok=True)
    target = TESSDATA_DIR / "eng.traineddata"
    if not target.is_file() or target.stat().st_size < 1_000_000:
        with httpx.stream("GET", BEST_ENG_URL, follow_redirects=True, timeout=120) as response:
            response.raise_for_status()
            with target.open("wb") as handle:
                for chunk in response.iter_bytes(1 << 20):
                    handle.write(chunk)
    return str(target)


VERSION = _version()
MODEL_PATH = _ensure_best_model()
# tessdata_best is a single-language model; TESSDATA_PREFIX points at the cache.
os.environ["TESSDATA_PREFIX"] = str(TESSDATA_DIR)
MODEL_NAME = "tessdata_best/eng.traineddata"


def run_ocr(image_path: str, options: dict) -> EngineResult:
    if not Path(image_path).is_file():
        raise FileNotFoundError(image_path)
    psm_value = options.get("psm", 6)
    if isinstance(psm_value, (list, tuple)):
        psm_value = psm_value[0]
    psm = int(psm_value)
    oem = int(options.get("oem", 1))
    config = f"--oem {oem} --psm {psm} -l eng --tessdata-dir {TESSDATA_DIR}"

    image = Image.open(image_path)
    data = pytesseract.image_to_data(
        image, config=config, output_type=pytesseract.Output.DICT
    )

    grouped: dict[tuple[int, int, int], list[int]] = {}
    for index, word in enumerate(data["text"]):
        if not (word or "").strip():
            continue
        confidence = float(data["conf"][index])
        if confidence < 0:
            continue
        key = (data["page_num"][index], data["block_num"][index], data["par_num"][index] * 10000 + data["line_num"][index])
        grouped.setdefault(key, []).append(index)

    lines: list[Line] = []
    for key in sorted(grouped):
        indexes = grouped[key]
        words = [data["text"][i].strip() for i in indexes]
        left = min(data["left"][i] for i in indexes)
        top = min(data["top"][i] for i in indexes)
        right = max(data["left"][i] + data["width"][i] for i in indexes)
        bottom = max(data["top"][i] + data["height"][i] for i in indexes)
        confidences = [float(data["conf"][i]) for i in indexes if float(data["conf"][i]) >= 0]
        lines.append(
            Line(
                text=" ".join(words),
                bbox=[int(left), int(top), int(right), int(bottom)],
                confidence=round(sum(confidences) / len(confidences), 2) if confidences else None,
                page=int(data["page_num"][indexes[0]]),
            )
        )

    return EngineResult(
        lines=lines,
        meta={"psm": psm, "oem": oem, "words": sum(len(v) for v in grouped.values())},
    )


app = create_engine_app(
    engine="tesseract",
    version=VERSION,
    model=MODEL_NAME,
    run_ocr=run_ocr,
)
