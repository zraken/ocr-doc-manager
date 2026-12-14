from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .auth import SESSION_COOKIE, auth_enabled, valid_token
from .config import APP_NAME, APP_VERSION, get_settings
from .db import init_db
from .routes import api, auth, dataset, health, library, pages

logger = logging.getLogger("ocrbench")


def create_app() -> FastAPI:
    settings = get_settings()
    settings.ensure_dirs()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db()
        app.state.started_at = time.time()
        from .services.processing import mark_interrupted_processing

        interrupted = mark_interrupted_processing()
        if interrupted:
            logger.warning("%s document(s) marked failed after restart during processing", interrupted)
        logger.info(
            "Document Manager %s started (data=%s results=%s db=%s)",
            APP_VERSION,
            settings.data_dir,
            settings.results_dir,
            settings.db_path,
        )
        yield
        logger.info("Document Manager stopped")

    app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=lifespan)

    templates_dir = Path(__file__).parent / "templates"
    static_dir = Path(__file__).parent / "static"
    app.state.templates = Jinja2Templates(directory=str(templates_dir))
    app.state.templates.env.globals["app_version"] = APP_VERSION
    app.state.started_at = time.time()

    @app.middleware("http")
    async def require_login(request, call_next):
        if not auth_enabled():
            return await call_next(request)
        path = request.url.path
        if path in ("/login", "/logout", "/healthz") or path.startswith("/static/") or path.startswith("/api/"):
            return await call_next(request)
        if valid_token(request.cookies.get(SESSION_COOKIE)):
            return await call_next(request)
        from urllib.parse import quote

        target = path + (f"?{request.url.query}" if request.url.query else "")
        from fastapi.responses import RedirectResponse

        return RedirectResponse(f"/login?next={quote(target)}", status_code=302)

    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    app.include_router(health.router)
    app.include_router(pages.router)
    app.include_router(dataset.router)
    app.include_router(library.router)
    app.include_router(api.router)
    app.include_router(auth.router)
    return app


app = create_app()
