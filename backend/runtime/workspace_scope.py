"""Per-conversation workspaces; optional local-repo root overrides the sandbox."""
from __future__ import annotations

from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path

workspace_scope: ContextVar[str] = ContextVar("workspace_scope", default="")
artifact_prefix: ContextVar[str] = ContextVar("artifact_prefix", default="")
# When set, file/shell tools operate under this absolute repo root instead of sandbox.
repo_root: ContextVar[str] = ContextVar("repo_root", default="")
repo_id: ContextVar[str] = ContextVar("repo_id", default="")
repo_ignore: ContextVar[tuple[str, ...]] = ContextVar("repo_ignore", default=())


def scoped_root(base: Path) -> Path:
    """Sandbox path for the current task (unchanged when no repo bound)."""
    scope = workspace_scope.get()
    return base / scope if scope else base


def active_work_root(sandbox_base: Path) -> Path:
    """Effective root for list/read/write/shell: local repo if bound, else sandbox."""
    bound = (repo_root.get() or "").strip()
    if bound:
        return Path(bound)
    return scoped_root(sandbox_base)


def scope_name(task_id: str) -> str:
    return sha256(task_id.encode()).hexdigest()[:20]


def in_repo_mode() -> bool:
    return bool((repo_root.get() or "").strip())
