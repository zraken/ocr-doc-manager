from __future__ import annotations

from sqlalchemy import select

from ocrbench.config import get_settings
from ocrbench.models import Annotation, Document, OcrResult
from ocrbench.services.classification import classify_text
from ocrbench.services.extraction import get_extractor
from ocrbench.services.importer import import_bytes
from ocrbench.services.processing import process_document

INVOICE_TEXT = """ACME HARDWARE SDN BHD
No 12, Jalan Ampang, 50450 Kuala Lumpur
INVOICE NO: INV-2024-001
Date: 12/03/2024
Bill To: Bravo Sdn Bhd
Widget x2 20.00
Gadget 5.50
Subtotal 25.50
Tax 1.53
TOTAL 27.03
Payment Due 26/03/2024"""

RECEIPT_TEXT = """99 SPEED MART
LOT 2811, JALAN ANGSA
Klang
03/02/2019 10:00
MILO 2KG 12.90
Subtotal 12.90
Tax 0.77
Total 13.67
Change 6.33
Thank you"""


class FakeClient:
    def __init__(self, text: str):
        self.text = text

    def ocr(self, image_path: str, options: dict | None = None) -> dict:
        lines = [line for line in self.text.splitlines() if line.strip()]
        return {
            "engine": "doctr",
            "engine_version": "1.2.0",
            "model": "det=db_resnet50 reco=parseq",
            "text": self.text,
            "blocks": [{"text": line, "bbox": [0, 0, 100, 20], "confidence": 0.9, "page": 1} for line in lines],
            "processing_ms": 123.0,
        }


def _import(session, png_bytes, name="invoice.png", tags=None):
    result = import_bytes(session, png_bytes, name, "receipt", difficulty_tags=tags)
    session.commit()
    return session.get(Document, result.document_id)


def test_classification_invoice():
    result = classify_text(INVOICE_TEXT)
    assert result.category == "invoice"
    assert result.score >= 0.5


def test_classification_receipt_fallback():
    result = classify_text(RECEIPT_TEXT)
    assert result.category == "receipt"


def test_classification_vehicle_and_utility():
    vehicle = classify_text("Vehicle Service Report\nOdometer Reading 45210 km\nLabor Charges 120.00\nWork Performed oil change")
    assert vehicle.category == "vehicle_report"
    utility = classify_text("Electricity Bill\nBilling Period March\nUsage 250 kWh Tariff 0.50\nMeter Reading 12345")
    assert utility.category == "utility_bill"


DROPOFF_TEXT = """Drop-Off
Package
Receipt: 1 of 1
THIS IS NOT A SHIPPING LABEL. PLEASE SAVE FOR YOUR RECORDS.
DROP-OFF LOCATION:
DROP-OFF DATE/TIME:
THE UPS STORE #1600
Tue 8 Dec 2026 11:49 AM
ESTIMATED PICKUP DATE:
TOTAL PACKAGES:
TRACKING/REFERENCE
1ZY2K0619028222390
THIS RECEIPT LISTS EACH PACKAGE RECEIVED"""


def test_shipping_dropoff_classification_and_extraction():
    result = classify_text(DROPOFF_TEXT)
    assert result.category == "shipping"
    assert result.score >= 0.5

    extraction = get_extractor("rules").extract(DROPOFF_TEXT, [])
    assert extraction.fields["vendor_name"] == "THE UPS STORE #1600"
    assert extraction.fields["tracking_number"] == "1ZY2K0619028222390"
    assert extraction.fields["document_date"] == "8 Dec 2026"
    assert "document_number" not in extraction.fields
    assert "currency" not in extraction.fields


def test_currency_not_guessed_from_substrings():
    extraction = get_extractor("rules").extract("CONFIRMED BOOKING\nTOTAL 10.00", [])
    assert "currency" not in extraction.fields
    extraction_rm = get_extractor("rules").extract("TOTAL RM 10.00", [])
    assert extraction_rm.fields["currency"] == "MYR"


