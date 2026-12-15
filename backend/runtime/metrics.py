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


def observe_tool(tool: str, *, ok: bool, agent: str = "") -> None:
    safe = (tool or "unknown").replace(" ", "_")[:64]
    incr(f"tool_calls.{safe}")
    incr("tool_calls_total")
    if not ok:
        incr(f"tool_fail.{safe}")
        incr("tool_fail_total")
    if agent:
        a = agent.replace(" ", "_")[:64]
        incr(f"agent_tool_calls.{a}")
        if not ok:
            incr(f"agent_tool_fail.{a}")


def observe_agent_turn(agent: str) -> None:
    if not agent:
        return
    a = agent.replace(" ", "_")[:64]
    incr(f"agent_turns.{a}")
    incr("agent_turns_total")


def ai_breakdown() -> dict[str, Any]:
    with _lock:
        data = dict(_counters)
    agents: dict[str, dict[str, float]] = {}
    tools: dict[str, dict[str, float]] = {}
    for key, val in data.items():
        if key.startswith("agent_turns."):
            name = key[len("agent_turns.") :].replace("_", " ")
            agents.setdefault(name, {})["turns"] = val
        elif key.startswith("agent_tool_calls."):
            name = key[len("agent_tool_calls.") :].replace("_", " ")
            agents.setdefault(name, {})["tool_calls"] = val
        elif key.startswith("agent_tool_fail."):
            name = key[len("agent_tool_fail.") :].replace("_", " ")
            agents.setdefault(name, {})["tool_fail"] = val
        elif key.startswith("tool_calls.") and key != "tool_calls_total":
            name = key[len("tool_calls.") :]
            tools.setdefault(name, {})["calls"] = val
        elif key.startswith("tool_fail.") and key != "tool_fail_total":
            name = key[len("tool_fail.") :]
            tools.setdefault(name, {})["fail"] = val
    return {
        "agents": [
            {
                "name": k,
                "turns": int(v.get("turns") or 0),
                "tool_calls": int(v.get("tool_calls") or 0),
                "tool_fail": int(v.get("tool_fail") or 0),
            }
            for k, v in sorted(agents.items(), key=lambda x: -x[1].get("turns", 0))
        ],
        "tools": [
            {
                "name": k,
                "calls": int(v.get("calls") or 0),
                "fail": int(v.get("fail") or 0),
            }
            for k, v in sorted(tools.items(), key=lambda x: -x[1].get("calls", 0))
        ],
        "totals": {
            "llm_calls": int(data.get("llm_calls") or 0),
            "prompt_tokens": int(data.get("llm_prompt_tokens") or 0),
            "completion_tokens": int(data.get("llm_completion_tokens") or 0),
            "tool_calls": int(data.get("tool_calls_total") or 0),
            "tool_fail": int(data.get("tool_fail_total") or 0),
            "agent_turns": int(data.get("agent_turns_total") or 0),
        },
    }


def snapshot() -> dict[str, Any]:
    with _lock:
        data = dict(_counters)
    return {
        "uptime_sec": round(time.time() - _started, 1),
        "counters": data,
        "ai": ai_breakdown(),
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
