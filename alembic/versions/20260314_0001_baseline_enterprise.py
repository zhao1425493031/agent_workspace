"""baseline enterprise columns

Revision ID: 20260314_0001
Revises:
Create Date: 2026-03-14

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260314_0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    try:
        cols = {c["name"] for c in insp.get_columns(table)}
    except Exception:
        return False
    return column in cols


def upgrade() -> None:
    # Ensure tables exist for greenfield; existing DBs rely on create_all + this additive migration.
    if not _has_column("tasks", "created_by"):
        op.add_column("tasks", sa.Column("created_by", sa.String(length=64), nullable=True))
        try:
            op.create_index("ix_tasks_created_by", "tasks", ["created_by"])
        except Exception:
            pass
    if not _has_column("task_memories", "created_by"):
        op.add_column("task_memories", sa.Column("created_by", sa.String(length=64), nullable=True))
        try:
            op.create_index("ix_task_memories_created_by", "task_memories", ["created_by"])
        except Exception:
            pass
    if not _has_column("approvals", "approval_chain_json"):
        op.add_column(
            "approvals",
            sa.Column("approval_chain_json", sa.Text(), nullable=False, server_default="[]"),
        )
    if not _has_column("approvals", "approval_step"):
        op.add_column(
            "approvals",
            sa.Column("approval_step", sa.Integer(), nullable=False, server_default="0"),
        )


def downgrade() -> None:
    if _has_column("approvals", "approval_step"):
        op.drop_column("approvals", "approval_step")
    if _has_column("approvals", "approval_chain_json"):
        op.drop_column("approvals", "approval_chain_json")
    if _has_column("task_memories", "created_by"):
        try:
            op.drop_index("ix_task_memories_created_by", table_name="task_memories")
        except Exception:
            pass
        op.drop_column("task_memories", "created_by")
    if _has_column("tasks", "created_by"):
        try:
            op.drop_index("ix_tasks_created_by", table_name="tasks")
        except Exception:
            pass
        op.drop_column("tasks", "created_by")