USPS_TEXT = """UNITED STATES
POSTAL SERVICE.
CRANBERRY TOWNSHIP
240 EXECUTIVE DR
CRANBERRY TOWNSHIP, PA 16066-6400
11/04/2026
TRACKING NJMBERS
9505 5158 8650 5308 6299 11
TRACK STATUS BY TEXT MESSAGE
Send tracking number to 28777 (USPS)
Priority Mail
Total $13.90"""


def test_usps_receipt_classifies_shipping_and_extracts_tracking():
    result = classify_text(USPS_TEXT)
    assert result.category == "shipping"
    assert result.score >= 0.5

    extraction = get_extractor("rules").extract(USPS_TEXT, [])
    assert extraction.fields["tracking_number"] == "".join(
        ["9505", "5158", "8650", "5308", "6299", "11"]
    )


def test_single_decisive_signal_classifies_confidently():
    result = classify_text("TRACKING NUMBER: ABC123456789")
    assert result.category == "shipping"
    assert result.score >= 0.9


FEDEX_TEXT = """FedEx.
Office
19095 Perry Hwy
Mars, PA 16046-9403
724.779.1999
November 4, 2026 10:23 AM
Receipt #: BFDK00603970
PACKAGE DROPPED OFF
FedEx Ground
792886015191
Total Packages: 1"""


def test_fedex_bare_tracking_line_extracted():
    extraction = get_extractor("rules").extract(FEDEX_TEXT, [])
    assert extraction.fields["tracking_number"] == "792886015191"
    assert classify_text(FEDEX_TEXT).category == "shipping"


def test_bare_digit_line_without_shipping_context_is_not_tracking():
    text = "CORNER STORE\nMember 111905432752\n036000291452\nTOTAL 12.00"
    extraction = get_extractor("rules").extract(text, [])
    assert "tracking_number" not in extraction.fields


def test_gas_hotel_rental_categories_exist():
    from ocrbench.fields import CATEGORY_KEYS, fields_for_category

    assert {"gas", "hotel", "rental_car"} <= set(CATEGORY_KEYS)
    for key in ("gas", "hotel", "rental_car"):
        field_keys = {f["key"] for f in fields_for_category(key)}
        assert {"vendor_name", "document_date", "total"} <= field_keys


def test_classification_gas_station_receipt():
    text = """Welcome to Shell
Shell 7-Eleven
10505 Jeff Fuqua Blvd
Orlando FL 32827
PUMP# 4
REGULAR
2.051G
PRICE/GAL
$4.129
FUEL TOTAL $ 8.47
TOTAL = $ 8.47
THANK YOU!"""
    result = classify_text(text)
    assert result.category == "gas"
    assert result.score >= 0.5


def test_classification_hotel_folio():
    text = """HILTON GARDEN INN
Guest Name: JOHN SMITH
Room Number: 214
Check In: 11/04/2026
Check Out: 11/06/2026
Room Rate 129.00
Resort Fee 10.00
Occupancy Tax 12.50
Folio Number 8841
Total 301.50"""
    result = classify_text(text)
    assert result.category == "hotel"
    assert result.score >= 0.5


def test_classification_rental_car_beats_vehicle_report():
    text = """HERTZ RENTAL CAR
Rental Agreement No: 778812
Vehicle Class: Intermediate
Odometer Out: 45210
Fuel Level Out: 8/8
Concession Fee 5.00
Total 152.30"""
    result = classify_text(text)
    assert result.category == "rental_car"
    assert result.score >= 0.5


COSTCO_TEXT = """COSTCO
WHOLESALE
Cranberry #328
1050 Cranberry Square Drive
Cranberry Township, PA 16066
SELF-CHECKOUT
Y4 Member 111905432752
5523795 NOOR DATES
8.99
SUBTOTAL
202.95
TAX
9.00
**** TOTAL
211951
AMOUNT: $211.95
A 6.00 % TAX RATE
TOTAL TAX
9.00"""


