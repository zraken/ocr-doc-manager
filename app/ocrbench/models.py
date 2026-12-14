"""Database schema.

Design notes
------------
* `Document` points at a byte-exact copy of the source file under data/originals.
  Original files are never modified; all derivatives live under data/processed.
* Extraction records are versioned (`Annotation.version`) so corrections never destroy
  prior human work.
* OCR passes are stored per page in `OcrResult`. Raw engine payloads
  are written to results/raw and referenced, never overwritten.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class SchemaMeta(Base):
    __tablename__ = "schema_meta"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    uid: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    original_name: Mapped[str] = mapped_column(String(512), nullable=False)
    original_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    mime: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    page_count: Mapped[int] = mapped_column(Integer, default=1)

    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    annotation_status: Mapped[str] = mapped_column(String(32), default="pending", index=True)

    # Processing state, independent of review (annotation) status:
    # pending | processing | done | failed
    ocr_status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    ocr_engine: Mapped[str | None] = mapped_column(String(64))
    processing_error: Mapped[str | None] = mapped_column(Text)
    classification_score: Mapped[float | None] = mapped_column(Float)

    source_name: Mapped[str | None] = mapped_column(String(256))
    source_url: Mapped[str | None] = mapped_column(String(1024))
    license: Mapped[str | None] = mapped_column(String(256))
    license_url: Mapped[str | None] = mapped_column(String(1024))
    notes: Mapped[str | None] = mapped_column(Text)

    duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"))
    difficulty_tags: Mapped[list | None] = mapped_column(JSON)

    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    pages: Mapped[list["DocumentPage"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="DocumentPage.page_number"
    )
    annotations: Mapped[list["Annotation"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="Annotation.version"
    )
    ocr_results: Mapped[list["OcrResult"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="OcrResult.created_at"
    )



class DocumentPage(Base):
    __tablename__ = "document_pages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    # Rendered, lossless view of the page used for OCR and previews.
    image_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    thumb_path: Mapped[str | None] = mapped_column(String(1024))

    document: Mapped[Document] = relationship(back_populates="pages")

    __table_args__ = (UniqueConstraint("document_id", "page_number", name="uq_page_doc_number"),)


class Annotation(Base):
    """Human-verified record. Versioned, append-only in spirit: edits create versions."""

    __tablename__ = "annotations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    full_text: Mapped[str] = mapped_column(Text, default="")
    fields: Mapped[dict] = mapped_column(JSON, default=dict)
    line_items: Mapped[list] = mapped_column(JSON, default=list)
    # Layout from the source/extraction when available: [{text, bbox:[x0,y0,x1,y1], page}]
    blocks: Mapped[list] = mapped_column(JSON, default=list)
    # pending | draft | verified | needs_review
    status: Mapped[str] = mapped_column(String(32), default="draft")
    # Fields the human marked as genuinely unreadable (distinct from absent).
    illegible_fields: Mapped[list] = mapped_column(JSON, default=list)
    change_note: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(64), default="human")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    document: Mapped[Document] = relationship(back_populates="annotations")

    __table_args__ = (UniqueConstraint("document_id", "version", name="uq_annotation_doc_version"),)


class OcrResult(Base):
    """One engine pass over one page.

    These are the production OCR outputs the document manager works from. The raw
    engine payload is always retained on disk (`raw_output_path`); `text` and
    `blocks` are the standardized projection used for search and extraction.
    Reprocessing appends a new row rather than overwriting, so history is kept.
    """

    __tablename__ = "ocr_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("document_pages.id", ondelete="CASCADE"), index=True)
    engine: Mapped[str] = mapped_column(String(64), index=True)
    engine_version: Mapped[str | None] = mapped_column(String(128))
    model: Mapped[str | None] = mapped_column(String(256))
    text: Mapped[str] = mapped_column(Text, default="")
    blocks: Mapped[list] = mapped_column(JSON, default=list)
    raw_output_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    processing_ms: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    document: Mapped["Document"] = relationship(back_populates="ocr_results")

    __table_args__ = (Index("ix_ocr_results_doc_engine", "document_id", "engine"),)

