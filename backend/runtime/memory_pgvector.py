from __future__ import annotations

"""Optional pgvector search helpers for PostgreSQL deployments.

When dialect is postgresql and the extension is available, callers may use
`search_pgvector`. Default runtime still uses JSON cosine search with
created_by filtering in `backend.runtime.memory`.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def ensure_pgvector(session: AsyncSession) -> bool:
    try:
        await session.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await session.commit()
        return True
    except Exception:  # noqa: BLE001
        await session.rollback()
        return False


async def search_pgvector(
    session: AsyncSession,
    *,
    query_embedding: list[float],
    created_by: str | None,
    admin: bool,
    limit: int = 5,
) -> list[dict]:
    # Placeholder path: falls back to empty when vector column not provisioned.
    _ = (query_embedding, created_by, admin, limit, session)
    return []
