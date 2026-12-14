from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import String, case, cast, func, select
from sqlalchemy.orm import Session, selectinload

from ..db import get_session
from ..fields import CATEGORIES, CATEGORY_KEYS, CATEGORY_LABELS
from ..models import Annotation, Document, OcrResult
from ..services.classification import classify_text
from ..services.processing import submit_process, submit_process_pending

router = APIRouter(tags=["library"])

PER_PAGE = 48
ENGINES = ["doctr", "tesseract"]


def _load(session: Session, uid: str) -> Document:
    document = session.scalar(
        select(Document)
        .where(Document.uid == uid)
        .options(selectinload(Document.pages), selectinload(Document.annotations), selectinload(Document.ocr_results))
    )
    if document is None:
        raise HTTPException(status_code=404, detail="document not found")
    return document


def _latest_annotation(document: Document) -> Annotation | None:
    return max(document.annotations, key=lambda a: a.version) if document.annotations else None


def _latest_ocr_text(document: Document) -> str:
    parts = []
    for page in sorted(document.pages, key=lambda p: p.page_number):
        results = [r for r in document.ocr_results if r.page_id == page.id]
        if results:
            latest = max(results, key=lambda r: (r.created_at, r.id))
            if latest.text:
                parts.append(latest.text)
    return "\n".join(parts)


def _search_ids(session: Session, q: str) -> set[int]:
    like = f"%{q}%"
    ids = set(session.scalars(select(OcrResult.document_id).where(OcrResult.text.ilike(like)).distinct()).all())
    ids.update(
        session.scalars(
            select(Annotation.document_id).where(
                Annotation.full_text.ilike(like) | cast(Annotation.fields, String).ilike(like)
            ).distinct()
        ).all()
    )
    return ids


