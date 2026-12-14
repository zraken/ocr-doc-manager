"""Document processing pipeline.

Import -> OCR (docTR) -> classify -> extract -> draft annotation for human
review. Originals are never modified, raw engine payloads are retained under
results/raw/processing/, and reprocessing appends a new OcrResult rather than
overwriting history. A verified (human-approved) annotation is never replaced:
reprocessing a reviewed document adds OCR results but leaves its approved
fields untouched.
"""

from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..config import get_settings
from ..db import SessionLocal
from ..models import Annotation, Document, OcrResult
from .classification import classify_text
from .engines import DockerControl, EngineClient, EngineRegistry
from .extraction import get_extractor

logger = logging.getLogger("ocrbench.processing")

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="processing")


def _load_config() -> dict:
    settings = get_settings()
    path = settings.config_dir / "processing.yaml"
    if not path.is_file():
        return {}
    import yaml

    return yaml.safe_load(path.read_text()) or {}


def _processing_config() -> dict:
    config = _load_config()
    return {
        "engine": config.get("engine", "doctr"),
        "extractor": config.get("extractor", "rules"),
        "auto_classify": bool(config.get("auto_classify", True)),
        "engine_options": config.get("engine_options", {}) or {},
    }


def _write_raw(document_uid: str, page_number: int, engine: str, payload: dict) -> str:
    settings = get_settings()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    target = (
        settings.raw_results_dir
        / "processing"
        / f"{document_uid}-p{page_number}-{engine}-{stamp}.json"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=1, ensure_ascii=False))
    return str(target.relative_to(settings.results_dir))


def _wait_healthy(client: EngineClient, timeout: int = 420) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        health = client.health()
        if health:
            return health
        time.sleep(2)
    raise RuntimeError(f"engine did not become healthy within {timeout}s")


def _latest_annotation(document: Document) -> Annotation | None:
    if not document.annotations:
        return None
    return max(document.annotations, key=lambda a: a.version)


def process_document(
    session,
    document: Document,
    *,
    engine_name: str | None = None,
    extractor_name: str | None = None,
    client=None,
    docker=None,
    classify: bool | None = None,
    stop_engine: bool = True,
) -> dict:
    """Run OCR + classification + extraction for one document.

    `client`/`docker` are injectable for tests. Returns a summary dict; OCR
    failures mark the document failed and are returned, not raised, so batch
    runs continue past a bad document.
    """
    config = _processing_config()
    engine_name = engine_name or config["engine"]
    extractor_name = extractor_name or config["extractor"]
    if classify is None:
        tags = document.difficulty_tags or []
        classify = config["auto_classify"] and "auto_classify" in tags

    document.ocr_status = "processing"
    document.processing_error = None
    session.commit()

    started_engine = False
    try:
        if client is None:
            registry = EngineRegistry()
            spec = registry.get(engine_name)
            docker = docker or DockerControl()
            container = spec["container"]
            if docker.available and not docker.running(container):
                docker.start(container)
                started_engine = True
            client = EngineClient(spec)
            _wait_healthy(client)
            options = dict(spec.get("config") or {})
            options.pop("lang", None)
            options.update(config.get("engine_options", {}).get(engine_name, {}))
        else:
            spec = {"name": engine_name}
            options = {}

        pages = sorted(document.pages, key=lambda p: p.page_number)
        if not pages:
            raise RuntimeError("document has no pages to OCR")

        full_text_parts: list[str] = []
        all_blocks: list[dict] = []
        for page in pages:
            image_path = f"/data/{page.image_path}"
            payload = client.ocr(image_path, options)
            raw_path = _write_raw(document.uid, page.page_number, engine_name, payload)
            blocks = []
            for block in payload.get("blocks", []) or []:
                entry = dict(block)
                entry["page"] = page.page_number
                blocks.append(entry)
            session.add(
                OcrResult(
                    document_id=document.id,
                    page_id=page.id,
                    engine=engine_name,
                    engine_version=payload.get("engine_version"),
                    model=payload.get("model"),
                    text=payload.get("text", ""),
                    blocks=blocks,
                    raw_output_path=raw_path,
                    processing_ms=payload.get("processing_ms"),
                )
            )
            full_text_parts.append(payload.get("text", ""))
            all_blocks.extend(blocks)
            session.commit()

        full_text = "\n".join(part for part in full_text_parts if part).strip()

        classification = None
        if classify:
            classification = classify_text(full_text)
            document.classification_score = classification.score
            if classification.score >= 0.5 and document.annotation_status != "verified":
                document.category = classification.category

        latest = _latest_annotation(document)
        if latest is None or latest.status != "verified":
            extraction = get_extractor(extractor_name).extract(full_text, all_blocks)
            next_version = (latest.version if latest else 0) + 1
            annotation = Annotation(
                document_id=document.id,
                version=next_version,
                full_text=full_text,
                fields=extraction.fields,
                line_items=extraction.line_items,
                blocks=all_blocks,
                status="draft",
                source=f"{engine_name}+{extractor_name}",
            )
            document.annotations.append(annotation)
            document.annotation_status = "draft"

        document.ocr_status = "done"
        document.ocr_engine = engine_name
        document.processing_error = None
        session.commit()
        logger.info(
            "processed %s with %s (category=%s score=%s)",
            document.original_name, engine_name, document.category,
            document.classification_score,
        )
        return {
            "uid": document.uid,
            "status": "done",
            "engine": engine_name,
            "extractor": extractor_name,
            "category": document.category,
            "classification": classification.as_dict() if classification else None,
            "pages": len(pages),
        }
    except Exception as exc:  # noqa: BLE001 - one bad document must not stop a batch
        session.rollback()
        fresh = session.get(Document, document.id)
        if fresh is not None:
            fresh.ocr_status = "failed"
            fresh.processing_error = str(exc)[:2000]
            session.commit()
        logger.exception("processing failed for %s", document.original_name)
        return {"uid": document.uid, "status": "failed", "engine": engine_name, "error": str(exc)[:500]}
    finally:
        if started_engine and stop_engine and docker is not None:
            try:
                spec = EngineRegistry().get(engine_name)
                docker.stop(spec["container"])
            except Exception:  # noqa: BLE001
                pass


