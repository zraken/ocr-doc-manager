from __future__ import annotations

import os

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..db import get_session
from ..fields import CATEGORY_KEYS
from ..services.importer import ImportError_, import_bytes
from ..services.processing import submit_process

router = APIRouter(tags=["api"])


@router.post("/api/documents")
async def upload_documents(
    files: list[UploadFile] = File(...),
    category: str = Form("auto"),
    source_name: str = Form("android"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    session: Session = Depends(get_session),
):
    """Machine upload endpoint for the future Android client.

    Multipart form: `files` (repeated), optional `category` ("auto" or a
    category key), optional `source_name`. If ANDROID_API_KEY is set in the app
    environment, requests must send it as the `X-API-Key` header; unset means
    LAN-trusted like the web UI. Auto uploads are queued for OCR immediately,
    same as the web inbox. Returns JSON per-file results.
    """
    expected_key = os.environ.get("ANDROID_API_KEY", "")
    if expected_key and x_api_key != expected_key:
        raise HTTPException(status_code=401, detail="invalid or missing API key")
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
                difficulty_tags=auto_tags,
            )
        except ImportError_ as exc:
            results.append({"file": upload.filename, "status": "error", "message": str(exc)})
            continue
        results.append(
            {"file": upload.filename, "status": result.status, "uid": result.uid, "document_id": result.document_id}
        )
    session.commit()

    if category == "auto":
        for result in results:
            if result["status"] == "imported" and result.get("document_id"):
                submit_process(result["document_id"], engine_name="doctr", classify=True)

    return JSONResponse(
        {
            "results": results,
            "imported": sum(1 for r in results if r["status"] == "imported"),
            "duplicates": sum(1 for r in results if r["status"] == "duplicate"),
            "errors": sum(1 for r in results if r["status"] == "error"),
        }
    )
