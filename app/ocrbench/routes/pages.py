from __future__ import annotations

import shutil

from fastapi import APIRouter, Request
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from ..config import get_settings
from ..db import SessionLocal
from ..fields import CATEGORIES
from ..models import Document

router = APIRouter(tags=["pages"])


@router.get("/")
def dashboard(request: Request):
    settings = get_settings()
    with SessionLocal() as session:
        total_docs = session.scalar(select(func.count(Document.id))) or 0
        verified = (
            session.scalar(select(func.count(Document.id)).where(Document.annotation_status == "verified")) or 0
        )
        awaiting_review = (
            session.scalar(
                select(func.count(Document.id)).where(Document.annotation_status.in_(["draft", "needs_review"]))
            )
            or 0
        )
        pending_ocr = (
            session.scalar(
                select(func.count(Document.id)).where(
                    Document.ocr_status.in_(["pending", "failed"]),
                    Document.annotation_status != "verified",
                )
            )
            or 0
        )
        failed_ocr = session.scalar(select(func.count(Document.id)).where(Document.ocr_status == "failed")) or 0
        per_category = dict(
            session.execute(select(Document.category, func.count(Document.id)).group_by(Document.category)).all()
        )
        recent = session.scalars(
            select(Document).options(selectinload(Document.pages)).order_by(Document.imported_at.desc()).limit(8)
        ).all()

    disk = shutil.disk_usage(settings.data_dir)
    categories = [
        {"key": c["key"], "label": c["label"], "count": per_category.get(c["key"], 0)}
        for c in CATEGORIES
    ]
    context = {
        "request": request,
        "total_docs": total_docs,
        "verified": verified,
        "awaiting_review": awaiting_review,
        "pending_ocr": pending_ocr,
        "failed_ocr": failed_ocr,
        "categories": categories,
        "recent": recent,
        "disk_free_gb": round(disk.free / 1e9, 1),
    }
    return request.app.state.templates.TemplateResponse(request, "index.html", context)
