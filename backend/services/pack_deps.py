from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any


def check_pack_dependencies(manifest: dict[str, Any], policies: dict[str, Any] | None = None) -> dict[str, Any]:
    """Probe env vars / binaries declared by a pack manifest or policies.json."""
    policies = policies or {}
    merged = {**(manifest.get("policies") or {}), **policies}
    requires_env = [str(x) for x in (merged.get("requires_env") or []) if str(x).strip()]
    requires_bin = [str(x) for x in (merged.get("requires_binaries") or []) if str(x).strip()]
    # Heuristics from known packs / tools
    tools = [str(x) for x in (manifest.get("tools") or [])]
    if "ffmpeg_edit" in tools and "ffmpeg" not in requires_bin:
        requires_bin.append("ffmpeg")
    if "browser_navigate" in tools or "browser_click" in tools:
        if "playwright" not in requires_bin:
            requires_bin.append("playwright")

    missing_env = [name for name in requires_env if not (os.environ.get(name) or "").strip()]
    # Also accept values from pydantic settings / .env already loaded into process
    if missing_env:
        try:
            from backend.core.config import get_settings

            settings = get_settings()
            still: list[str] = []
            for name in missing_env:
                attr = name.lower()
                if hasattr(settings, attr) and str(getattr(settings, attr) or "").strip():
                    continue
                still.append(name)
            missing_env = still
        except Exception:  # noqa: BLE001
            pass

    missing_bin: list[str] = []
    notes: list[str] = []
    for name in requires_bin:
        key = name.lower().strip()
        if key in {"ffmpeg", "ffprobe"}:
            if shutil.which(key) is None:
                missing_bin.append(key)
                notes.append(f"未找到 {key}，请安装并加入 PATH（Docker 镜像已含 ffmpeg）。")
        elif key == "playwright":
            try:
                import playwright  # noqa: F401
            except Exception:  # noqa: BLE001
                missing_bin.append("playwright")
                notes.append("未安装 playwright：pip install playwright && playwright install chromium")
        elif key == "docker":
            if shutil.which("docker") is None:
                missing_bin.append("docker")
                notes.append("未找到 docker CLI；SHELL_BACKEND=docker 时需要。")
        else:
            if shutil.which(key) is None:
                missing_bin.append(key)

    ok = not missing_env and not missing_bin
    return {
        "ok": ok,
        "requires_env": requires_env,
        "requires_binaries": requires_bin,
        "missing_env": missing_env,
        "missing_binaries": missing_bin,
        "notes": notes,
        "hint": (
            "依赖齐全"
            if ok
            else "部分依赖缺失：能力可安装，但相关工具可能降级或失败。"
        ),
    }


def check_local_pack_dir(pack_dir: Path) -> dict[str, Any]:
    import json

    manifest: dict[str, Any] = {}
    policies: dict[str, Any] = {}
    mp = pack_dir / "manifest.json"
    pp = pack_dir / "policies.json"
    if mp.is_file():
        try:
            manifest = json.loads(mp.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            manifest = {}
    if pp.is_file():
        try:
            policies = json.loads(pp.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            policies = {}
    result = check_pack_dependencies(manifest if isinstance(manifest, dict) else {}, policies)
    result["pack_id"] = str((manifest or {}).get("id") or pack_dir.name)
    result["path"] = str(pack_dir)
    return result
