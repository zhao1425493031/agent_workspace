from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.db.base import Base


class DataSource(Base):
    """Read-only business DB connector for AI retrieval."""

    __tablename__ = "data_sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, default="sqlite")
    # Encrypted DSN / path. sqlite: absolute or relative path; others: SQLAlchemy URL without +driver.
    dsn_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # JSON list of table/view names; empty = none (must opt-in)
    table_allowlist_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    # Optional SSH jump host id (host_targets.id)
    ssh_host_id: Mapped[str | None] = mapped_column(String(36), nullable=True, default=None)
    # Remote DB host/port when using SSH tunnel (local side binds ephemeral)
    remote_host: Mapped[str] = mapped_column(String(255), nullable=False, default="127.0.0.1")
    remote_port: Mapped[int] = mapped_column(Integer, nullable=False, default=5432)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class HostTarget(Base):
    """Pre-registered SSH host for monitoring (command allowlist only)."""

    __tablename__ = "host_targets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False, default=22)
    username: Mapped[str] = mapped_column(String(120), nullable=False, default="root")
    auth_type: Mapped[str] = mapped_column(String(16), nullable=False, default="key")
    # Encrypted private key PEM or password
    secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # JSON list of check ids from ALLOWED_HOST_CHECKS
    check_allowlist_json: Mapped[str] = mapped_column(
        Text, nullable=False, default='["uptime","disk","memory","load"]'
    )
    tags_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    last_status_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
