from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from backend.core.config import DATA_DIR
from backend.db.session import session_scope
from backend.models.runtime import Artifact
from backend.runtime.events import emit_event


def artifacts_root() -> Path:
    root = DATA_DIR / "artifacts"
    root.mkdir(parents=True, exist_ok=True)
    return root


def guess_content_type(name: str) -> str:
    suffix = Path(name).suffix.lower()
    return {
        ".md": "text/markdown",
        ".json": "application/json",
        ".html": "text/html",
        ".csv": "text/csv",
        ".txt": "text/plain",
        ".py": "text/x-python",
        ".yml": "text/yaml",
        ".yaml": "text/yaml",
    }.get(suffix, "text/plain")


async def save_artifact(
    task_id: str,
    name: str,
    body: str | bytes,
    content_type: str | None = None,
) -> str:
    """Upsert artifact by (task_id, name) so rewrite does not create duplicates."""
    task_dir = artifacts_root() / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(name).name or "artifact.md"
    path = task_dir / safe_name
    data = body.encode("utf-8") if isinstance(body, str) else body
    path.write_bytes(data)
    rel = str(path.relative_to(DATA_DIR)).replace("\\", "/")
    ctype = content_type or guess_content_type(safe_name)
    now = datetime.now(timezone.utc)

    async with session_scope() as session:
        existing = (
            await session.execute(
                select(Artifact).where(Artifact.task_id == task_id, Artifact.name == safe_name)
            )
        ).scalar_one_or_none()
        if existing:
            existing.content_type = ctype
            existing.relative_path = rel
            existing.size_bytes = len(data)
            artifact_id = existing.id
            created = False
        else:
            artifact_id = str(uuid.uuid4())
            session.add(
                Artifact(
                    id=artifact_id,
                    task_id=task_id,
                    name=safe_name,
                    content_type=ctype,
                    relative_path=rel,
                    size_bytes=len(data),
                    created_at=now,
                )
            )
            created = True

    await emit_event(
        task_id,
        "artifact",
        title=f"产物：{safe_name}",
        content=f"{'已更新' if not created else '已保存'} {safe_name} ({len(data)} bytes)",
        payload={"artifact_id": artifact_id, "name": safe_name, "path": rel, "updated": not created},
        log_level="success",
    )
    return artifact_id
