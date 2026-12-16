"""Force-map user intent to specialized agents for personal daily use."""
from __future__ import annotations


CODE_REVIEW_AGENT = "Code Review Agent"
DOC_WRITER_AGENT = "Doc Writer Agent"

_CODE_REVIEW_KEYS = (
    "code review",
    "codereview",
    "代码审阅",
    "代码评审",
    "审阅代码",
    "做一次 review",
    "做一次 code review",
    "对本仓库做",
    "review 仓库",
    "review this",
)

_DOC_KEYS = (
    "写 readme",
    "更新 readme",
    "写一份 readme",
    "写文档",
    "写技术文档",
    "写一份技术文档",
    "技术文档",
    "写纪要",
    "文档大纲",
    "readme",
    "写一份说明",
    "整理文档",
)


def suggest_agent(text: str, repo_id: str | None = None) -> str | None:
    """Return a forced agent name when intent is clear; else None.

    Manual agent selection in the UI still wins when the client sends a non-default
    agent; callers should only apply this when mode is auto / user left default.
    """
    blob = (text or "").strip().lower()
    if not blob:
        return None
    if any(k in blob for k in _CODE_REVIEW_KEYS):
        return CODE_REVIEW_AGENT
    if any(k in blob for k in _DOC_KEYS):
        return DOC_WRITER_AGENT
    if repo_id and ("审阅" in blob or "review" in blob):
        return CODE_REVIEW_AGENT
    return None
