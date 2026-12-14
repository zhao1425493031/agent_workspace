from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from backend.core.config import DATA_DIR
from backend.db.session import session_scope
from backend.models.runtime import Artifact
from backend.runtime.events import emit_event


def artifacts_root() -> Path:
    root = DATA_DIR / "artifacts"
    root.mkdir(parents=True, exist_ok=True)
    return root


async def save_artifact(
    task_id: str,
    name: str,
    body: str | bytes,
    content_type: str = "text/markdown",
) -> str:
    task_dir = artifacts_root() / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(name).name or "artifact.md"
    path = task_dir / safe_name
    data = body.encode("utf-8") if isinstance(body, str) else body
    path.write_bytes(data)
    rel = str(path.relative_to(DATA_DIR)).replace("\\", "/")
    artifact_id = str(uuid.uuid4())

    async with session_scope() as session:
        session.add(
            Artifact(
                id=artifact_id,
                task_id=task_id,
                name=safe_name,
                content_type=content_type,
                relative_path=rel,
                size_bytes=len(data),
                created_at=datetime.now(timezone.utc),
            )
        )

    await emit_event(
        task_id,
        "artifact",
        title=f"产物：{safe_name}",
        content=f"已保存 {safe_name} ({len(data)} bytes)",
        payload={"artifact_id": artifact_id, "name": safe_name, "path": rel},
        log_level="success",
    )
    return artifact_id
