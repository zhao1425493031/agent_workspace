"""Per-conversation workspaces; parallel specialists get independent subfolders."""
from contextvars import ContextVar
from pathlib import Path
from hashlib import sha256

workspace_scope: ContextVar[str] = ContextVar("workspace_scope", default="")
artifact_prefix: ContextVar[str] = ContextVar("artifact_prefix", default="")


def scoped_root(base: Path) -> Path:
    scope = workspace_scope.get()
    return base / scope if scope else base


def scope_name(task_id: str) -> str:
    return sha256(task_id.encode()).hexdigest()[:20]
