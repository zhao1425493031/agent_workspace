"""workspaces, probe history, deploy releases, schedule job_kind

Revision ID: 20261215_0004
Revises: 20261215_0003
Create Date: 2026-12-15
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_0004"
down_revision = "20261215_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_workspaces_slug", "workspaces", ["slug"], unique=True)
    op.create_index("ix_workspaces_created_by", "workspaces", ["created_by"])

    op.create_table(
        "workspace_members",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("workspace_id", sa.String(length=36), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="operator"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("workspace_id", "user_id", name="uq_workspace_member"),
    )
    op.create_index("idx_workspace_member_user", "workspace_members", ["user_id"])

    op.create_table(
        "host_probe_history",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("host_id", sa.String(length=36), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False, server_default="ok"),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_host_probe_history_host_id", "host_probe_history", ["host_id"])
    op.create_index("idx_host_probe_host_created", "host_probe_history", ["host_id", "created_at"])

    op.create_table(
        "deploy_releases",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("task_id", sa.String(length=36), nullable=False, server_default=""),
        sa.Column("target", sa.String(length=120), nullable=False, server_default="local-static"),
        sa.Column("dest_path", sa.Text(), nullable=False, server_default=""),
        sa.Column("backup_path", sa.Text(), nullable=False, server_default=""),
        sa.Column("preview_url", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("file_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_deploy_task", "deploy_releases", ["task_id"])

    with op.batch_alter_table("schedules") as batch:
        batch.add_column(
            sa.Column("job_kind", sa.String(length=32), nullable=False, server_default="task")
        )
    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("workspace_id", sa.String(length=36), nullable=True))
        batch.create_index("ix_tasks_workspace_id", ["workspace_id"])


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.drop_index("ix_tasks_workspace_id")
        batch.drop_column("workspace_id")
    with op.batch_alter_table("schedules") as batch:
        batch.drop_column("job_kind")
    op.drop_table("deploy_releases")
    op.drop_table("host_probe_history")
    op.drop_table("workspace_members")
    op.drop_table("workspaces")
