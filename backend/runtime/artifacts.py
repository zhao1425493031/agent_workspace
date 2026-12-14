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


def normalize_artifact_name(name: str) -> str:
    """Keep sandbox-relative posix path; reject absolute / parent traversal."""
    raw = (name or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/"):
        raise ValueError("产物路径无效")
    if len(raw) >= 2 and raw[1] == ":":
        raise ValueError("产物路径无效")
    parts: list[str] = []
    for part in raw.split("/"):
        if part in {"", "."}:
            continue
        if part == "..":
            raise ValueError("产物路径不允许包含 ..")
        parts.append(part)
    if not parts:
        raise ValueError("产物路径无效")
    return "/".join(parts)


def guess_content_type(name: str) -> str:
    suffix = Path(name).suffix.lower()
    return {
        ".zip": "application/zip",
        ".md": "text/markdown",
        ".json": "application/json",
        ".html": "text/html",
        ".htm": "text/html",
        ".css": "text/css",
        ".js": "text/javascript",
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
    """Upsert artifact by (task_id, name). ``name`` may be ``pages/index.html``."""
    safe_name = normalize_artifact_name(name)
    task_dir = (artifacts_root() / task_id).resolve()
    task_dir.mkdir(parents=True, exist_ok=True)
    path = (task_dir / Path(*safe_name.split("/"))).resolve()
    if path != task_dir and task_dir not in path.parents:
        raise ValueError("产物路径越界")

    path.parent.mkdir(parents=True, exist_ok=True)
    data = body.encode("utf-8") if isinstance(body, str) else body
    path.write_bytes(data)
    rel = str(path.relative_to(DATA_DIR.resolve())).replace("\\", "/")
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