def test_address_and_label_amounts_from_costco_receipt():
    extraction = get_extractor("rules").extract(COSTCO_TEXT, [])
    assert extraction.fields["vendor_name"] == "COSTCO"
    assert extraction.fields["address"] == "Cranberry #328, 1050 Cranberry Square Drive, Cranberry Township, PA 16066"
    assert extraction.fields["subtotal"] == "202.95"
    assert extraction.fields["tax"] == "9.00"
    assert extraction.fields["total"] == "211.95"


def test_rules_extractor_invoice():
    extraction = get_extractor("rules").extract(INVOICE_TEXT, [])
    assert extraction.fields["vendor_name"] == "ACME HARDWARE SDN BHD"
    assert extraction.fields["document_date"] == "12/03/2024"
    assert extraction.fields["total"] == "27.03"
    assert extraction.fields["subtotal"] == "25.50"
    assert extraction.fields["document_number"] == "INV-2024-001"
    descriptions = {item["description"] for item in extraction.line_items}
    assert "Widget" in descriptions
    assert "Gadget" in descriptions
    assert all("Tax" not in d and d != "Ta" for d in descriptions)
    widget = next(item for item in extraction.line_items if item["description"] == "Widget")
    assert widget["quantity"] == "2"
    assert widget["extended_price"] == "20.00"


def test_processing_end_to_end_with_fake_engine(session, png_bytes):
    document = _import(session, png_bytes, tags=["auto_classify"])
    result = process_document(session, document, client=FakeClient(INVOICE_TEXT), classify=True)

    assert result["status"] == "done"
    assert document.ocr_status == "done"
    assert document.category == "invoice"
    assert document.classification_score >= 0.5

    annotation = max(document.annotations, key=lambda a: a.version)
    assert annotation.status == "draft"
    assert annotation.source == "doctr+rules"
    assert annotation.fields["total"] == "27.03"

    ocr_results = session.scalars(select(OcrResult).where(OcrResult.document_id == document.id)).all()
    assert len(ocr_results) == 1
    assert (get_settings().results_dir / ocr_results[0].raw_output_path).is_file()


def test_processing_never_replaces_verified_annotation(session, png_bytes):
    document = _import(session, png_bytes, name="verified.png")
    session.add(
        Annotation(
            document_id=document.id, version=1, status="verified",
            full_text="ORIGINAL HUMAN TEXT", fields={"total": "1.00"}, source="human",
        )
    )
    document.annotation_status = "verified"
    session.commit()

    result = process_document(session, document, client=FakeClient(RECEIPT_TEXT), classify=True)
    assert result["status"] == "done"
    assert document.annotation_status == "verified"
    assert len(document.annotations) == 1
    assert document.annotations[0].full_text == "ORIGINAL HUMAN TEXT"


def test_failed_ocr_marks_document_failed_without_raising(session, png_bytes):
    class BrokenClient:
        def ocr(self, image_path, options=None):
            raise RuntimeError("engine exploded")

    document = _import(session, png_bytes, name="broken.png")
    result = process_document(session, document, client=BrokenClient())
    assert result["status"] == "failed"
    assert document.ocr_status == "failed"
    assert "engine exploded" in (document.processing_error or "")


def test_library_inbox_and_search_pages(client, session, png_bytes):
    document = _import(session, png_bytes, name="shop-receipt.png", tags=["auto_classify"])
    process_document(session, document, client=FakeClient(RECEIPT_TEXT), classify=True)

    library = client.get("/library")
    assert library.status_code == 200
    assert "shop-receipt.png" in library.text

    search = client.get("/library?q=MILO")
    assert search.status_code == 200
    assert "shop-receipt.png" in search.text

    inbox = client.get("/inbox")
    assert inbox.status_code == 200

    detail = client.get(f"/documents/{document.uid}")
    assert detail.status_code == 200
    assert "MILO 2KG" in detail.text


def test_search_redirect(client):
    response = client.get("/search?q=total", follow_redirects=False)
    assert response.status_code == 302
    assert "/library?q=total" in response.headers["location"]


