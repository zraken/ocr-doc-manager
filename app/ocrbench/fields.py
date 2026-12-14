"""Field definitions and per-category applicability.

A field is captured for a document only when the category calls for it. Anything
printed but unreadable is recorded in `illegible_fields`, which is deliberately
different from a field that is simply absent from the document.
"""

from __future__ import annotations

CATEGORIES: list[dict] = [
    {"key": "receipt", "label": "Retail receipt", "target": 40},
    {"key": "invoice", "label": "Invoice", "target": 30},
    {"key": "vehicle_report", "label": "Vehicle repair/service report", "target": 25},
    {"key": "shipping", "label": "Shipping/package receipt", "target": 20},
    {"key": "utility_bill", "label": "Utility bill/statement", "target": 20},
    {"key": "warranty_manual", "label": "Warranty/manual", "target": 15},
    {"key": "home_repair", "label": "Home repair document", "target": 15},
    {"key": "gas", "label": "Gas / fuel receipt", "target": 20},
    {"key": "hotel", "label": "Hotel receipt", "target": 15},
    {"key": "rental_car", "label": "Rental car receipt", "target": 15},
    {"key": "difficult_scan", "label": "Difficult/poor-quality scan", "target": 15},
]

CATEGORY_KEYS = [c["key"] for c in CATEGORIES]
CATEGORY_LABELS = {c["key"]: c["label"] for c in CATEGORIES}
CATEGORY_TARGETS = {c["key"]: c["target"] for c in CATEGORIES}

FIELDS: list[dict] = [
    # General
    {"key": "vendor_name", "label": "Vendor / company", "group": "General", "type": "text"},
    {"key": "document_date", "label": "Document date", "group": "General", "type": "text", "placeholder": "YYYY-MM-DD"},
    {"key": "document_number", "label": "Document number", "group": "General", "type": "text"},
    {"key": "address", "label": "Address", "group": "General", "type": "textarea"},
    {"key": "currency", "label": "Currency", "group": "General", "type": "text", "placeholder": "USD"},
    # Financial
    {"key": "subtotal", "label": "Subtotal", "group": "Financial", "type": "text"},
    {"key": "tax", "label": "Tax", "group": "Financial", "type": "text"},
    {"key": "discount", "label": "Discount", "group": "Financial", "type": "text"},
    {"key": "total", "label": "Total", "group": "Financial", "type": "text"},
    {"key": "payment_method", "label": "Payment method", "group": "Financial", "type": "text"},
    {"key": "account_number", "label": "Account number", "group": "General", "type": "text"},
    # Fuel
    {"key": "fuel_gallons", "label": "Fuel gallons", "group": "Fuel", "type": "text"},
    {"key": "price_per_gallon", "label": "Price per gallon", "group": "Fuel", "type": "text"},
    {"key": "pump_number", "label": "Pump number", "group": "Fuel", "type": "text"},
    # Hotel stay
    {"key": "guest_name", "label": "Guest name", "group": "Stay", "type": "text"},
    {"key": "room_number", "label": "Room number", "group": "Stay", "type": "text"},
    {"key": "check_in_date", "label": "Check-in date", "group": "Stay", "type": "text"},
    {"key": "check_out_date", "label": "Check-out date", "group": "Stay", "type": "text"},
    # Rental car
    {"key": "vehicle_class", "label": "Vehicle class", "group": "Rental", "type": "text"},
    {"key": "pickup_date", "label": "Pickup date", "group": "Rental", "type": "text"},
    {"key": "return_date", "label": "Return date", "group": "Rental", "type": "text"},
    {"key": "rental_location", "label": "Rental location", "group": "Rental", "type": "text"},
    # Vehicle
    {"key": "vehicle", "label": "Vehicle (make/model/year)", "group": "Vehicle", "type": "text"},
    {"key": "service_date", "label": "Service date", "group": "Vehicle", "type": "text"},
    {"key": "odometer_reading", "label": "Odometer reading", "group": "Vehicle", "type": "text"},
    {"key": "labor_charges", "label": "Labor charges", "group": "Vehicle", "type": "text"},
    {"key": "parts_charges", "label": "Parts charges", "group": "Vehicle", "type": "text"},
    {"key": "service_cost", "label": "Total service cost", "group": "Vehicle", "type": "text"},
    {"key": "work_performed", "label": "Work performed", "group": "Vehicle", "type": "textarea"},
    # Shipping
    {"key": "tracking_number", "label": "Tracking number", "group": "Shipping", "type": "text"},
    {"key": "carrier", "label": "Carrier", "group": "Shipping", "type": "text"},
    {"key": "shipment_date", "label": "Shipment date", "group": "Shipping", "type": "text"},
    {"key": "recipient", "label": "Recipient", "group": "Shipping", "type": "text"},
    {"key": "delivery_address", "label": "Delivery address", "group": "Shipping", "type": "textarea"},
    # Utility
    {"key": "meter_reading", "label": "Meter reading", "group": "Utility", "type": "text"},
    {"key": "usage_kwh", "label": "Usage (kWh)", "group": "Utility", "type": "text"},
    {"key": "billing_period", "label": "Billing period", "group": "Utility", "type": "text"},
]

FIELD_KEYS = [f["key"] for f in FIELDS]
FIELD_GROUPS: dict[str, list[dict]] = {}
for _f in FIELDS:
    FIELD_GROUPS.setdefault(_f["group"], []).append(_f)

GENERAL_GROUP = ["General", "Financial"]
CATEGORY_GROUPS: dict[str, list[str]] = {
    "receipt": GENERAL_GROUP,
    "invoice": GENERAL_GROUP,
    "utility_bill": GENERAL_GROUP + ["Utility"],
    "home_repair": GENERAL_GROUP,
    "gas": GENERAL_GROUP + ["Fuel"],
    "hotel": GENERAL_GROUP + ["Stay"],
    "rental_car": GENERAL_GROUP + ["Rental", "Vehicle"],
    "warranty_manual": GENERAL_GROUP,
    "difficult_scan": GENERAL_GROUP,
    "vehicle_report": ["General", "Financial", "Vehicle"],
    "shipping": ["General", "Shipping"],
}


def fields_for_category(category: str) -> list[dict]:
    groups = CATEGORY_GROUPS.get(category, GENERAL_GROUP)
    return [f for f in FIELDS if f["group"] in groups]


def grouped_fields(category: str) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for field in fields_for_category(category):
        groups.setdefault(field["group"], []).append(field)
    return groups


def line_items_enabled(category: str) -> bool:
    return category in {"receipt", "invoice", "vehicle_report", "home_repair", "gas", "hotel", "rental_car"}


ANNOTATION_STATUSES = ["pending", "draft", "needs_review", "verified"]
