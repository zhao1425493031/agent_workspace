from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from backend.core.config import DATA_DIR, get_settings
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


async def deploy_static(task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    """Copy sandbox files to a pre-registered local publish target and register artifact index."""
    settings = get_settings()
    source = str(args.get("source") or ".").strip() or "."
    target_name = str(args.get("target") or "local-static").strip()
    targets_raw = getattr(settings, "deploy_targets_json", "") or ""
    try:
        targets = json.loads(targets_raw) if targets_raw.strip() else {}
    except json.JSONDecodeError:
        targets = {}
    if not targets:
        # Default safe target under data/publish/<task>
        targets = {"local-static": str(DATA_DIR / "publish")}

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

    index = {
        "target": target_name,
        "dest": str(dest),
        "files": copied[:200],
        "file_count": len(copied),
    }
    await save_artifact(
        task_id,
        f"deploy/{target_name}-index.json",
        json.dumps(index, ensure_ascii=False, indent=2),
        content_type="application/json",
    )
    return True, (
        f"已发布到目标 {target_name}\n路径：{dest}\n文件数：{len(copied)}\n"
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
