"""Amount parsing and keyword-anchored extraction helpers.

Shared by the rules extractor (`services/extraction.py`). The keyword
approach is deliberately identical for every OCR engine: find a line carrying
the field label and take its last amount, so a field means the same thing
regardless of which engine produced the text. Raw OCR is never modified.
"""

from __future__ import annotations

import re

CURRENCY = re.compile(r"[¥$€£₩]")
# Prices with 2 or 3 decimals: MYR receipts and many Asian formats use 3.
PRICE = re.compile(r"\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2,3})|\d+[.,]\d{2,3}")


def parse_amount(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        items = [str(item).strip() for item in value if str(item).strip()]
        if not items or len(set(items)) != 1:
            return None
        value = items[0]
    text = str(value).strip().replace(" ", "")
    text = CURRENCY.sub("", text)
    negative = text.startswith("-") or (text.startswith("(") and text.endswith(")"))
    text = text.strip("()")
    text = text.lstrip("-")
    if not text:
        return None
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        parts = text.split(",")
        text = "".join(parts) if len(parts[-1]) == 3 else text.replace(",", ".")
    try:
        amount = float(text)
    except ValueError:
        return None
    return -amount if negative else amount


KEYWORDS = {
    "total": [r"\btotal\b", r"\bamount\s+due\b", r"\bgrand\s+total\b", r"\btotal\s+amount\b"],
    "subtotal": [r"\bsub\s*-?\s*total\b", r"\bsubtotal\b"],
    "discount": [r"\bdiscount\b"],
    "tax": [r"\btax\b", r"\bgst\b", r"\bvat\b", r"\bservice\s+tax\b"],
}


def extract_amount(text: str, field: str) -> float | None:
    """Last amount on the last line carrying the field's keyword."""
    patterns = KEYWORDS.get(field)
    if not patterns:
        return None
    best = None
    for line in (text or "").splitlines():
        lowered = line.casefold()
        if not any(re.search(pattern, lowered) for pattern in patterns):
            continue
        amounts = PRICE.findall(line)
        if amounts:
            best = parse_amount(amounts[-1])
    return best
