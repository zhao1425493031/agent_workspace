from __future__ import annotations

import uuid
from datetime import datetime, timezone

from backend.db.session import session_scope
from backend.models.audit import AuditLog


async def write_audit(
    *,
    action: str,
    actor: str = "",
    role: str = "",
    resource: str = "",
    detail: str = "",
) -> None:
    async with session_scope() as session:
        session.add(
            AuditLog(
                id=str(uuid.uuid4()),
                action=action[:120],
                actor=(actor or "")[:120],
                role=(role or "")[:32],
                resource=(resource or "")[:200],
                detail=(detail or "")[:4000],
                created_at=datetime.now(timezone.utc),
            )
        )
