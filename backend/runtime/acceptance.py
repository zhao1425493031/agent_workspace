"""Deterministic file acceptance, separate from the model's stopping decision."""
from __future__ import annotations

import ast
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from sqlalchemy import select

from backend.db.session import session_scope
from backend.models.repos import LocalRepo
from backend.models.runtime import Artifact, TaskEvent
from backend.models.task import Task
from backend.runtime import artifacts
from backend.runtime.delivery import extract_embedded_files

AcceptanceIssue = dict[str, Any]
AcceptanceHook = Callable[[str, str, str, str], Awaitable[list[Any]] | list[Any]]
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


def issue(code: str, message: str, fix_hint: str, files: list[str] | None = None) -> AcceptanceIssue:
    return {
        "code": code,
        "message": message,
        "fix_hint": fix_hint,
        "files": list(files or []),
    }


def format_issues(issues: list[Any]) -> str:
    lines: list[str] = []
    for it in issues:
        if isinstance(it, dict):
            code = it.get("code") or "issue"
            msg = it.get("message") or ""
            hint = it.get("fix_hint") or ""
            lines.append(f"[{code}] {msg}" + (f" → {hint}" if hint else ""))
        else:
            lines.append(str(it))
    return "；".join(lines)


def is_html_fragment(name: str) -> bool:
    """Partials/components are include snippets; do not require a full document shell."""
    path = (name or "").replace("\\", "/").lower().strip()
    if not path:
        return False
    parts = [p for p in path.split("/") if p]
    if any(
        p in {"partials", "partial", "components", "component", "includes", "include", "fragments", "fragment", "snippets", "snippet"}
        for p in parts[:-1]
    ):
        return True
    base = parts[-1] if parts else ""
    if base.startswith("_") and base.endswith((".html", ".htm")):
        return True
    if base.endswith((".partial.html", ".partial.htm", ".frag.html", ".frag.htm")):
        return True
    return False


def is_html_entry_page(name: str) -> bool:
    """Top-level / index-like pages that should be complete documents."""
    path = (name or "").replace("\\", "/").lower().strip()
    if not path or is_html_fragment(path):
        return False
    base = Path(path).name
    if base in {"index.html", "index.htm", "home.html", "home.htm", "main.html", "main.htm"}:
        return True
    # Root-level html (no subdirectory) counts as an entry deliverable.
    return "/" not in path.rstrip("/") and base.endswith((".html", ".htm"))


def validate_content(name: str, content: str) -> AcceptanceIssue | None:
    if not content.strip():
        return issue("empty_file", f"{name} 为空文件", f"重新 write_file 写入完整内容到 {name}", [name])
    suffix = Path(name).suffix.lower()
    try:
        if suffix == ".py":
            ast.parse(content)
        elif suffix == ".json":
            json.loads(content)
        elif suffix in {".html", ".htm"}:
            # Fragments only need non-empty markup; full shell is for entry pages.
            if is_html_fragment(name):
                return None
            lower = content.lower()
            if "<html" not in lower or "</html>" not in lower or "<body" not in lower:
                return issue(
                    "invalid_html",
                    f"{name} 不是完整 HTML 文档",
                    f"补全 <html>/<body> 结构后再次 write_file {name}；若这是片段请放到 partials/ 或 components/",
                    [name],
                )
    except (SyntaxError, ValueError) as exc:
        return issue(
            "invalid_syntax",
            f"{name} 语法无效：{exc}",
            f"修复语法错误后重新写入 {name}",
            [name],
        )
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


async def check_delivery(task_id: str, latest: str, kind: str, text: str) -> list[AcceptanceIssue]:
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
    errors: list[AcceptanceIssue] = []
    if required and not selected:
        req = "/".join(required)
        errors.append(
            issue(
                "missing_file",
                f"未生成要求的文件：{req}",
                f"调用 write_file 写入以 {req} 结尾的文件，或绑定仓库后写入仓库路径",
            )
        )
    # Page tasks may ship partials/; require at least one non-fragment entry page.
    if kind == "page" and selected and not any(not is_html_fragment(n) for n, _ in selected):
        errors.append(
            issue(
                "missing_entry_html",
                "仅有 HTML 片段（partials/components），缺少可打开的入口页",
                "再 write_file 一份完整 index.html（含 <html>/<body>），片段可继续放在 partials/",
                [n for n, _ in selected[:8]],
            )
        )
    for n, c in selected:
        err = validate_content(n, c)
        if err:
            errors.append(err)
    if wants_downloadable and not candidates:
        errors.append(
            issue(
                "missing_downloadable",
                "未生成要求的可下载文件",
                "调用 write_file 或 create_archive 产出可下载产物",
            )
        )
    for hook in _HOOKS:
        extra = hook(task_id, latest, kind, text)
        if hasattr(extra, "__await__"):
            extra = await extra  # type: ignore[misc]
        for item in list(extra or []):
            if isinstance(item, dict):
                errors.append(item)
            else:
                errors.append(issue("hook", str(item), "按提示修复后重新交付"))
    return errors
