from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from sqlalchemy import select

from backend.db.session import session_scope
from backend.models.runtime import Artifact
from backend.runtime.artifacts import guess_content_type, save_artifact

DeliveryKind = Literal["page", "code", "doc", "generic"]

_FENCE_RE = re.compile(
    r"```(?P<lang>[a-zA-Z0-9_+-]*)\s*\n(?P<body>.*?)```",
    re.DOTALL,
)

_LANG_EXT = {
    "html": ".html",
    "htm": ".html",
    "css": ".css",
    "js": ".js",
    "javascript": ".js",
    "ts": ".ts",
    "typescript": ".ts",
    "json": ".json",
    "py": ".py",
    "python": ".py",
    "md": ".md",
    "markdown": ".md",
    "yml": ".yml",
    "yaml": ".yml",
    "txt": ".txt",
    "sql": ".sql",
}


def _looks_like_html_document(text: str) -> bool:
    head = text.lstrip()[:200].lower()
    return head.startswith("<!doctype html") or head.startswith("<html")


def extract_embedded_files(text: str) -> list[tuple[str, str]]:
    """Pull deliverable files out of an assistant reply (fences or raw HTML)."""
    if not text or not text.strip():
        return []

    files: list[tuple[str, str]] = []
    used_names: set[str] = set()

    def _add(name: str, body: str) -> None:
        body = body.strip()
        if not body:
            return
        base = Path(name).as_posix()
        stem, suffix = Path(base).stem, Path(base).suffix
        candidate = base
        i = 2
        while candidate.lower() in used_names:
            parent = Path(base).parent
            candidate = (
                f"{parent.as_posix()}/{stem}-{i}{suffix}"
                if str(parent) not in {".", ""}
                else f"{stem}-{i}{suffix}"
            )
            i += 1
        used_names.add(candidate.lower())
        files.append((candidate, body))

    for match in _FENCE_RE.finditer(text):
        lang = (match.group("lang") or "").strip().lower()
        body = match.group("body") or ""
        if not lang:
            if _looks_like_html_document(body):
                _add("pages/index.html", body)
            continue
        if lang in {"md", "markdown", "text"}:
            continue
        ext = _LANG_EXT.get(lang)
        if not ext:
            continue
        default_name = {
            ".html": "pages/index.html",
            ".css": "pages/styles.css",
            ".js": "pages/app.js",
            ".py": "src/main.py",
            ".json": "data.json",
        }.get(ext, f"delivery{ext}")
        _add(default_name, body)

    if not files and _looks_like_html_document(text):
        _add("pages/index.html", text.strip())

    if not any(n.endswith(".html") for n, _ in files):
        m = re.search(
            r"(<!DOCTYPE html\b.*?</html>)",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if m:
            _add("pages/index.html", m.group(1))

    return files


def summary_without_code_fences(text: str, limit: int = 4000) -> str:
    cleaned = _FENCE_RE.sub("\n\n（代码已拆分为独立产物文件）\n\n", text or "")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if len(cleaned) > limit:
        return cleaned[:limit] + "\n\n…"
    return cleaned


async def list_artifact_names(task_id: str) -> list[str]:
    async with session_scope() as session:
        rows = (
            await session.execute(select(Artifact.name).where(Artifact.task_id == task_id))
        ).scalars().all()
        return list(rows)


def has_structured_delivery(names: list[str]) -> bool:
    return any(not n.lower().endswith(".md") for n in names)


def is_qa_style_task(task_hint: str = "") -> bool:
    """True for short Q&A / fact lookups that should end with a text answer."""
    blob = (task_hint or "").strip()
    if not blob:
        return False
    # Explicit build tasks are never Q&A
    if infer_delivery_kind(blob) in {"page", "code"}:
        return False
    qa_markers = (
        "怎么样",
        "如何",
        "多少",
        "什么",
        "是否",
        "吗？",
        "吗?",
        "？",
        "?",
        "天气",
        "气温",
        "温度",
        "预报",
        "who ",
        "what ",
        "when ",
        "where ",
        "how ",
        "why ",
    )
    lower = blob.lower()
    return any(m in blob or m in lower for m in qa_markers)


def infer_delivery_kind(task_hint: str = "") -> DeliveryKind:
    blob = (task_hint or "").lower()
    page_keys = (
        "网页",
        "主页",
        "页面",
        "网站",
        "html",
        "web开发",
        "homepage",
        "landing",
        "前端页面",
    )
    code_keys = (
        "脚本",
        "代码",
        "python 脚本",
        "python脚本",
        "写一个 python",
        "程序",
        "函数",
        "refactor",
        "修复 bug",
        ".py",
        "shell 命令",
        "命令行",
    )
    doc_keys = (
        "调研",
        "报告",
        "文档",
        "分析",
        "总结",
        "research",
        "report",
        "说明",
        "方案文档",
    )
    if any(k in blob for k in page_keys):
        return "page"
    if any(k in blob for k in doc_keys):
        return "doc"
    if any(k in blob for k in code_keys):
        return "code"
    return "generic"


def forced_delivery_prompt(task_name: str, kind: DeliveryKind) -> str:
    if kind == "page":
        return (
            f"立即完成任务「{task_name}」。"
            "请调用 write_file 写入 pages/index.html（完整可打开的单页 HTML，内含样式），"
            "或输出完整 ```html 代码块。不要规划，不要交接说明。"
        )
    if kind == "code":
        return (
            f"立即完成任务「{task_name}」。"
            "请调用 write_file 写入可运行代码文件（优先 src/main.py，或任务所需扩展名），"
            "或输出带语言标签的完整代码块。不要规划，不要交接说明。"
        )
    if kind == "doc":
        return (
            f"立即完成任务「{task_name}」。"
            "请调用 write_file 写入 reports/final.md（完整调研/分析正文），"
            "或输出完整 Markdown 终稿。不要规划，不要口头交接。"
        )
    return (
        f"立即完成任务「{task_name}」。"
        "请调用 write_file 写出最终可下载文件（文档用 reports/final.md；代码用对应扩展名），"
        "或输出完整 fenced 代码块。不要规划，不要交接说明。"
    )


def is_incomplete_turn(
    text: str,
    *,
    artifact_names: list[str] | None = None,
    task_hint: str = "",
) -> bool:
    """True when the model stopped at a plan / promise without a real deliverable.

    Only strong unfinished-intent markers count; casual future tense alone does not.
    """
    names = artifact_names or []
    if has_structured_delivery(names):
        return False
    if extract_embedded_files(text or ""):
        return False

    t = (text or "").strip()
    if not t:
        return True

    kind = infer_delivery_kind(f"{task_hint}\n{t}")
    # Page tasks without HTML file/fence remain incomplete
    if kind == "page" and not any(n.lower().endswith((".html", ".htm")) for n in names):
        strong_done = "```html" in t.lower() or _looks_like_html_document(t)
        if not strong_done:
            return True

    # A concise answer is complete. Only explicit promises with no body are unfinished.
    return t.startswith(("现在交给", "即将交接", "执行前规划", "规划如下")) and "\n\n" not in t



async def finalize_delivery(
    task_id: str,
    task_name: str,
    final_text: str,
    *,
    agent: str = "",
) -> list[str]:
    """Persist the right file types for a finished turn. Returns saved names."""
    saved: list[str] = []
    existing = await list_artifact_names(task_id)
    existing_lower = {n.lower() for n in existing}

    extracted = extract_embedded_files(final_text)
    for fname, body in extracted:
        await save_artifact(task_id, fname, body, guess_content_type(fname))
        saved.append(fname)
        existing_lower.add(fname.lower())

    non_md_existing = [n for n in existing_lower if not n.endswith(".md")]
    has_structured = bool(extracted) or bool(non_md_existing)

    notes = summary_without_code_fences(final_text)
    if has_structured:
        if notes and notes not in {"（代码已拆分为独立产物文件）"}:
            note_name = "delivery-notes.md"
            await save_artifact(
                task_id,
                note_name,
                f"# {task_name}\n\n{notes}\n",
                "text/markdown",
            )
            saved.append(note_name)
    else:
        await save_artifact(
            task_id,
            "final-answer.md",
            f"# {task_name}\n\n{final_text.strip()}\n",
            "text/markdown",
        )
        saved.append("final-answer.md")

    return saved
