from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote_plus

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
FRONTEND_DIR = ROOT_DIR / "frontend"

Dialect = Literal["sqlite", "mysql", "postgresql"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        # Prefer project .env over ambient process env for local single-user runs.
        return init_settings, dotenv_settings, env_settings, file_secret_settings

    app_name: str = "Agent Workspace"
    app_version: str = "2.2.0"
    app_env: Literal["development", "production"] = "development"
    debug: bool = False
    secret_key: str = "dev-change-me-agent-workspace-secret"

    host: str = "127.0.0.1"
    port: int = 8020
    reload: bool = False

    # sqlite | mysql | postgresql — overridable by DATABASE_URL scheme
    db_dialect: Dialect = "sqlite"
    database_url: str | None = None

    db_host: str = "127.0.0.1"
    db_port: int | None = None
    db_user: str = "agent"
    db_password: str = "agent"
    db_name: str = "agent_workspace"
    db_sqlite_path: Path = DATA_DIR / "agent_workspace.db"

    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_recycle: int = 1800
    db_echo: bool = False

    # Worker
    worker_poll_interval_sec: float = 1.0
    worker_lease_sec: int = 60
    worker_heartbeat_sec: int = 20
    task_timeout_sec: int = 300
    task_max_attempts: int = 3
    executor_mode: Literal["demo", "llm", "auto"] = "auto"
    llm_timeout_sec: float = 120.0
    agent_max_steps: int = 12
    approval_timeout_sec: int = 180
    workspace_sandbox_dir: Path = DATA_DIR / "workspace"
    auto_approve_write_tools: bool = False

    cors_origins: str = Field(default="*")

    @field_validator("workspace_sandbox_dir", mode="before")
    @classmethod
    def _expand_sandbox(cls, value: object) -> object:
        if value is None or value == "":
            return DATA_DIR / "workspace"
        path = Path(str(value))
        if not path.is_absolute():
            return ROOT_DIR / path
        return path

    @field_validator("db_sqlite_path", mode="before")
    @classmethod
    def _expand_sqlite_path(cls, value: object) -> object:
        if value is None or value == "":
            return DATA_DIR / "agent_workspace.db"
        path = Path(str(value))
        if not path.is_absolute():
            return ROOT_DIR / path
        return path

    @model_validator(mode="after")
    def _resolve_dialect_and_url(self) -> Settings:
        if self.database_url:
            url = self.database_url.strip()
            dialect = _dialect_from_url(url)
            object.__setattr__(self, "db_dialect", dialect)
            object.__setattr__(self, "database_url", _normalize_async_url(url, dialect))
            return self

        if self.db_dialect == "sqlite":
            self.db_sqlite_path.parent.mkdir(parents=True, exist_ok=True)
            sqlite_url = f"sqlite+aiosqlite:///{self.db_sqlite_path.as_posix()}"
            object.__setattr__(self, "database_url", sqlite_url)
            return self

        port = self.db_port
        if port is None:
            port = 5432 if self.db_dialect == "postgresql" else 3306

        user = quote_plus(self.db_user)
        password = quote_plus(self.db_password)
        if self.db_dialect == "postgresql":
            url = f"postgresql+asyncpg://{user}:{password}@{self.db_host}:{port}/{self.db_name}"
        else:
            url = (
                f"mysql+asyncmy://{user}:{password}@{self.db_host}:{port}/{self.db_name}"
                "?charset=utf8mb4"
            )
        object.__setattr__(self, "database_url", url)
        return self

    @property
    def is_sqlite(self) -> bool:
        return self.db_dialect == "sqlite"

    @property
    def cors_origin_list(self) -> list[str]:
        raw = [item.strip() for item in self.cors_origins.split(",") if item.strip()]
        return raw or ["*"]


def _dialect_from_url(url: str) -> Dialect:
    lowered = url.lower()
    if lowered.startswith("sqlite"):
        return "sqlite"
    if lowered.startswith("postgres") or "+asyncpg://" in lowered:
        return "postgresql"
    if lowered.startswith("mysql"):
        return "mysql"
    raise ValueError(f"Unsupported DATABASE_URL scheme: {url}")


def _normalize_async_url(url: str, dialect: Dialect) -> str:
    if dialect == "postgresql":
        if url.startswith("postgres://"):
            return "postgresql+asyncpg://" + url[len("postgres://") :]
        if url.startswith("postgresql://"):
            return "postgresql+asyncpg://" + url[len("postgresql://") :]
        return url
    if dialect == "mysql":
        if url.startswith("mysql://"):
            return "mysql+asyncmy://" + url[len("mysql://") :]
        if url.startswith("mysql+pymysql://"):
            return "mysql+asyncmy://" + url[len("mysql+pymysql://") :]
        return url
    if dialect == "sqlite":
        if url.startswith("sqlite:///"):
            return "sqlite+aiosqlite:///" + url[len("sqlite:///") :]
        return url
    return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