def process_pending(
    session,
    *,
    engine_name: str | None = None,
    extractor_name: str | None = None,
    limit: int | None = None,
    classify: bool | None = None,
) -> list[dict]:
    stmt = (
        select(Document)
        .options(selectinload(Document.pages), selectinload(Document.annotations))
        .where(
            Document.ocr_status.in_(["pending", "failed"]),
            Document.annotation_status != "verified",
        )
        .order_by(Document.imported_at)
    )
    documents = session.scalars(stmt).all()
    if limit:
        documents = documents[:limit]
    return [
        process_document(
            session, document,
            engine_name=engine_name, extractor_name=extractor_name, classify=classify,
        )
        for document in documents
    ]


def mark_interrupted_processing() -> int:
    """Documents left in `processing` by a restart are marked failed for retry."""
    with SessionLocal() as session:
        documents = session.scalars(select(Document).where(Document.ocr_status == "processing")).all()
        for document in documents:
            document.ocr_status = "failed"
            document.processing_error = "interrupted by application restart"
        session.commit()
        return len(documents)


def _process_in_background(document_id: int, engine_name: str | None, classify: bool | None) -> None:
    with SessionLocal() as session:
        document = session.scalar(
            select(Document)
            .where(Document.id == document_id)
            .options(selectinload(Document.pages), selectinload(Document.annotations))
        )
        if document is not None:
            process_document(session, document, engine_name=engine_name, classify=classify)


def submit_process(document_id: int, engine_name: str | None = None, classify: bool | None = None):
    return _executor.submit(_process_in_background, document_id, engine_name, classify)


def _process_pending_in_background(engine_name: str | None, limit: int | None, classify: bool | None) -> None:
    with SessionLocal() as session:
        process_pending(session, engine_name=engine_name, limit=limit, classify=classify)


def submit_process_pending(engine_name: str | None = None, limit: int | None = None, classify: bool | None = None):
    return _executor.submit(_process_pending_in_background, engine_name, limit, classify)
