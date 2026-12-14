import os
import shutil
import tempfile
from pathlib import Path

# Settings and the SQLAlchemy engine are created at import time, so the test
# environment must be configured before any ocrbench module is imported.
_TEST_ROOT = tempfile.mkdtemp(prefix="ocrbench-tests-")
os.environ["OCRBENCH_DATA_DIR"] = os.path.join(_TEST_ROOT, "data")
os.environ["OCRBENCH_RESULTS_DIR"] = os.path.join(_TEST_ROOT, "results")
os.environ["OCRBENCH_MODELS_DIR"] = os.path.join(_TEST_ROOT, "models")
os.environ["OCRBENCH_CONFIG_DIR"] = os.path.join(_TEST_ROOT, "config")

# Tests exercise the real pipeline and engine definitions, so the shipped YAML
# configuration is copied into the temporary config directory.
_config_dir = Path(os.environ["OCRBENCH_CONFIG_DIR"])
_config_dir.mkdir(parents=True, exist_ok=True)
for _candidate in (Path("/config"), Path("/app/config")):
    if _candidate.is_dir() and any(_candidate.glob("*.yaml")):
        for _path in _candidate.glob("*.yaml"):
            shutil.copy2(_path, _config_dir / _path.name)
        break

import pytest  # noqa: E402

from ocrbench.db import SessionLocal, engine, init_db  # noqa: E402
from ocrbench.models import Base  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def database():
    init_db()
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture(autouse=True)
def isolated_state():
    """Truncate all tables and clear imported files before every test."""
    import shutil

    from ocrbench.config import get_settings

    settings = get_settings()
    settings.ensure_dirs()
    with engine.begin() as connection:
        for table in reversed(Base.metadata.sorted_tables):
            connection.execute(table.delete())
    for directory in (settings.originals_dir, settings.processed_dir):
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True, exist_ok=True)
    yield


@pytest.fixture()
def session():
    with SessionLocal() as session:
        yield session
        session.rollback()


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from ocrbench.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def png_bytes():
    import io

    from PIL import Image, ImageDraw

    image = Image.new("RGB", (600, 800), "white")
    draw = ImageDraw.Draw(image)
    draw.text((40, 60), "ACME HARDWARE", fill="black")
    draw.text((40, 100), "Total 12.34", fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture()
def pdf_bytes():
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 120), "INVOICE 2024-001", fontsize=18)
    page.insert_text((72, 160), "Total: 99.50 USD", fontsize=12)
    data = document.tobytes()
    document.close()
    return data
