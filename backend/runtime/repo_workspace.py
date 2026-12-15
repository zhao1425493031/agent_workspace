from __future__ import annotations

import json
import re
from pathlib import Path

from backend.core.config import get_settings

# Directories / files never listed or auto-walked inside a local repo.
DEFAULT_IGNORE_NAMES = {
    ".git",
    ".svn",
    ".hg",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".next",
    ".turbo",
    "coverage",
    ".idea",
    ".vscode",
    "target",
    "vendor",
}


def is_ignored_name(name: str, extra: list[str] | None = None) -> bool:
    n = (name or "").strip()
    if not n:
        return True
    if n in DEFAULT_IGNORE_NAMES:
        return True
    if n.startswith(".") and n not in {".env.example", ".gitignore", ".editorconfig"}:
        # keep common config; hide other dotdirs/files from list_dir noise
        if n in {".env"}:
            return True
    for pat in extra or []:
        p = str(pat).strip()
        if not p:
            continue
        if p.endswith("*") and n.startswith(p[:-1]):
            return True
        if n == p:
            return True
    return False


def parse_ignore_json(raw: str | None) -> list[str]:
    try:
        data = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    return [str(x).strip() for x in data if str(x).strip()]


def validate_repo_root(path_str: str) -> Path:
    """Resolve and validate a registered repo root (must exist as directory)."""
    raw = (path_str or "").strip().strip('"')
    if not raw:
        raise ValueError("仓库路径为空")
    root = Path(raw).expanduser().resolve()
    if not root.exists():
        raise ValueError(f"路径不存在：{root}")
    if not root.is_dir():
        raise ValueError(f"不是目录：{root}")
    # Reject obviously dangerous roots
    parts = {p.lower() for p in root.parts}
    if root.anchor and len(root.parts) <= 1:
        raise ValueError("不能登记盘符根目录")
    forbidden = {"windows", "system32", "program files", "program files (x86)"}
    if any(f in parts for f in forbidden):
        raise ValueError("禁止登记系统目录")
    return root


def safe_under_root(root: Path, relative: str) -> Path:
    rel = (relative or ".").replace("\\", "/").lstrip("/")
    # block absolute and parent escapes in the relative string
    if re.match(r"^[a-zA-Z]:", rel) or rel.startswith("/"):
        raise ValueError("禁止绝对路径")
    candidate = (root / rel).resolve()
    if root != candidate and root not in candidate.parents:
        raise ValueError("路径越出已登记仓库")
    return candidate


def git_command_blocked(argv: list[str]) -> str | None:
    """Return error message if git subcommand is disallowed."""
    if not argv:
        return None
    exe = Path(argv[0]).name.lower()
    if exe.endswith(".exe"):
        exe = exe[:-4]
    if exe != "git":
        return None
    settings = get_settings()
    # find subcommand (skip global flags)
    sub = ""
    for a in argv[1:]:
        if a.startswith("-"):
            continue
        sub = a.lower()
        break
    dangerous = {
        "push",
        "remote",
        "rebase",
        "reset",
        "clean",
        "checkout",
        "switch",
        "branch",
        "tag",
        "stash",
        "filter-branch",
        "filter-repo",
    }
    if sub in dangerous:
        if sub == "push" and getattr(settings, "repo_git_allow_push", False):
            return None
        return (
            f"已拦截 git {sub or '…'}。"
            "默认仅允许 status/diff/log/add/commit/show/blame；"
            "push 需 REPO_GIT_ALLOW_PUSH=true。"
        )
    return None