@router.get("/library")
def library(
    request: Request,
    session: Session = Depends(get_session),
    q: str | None = None,
    category: str | None = None,
    status: str | None = None,
    page: int = Query(1, ge=1),
):
    stmt = select(Document).options(selectinload(Document.pages), selectinload(Document.annotations), selectinload(Document.ocr_results))
    count_stmt = select(func.count(Document.id))
    if category in CATEGORY_KEYS:
        stmt = stmt.where(Document.category == category)
        count_stmt = count_stmt.where(Document.category == category)
    if status in {"pending", "draft", "needs_review", "verified"}:
        stmt = stmt.where(Document.annotation_status == status)
        count_stmt = count_stmt.where(Document.annotation_status == status)
    if q:
        ids = _search_ids(session, q)
        stmt = stmt.where(Document.id.in_(ids or [0]))
        count_stmt = count_stmt.where(Document.id.in_(ids or [0]))

    total = session.scalar(count_stmt) or 0
    if q:
        # Exact filename matches first, then newest.
        ordering = case((Document.original_name.ilike(q), 0), else_=1)
        stmt = stmt.order_by(ordering, Document.imported_at.desc())
    else:
        stmt = stmt.order_by(Document.imported_at.desc())
    documents = session.scalars(
        stmt.offset((page - 1) * PER_PAGE).limit(PER_PAGE)
    ).all()
    rows = [
        {
            "document": d,
            "annotation": _latest_annotation(d),
            "ocr_text": _latest_ocr_text(d),
        }
        for d in documents
    ]
    return request.app.state.templates.TemplateResponse(
        request,
        "library.html",
        {
            "rows": rows,
            "categories": CATEGORIES,
            "category_labels": CATEGORY_LABELS,
            "filters": {"q": q or "", "category": category or "", "status": status or ""},
            "total": total,
            "page": page,
            "pages": max(1, (total + PER_PAGE - 1) // PER_PAGE),
        },
    )


@router.get("/search")
def search_redirect(request: Request, q: str = ""):
    return RedirectResponse(f"/library?q={q}", status_code=302)


@router.get("/inbox")
def inbox(request: Request, session: Session = Depends(get_session)):
    stmt = (
        select(Document)
        .options(selectinload(Document.pages), selectinload(Document.annotations))
        .where(
            (
                Document.ocr_status.in_(["pending", "failed"])
                & (Document.annotation_status != "verified")
            )
            | Document.annotation_status.in_(["pending", "draft", "needs_review"])
        )
        .order_by(Document.imported_at)
    )
    documents = session.scalars(stmt).all()
    pending_ocr = (
        session.scalar(
            select(func.count(Document.id)).where(
                Document.ocr_status.in_(["pending", "failed"]),
                Document.annotation_status != "verified",
            )
        )
        or 0
    )
    awaiting_review = (
        session.scalar(
            select(func.count(Document.id)).where(Document.annotation_status.in_(["draft", "needs_review"]))
        )
        or 0
    )
    return request.app.state.templates.TemplateResponse(
        request,
        "inbox.html",
        {
            "documents": documents,
            "annotations": {d.id: _latest_annotation(d) for d in documents},
            "pending_ocr": pending_ocr,
            "awaiting_review": awaiting_review,
            "categories": CATEGORIES,
            "engines": ENGINES,
        },
    )


@router.post("/documents/{uid}/process")
def process_one(
    uid: str,
    engine: str = Form("doctr"),
    classify: str | None = Form(None),
    session: Session = Depends(get_session),
):
    document = _load(session, uid)
    submit_process(document.id, engine_name=engine or "doctr", classify=classify == "on")
    return RedirectResponse(f"/documents/{uid}", status_code=303)


@router.post("/inbox/process-all")
def process_all(engine: str = Form("doctr"), classify: str | None = Form(None)):
    submit_process_pending(engine_name=engine or "doctr", classify=classify == "on")
    return RedirectResponse("/inbox", status_code=303)


@router.post("/inbox/bulk-approve")
def bulk_approve(ids: list[str] = Form(default=[]), session: Session = Depends(get_session)):
    """Approve selected drafts as-is, creating verified human versions."""
    approved = 0
    for raw_id in ids:
        if not raw_id.isdigit():
            continue
        document = session.scalar(
            select(Document)
            .where(Document.id == int(raw_id))
            .options(selectinload(Document.annotations))
        )
        if document is None:
            continue
        latest = _latest_annotation(document)
        if latest is None or latest.status not in {"draft", "needs_review"}:
            continue
        document.annotations.append(
            Annotation(
                document_id=document.id,
                version=latest.version + 1,
                full_text=latest.full_text,
                fields=dict(latest.fields or {}),
                line_items=list(latest.line_items or []),
                blocks=list(latest.blocks or []),
                status="verified",
                change_note="bulk approve from inbox",
                source="human",
            )
        )
        document.annotation_status = "verified"
        approved += 1
    if approved:
        session.commit()
    return RedirectResponse("/inbox", status_code=303)


@router.get("/vehicles")
def vehicles(request: Request, session: Session = Depends(get_session)):
    documents = session.scalars(
        select(Document)
        .options(selectinload(Document.annotations))
        .where(Document.category == "vehicle_report")
        .order_by(Document.imported_at)
    ).all()

    def sort_key(document: Document):
        ann = _latest_annotation(document)
        fields = ann.fields if ann and ann.fields else {}
        odometer = fields.get("odometer_reading") or ""
        digits = "".join(ch for ch in str(odometer) if ch.isdigit())
        return (fields.get("service_date") or fields.get("document_date") or "", int(digits) if digits else 0)

    groups: dict[str, dict] = {}
    for document in documents:
        ann = _latest_annotation(document)
        fields = ann.fields if ann and ann.fields else {}
        vehicle = (fields.get("vehicle") or "").strip()
        key = vehicle.casefold() or "unknown"
        group = groups.setdefault(key, {"vehicle": vehicle or "Unknown vehicle", "documents": []})
        group["documents"].append((document, ann))
    for group in groups.values():
        group["documents"].sort(key=lambda pair: sort_key(pair[0]))
        odometers = []
        for document, ann in group["documents"]:
            value = (ann.fields or {}).get("odometer_reading") if ann and ann.fields else None
            if value:
                odometers.append(str(value))
        group["latest_odometer"] = odometers[-1] if odometers else ""

    return request.app.state.templates.TemplateResponse(
        request,
        "vehicles.html",
        {"groups": sorted(groups.values(), key=lambda g: g["vehicle"])},
    )


@router.get("/documents/{uid}")
def document_view(request: Request, uid: str, session: Session = Depends(get_session)):
    document = _load(session, uid)
    annotation = _latest_annotation(document)
    ocr_text = _latest_ocr_text(document)
    return request.app.state.templates.TemplateResponse(
        request,
        "document_view.html",
        {
            "document": document,
            "annotation": annotation,
            "ocr_text": ocr_text,
            "classification": classify_text(ocr_text).as_dict() if ocr_text else None,
            "ocr_results": sorted(document.ocr_results, key=lambda r: (r.created_at, r.id), reverse=True),
            "category_label": CATEGORY_LABELS.get(document.category, document.category),
            "engines": ENGINES,
        },
    )
