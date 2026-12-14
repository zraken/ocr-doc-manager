"""Document import.

Guarantees:
* the source file is copied byte-for-byte into data/originals/<uid>/ and never
  modified afterwards;
* duplicates are detected by SHA-256 before anything is persisted;
* PDF pages are rendered to PNG under data/processed/<uid>/ (derivatives only);
* a JPEG thumbnail is generated for the dataset browser.
"""

from __future__ import annotations

import hashlib
import io
import mimetypes
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Document, DocumentPage

try:  # HEIC/HEIF from phone cameras
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # noqa: BLE001 - optional, import still works without HEIC
    pillow_heif = None  # type: ignore[assignment]

import pymupdf  # noqa: E402

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".heic", ".heif"}
SUPPORTED_EXTENSIONS = IMAGE_EXTENSIONS | {".pdf"}
PDF_RENDER_DPI = 300
THUMB_MAX = 480
MAX_UPLOAD_MB = 80
UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._ -]")


class ImportError_(Exception):
    """Raised for user-actionable import failures."""


@dataclass
class ImportResult:
    status: str  # imported | duplicate | skipped
    uid: str | None = None
    document_id: int | None = None
    message: str | None = None
    category: str | None = None


def _safe_name(name: str) -> str:
    base = Path(name).name.strip().replace("..", "_")
    base = UNSAFE_CHARS.sub("_", base)
    return base[:180] or "document"


def _relative(path: Path) -> str:
    return str(path.relative_to(get_settings().data_dir))


def _thumbnail(source: Image.Image, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    thumb = ImageOps.exif_transpose(source).convert("RGB")
    thumb.thumbnail((THUMB_MAX, THUMB_MAX), Image.Resampling.LANCZOS)
    thumb.save(out, "JPEG", quality=82, optimize=True)


def import_bytes(
    session: Session,
    data: bytes,
    filename: str,
    category: str,
    source_name: str | None = None,
    source_url: str | None = None,
    license_: str | None = None,
    license_url: str | None = None,
    notes: str | None = None,
    difficulty_tags: list[str] | None = None,
) -> ImportResult:
    settings = get_settings()
    safe = _safe_name(filename)
    extension = Path(safe).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ImportError_(f"unsupported file type: {extension or 'none'}")
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise ImportError_(f"file exceeds {MAX_UPLOAD_MB} MB limit")
    if not data:
        raise ImportError_("empty file")

    digest = hashlib.sha256(data).hexdigest()
    existing = session.scalar(select(Document).where(Document.sha256 == digest))
    if existing is not None:
        return ImportResult(
            status="duplicate",
            uid=existing.uid,
            document_id=existing.id,
            message=f"identical content already imported as {existing.original_name}",
            category=existing.category,
        )

    uid = str(uuid.uuid4())
    doc_dir = settings.originals_dir / uid
    doc_dir.mkdir(parents=True, exist_ok=True)
    original_path = doc_dir / safe
    original_path.write_bytes(data)

    mime = mimetypes.guess_type(safe)[0] or "application/octet-stream"
    processed_dir = settings.processed_dir / uid
    thumb_dir = processed_dir / "thumbs"
    pages: list[DocumentPage] = []
    width = height = None
    page_count = 1

    try:
        if extension == ".pdf":
            with pymupdf.open(stream=data, filetype="pdf") as pdf:
                page_count = pdf.page_count
                if page_count == 0:
                    raise ImportError_("PDF contains no pages")
                for index, page in enumerate(pdf):
                    pix = page.get_pixmap(dpi=PDF_RENDER_DPI, alpha=False)
                    image_path = processed_dir / f"page-{index + 1:03d}.png"
                    image_path.parent.mkdir(parents=True, exist_ok=True)
                    pix.save(str(image_path))
                    with Image.open(image_path) as rendered:
                        width, height = rendered.size
                        _thumbnail(rendered, thumb_dir / f"page-{index + 1:03d}.jpg")
                    pages.append(
                        DocumentPage(
                            page_number=index + 1,
                            image_path=_relative(image_path),
                            width=width,
                            height=height,
                            thumb_path=_relative(thumb_dir / f"page-{index + 1:03d}.jpg"),
                        )
                    )
        else:
            try:
                with Image.open(io.BytesIO(data)) as img:
                    img.load()
                    width, height = img.size
                    _thumbnail(img, thumb_dir / "page-001.jpg")
            except Exception as exc:  # noqa: BLE001
                raise ImportError_(f"cannot decode image: {exc}") from exc
            pages.append(
                DocumentPage(
                    page_number=1,
                    image_path=_relative(original_path),
                    width=width or 0,
                    height=height or 0,
                    thumb_path=_relative(thumb_dir / "page-001.jpg"),
                )
            )
    except ImportError_:
        # Never leave a half-imported original behind.
        original_path.unlink(missing_ok=True)
        raise
    except Exception as exc:  # noqa: BLE001
        original_path.unlink(missing_ok=True)
        raise ImportError_(f"failed to process file: {exc}") from exc

    document = Document(
        uid=uid,
        original_name=safe,
        original_path=_relative(original_path),
        sha256=digest,
        mime=mime,
        size_bytes=len(data),
        width=width,
        height=height,
        page_count=page_count,
        category=category,
        annotation_status="pending",
        source_name=source_name,
        source_url=source_url,
        license=license_,
        license_url=license_url,
        notes=notes,
        difficulty_tags=difficulty_tags or [],
        imported_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
        pages=pages,
    )
    session.add(document)
    session.flush()
    return ImportResult(status="imported", uid=uid, document_id=document.id, category=category)


def import_path(session: Session, path: Path, category: str, **kwargs) -> ImportResult:
    if not path.is_file():
        raise ImportError_(f"not a file: {path}")
    return import_bytes(session, path.read_bytes(), path.name, category, **kwargs)
