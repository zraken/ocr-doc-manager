"""Command line tools for batch operations inside the app container.

Examples:
  docker compose exec app python -m ocrbench.cli import-folder --path /data/tmp/inbox --category auto
  docker compose exec app python -m ocrbench.cli process --pending --classify
  docker compose exec app python -m ocrbench.cli stats
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from .config import get_settings
from .db import SessionLocal, init_db
from .fields import CATEGORY_KEYS
from .models import Document
from .services.importer import ImportError_, import_path


def cmd_import_folder(args: argparse.Namespace) -> int:
    root = Path(args.path)
    if not root.exists():
        print(f"path does not exist: {root}", file=sys.stderr)
        return 2
    if args.category not in CATEGORY_KEYS and args.category != "auto":
        print(f"invalid category, expected one of: {', '.join(CATEGORY_KEYS)} or auto", file=sys.stderr)
        return 2
    actual_category = "receipt" if args.category == "auto" else args.category
    auto_tags = ["auto_classify"] if args.category == "auto" or getattr(args, "auto_classify", False) else None
    pattern = "**/*" if args.recursive else "*"
    files = [p for p in root.glob(pattern) if p.is_file()]
    imported = duplicates = failed = 0
    with SessionLocal() as session:
        for path in sorted(files):
            try:
                result = import_path(
                    session,
                    path,
                    actual_category,
                    source_name=args.source_name,
                    license_=args.license,
                    difficulty_tags=auto_tags,
                )
            except ImportError_ as exc:
                # Non-document files in a folder are skipped, not fatal.
                failed += 1
                print(f"  skip {path.name}: {exc}", file=sys.stderr)
                continue
            if result.status == "imported":
                imported += 1
            else:
                duplicates += 1
            session.commit()
    print(json.dumps({"imported": imported, "duplicates": duplicates, "skipped": failed}, indent=2))
    return 0


def cmd_process(args: argparse.Namespace) -> int:
    """OCR, classify and extract pending documents (default) or one document."""
    from .services.processing import process_document, process_pending

    with SessionLocal() as session:
        if args.pending:
            results = process_pending(
                session,
                engine_name=args.engine,
                extractor_name=args.extractor,
                limit=args.limit,
                classify=True if args.classify else None,
            )
        elif args.document:
            stmt = select(Document).options(selectinload(Document.pages), selectinload(Document.annotations))
            if args.document.isdigit():
                stmt = stmt.where(Document.id == int(args.document))
            else:
                stmt = stmt.where(Document.uid == args.document)
            document = session.scalar(stmt)
            if document is None:
                print(f"document not found: {args.document}", file=sys.stderr)
                return 2
            results = [
                process_document(
                    session, document,
                    engine_name=args.engine, extractor_name=args.extractor,
                    classify=True if args.classify else None,
                )
            ]
        else:
            print("specify --document UID_OR_ID or --pending", file=sys.stderr)
            return 2
    print(json.dumps(results, indent=2))
    return 0 if all(r["status"] == "done" for r in results) else 1


def cmd_stats(_: argparse.Namespace) -> int:
    with SessionLocal() as session:
        total = session.scalar(select(func.count(Document.id))) or 0
        by_category = dict(
            session.execute(select(Document.category, func.count(Document.id)).group_by(Document.category)).all()
        )
        by_status = dict(
            session.execute(
                select(Document.annotation_status, func.count(Document.id)).group_by(Document.annotation_status)
            ).all()
        )
        by_ocr = dict(
            session.execute(select(Document.ocr_status, func.count(Document.id)).group_by(Document.ocr_status)).all()
        )
        duplicates = session.scalar(select(func.count(Document.id)).where(Document.duplicate_of_id.is_not(None))) or 0
    settings = get_settings()
    print(
        json.dumps(
            {
                "documents": total,
                "by_category": by_category,
                "by_annotation_status": by_status,
                "by_ocr_status": by_ocr,
                "marked_duplicates": duplicates,
                "data_dir": str(settings.data_dir),
            },
            indent=2,
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    init_db()
    parser = argparse.ArgumentParser(prog="ocrbench", description="Document manager batch tools")
    sub = parser.add_subparsers(dest="command", required=True)

    folder = sub.add_parser("import-folder", help="import every document in a directory")
    folder.add_argument("--path", required=True)
    folder.add_argument("--category", required=True, help="category key, or auto to classify after OCR")
    folder.add_argument("--source-name", default=None)
    folder.add_argument("--license", default=None)
    folder.add_argument("--recursive", action="store_true")
    folder.add_argument("--auto-classify", action="store_true", help="tag imports for classification during processing")
    folder.set_defaults(func=cmd_import_folder)

    process = sub.add_parser("process", help="OCR, classify and extract documents")
    process.add_argument("--document", default=None, help="document UID or numeric ID")
    process.add_argument("--pending", action="store_true", help="process every document waiting for OCR")
    process.add_argument("--engine", default="doctr")
    process.add_argument("--extractor", default="rules")
    process.add_argument("--classify", action="store_true", help="classify during processing")
    process.add_argument("--limit", type=int, default=None)
    process.set_defaults(func=cmd_process)

    stats = sub.add_parser("stats", help="show dataset counts")
    stats.set_defaults(func=cmd_stats)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
