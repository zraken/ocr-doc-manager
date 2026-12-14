from __future__ import annotations

import io

from sqlalchemy import select

from ocrbench.db import SessionLocal
from ocrbench.models import Annotation, Document

PNG = None


def _upload(client, png_bytes, category="receipt", name="receipt.png"):
    response = client.post(
        "/dataset/upload",
        files={"files": (name, io.BytesIO(png_bytes), "image/png")},
        data={"category": category, "source_name": "unit-test"},
        follow_redirects=False,
    )
    assert response.status_code == 200
    with SessionLocal() as session:
        document = session.scalar(select(Document).where(Document.original_name == name))
        assert document is not None
        return document.uid


def test_upload_and_dataset_pages(client, png_bytes):
    uid = _upload(client, png_bytes, name="detail.png")

    index = client.get("/dataset")
    assert index.status_code == 200
    assert "Retail receipt" in index.text

    detail = client.get(f"/dataset/{uid}")
    assert detail.status_code == 200
    assert "Verified record" in detail.text

    annotate = client.get(f"/dataset/{uid}/annotate")
    assert annotate.status_code == 200
    assert "Full text" in annotate.text


def test_annotation_versioning_and_status(client, png_bytes):
    uid = _upload(client, png_bytes, name="versions.png")

    first = client.post(
        f"/dataset/{uid}/annotate",
        data={"full_text": "ACME HARDWARE\nTotal 12.34", "status": "draft", "change_note": "first pass",
              "field_vendor_name": "ACME HARDWARE", "field_total": "12.34"},
        follow_redirects=False,
    )
    assert first.status_code == 303

    second = client.post(
        f"/dataset/{uid}/annotate",
        data={"full_text": "ACME HARDWARE\nTotal 12.34\nThank you", "status": "verified",
              "change_note": "added closing line", "field_total": "12.34",
              "illegible_tax": "on"},
        follow_redirects=False,
    )
    assert second.status_code == 303

    with SessionLocal() as session:
        document = session.scalar(select(Document).where(Document.uid == uid))
        assert document.annotation_status == "verified"
        versions = session.scalars(
            select(Annotation).where(Annotation.document_id == document.id).order_by(Annotation.version)
        ).all()
        assert [v.version for v in versions] == [1, 2]
        assert versions[0].full_text.endswith("12.34")
        assert versions[1].fields["total"] == "12.34"
        assert versions[1].illegible_fields == ["tax"]
        # historical version remains retrievable and unchanged
        assert client.get(f"/dataset/{uid}/annotate?version=1").status_code == 200
        assert versions[0].change_note == "first pass"


def test_empty_full_text_cannot_be_verified(client, png_bytes):
    uid = _upload(client, png_bytes, name="empty.png")
    response = client.post(
        f"/dataset/{uid}/annotate",
        data={"full_text": "   ", "status": "verified"},
        follow_redirects=False,
    )
    assert response.status_code == 400


def test_line_items_are_stored(client, png_bytes):
    uid = _upload(client, png_bytes, name="lines.png")
    client.post(
        f"/dataset/{uid}/annotate",
        data={
            "full_text": "widget 2 x 3.00",
            "status": "draft",
            "item_description": ["widget", ""],
            "item_quantity": ["2", ""],
            "item_unit_price": ["3.00", ""],
            "item_extended_price": ["6.00", ""],
        },
        follow_redirects=False,
    )
    with SessionLocal() as session:
        document = session.scalar(select(Document).where(Document.uid == uid))
        latest = max(document.annotations, key=lambda a: a.version)
        assert latest.line_items == [
            {"description": "widget", "quantity": "2", "unit_price": "3.00", "extended_price": "6.00"}
        ]


def test_exports(client, png_bytes):
    _upload(client, png_bytes, name="export.png")
    csv_response = client.get("/dataset/export.csv")
    assert csv_response.status_code == 200
    assert "original_name" in csv_response.text
    assert "export.png" in csv_response.text

    json_response = client.get("/dataset/export.json")
    assert json_response.status_code == 200
    payload = json_response.json()
    assert isinstance(payload, list) and payload
    assert "sha256" in payload[0]


def test_media_path_traversal_blocked(client):
    assert client.get("/media/../.env").status_code == 404
    assert client.get("/media/nonexistent.png").status_code == 404