def test_auto_upload_queues_processing(client, session, png_bytes, monkeypatch):
    import io

    calls = []
    monkeypatch.setattr(
        "ocrbench.routes.dataset.submit_process",
        lambda document_id, engine_name=None, classify=None: calls.append((document_id, engine_name, classify)),
    )
    response = client.post(
        "/dataset/upload",
        files={"files": ("auto-receipt.png", io.BytesIO(png_bytes), "image/png")},
        data={"category": "auto"},
    )
    assert response.status_code == 200
    assert len(calls) == 1
    document_id, engine_name, classify = calls[0]
    assert engine_name == "doctr" and classify is True
    document = session.get(Document, document_id)
    assert document is not None
    assert "auto_classify" in (document.difficulty_tags or [])


def test_explicit_category_upload_does_not_auto_process(client, png_bytes, monkeypatch):
    import io

    calls = []
    monkeypatch.setattr(
        "ocrbench.routes.dataset.submit_process",
        lambda document_id, engine_name=None, classify=None: calls.append(document_id),
    )
    response = client.post(
        "/dataset/upload",
        files={"files": ("manual-receipt.png", io.BytesIO(png_bytes), "image/png")},
        data={"category": "receipt"},
    )
    assert response.status_code == 200
    assert calls == []


def test_vendor_welcome_and_usps():
    assert get_extractor("rules").extract("Welcome to Shell\nSHELL\nTOTAL 1.00", []).fields["vendor_name"] == "Shell"
    usps = get_extractor("rules").extract("UNITED STATES\nPOSTAL SERVICE.\nTOTAL 1.00", [])
    assert usps.fields["vendor_name"] == "UNITED STATES POSTAL SERVICE"


def test_address_without_comma_before_state():
    text = "SHELL\n10505 Jeff Fuqua Blvd\nOrlando FL 32827\nTOTAL 8.47"
    fields = get_extractor("rules").extract(text, []).fields
    assert fields["address"] == "10505 Jeff Fuqua Blvd, Orlando FL 32827"


def test_hotel_category_fields():
    text = """HILTON GARDEN INN
Guest Name: JOHN SMITH
Room Number: 214
Check In: 11/04/2026
Check Out: 11/06/2026
Room Rate 129.00
Total 301.50"""
    fields = get_extractor("rules").extract(text, []).fields
    assert fields["guest_name"] == "JOHN SMITH"
    assert fields["room_number"] == "214"
    assert fields["check_in_date"] == "11/04/2026"
    assert fields["check_out_date"] == "11/06/2026"


def test_rental_category_fields():
    text = """HERTZ RENTAL CAR
Rental Agreement No: 778812
Vehicle Class: Intermediate
Odometer Out: 45210
Pickup Date: 11/04/2026
Return Date: 11/06/2026
Total 152.30"""
    fields = get_extractor("rules").extract(text, []).fields
    assert fields["vehicle_class"] == "Intermediate"
    assert fields["odometer_reading"] == "45210"
    assert fields["pickup_date"] == "11/04/2026"
    assert fields["return_date"] == "11/06/2026"


def test_gas_vehicle_utility_shipping_fields():
    gas = get_extractor("rules").extract("SHELL\nPUMP# 4\nREGULAR 2.051G\nPRICE/GAL $4.129\nFUEL TOTAL $ 8.47", []).fields
    assert gas["fuel_gallons"] == "2.051"
    assert gas["price_per_gallon"] == "4.129"
    assert gas["pump_number"] == "4"

    vehicle = get_extractor("rules").extract(
        "Vehicle: Ford F-150 2021\nWork Performed: oil change and tire rotation\nLabor Charges 80.00\nTotal 80.00",
        [],
    ).fields
    assert vehicle["vehicle"] == "Ford F-150 2021"
    assert vehicle["labor_charges"] == "80.00"
    assert vehicle["service_cost"] == "80.00"
    assert "oil change" in vehicle["work_performed"]

    utility = get_extractor("rules").extract(
        "Electric Company\nAccount Number: 123456789\nBilling Period: March 2026\nUsage 250 kWh\nMeter Reading 12345\nTotal 45.00",
        [],
    ).fields
    assert utility["account_number"] == "123456789"
    assert utility["usage_kwh"] == "250"
    assert utility["meter_reading"] == "12345"

    shipping = get_extractor("rules").extract("UPS\nShip To: Jane Doe\nTracking Number: 1Z12345W1234567890\nTotal 9.99", []).fields
    assert shipping["carrier"] == "UPS"
    assert shipping["recipient"] == "Jane Doe"
    assert shipping["tracking_number"] == "1Z12345W1234567890"


