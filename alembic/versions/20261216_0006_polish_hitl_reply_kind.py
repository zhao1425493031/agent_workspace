"""task_messages.reply_kind + tasks.pending_hitl_id

Revision ID: 20261216_0006
Revises: 20261215_0005
Create Date: 2026-12-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261216_0006"
down_revision = "20261215_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("task_messages") as batch:
        batch.add_column(
            sa.Column("reply_kind", sa.String(length=16), nullable=False, server_default="followup")
        )
    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("pending_hitl_id", sa.String(length=36), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.drop_column("pending_hitl_id")
    with op.batch_alter_table("task_messages") as batch:
        batch.drop_column("reply_kind")
