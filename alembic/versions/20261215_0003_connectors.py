"""data sources and host targets

Revision ID: 20261215_0003
Revises: 20260315_0002
Create Date: 2026-12-15

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20261215_0003"
down_revision: Union[str, None] = "20260315_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return name in insp.get_table_names()


def upgrade() -> None:
    if not _has_table("data_sources"):
        op.create_table(
            "data_sources",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("kind", sa.String(length=32), nullable=False, server_default="sqlite"),
            sa.Column("dsn_encrypted", sa.Text(), nullable=False, server_default=""),
            sa.Column("table_allowlist_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("ssh_host_id", sa.String(length=36), nullable=True),
            sa.Column("remote_host", sa.String(length=255), nullable=False, server_default="127.0.0.1"),
            sa.Column("remote_port", sa.Integer(), nullable=False, server_default="5432"),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_data_sources_name", "data_sources", ["name"], unique=True)

    if not _has_table("host_targets"):
        op.create_table(
            "host_targets",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("host", sa.String(length=255), nullable=False),
            sa.Column("port", sa.Integer(), nullable=False, server_default="22"),
            sa.Column("username", sa.String(length=120), nullable=False, server_default="root"),
            sa.Column("auth_type", sa.String(length=16), nullable=False, server_default="key"),
            sa.Column("secret_encrypted", sa.Text(), nullable=False, server_default=""),
            sa.Column(
                "check_allowlist_json",
                sa.Text(),
                nullable=False,
                server_default='["uptime","disk","memory","load"]',
            ),
            sa.Column("tags_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("last_status_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_host_targets_name", "host_targets", ["name"], unique=True)


def downgrade() -> None:
    if _has_table("data_sources"):
        op.drop_table("data_sources")
    if _has_table("host_targets"):
        op.drop_table("host_targets")
