from __future__ import annotations

import threading
import time
from typing import Any


_lock = threading.Lock()
_counters: dict[str, float] = {}
_started = time.time()


def incr(name: str, value: float = 1.0) -> None:
    with _lock:
        _counters[name] = _counters.get(name, 0.0) + value


def observe_tokens(prompt: int = 0, completion: int = 0) -> None:
    if prompt:
        incr("llm_prompt_tokens", prompt)
    if completion:
        incr("llm_completion_tokens", completion)
    incr("llm_calls", 1)


def snapshot() -> dict[str, Any]:
    with _lock:
        data = dict(_counters)
    return {
        "uptime_sec": round(time.time() - _started, 1),
        "counters": data,
    }


def prometheus_text() -> str:
    snap = snapshot()
    lines = [
        f"# HELP agent_workspace_uptime_sec Process uptime",
        f"# TYPE agent_workspace_uptime_sec gauge",
        f"agent_workspace_uptime_sec {snap['uptime_sec']}",
    ]
    for key, val in sorted(snap["counters"].items()):
        metric = "agent_workspace_" + key.replace(".", "_")
        lines.append(f"# TYPE {metric} counter")
        lines.append(f"{metric} {val}")
    return "\n".join(lines) + "\n"
