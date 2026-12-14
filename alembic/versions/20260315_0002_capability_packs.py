"""capability packs, agent skill binding, media jobs

Revision ID: 20260315_0002
Revises: 20260314_0001
Create Date: 2026-03-15

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260315_0002"
down_revision: Union[str, None] = "20260314_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return name in insp.get_table_names()


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    try:
        cols = {c["name"] for c in insp.get_columns(table)}
    except Exception:
        return False
    return column in cols


def upgrade() -> None:
    if not _has_table("capability_packs"):
        op.create_table(
            "capability_packs",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("pack_id", sa.String(length=120), nullable=False),
            sa.Column("name", sa.String(length=200), nullable=False, server_default=""),
            sa.Column("version", sa.String(length=64), nullable=False, server_default="0.0.0"),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("source", sa.String(length=32), nullable=False, server_default="local"),
            sa.Column("source_uri", sa.String(length=512), nullable=False, server_default=""),
            sa.Column("manifest_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("policies_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("signature", sa.String(length=256), nullable=False, server_default=""),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
            sa.Column("installed_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("ix_capability_packs_pack_id", "capability_packs", ["pack_id"], unique=True)

    if not _has_table("media_jobs"):
        op.create_table(
            "media_jobs",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("task_id", sa.String(length=36), nullable=False),
            sa.Column("kind", sa.String(length=64), nullable=False, server_default="ffmpeg"),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
            sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("result_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("error_message", sa.Text(), nullable=False, server_default=""),
            sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("lease_owner", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_media_jobs_task_id", "media_jobs", ["task_id"])
        op.create_index("ix_media_jobs_status", "media_jobs", ["status"])

    if _has_table("agents") and not _has_column("agents", "skill_ids"):
        op.add_column(
            "agents",
            sa.Column("skill_ids", sa.Text(), nullable=False, server_default="[]"),
        )
    if _has_table("agents") and not _has_column("agents", "pack_id"):
        op.add_column(
            "agents",
            sa.Column("pack_id", sa.String(length=120), nullable=True),
        )


def downgrade() -> None:
    if _has_table("agents") and _has_column("agents", "pack_id"):
        op.drop_column("agents", "pack_id")
    if _has_table("agents") and _has_column("agents", "skill_ids"):
        op.drop_column("agents", "skill_ids")
    if _has_table("media_jobs"):
        op.drop_table("media_jobs")
    if _has_table("capability_packs"):
        op.drop_table("capability_packs")
