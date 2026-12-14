from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..config import get_settings
from ..db import get_session
from ..fields import (
    ANNOTATION_STATUSES,
    CATEGORIES,
    CATEGORY_KEYS,
    CATEGORY_LABELS,
    CATEGORY_TARGETS,
    FIELD_KEYS,
    fields_for_category,
    grouped_fields,
    line_items_enabled,
)
from ..models import Annotation, Document
from ..services.importer import ImportError_, import_bytes
from ..services.processing import submit_process

router = APIRouter(tags=["dataset"])
PER_PAGE = 48


def _load_document(session: Session, uid: str) -> Document:
    document = session.scalar(
        select(Document)
        .where(Document.uid == uid)
        .options(selectinload(Document.pages), selectinload(Document.annotations))
    )
    if document is None:
        raise HTTPException(status_code=404, detail="document not found")
    return document


@router.get("/dataset")
def dataset_list(
    request: Request,
    session: Session = Depends(get_session),
    category: str | None = None,
    status: str | None = None,
    q: str | None = None,
    page: int = Query(1, ge=1),
):
    stmt = select(Document)
    count_stmt = select(func.count(Document.id))
    if category in CATEGORY_KEYS:
        stmt = stmt.where(Document.category == category)
        count_stmt = count_stmt.where(Document.category == category)
    if status in ANNOTATION_STATUSES:
        stmt = stmt.where(Document.annotation_status == status)
        count_stmt = count_stmt.where(Document.annotation_status == status)
    if q:
        like = f"%{q}%"
        condition = Document.original_name.ilike(like) | Document.source_name.ilike(like)
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)

    total = session.scalar(count_stmt) or 0
    documents = session.scalars(
        stmt.options(selectinload(Document.pages))
        .order_by(Document.imported_at.desc())
        .offset((page - 1) * PER_PAGE)
        .limit(PER_PAGE)
    ).all()

    per_category = dict(
        session.execute(select(Document.category, func.count(Document.id)).group_by(Document.category)).all()
    )
    per_status = dict(
        session.execute(
            select(Document.annotation_status, func.count(Document.id)).group_by(Document.annotation_status)
        ).all()
    )
    return request.app.state.templates.TemplateResponse(
        request,
        "dataset.html",
        {
            "documents": documents,
            "categories": CATEGORIES,
            "category_labels": CATEGORY_LABELS,
            "targets": CATEGORY_TARGETS,
            "per_category": per_category,
            "per_status": per_status,
            "statuses": ANNOTATION_STATUSES,
            "filters": {"category": category or "", "status": status or "", "q": q or ""},
            "total": total,
            "page": page,
            "pages": max(1, (total + PER_PAGE - 1) // PER_PAGE),
        },
    )


@router.post("/dataset/upload")
async def dataset_upload(
    request: Request,
    files: list[UploadFile] = File(...),
    category: str = Form(...),
    source_name: str = Form(""),
    source_url: str = Form(""),
    license_: str = Form("", alias="license"),
    license_url: str = Form(""),
    session: Session = Depends(get_session),
):
    if category != "auto" and category not in CATEGORY_KEYS:
        raise HTTPException(status_code=400, detail="invalid category")
    actual_category = "receipt" if category == "auto" else category
    auto_tags = ["auto_classify"] if category == "auto" else None
    results = []
    for upload in files:
        if not upload.filename:
            continue
        data = await upload.read()
        try:
            result = import_bytes(
                session,
                data,
                upload.filename,
                actual_category,
                source_name=source_name or None,
                source_url=source_url or None,
                license_=license_ or None,
                license_url=license_url or None,
                difficulty_tags=auto_tags,
            )
        except ImportError_ as exc:
            results.append({"file": upload.filename, "status": "error", "message": str(exc)})
            continue
        results.append(
            {
                "file": upload.filename,
                "status": result.status,
                "uid": result.uid,
                "document_id": result.document_id,
                "message": result.message,
            }
        )
    session.commit()
    # "Auto" uploads are queued for OCR immediately, so an
    # upload produces output without a second click. Explicit-category
    # uploads are not auto-processed.
    if category == "auto":
        for result in results:
            if result["status"] == "imported" and result.get("document_id"):
                submit_process(result["document_id"], engine_name="doctr", classify=True)
    imported = sum(1 for r in results if r["status"] == "imported")
    duplicates = sum(1 for r in results if r["status"] == "duplicate")
    errors = sum(1 for r in results if r["status"] == "error")
    return request.app.state.templates.TemplateResponse(
        request,
        "import_result.html",
        {"results": results, "imported": imported, "duplicates": duplicates, "errors": errors, "category": category},
    )


@router.get("/media/{path:path}")
def media(path: str):
    settings = get_settings()
    base = settings.data_dir.resolve()
    target = (base / path).resolve()
    if not str(target).startswith(str(base)) or not target.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(target, headers={"Cache-Control": "private, max-age=3600"})


@router.get("/dataset/export.json")
def export_json(session: Session = Depends(get_session)):
    documents = session.scalars(
        select(Document).options(selectinload(Document.pages), selectinload(Document.annotations))
    ).all()
    payload = []
    for document in documents:
        latest = max(document.annotations, key=lambda a: a.version) if document.annotations else None
        payload.append(
            {
                "uid": document.uid,
                "original_name": document.original_name,
                "category": document.category,
                "annotation_status": document.annotation_status,
                "sha256": document.sha256,
                "mime": document.mime,
                "size_bytes": document.size_bytes,
                "width": document.width,
                "height": document.height,
                "page_count": document.page_count,
                "source": {
                    "name": document.source_name,
                    "url": document.source_url,
                    "license": document.license,
                    "license_url": document.license_url,
                },
                "difficulty_tags": document.difficulty_tags or [],
                "annotation": None
                if latest is None
                else {
                    "version": latest.version,
                    "status": latest.status,
                    "fields": latest.fields,
                    "line_items": latest.line_items,
                    "illegible_fields": latest.illegible_fields,
                },
                "imported_at": document.imported_at.isoformat() if document.imported_at else None,
            }
        )
    return JSONResponse(
        payload,
        headers={"Content-Disposition": 'attachment; filename = "dataset-export.json"'},
    )


@router.get("/dataset/export.csv")
def export_csv(session: Session = Depends(get_session)):
    documents = session.scalars(select(Document).options(selectinload(Document.annotations))).all()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "uid", "original_name", "category", "annotation_status", "sha256", "mime",
            "size_bytes", "width", "height", "page_count", "source_name", "source_url",
            "license", "license_url", "difficulty_tags", "annotation_version", "imported_at",
        ]
    )
    for document in documents:
        latest = max(document.annotations, key=lambda a: a.version) if document.annotations else None
        writer.writerow(
            [
                document.uid, document.original_name, document.category,
                document.annotation_status, document.sha256, document.mime, document.size_bytes,
                document.width, document.height, document.page_count, document.source_name or "",
                document.source_url or "", document.license or "", document.license_url or "",
                ";".join(document.difficulty_tags or []),
                latest.version if latest else 0,
                document.imported_at.isoformat() if document.imported_at else "",
            ]
        )
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename = "dataset-export.csv"'},
    )


