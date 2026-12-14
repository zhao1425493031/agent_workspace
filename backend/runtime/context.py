from __future__ import annotations

from typing import Any

from backend.core.config import get_settings


def maybe_compress_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop/summarize middle turns when history grows too long."""
    settings = get_settings()
    max_msgs = max(8, int(settings.context_max_messages))
    if len(messages) <= max_msgs:
        return messages

    system = [m for m in messages if m.get("role") == "system"][:1]
    rest = [m for m in messages if m.get("role") != "system"]
    keep_tail = max(6, max_msgs - 2)
    head = rest[:2]
    tail = rest[-keep_tail:]
    middle = rest[2:-keep_tail] if len(rest) > keep_tail + 2 else []
    if not middle:
        return messages

    summary_bits: list[str] = []
    budget = settings.context_summarize_chars
    used = 0
    for m in middle:
        role = m.get("role")
        content = m.get("content")
        if isinstance(content, list):
            content = str(content)[:400]
        text = str(content or "")[:400]
        if m.get("tool_calls"):
            text = text or f"(tool_calls x{len(m['tool_calls'])})"
        line = f"- {role}: {text}"
        if used + len(line) > budget:
            break
        summary_bits.append(line)
        used += len(line)

    summary_msg = {
        "role": "user",
        "content": (
            "【上下文自动摘要——中间步骤已压缩】\n"
            + "\n".join(summary_bits)
            + "\n请基于摘要与后续消息继续执行。"
        ),
    }
    return [*system, *head, summary_msg, *tail]
