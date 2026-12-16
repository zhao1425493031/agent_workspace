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
    app_version: str = "3.3.0"
    app_env: Literal["development", "production"] = "development"
    debug: bool = False
    secret_key: str = "dev-change-me-agent-workspace-secret"
    secret_key_previous: str = ""
    api_token: str = ""
    # Comma-separated extra tokens as token:role (admin|operator|viewer)
    api_tokens_extra: str = ""
    # Default local admin (seeded on boot). Change in production.
    admin_password: str = "admin123"
    local_login_enabled: bool = True
    run_mode: Literal["all", "api", "worker"] = "all"

    host: str = "127.0.0.1"
    port: int = 8020
    reload: bool = False
    redis_url: str = ""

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
    # Many Bedrock / gateway models reject `temperature`; default off to match working requests.
    llm_send_temperature: bool = False
    llm_max_retries: int = 2
    agent_max_steps: int = 12
    approval_timeout_sec: int = 180
    workspace_sandbox_dir: Path = DATA_DIR / "workspace"
    auto_approve_write_tools: bool = False
    shell_timeout_sec: int = 30
    shell_max_output_chars: int = 8000
    shell_backend: Literal["process", "docker"] = "process"
    shell_allowlist: str = "python,python3,pip,pytest,node,npm,npx,git,ls,dir,type,cat,echo,pwd,whoami,rg,findstr,ffmpeg,ffprobe,ruff"
    shell_allowlist_production: str = "python,python3,pytest,node,npm,npx,git,ls,dir,type,cat,echo,pwd,whoami,rg,findstr,ffmpeg,ffprobe,ruff"
    docker_image: str = "python:3.11-slim"
    docker_network_disabled: bool = True
    docker_run_hardened: bool = True
    memory_inject_limit: int = 5
    memory_summary_max_chars: int = 2000
    # How many recent memories to score in-process (personal use; no pgvector needed)
    memory_search_scan_limit: int = 500
    # Drop weak hash-embedding hits from prompt inject (UI + system prompt)
    memory_inject_min_score: float = 0.35
    memory_auto_min_chars: int = 80
    memory_auto_dedupe_threshold: float = 0.92
    memory_auto_task_only: bool = True
    # When openai_compatible fails at write time, still store local hash (runtime-safe)
    embedding_strict_write: bool = False
    # Local repo workspace: allow `git push` (default off)
    repo_git_allow_push: bool = False
    llm_stream: bool = True
    context_max_messages: int = 24
    context_summarize_chars: int = 6000
    context_use_llm_summary: bool = False
    intent_route_llm: bool = False
    worker_concurrency: int = 2
    browser_enabled: bool = True
    browser_timeout_sec: int = 30
    skills_dir: Path = ROOT_DIR / "skills"
    packs_dir: Path = ROOT_DIR / "packs"
    eval_dir: Path = ROOT_DIR / "evals"
    # JSON map of deploy target name -> absolute/relative directory
    deploy_targets_json: str = ""
    # media worker / video generation
    worker_kind: Literal["general", "media"] = "general"
    media_worker_enabled: bool = False
    video_gen_base_url: str = ""
    video_gen_api_key: str = ""
    video_gen_model: str = "default"
    # schema: create_all_compat keeps DX; alembic_preferred runs upgrade when possible
    schema_bootstrap: Literal["create_all_compat", "alembic_only"] = "create_all_compat"
    auto_install_packs: bool = True
    pack_registry_url: str = ""
    scheduler_enabled: bool = True
    scheduler_poll_sec: float = 15.0
    rate_limit_per_minute: int = 120
    quota_tasks_per_day: int = 0
    quota_tokens_per_month: int = 0
    egress_allowlist: str = ""
    approval_chain: str = ""
    audit_retention_days: int = 90
    alert_webhook_url: str = ""
    alert_cpu_percent: float = 90.0
    alert_memory_percent: float = 90.0

    # OIDC SSO
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = "http://127.0.0.1:8020/api/auth/oidc/callback"
    oidc_scopes: str = "openid profile email"
    oidc_role_claim: str = "groups"
    oidc_admin_groups: str = "admin,admins"
    oidc_operator_groups: str = "operator,operators,developers"
    oidc_viewer_groups: str = "viewer,viewers,readonly"

    # Embeddings / observability
    embedding_provider: Literal["local", "openai_compatible"] = "local"
    embedding_base_url: str = ""
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    otel_enabled: bool = False
    otel_exporter_otlp_endpoint: str = ""

    cors_origins: str = Field(default="*")

    # Logging: daily files under LOG_DIR, split every LOG_MAX_BYTES
    log_dir: Path = ROOT_DIR / "logs"
    log_level: str = "INFO"
    log_max_bytes: int = 10 * 1024 * 1024
    log_backup_count: int = 20
    log_retention_days: int = 14

    @field_validator("skills_dir", "packs_dir", "eval_dir", "log_dir", mode="before")
    @classmethod
    def _expand_dirs(cls, value: object) -> object:
        if value is None or value == "":
            return value
        path = Path(str(value))
        if not path.is_absolute():
            return ROOT_DIR / path
        return path

    @property
    def shell_allowlist_set(self) -> set[str]:
        raw = self.shell_allowlist
        if self.app_env == "production" and self.shell_allowlist_production.strip():
            raw = self.shell_allowlist_production
        return {x.strip().lower() for x in raw.split(",") if x.strip()}

    @property
    def egress_allowlist_set(self) -> set[str]:
        return {x.strip().lower() for x in self.egress_allowlist.split(",") if x.strip()}

    @property
    def api_token_roles(self) -> dict[str, str]:
        """Map token -> role. Primary API_TOKEN is always admin."""
        mapping: dict[str, str] = {}
        primary = (self.api_token or "").strip()
        if primary:
            mapping[primary] = "admin"
        for part in (self.api_tokens_extra or "").split(","):
            part = part.strip()
            if not part:
                continue
            if ":" in part:
                tok, role = part.rsplit(":", 1)
                tok, role = tok.strip(), role.strip().lower() or "operator"
            else:
                tok, role = part, "operator"
            if tok:
                mapping[tok] = role if role in {"admin", "operator", "viewer"} else "operator"
        return mapping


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
