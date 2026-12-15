from __future__ import annotations

import json
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.core.config import DATA_DIR, get_settings
from backend.db.session import session_scope
from backend.models.workspace import DeployRelease
from backend.runtime.artifacts import save_artifact
from backend.runtime.workspace_scope import scoped_root


def _sandbox() -> Path:
    root = scoped_root(Path(get_settings().workspace_sandbox_dir))
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _safe_rel(root: Path, relative: str) -> Path:
    candidate = (root / (relative or ".")).resolve()
    if root != candidate and root not in candidate.parents:
        raise ValueError("路径越出工作区沙箱")
    return candidate


def _targets() -> dict[str, str]:
    settings = get_settings()
    targets_raw = getattr(settings, "deploy_targets_json", "") or ""
    try:
        targets = json.loads(targets_raw) if targets_raw.strip() else {}
    except json.JSONDecodeError:
        targets = {}
    if not targets:
        targets = {"local-static": str(DATA_DIR / "publish")}
    return {str(k): str(v) for k, v in targets.items()}


async def deploy_static(task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    """Copy sandbox files to a pre-registered local publish target; keep backup for rollback."""
    source = str(args.get("source") or ".").strip() or "."
    target_name = str(args.get("target") or "local-static").strip()
    targets = _targets()
    if target_name not in targets:
        return False, f"未知发布目标：{target_name}（已配置：{', '.join(targets) or '无'}）"

    root = _sandbox()
    try:
        src = _safe_rel(root, source)
    except ValueError as exc:
        return False, str(exc)
    if not src.exists():
        return False, f"源路径不存在：{source}"

    dest_root = Path(targets[target_name])
    dest = dest_root / task_id[:12]
    backup = dest_root / "_backups" / f"{task_id[:12]}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    if dest.exists():
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(dest, backup)
    else:
        backup.mkdir(parents=True, exist_ok=True)

    dest.mkdir(parents=True, exist_ok=True)
    if src.is_file():
        shutil.copy2(src, dest / src.name)
        copied = [src.name]
    else:
        copied = []
        for path in src.rglob("*"):
            if path.is_file():
                rel = path.relative_to(src)
                out = dest / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, out)
                copied.append(str(rel).replace("\\", "/"))

    preview = f"/publish/{task_id[:12]}/"
    index = {
        "target": target_name,
        "dest": str(dest),
        "backup": str(backup),
        "preview_url": preview,
        "files": copied[:200],
        "file_count": len(copied),
    }
    await save_artifact(
        task_id,
        f"deploy/{target_name}-index.json",
        json.dumps(index, ensure_ascii=False, indent=2),
        content_type="application/json",
    )
    release_id = str(uuid.uuid4())
    async with session_scope() as session:
        # mark previous active for same dest as superseded
        from sqlalchemy import select

        prev = (
            await session.execute(
                select(DeployRelease).where(
                    DeployRelease.dest_path == str(dest),
                    DeployRelease.status == "active",
                )
            )
        ).scalars().all()
        for p in prev:
            p.status = "superseded"
        session.add(
            DeployRelease(
                id=release_id,
                task_id=task_id,
                target=target_name,
                dest_path=str(dest),
                backup_path=str(backup),
                preview_url=preview,
                file_count=len(copied),
                status="active",
                created_at=datetime.now(timezone.utc),
            )
        )
    return True, (
        f"已发布到目标 {target_name}\n路径：{dest}\n备份：{backup}\n"
        f"预览：{preview}\n发布 ID：{release_id}\n文件数：{len(copied)}\n"
        f"示例：{', '.join(copied[:8])}"
    )


async def deploy_compose_hint(task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    """Generate a docker-compose snippet for the sandbox app (does not SSH remotely)."""
    service = str(args.get("service") or "app").strip() or "app"
    image = str(args.get("image") or "app:local").strip()
    port = int(args.get("port") or 8080)
    compose = (
        f"services:\n"
        f"  {service}:\n"
        f"    image: {image}\n"
        f"    ports:\n"
        f"      - \"{port}:{port}\"\n"
        f"    restart: unless-stopped\n"
    )
    rel = str(args.get("path") or "deploy/docker-compose.yml")
    await save_artifact(task_id, rel, compose, content_type="text/yaml")
    root = _sandbox()
    out = root / rel
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(compose, encoding="utf-8")
    return True, f"已生成 compose 草稿：{rel}（需人工/CI 应用到目标集群）"
