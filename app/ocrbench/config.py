"""Application configuration.

All paths default to the project layout that `docker-compose.yml` mounts, so the
app also runs directly on a host for development (`uvicorn ocrbench.main:app`).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_NAME = "Document Manager"
APP_VERSION = "0.1.0"
SCHEMA_VERSION = 6


def _project_root() -> Path:
    # /app/ocrbench/config.py -> /app ; the compose file mounts the host project dir
    return Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")
    app_port: int = Field(default=8080, validation_alias="APP_PORT")

    data_dir: Path = Field(
        default_factory=lambda: Path("/data"), validation_alias="OCRBENCH_DATA_DIR"
    )
    results_dir: Path = Field(
        default_factory=lambda: Path("/results"), validation_alias="OCRBENCH_RESULTS_DIR"
    )
    models_dir: Path = Field(
        default_factory=lambda: Path("/models"), validation_alias="OCRBENCH_MODELS_DIR"
    )
    config_dir: Path = Field(
        default_factory=lambda: Path("/config"), validation_alias="OCRBENCH_CONFIG_DIR"
    )

    @property
    def originals_dir(self) -> Path:
        return self.data_dir / "originals"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def records_dir(self) -> Path:
        return self.data_dir / "records"

    @property
    def manifests_dir(self) -> Path:
        return self.data_dir / "manifests"

    @property
    def db_dir(self) -> Path:
        return self.data_dir / "db"

    @property
    def db_path(self) -> Path:
        return self.db_dir / "ocrbench.sqlite3"

    @property
    def raw_results_dir(self) -> Path:
        return self.results_dir / "raw"

    @property
    def metrics_dir(self) -> Path:
        return self.results_dir / "metrics"

    @property
    def reports_dir(self) -> Path:
        return self.results_dir / "reports"

    def ensure_dirs(self) -> None:
        for path in (
            self.originals_dir,
            self.processed_dir,
            self.records_dir,
            self.manifests_dir,
            self.db_dir,
            self.raw_results_dir,
            self.metrics_dir,
            self.reports_dir,
            self.models_dir,
            self.config_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
