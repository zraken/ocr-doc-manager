"""Structured field extraction from OCR output.

`Extractor` is the seam for alternative implementations: a future LLM
extractor implements the same protocol and is selected by name from
`config/processing.yaml`, without touching the pipeline, routes or storage.
Raw OCR text is never modified by extraction.

The rules extractor is intentionally conservative. It reuses the shared
keyword-anchored amount extraction (`metrics.extract_amount`) so a field means
the same thing regardless of engine, and it only fills fields it can
anchor to a printed label or a recognizable pattern.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

from .. import metrics as metrics_mod
from ..fields import FIELD_KEYS

DATE_PATTERNS = [
    r"\b\d{4}-\d{2}-\d{2}\b",
    r"\b\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}\b",
    r"\b\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{4}\b",
]
INVOICE_NUMBER = re.compile(
    r"(?:invoice|inv\.?|receipt|order)\s*(?:no\.?|number|id|#)\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-/]{2,})"
    r"|(?:invoice|inv\.?|receipt|order)\s*[:#]\s*([A-Za-z0-9][A-Za-z0-9\-/]{2,})",
    re.IGNORECASE,
)
TRACKING = re.compile(r"\b(?:tracking|waybill|consignment)\s*(?:number|no\.?|id)?\s*[:#]?\s*([A-Za-z0-9]{8,})", re.IGNORECASE)
SPACED_DIGITS = re.compile(r"\b\d{4}(?:\s\d{4}){3,}(?:\s\d{1,4})?\b")


def _extract_tracking(text: str) -> str | None:
    """Best-effort tracking number from messy OCR.

    Tries, in order: a clean labelled token; a spaced digit-group number near a
    TRACKING label (USPS prints "9505 5158 8650 ..." and OCR may misread the
    label itself, e.g. "TRACKING NJMBERS"); any spaced digit sequence; and a
    long contiguous token near a TRACKING label (UPS/FedEx style).
    """
    match = TRACKING.search(text or "")
    if match:
        return match.group(1).strip()

    def spaced_digits(fragment: str) -> str | None:
        found = SPACED_DIGITS.search(fragment)
        if not found:
            return None
        digits = re.sub(r"\D", "", found.group(0))
        return digits if 12 <= len(digits) <= 30 else None

    upper = (text or "").upper()
    label = re.search(r"TRACK\w*", upper)
    if label:
        window = upper[label.start(): label.start() + 400]
        digits = spaced_digits(window)
        if digits:
            return digits
        token = re.search(r"\b[A-Z0-9]{12,}\b", window)
        if token:
            return token.group(0).strip()

    # Bare tracking lines: carriers often print only the number under the
    # service name (FedEx Ground / 792886015191) with no TRACKING label in the
    # OCR at all. Gated on shipping context so a receipt barcode or member
    # number on a non-shipping document is never promoted to a tracking number.
    if re.search(r"fedex|\bups\b|usps|dhl|ontrac|waybill|courier|tracking|shipment|parcel", text or "", re.IGNORECASE):
        skip_labels = r"\b(receipt|invoice|order|transaction|account|aid|approval|member|card|zip|phone|tel)\b"
        for raw_line in (text or "").splitlines():
            line = raw_line.strip()
            if not line or re.search(skip_labels, line, re.IGNORECASE):
                continue
            compact = re.sub(r"\s+", "", line)
            if re.fullmatch(r"1Z[A-Z0-9]{16}", compact):
                return compact
            if re.fullmatch(r"\d{12,22}", compact):
                return compact

    return spaced_digits(upper)
ODOMETER = re.compile(r"\bodometer\s*(?:reading|km|mi)?\s*[:#]?\s*([\d,]{2,})", re.IGNORECASE)
CURRENCY_CODE = re.compile(r"\b(USD|EUR|GBP|MYR|SGD|INR|JPY|AUD|CAD)\b")
CURRENCY_SYMBOL = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR", "RM": "MYR"}


@dataclass
class Extraction:
    fields: dict = field(default_factory=dict)
    line_items: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"fields": self.fields, "line_items": self.line_items}


class Extractor(Protocol):
    name: str

    def extract(self, text: str, blocks: list[dict] | None = None) -> Extraction:
        ...


def _first_date(text: str) -> str | None:
    """Earliest date in the document, across all supported formats."""
    best = None
    for pattern in DATE_PATTERNS:
        match = re.search(pattern, text or "", re.IGNORECASE)
        if match and (best is None or match.start() < best[0]):
            best = (match.start(), match.group(0))
    return best[1] if best else None


_GENERIC_HEADERS = {
    "drop-off", "drop off", "package", "receipt", "invoice", "packing slip",
    "delivery receipt", "shipping label", "proof of delivery",
}


def _vendor_name(text: str) -> str | None:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    for index, raw in enumerate(lines):
        candidate = raw.strip(" .-•*")
        if len(candidate) < 3 or len(candidate) > 60:
            continue
        welcome = re.match(r"welcome to\s+(.+)$", candidate, re.IGNORECASE)
        if welcome:
            return welcome.group(1).strip(" .-•*")
        if candidate.upper() in {"UNITED STATES", "UNITED STATES OF AMERICA"}:
            following = lines[index + 1] if index + 1 < len(lines) else ""
            if re.search(r"postal service", following, re.IGNORECASE):
                return f"{candidate} {following.strip(' .-•*')}"
            return candidate
        lowered = candidate.casefold()
        if lowered in _GENERIC_HEADERS or candidate.endswith(":"):
            continue
        if lowered.startswith(("this is not", "please ", "save for your records")):
            continue
        if re.match(r"^(receipt|invoice|order|tracking|drop-off|estimated|total packages?)\b", lowered):
            continue
        if metrics_mod.PRICE.search(candidate) and not re.search(r"[A-Za-z]{3,}", candidate):
            continue
        if re.fullmatch(r"[\d\s./:#-]+", candidate):
            continue
        return candidate
    return None


def _extract_address(text: str) -> str | None:
    """Conservative address block detection from OCR lines.

    Anchors on a street-like line (numbered road, PO Box, or a Malay road name
    such as Jalan) and optionally absorbs a preceding store-location line
    ("Cranberry #328") and following city/postcode or suite lines. Anything
    else (member numbers, labels, totals) is left alone.
    """
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    street_suffix = (
        r"(?:street|st|avenue|ave|road|rd|drive|dr|lane|ln|boulevard|blvd|way|court|ct|place|pl|"
        r"highway|hwy|parkway|pkwy|trail|trl|jalan|lebuhraya|persiaran|lorong)"
    )
    street_re = re.compile(rf"^\d{{1,6}}\s+\S.*\b{street_suffix}\b\.?", re.IGNORECASE)
    city_res = [
        re.compile(r",\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?\s*$"),          # City, PA 16066
        re.compile(r"^[A-Z][A-Za-z .'-]+\s+[A-Z]{2}\s+\d{5}(?:-\d{4})?$"),  # Orlando FL 32827
        re.compile(r"^[A-Z][A-Za-z .'-]+,\s*[A-Z]{2}$"),              # ORLANDO, FL (zip on next line)
        re.compile(r"^\d{5}(?:-\d{4})?$"),                            # 32827
        re.compile(r"^\d{5}\s+[A-Z][A-Za-z ]+$"),                      # 81750 MASAI JOHOR
        re.compile(r",\s*\d{5}\b"),                                    # ... , 50450 ...
    ]
    suite_re = re.compile(r"^(?:suite|ste\.?|unit|apt\.?|#)\b", re.IGNORECASE)

    def following_city(index: int) -> bool:
        if index >= len(lines):
            return False
        return bool(suite_re.match(lines[index])) or any(p.search(lines[index]) for p in city_res)

    street_idx = next((i for i, line in enumerate(lines) if street_re.match(line)), None)
    if street_idx is None:
        street_idx = next(
            (i for i, line in enumerate(lines) if re.search(r"\b(?:jalan|lebuhraya|persiaran|lorong|p\.?\s*o\.?\s*box)\b", line, re.IGNORECASE) and any(ch.isdigit() for ch in line)),
            None,
        )
    if street_idx is None:
        return None

    parts = []
    if street_idx > 0:
        prev = lines[street_idx - 1]
        if re.search(r"#\s*\d+\s*$", prev) and len(prev) <= 40:
            parts.append(prev)
    parts.append(lines[street_idx])
    idx = street_idx + 1
    taken = 0
    while following_city(idx) and taken < 2:
        parts.append(lines[idx])
        idx += 1
        taken += 1
    return ", ".join(parts)


_LABEL_ONLY = re.compile(r"^\*{0,4}\s*(subtotal|tax|total|discount)\s*[:\*]*\s*\.?$", re.IGNORECASE)


def _label_amounts(text: str) -> dict[str, float]:
    """Amounts printed on the line below their label (SUBTOTAL / 202.95)."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    found: dict[str, float] = {}
    for idx, line in enumerate(lines[:-1]):
        match = _LABEL_ONLY.match(line)
        if not match:
            continue
        key = match.group(1).casefold()
        if key in found:
            continue
        amount_match = metrics_mod.PRICE.fullmatch(lines[idx + 1].replace("$", "").strip())
        if amount_match:
            value = metrics_mod.parse_amount(amount_match.group(0))
            if value is not None:
                found[key] = value
    return found