@router.get("/dataset/{uid}")
def document_detail(request: Request, uid: str, session: Session = Depends(get_session)):
    document = _load_document(session, uid)
    latest = max(document.annotations, key=lambda a: a.version) if document.annotations else None
    return request.app.state.templates.TemplateResponse(
        request,
        "document.html",
        {
            "document": document,
            "latest": latest,
            "annotations": sorted(document.annotations, key=lambda a: a.version, reverse=True),
            "category_label": CATEGORY_LABELS.get(document.category, document.category),
            "categories": CATEGORIES,
            "statuses": ANNOTATION_STATUSES,
        },
    )


@router.post("/dataset/{uid}/metadata")
def update_metadata(
    request: Request,
    uid: str,
    category: str = Form(...),
    source_name: str = Form(""),
    source_url: str = Form(""),
    license_: str = Form("", alias="license"),
    license_url: str = Form(""),
    notes: str = Form(""),
    difficulty_tags: str = Form(""),
    session: Session = Depends(get_session),
):
    document = _load_document(session, uid)
    if category not in CATEGORY_KEYS:
        raise HTTPException(status_code=400, detail="invalid category")
    document.category = category
    document.source_name = source_name or None
    document.source_url = source_url or None
    document.license = license_ or None
    document.license_url = license_url or None
    document.notes = notes or None
    document.difficulty_tags = [t.strip() for t in difficulty_tags.split(",") if t.strip()]
    session.commit()
    return RedirectResponse(f"/dataset/{uid}", status_code=303)


