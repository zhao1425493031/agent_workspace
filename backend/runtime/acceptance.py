"""Deterministic file acceptance, separate from the model's stopping decision."""
from __future__ import annotations

import ast
import json
from collections.abc import Awaitable, Callable
from pathlib import Path

from sqlalchemy import select

from backend.db.session import session_scope
from backend.models.repos import LocalRepo
from backend.models.runtime import Artifact, TaskEvent
from backend.models.task import Task
from backend.runtime import artifacts
from backend.runtime.delivery import extract_embedded_files

AcceptanceHook = Callable[[str, str, str, str], Awaitable[list[str]] | list[str]]
_HOOKS: list[AcceptanceHook] = []

_ACCEPT_SUFFIXES = {
    ".html",
    ".htm",
    ".py",
    ".json",
    ".md",
    ".txt",
    ".js",
    ".ts",
    ".sh",
    ".go",
    ".rs",
    ".java",
    ".css",
    ".csv",
}


def register_acceptance_hook(hook: AcceptanceHook) -> None:
    """Extension point for enterprise/business acceptance checks."""
    _HOOKS.append(hook)


def validate_content(name: str, content: str) -> str | None:
    if not content.strip():
        return f"{name} 为空文件"
    suffix = Path(name).suffix.lower()
    try:
        if suffix == ".py":
            ast.parse(content)
        elif suffix == ".json":
            json.loads(content)
        elif suffix in {".html", ".htm"}:
            lower = content.lower()
            if "<html" not in lower or "</html>" not in lower or "<body" not in lower:
                return f"{name} 不是完整 HTML 文档"
    except (SyntaxError, ValueError) as exc:
        return f"{name} 语法无效：{exc}"
    return None


def _parse_payload(raw: str | None) -> dict:
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


async def _candidates_from_repo_writes(task_id: str) -> dict[str, str]:
    """Files written into a bound local repo count as deliverables (not only sandbox artifacts)."""
    out: dict[str, str] = {}
    async with session_scope() as session:
        task = await session.get(Task, task_id)
        rid = getattr(task, "repo_id", None) if task else None
        if not rid:
            return out
        repo = await session.get(LocalRepo, rid)
        if repo is None or not (repo.root_path or "").strip():
            return out
        root = Path(repo.root_path).expanduser()
        try:
            root = root.resolve()
        except OSError:
            return out
        if not root.is_dir():
            return out
        events = (
            await session.execute(
                select(TaskEvent)
                .where(TaskEvent.task_id == task_id, TaskEvent.event_type == "repo_write")
                .order_by(TaskEvent.seq.asc())
            )
        ).scalars().all()
        from backend.runtime.repo_workspace import safe_under_root

        for ev in events:
            payload = _parse_payload(ev.payload_json)
            rel = str(payload.get("path") or "").strip().replace("\\", "/")
            if not rel:
                continue
            suffix = Path(rel).suffix.lower()
            if suffix not in _ACCEPT_SUFFIXES:
                continue
            try:
                path = safe_under_root(root, rel)
            except ValueError:
                continue
            if not path.is_file() or path.stat().st_size > 2_000_000:
                continue
            out.setdefault(rel, path.read_text(encoding="utf-8", errors="replace"))
    return out


async def check_delivery(task_id: str, latest: str, kind: str, text: str) -> list[str]:
    # Only explicit file-production requests have file acceptance requirements.
    explicit = any(
        k in latest.lower()
        for k in (
            "制作",
            "生成",
            "创建",
            "做一个",
            "做一版",
            "开发",
            "写一个",
            "导出",
            "build ",
            "create ",
            "write ",
        )
    )
    if not explicit:
        return []
    candidates = dict(extract_embedded_files(text))
    async with session_scope() as session:
        rows = (await session.execute(select(Artifact).where(Artifact.task_id == task_id))).scalars().all()
        for row in rows:
            path = (artifacts.DATA_DIR / row.relative_path).resolve()
            root = artifacts.DATA_DIR.resolve()
            if (
                path.is_relative_to(root)
                and path.is_file()
                and path.stat().st_size <= 2_000_000
                and path.suffix.lower() in _ACCEPT_SUFFIXES
            ):
                candidates.setdefault(row.name, path.read_text(encoding="utf-8", errors="replace"))
    for name, body in (await _candidates_from_repo_writes(task_id)).items():
        candidates.setdefault(name, body)
    # Prefer real artifact / fence content. Do not invent final-answer.md just to
    # satisfy acceptance — chat text is enough unless the user asked for a file.
    wants_downloadable = any(
        k in latest.lower()
        for k in ("可下载", "导出文件", "下载文件", "打包", "zip", "压缩包", "write_file", "保存为")
    )
    if text.strip() and kind == "doc" and wants_downloadable and not candidates:
        candidates.setdefault("final-answer.md", text)
    required = (".html", ".htm") if kind == "page" else ()
    if kind == "code" and any(k in latest.lower() for k in ("脚本", "可运行", "代码文件", "python", ".py")):
        required = (
            (".py",)
            if "python" in latest.lower() or ".py" in latest
            else (".py", ".js", ".ts", ".sh", ".go", ".rs", ".java")
        )
    selected = [(n, c) for n, c in candidates.items() if n.lower().endswith(required)] if required else []
    if required and not selected:
        return ["未生成要求的文件：" + "/".join(required)]
    errors = [error for n, c in selected if (error := validate_content(n, c))]
    if wants_downloadable and not candidates:
        errors.append("未生成要求的可下载文件")
    for hook in _HOOKS:
        extra = hook(task_id, latest, kind, text)
        if hasattr(extra, "__await__"):
            extra = await extra  # type: ignore[misc]
        if extra:
            errors.extend(list(extra))
    return errors