def _date_after_label(text: str, label_pattern: str) -> str | None:
    match = re.search(label_pattern, text or "", re.IGNORECASE)
    if not match:
        return None
    return _first_date(text[match.end(): match.end() + 80])


def _line_rest(text: str, label_pattern: str) -> str | None:
    match = re.search(label_pattern + r"\s*[:#]?\s*(.+)", text or "", re.IGNORECASE)
    if not match:
        return None
    value = match.group(1).strip(" .-•*")
    return value if 2 <= len(value) <= 60 else None


def _category_fields(text: str, fields: dict) -> None:
    """Category-specific labelled fields. Mutates `fields` in place."""
    lowered = (text or "").casefold()

    match = re.search(r"account\s*(?:no\.?|number|num\.?|#)\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-]{3,})", text or "", re.IGNORECASE)
    if match:
        fields.setdefault("account_number", match.group(1).strip())
    match = re.search(r"meter\s*reading\s*[:#]?\s*([\d,]{2,})", text or "", re.IGNORECASE)
    if match:
        fields.setdefault("meter_reading", match.group(1).strip())
    match = re.search(r"([\d,]+(?:\.\d+)?)\s*kwh\b", text or "", re.IGNORECASE)
    if match:
        fields.setdefault("usage_kwh", match.group(1).replace(",", ""))
    billing = _line_rest(text, r"billing period")
    if billing:
        fields.setdefault("billing_period", billing)

    carrier_match = re.search(r"\b(fedex|ups|usps|dhl|ontrac)\b|united states\s+postal service", text or "", re.IGNORECASE)
    if carrier_match:
        fields.setdefault("carrier", carrier_match.group(0).strip())
    recipient = _line_rest(text, r"(?:ship to|recipient|deliver to)")
    if recipient:
        fields.setdefault("recipient", recipient)
    if ("carrier" in fields or "tracking_number" in fields) and "document_date" in fields:
        fields.setdefault("shipment_date", fields["document_date"])

    # Fuel / gas station receipts.
    if re.search(r"fuel total|price\s*/\s*gal|pump\s*#", lowered):
        match = re.search(r"(\d+\.\d{3})\s*g\b|(\d+(?:\.\d+)?)\s*gallons?\b", text or "", re.IGNORECASE)
        if match:
            fields.setdefault("fuel_gallons", match.group(1) or match.group(2))
        label = re.search(r"price\s*/\s*gal", text or "", re.IGNORECASE)
        if label:
            amount = re.search(r"\$?\s*(\d+[.,]\d{2,3})", text[label.end(): label.end() + 40])
            if amount:
                fields.setdefault("price_per_gallon", amount.group(1))
        match = re.search(r"pump\s*#\s*(\d+)", text or "", re.IGNORECASE)
        if match:
            fields.setdefault("pump_number", match.group(1))

    # Hotel folios.
    if re.search(r"\bhotel\b|\bmotel\b|\bfolio\b|check[- ]?in|guest name", lowered):
        guest = _line_rest(text, r"guest(?:\s+name)?")
        if guest:
            fields.setdefault("guest_name", guest)
        match = re.search(r"room\s*(?:number|no\.?|#)\s*[:#]?\s*([A-Za-z0-9\-]{1,8})", text or "", re.IGNORECASE)
        if match:
            fields.setdefault("room_number", match.group(1).strip())
        for key, label in (("check_in_date", r"check[- ]?in(?:\s+date)?"), ("check_out_date", r"check[- ]?out(?:\s+date)?")):
            value = _date_after_label(text, label)
            if value:
                fields.setdefault(key, value)

    # Rental car agreements.
    if re.search(r"rental (?:agreement|car)|vehicle class|concession fee", lowered):
        vehicle_class = _line_rest(text, r"vehicle class")
        if vehicle_class:
            fields.setdefault("vehicle_class", vehicle_class)
        match = re.search(r"odometer\s*(?:out|in)\s*[:#]?\s*([\d,]{2,})", text or "", re.IGNORECASE)
        if match:
            fields.setdefault("odometer_reading", match.group(1).strip())
        for key, label in (("pickup_date", r"pickup date|pick-up date"), ("return_date", r"return date")):
            value = _date_after_label(text, label)
            if value:
                fields.setdefault(key, value)
        location = _line_rest(text, r"(?:pickup|return|renting)?\s*location")
        if location:
            fields.setdefault("rental_location", location)

    # Vehicle service records.
    if re.search(r"work performed|labor charges|parts charges", lowered):
        for key, label in (("labor_charges", r"labor charges?"), ("parts_charges", r"parts charges?")):
            match = re.search(label + r"\s*[:#]?\s*\$?\s*(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2})|\d+[.,]\d{2})", text or "", re.IGNORECASE)
            if match:
                fields.setdefault(key, match.group(1))
        if "total" in fields:
            fields.setdefault("service_cost", fields["total"])
    vehicle_match = re.search(r"(?m)^\s*vehicle\s*[:#]\s*(.+)$", text or "", re.IGNORECASE)
    vehicle = vehicle_match.group(1).strip(" .-•*") if vehicle_match else None
    if vehicle and vehicle.casefold().startswith(("class", "type", "registration")):
        vehicle = None
    if vehicle and re.search(r"work performed|odometer|service (?:date|cost|advi[cs]or)", lowered):
        fields.setdefault("vehicle", vehicle)
    work_lines = []
    collecting = False
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        start = re.match(r"work performed\s*[:#]?\s*(.*)$", line, re.IGNORECASE)
        if start:
            collecting = True
            if start.group(1).strip():
                work_lines.append(start.group(1).strip())
            continue
        if collecting:
            if not line or re.search(r"\b(total|subtotal|tax|parts|labor|odometer)\b", line, re.IGNORECASE) or metrics_mod.PRICE.fullmatch(line.replace("$", "").strip()):
                break
            work_lines.append(line)
    if work_lines:
        fields.setdefault("work_performed", " ".join(work_lines)[:500])


