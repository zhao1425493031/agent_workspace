"""local_repos + tasks.repo_id

Revision ID: 20261215_0005
Revises: 20261215_0004
Create Date: 2026-12-15
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_0005"
down_revision = "20261215_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "local_repos",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("root_path", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("ignore_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("name"),
    )
    op.create_index("ix_local_repos_created_by", "local_repos", ["created_by"])
    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("repo_id", sa.String(length=36), nullable=True))
        batch.create_index("ix_tasks_repo_id", ["repo_id"])


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.drop_index("ix_tasks_repo_id")
        batch.drop_column("repo_id")
    op.drop_table("local_repos")