@router.get("/dataset/{uid}/annotate")
def annotate_form(
    request: Request, uid: str, session: Session = Depends(get_session), version: int | None = None
):
    document = _load_document(session, uid)
    versions = sorted(document.annotations, key=lambda a: a.version)
    selected = None
    if version is not None:
        selected = next((a for a in versions if a.version == version), None)
        if selected is None:
            raise HTTPException(status_code=404, detail="annotation version not found")
    annotation = selected or (versions[-1] if versions else None)
    return request.app.state.templates.TemplateResponse(
        request,
        "annotate.html",
        {
            "document": document,
            "annotation": annotation,
            "annotation_version": annotation.version if annotation else 0,
            "versions": list(reversed(versions)),
            "fields_by_group": grouped_fields(document.category),
            "line_items": (annotation.line_items if annotation and annotation.line_items else []),
            "line_items_enabled": line_items_enabled(document.category),
            "illegible": set(annotation.illegible_fields or []) if annotation else set(),
            "category_label": CATEGORY_LABELS.get(document.category, document.category),
            "statuses": ANNOTATION_STATUSES,
            "readonly_version": selected is not None and versions and selected.version != versions[-1].version,
        },
    )


@router.post("/dataset/{uid}/annotate")
async def save_annotation(
    request: Request,
    uid: str,
    session: Session = Depends(get_session),
    full_text: str = Form(""),
    status: str = Form("draft"),
    change_note: str = Form(""),
):
    document = _load_document(session, uid)
    form = await request.form()

    if status not in ANNOTATION_STATUSES:
        raise HTTPException(status_code=400, detail="invalid annotation status")
    if status == "verified" and not full_text.strip():
        raise HTTPException(status_code=400, detail="cannot verify an annotation with empty full text")

    allowed = {f["key"] for f in fields_for_category(document.category)}
    fields = {}
    for key in FIELD_KEYS:
        if key not in allowed:
            continue
        value = (form.get(f"field_{key}") or "").strip()
        if value:
            fields[key] = value

    illegible = [
        key for key in FIELD_KEYS if key in allowed and form.get(f"illegible_{key}") in {"on", "true", "1"}
    ]

    descriptions = form.getlist("item_description")
    quantities = form.getlist("item_quantity")
    unit_prices = form.getlist("item_unit_price")
    extended = form.getlist("item_extended_price")
    line_items = []
    for index, description in enumerate(descriptions):
        row = {
            "description": (description or "").strip(),
            "quantity": (quantities[index] if index < len(quantities) else "").strip(),
            "unit_price": (unit_prices[index] if index < len(unit_prices) else "").strip(),
            "extended_price": (extended[index] if index < len(extended) else "").strip(),
        }
        if any(row.values()):
            line_items.append(row)

    next_version = (max((a.version for a in document.annotations), default=0)) + 1
    annotation = Annotation(
        document_id=document.id,
        version=next_version,
        full_text=full_text,
        fields=fields,
        line_items=line_items,
        illegible_fields=illegible,
        status=status,
        change_note=change_note or None,
        source="human",
    )
    session.add(annotation)
    document.annotation_status = status
    session.commit()
    return RedirectResponse(f"/dataset/{uid}", status_code=303)