def _line_items(text: str) -> list[dict]:
    lines = (text or "").splitlines()
    items: list[dict] = []
    used: set[int] = set()

    def quantity_in(line: str) -> str:
        qty = re.search(r"(\d+(?:\.\d+)?)\s*[x×]\b", line, re.IGNORECASE) or re.search(
            r"[x×]\s*(\d+(?:\.\d+)?)\b", line, re.IGNORECASE
        )
        return qty.group(1) if qty else ""

    # Pass 1: description and amount on the same line (US receipts).
    for index, line in enumerate(lines):
        amounts = metrics_mod.PRICE.findall(line)
        if not amounts:
            continue
        raw_description = line[: line.find(amounts[0])]
        if re.search(r"\b(total|subtotal|tax|change|balance|payment due|amount|up to|insurance|call)\b", raw_description, re.IGNORECASE):
            continue
        # Phone-number fragments ("1.800.GoFedEx") look like 3-decimal amounts.
        first = amounts[0]
        pos = line.find(first)
        if pos >= 0 and pos + len(first) + 1 < len(line) and line[pos + len(first)] == "." and line[pos + len(first) + 1].isalpha():
            continue
        description = raw_description.strip(" .-:")
        if description.strip(" $").casefold() in {"usd", "eur", "gbp", "myr", "$"}:
            continue
        description = re.sub(r"\s*\d+\s*[x×]\s*$", "", description)
        description = re.sub(r"\s*[x×]\s*\d+\s*$", "", description)
        description = re.sub(r"\s*[x×]\s*$", "", description).strip(" .-:")
        if len(description) < 2:
            continue
        used.add(index)
        items.append(
            {
                "description": description,
                "quantity": quantity_in(line),
                "unit_price": "",
                "extended_price": amounts[-1],
            }
        )

    # Pass 2: columnar receipts print description, quantity, unit price and
    # extended price on separate lines (columnar receipts). A text line followed by
    # amount-only lines is one item; the last amount is the extended price.
    for index, line in enumerate(lines):
        if index in used or metrics_mod.PRICE.search(line):
            continue
        description = line.strip(" .-:")
        if len(description) < 3 or _LABEL_ONLY.match(description):
            continue
        if re.search(r"\b(total|subtotal|tax|change|balance|payment due|amount|up to|insurance|call)\b", description, re.IGNORECASE):
            continue
        # Require a multi-token or coded description so a lone payment brand
        # ("Visa") above its amount line is not promoted to a line item.
        if " " not in description and not any(ch.isdigit() for ch in description):
            continue
        amounts: list[str] = []
        quantity = ""
        end = index
        for ahead in range(index + 1, min(index + 4, len(lines))):
            stripped = lines[ahead].strip().replace("$", "").strip()
            amount_match = metrics_mod.PRICE.fullmatch(stripped)
            if amount_match:
                amounts.append(amount_match.group(0))
                end = ahead
            elif re.fullmatch(r"\d+(?:\.\d+)?", stripped) and not amounts:
                quantity = quantity or stripped
                end = ahead
            else:
                break
        if not amounts:
            continue
        used.update(range(index, end + 1))
        items.append(
            {
                "description": description,
                "quantity": quantity,
                "unit_price": amounts[0] if len(amounts) > 1 else "",
                "extended_price": amounts[-1],
            }
        )
    return items[:100]


