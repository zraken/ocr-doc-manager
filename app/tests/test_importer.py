from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from ocrbench.config import get_settings
from ocrbench.models import Document
from ocrbench.services.importer import ImportError_, import_bytes, import_path


def test_image_import_preserves_bytes(session, png_bytes):
    result = import_bytes(session, png_bytes, "receipt.png", "receipt")
    session.commit()

    assert result.status == "imported"
    document = session.get(Document, result.document_id)
    assert document is not None
    assert document.category == "receipt"
    assert document.annotation_status == "pending"
    assert document.page_count == 1
    assert (document.width, document.height) == (600, 800)

    settings = get_settings()
    original = settings.data_dir / document.original_path
    assert original.read_bytes() == png_bytes
    assert hashlib.sha256(png_bytes).hexdigest() == document.sha256


def test_duplicate_content_is_rejected(session, png_bytes):
    first = import_bytes(session, png_bytes, "a.png", "receipt")
    second = import_bytes(session, png_bytes, "b.png", "receipt")
    session.commit()

    assert first.status == "imported"
    assert second.status == "duplicate"
    assert second.document_id == first.document_id


def test_pdf_pages_are_rendered(session, pdf_bytes):
    result = import_bytes(session, pdf_bytes, "invoice.pdf", "invoice")
    session.commit()

    document = session.get(Document, result.document_id)
    assert document.page_count == 1
    page = document.pages[0]
    assert page.image_path.startswith("processed/")
    rendered = get_settings().data_dir / page.image_path
    assert rendered.is_file()
    assert page.width > 1000, "300 DPI A4 render should be wide"
    assert (get_settings().data_dir / page.thumb_path).is_file()


def test_unsupported_extension_rejected(session):
    with pytest.raises(ImportError_):
        import_bytes(session, b"hello", "notes.txt", "receipt")


def test_empty_file_rejected(session):
    with pytest.raises(ImportError_):
        import_bytes(session, b"", "empty.png", "receipt")


def test_corrupt_image_does_not_leave_orphan(session):
    with pytest.raises(ImportError_):
        import_bytes(session, b"not-an-image", "broken.png", "receipt")

    settings = get_settings()
    orphans = [p for p in settings.originals_dir.rglob("broken.png")]
    assert orphans == []


def test_import_path_reads_from_disk(session, tmp_path: Path, png_bytes):
    source = tmp_path / "scan.png"
    source.write_bytes(png_bytes)
    result = import_path(session, source, "receipt", source_name="unit-test")
    session.commit()
    assert result.status == "imported"
    document = session.get(Document, result.document_id)
    assert document.source_name == "unit-test"
