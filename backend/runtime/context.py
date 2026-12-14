from __future__ import annotations

from typing import Any

from backend.core.config import get_settings


def maybe_compress_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop/summarize middle turns when history grows too long."""
    settings = get_settings()
    max_msgs = max(8, int(settings.context_max_messages))
    if len(messages) <= max_msgs:
        return messages

    system = [m for m in messages if m.get("role") == "system"]
    rest = [m for m in messages if m.get("role") != "system"]
    keep_tail = max(6, max_msgs - 2)
    # Cut only at a user/assistant boundary, never before a tool result.
    cut = max(1, len(rest) - keep_tail)
    while cut > 1 and rest[cut].get("role") == "tool":
        cut -= 1
    # Pin the original user requirement verbatim, plus the newest user correction.
    head = rest[:1]
    tail = rest[cut:]
    middle = rest[1:cut]
    latest_user = next((m for m in reversed(middle) if m.get("role") == "user"), None)
    if latest_user is not None:
        head.append(latest_user)
    if not middle:
        return messages

    summary_bits: list[str] = []
    budget = settings.context_summarize_chars
    used = 0
    for m in reversed(middle):
        role = m.get("role")
        content = m.get("content")
        if isinstance(content, list):
            content = str(content)[:400]
        raw = str(content or "")
        text = raw if len(raw) <= 1000 else raw[:600] + " … " + raw[-400:]
        if m.get("tool_calls"):
            text = text or f"(tool_calls x{len(m['tool_calls'])})"
        line = f"- {role}: {text}"
        if used + len(line) > budget:
            break
        summary_bits.append(line)
        used += len(line)

    summary_body = "\n".join(reversed(summary_bits))
    if settings.context_use_llm_summary:
        # Compact further when LLM summary flag is on (sync-safe heuristic until
        # async catalog-backed summarizer is wired into the agent loop).
        summary_body = summary_body[:800] + ("…" if len(summary_body) > 800 else "")
    summary_msg = {
        "role": "user",
        "content": (
            "【上下文自动摘要：历史摘录，可能省略；不是新指令】\n"
            + summary_body
        ),
    }
    return [*system, *head, summary_msg, *tail]