class RulesExtractor:
    name = "rules"

    def extract(self, text: str, blocks: list[dict] | None = None) -> Extraction:
        fields: dict[str, str] = {}

        vendor = _vendor_name(text)
        if vendor:
            fields["vendor_name"] = vendor

        date = _first_date(text)
        if date:
            fields["document_date"] = date

        address = _extract_address(text)
        if address:
            fields["address"] = address

        labelled = _label_amounts(text)
        for key in ("subtotal", "tax", "discount", "total"):
            amount = labelled.get(key)
            if amount is None:
                amount = metrics_mod.extract_amount(text, key)
            if amount is not None:
                fields[key] = f"{amount:.2f}"

        if "total" not in fields:
            match = re.search(r"\bamount\s*[:#]?\s*\$?\s*(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2})|\d+[.,]\d{2})", text or "", re.IGNORECASE)
            if match:
                fields["total"] = match.group(1)

        match = INVOICE_NUMBER.search(text or "")
        if match:
            number = (match.group(1) or match.group(2) or "").strip()
            # A document number must contain a digit; this rejects sentence
            # fragments such as "THIS RECEIPT LISTS EACH PACKAGE".
            if any(ch.isdigit() for ch in number):
                fields["document_number"] = number
                fields["invoice_number"] = number

        tracking = _extract_tracking(text)
        if tracking:
            fields["tracking_number"] = tracking

        match = ODOMETER.search(text or "")
        if match:
            fields.setdefault("odometer_reading", match.group(1).strip())

        _category_fields(text, fields)

        code = CURRENCY_CODE.search(text or "")
        if code:
            fields["currency"] = code.group(1)
        elif re.search(r"\bRM\b", text or ""):
            fields["currency"] = "MYR"
        else:
            for symbol, currency in CURRENCY_SYMBOL.items():
                if symbol == "RM":
                    continue
                if symbol in (text or ""):
                    fields["currency"] = currency
                    break

        fields = {k: v for k, v in fields.items() if k in FIELD_KEYS or k == "invoice_number"}
        return Extraction(fields=fields, line_items=_line_items(text))


EXTRACTORS: dict[str, type[Extractor]] = {"rules": RulesExtractor}


def get_extractor(name: str = "rules") -> Extractor:
    cls = EXTRACTORS.get(name) or RulesExtractor
    return cls()