def test_split_line_items_columnar_receipt():
    text = """STORE
-TICKET CP
2
60.000
60.000
Visa
211.95"""
    items = get_extractor("rules").extract(text, []).line_items
    ticket = [i for i in items if "TICKET" in i["description"]]
    assert ticket and ticket[0]["quantity"] == "2"
    assert ticket[0]["extended_price"] == "60.000"
    assert all(i["description"] != "Visa" for i in items)


def test_bulk_approve_creates_verified_versions(client, session, png_bytes):
    document = _import(session, png_bytes, name="bulk.png", tags=["auto_classify"])
    process_document(session, document, client=FakeClient(RECEIPT_TEXT), classify=True)
    assert document.annotation_status == "draft"

    response = client.post("/inbox/bulk-approve", data={"ids": str(document.id)}, follow_redirects=False)
    assert response.status_code == 303
    session.refresh(document)
    assert document.annotation_status == "verified"
    latest = max(document.annotations, key=lambda a: a.version)
    assert latest.status == "verified"
    assert latest.source == "human"


def test_vehicles_page_groups_records(client, session, png_bytes):
    document = _import(session, png_bytes, name="service.png")
    document.category = "vehicle_report"
    session.commit()
    vehicle_text = "AUTO SHOP\nVehicle: Ford F-150 2021\nOdometer Reading 45210\nWork Performed: oil change\nTotal 80.00"
    process_document(session, document, client=FakeClient(vehicle_text))
    response = client.get("/vehicles")
    assert response.status_code == 200
    assert "Ford F-150 2021" in response.text
    assert "service.png" in response.text


def test_api_upload_queues_processing(client, png_bytes, monkeypatch):
    import io

    calls = []
    monkeypatch.setattr(
        "ocrbench.routes.api.submit_process",
        lambda document_id, engine_name=None, classify=None: calls.append((document_id, engine_name, classify)),
    )
    response = client.post(
        "/api/documents",
        files={"files": ("api-receipt.png", io.BytesIO(png_bytes), "image/png")},
        data={"category": "auto", "source_name": "android"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["imported"] == 1
    assert calls and calls[0][1] == "doctr" and calls[0][2] is True


def test_api_upload_requires_key_when_configured(client, png_bytes, monkeypatch):
    import io

    monkeypatch.setenv("ANDROID_API_KEY", "test-secret")
    files = {"files": ("api-receipt.png", io.BytesIO(png_bytes), "image/png")}
    assert client.post("/api/documents", files=files).status_code == 401
    files["files"] = ("api-receipt.png", io.BytesIO(png_bytes), "image/png")
    ok = client.post("/api/documents", files=files, headers={"X-API-Key": "test-secret"})
    assert ok.status_code == 200


def test_line_items_reject_non_item_amount_lines():
    text = """AMOUNT: $211.95
USD$8.47
Up to $100.00 included
Or call 1.800.GoFedEx (1.800.463.3339)
Widget 10.00"""
    descriptions = [i["description"] for i in get_extractor("rules").extract(text, []).line_items]
    assert descriptions == ["Widget"]


def test_carrier_detected_across_newline_usps():
    fields = get_extractor("rules").extract("UNITED STATES\nPOSTAL SERVICE.\nTracking Number: 9505515886505308629911", []).fields
    assert fields["carrier"].upper().endswith("POSTAL SERVICE")
