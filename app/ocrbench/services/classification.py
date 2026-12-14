"""Rule-based document classification from OCR text.

Signals are keyword weighted and deliberately transparent: the score is the
fraction of matched signal weight, and the matched terms are returned so the UI
can show *why* a document landed in a category. A human can always override the
category in metadata; classification never touches verified documents.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# category -> (weight, [patterns]). Order matters only for tie-breaking.
SIGNALS: dict[str, tuple[float, list[str]]] = {
    # Rental car first: rental agreements contain vehicle/odometer vocabulary
    # that would otherwise tie with vehicle_report, and the specific rental
    # signals should win that tie.
    "rental_car": (1.0, [
        r"\brental agreement\b", r"\brental car\b", r"\bvehicle class\b", r"\bfuel level\b",
        r"\bodometer (?:out|in)\b", r"\bconcession fee\b", r"\brental period\b", r"\bmiles driven\b",
        r"\badditional driver\b", r"\b(?:hertz|avis|enterprise|alamo|thrifty)\b",
    ]),
    "vehicle_report": (1.0, [
        r"\bodometer\b", r"\bvehicle\b", r"\blicen[cs]e plate\b", r"\bwork performed\b",
        r"\blabor charges?\b", r"\bparts charges?\b", r"\bservice (?:date|cost|advi[cs]or)\b",
        r"\bmechanic\b", r"\bvin\b",
    ]),
    "utility_bill": (1.0, [
        r"\belectric(?:ity)?\b", r"\bwater bill\b", r"\bgas bill\b", r"\butility\b",
        r"\bkwh\b", r"\btariff\b", r"\bmeter reading\b", r"\baccount (?:no|number)\b.*\b(?:usage|billing)\b",
        r"\bbilling period\b",
    ]),
    "shipping": (1.0, [
        r"\btracking (?:number|no\.?|id)\b", r"\btracking\s*/\s*reference\b", r"\bwaybill\b", r"\bparcel\b", r"\bcourier\b",
        r"\bshipment\b", r"\bconsignment\b", r"\bdelivered to\b", r"\bdrop-off\b", r"\btotal packages\b",
        r"\bestimated pickup\b", r"\bpackage receipt\b", r"track\w*\s*(?:n[uj]mbers?|#)", r"\busps\b|usps",
        r"priority mai\w*", r"postal service",
    ]),
    "home_repair": (1.0, [
        r"\bplumb(?:er|ing)\b", r"\belectrician\b", r"\brepair (?:estimate|invoice|quotation)\b",
        r"\bwork order\b", r"\bon-?site (?:visit|repair)\b", r"\bcall[- ]?out\b",
    ]),
    "gas": (1.0, [
        r"\bfuel total\b", r"price\s*/\s*gal", r"\bpump\s*#", r"\d+\.\d{3}\s*g\b",
        r"\bgallons?\b", r"\bunleaded\b", r"\bdiesel\b", r"\bgas station\b", r"pay at the pump",
    ]),
    "hotel": (1.0, [
        r"\bhotel\b", r"\bmotel\b", r"\bcheck[- ]?in\b", r"\bcheck[- ]?out\b",
        r"\broom (?:rate|number|night)\b", r"\bfolio\b", r"\bguest name\b",
        r"\bresort fee\b", r"\boccupancy tax\b", r"\broom service\b",
    ]),
    "warranty_manual": (1.0, [
        r"\bwarranty\b", r"\bus(?:er|'s|ers') manual\b", r"\bowner'?s manual\b",
        r"\bterms of warranty\b", r"\bmodel (?:no|number)\b.*\bmanual\b",
    ]),
    "invoice": (1.0, [
        r"\binvoice (?:no|number|#)\b", r"\bbill to\b", r"\bpayment due\b", r"\bdue date\b",
        r"\binvoice\b", r"\bamount due\b",
    ]),
    "receipt": (0.7, [
        r"\btotal\b", r"\bcashier\b", r"\bchange\b", r"\bthank you\b", r"\bsubtotal\b", r"\btendered\b",
    ]),
}

# Decisive signals: a single one settles the category. Counting alone would
# strand a USPS receipt at 0.33 because its header OCRs as "TRACKING NJMBERS"
# and only one textbook phrase survives intact.
STRONG_SIGNALS: dict[str, list[str]] = {
    "shipping": [r"track\w*\s*(?:numbers?|n[uj]mbers?|no\.?|id|#|reference)", r"\bwaybill\b", r"\bconsignment\b"],
    "invoice": [r"\binvoice\s*(?:no\.?|number|#)\b"],
    "vehicle_report": [r"\bodometer\b"],
    "utility_bill": [r"\bkwh\b", r"\bmeter reading\b", r"\bbilling period\b"],
    "warranty_manual": [r"\bwarranty\b", r"\bowner'?s manual\b"],
    "gas": [r"\bfuel total\b", r"price\s*/\s*gal", r"\bpump\s*#"],
    "hotel": [r"\bfolio\b", r"\bguest name\b", r"\broom rate\b", r"\bresort fee\b", r"\boccupancy tax\b"],
    "rental_car": [r"\brental (?:agreement|car)\b", r"\bvehicle class\b", r"\bfuel level\b"],
}


@dataclass
class Classification:
    category: str
    score: float
    signals: list[str]

    def as_dict(self) -> dict:
        return {"category": self.category, "score": round(self.score, 3), "signals": self.signals}


def classify_text(text: str) -> Classification:
    lowered = (text or "").casefold()
    best_category, best_score, best_signals = "receipt", 0.0, []
    for category, (weight, patterns) in SIGNALS.items():
        matched = [p.strip(r"\b") for p in patterns if re.search(p, lowered)]
        if not matched:
            continue
        score = weight * min(1.0, len(matched) / 3.0)
        if any(re.search(p, lowered) for p in STRONG_SIGNALS.get(category, [])):
            score = max(score, 0.9)
        if score > best_score:
            best_category, best_score, best_signals = category, score, matched
    # A receipt with only generic retail words is the safe fallback.
    return Classification(category=best_category, score=round(best_score, 3), signals=best_signals)
