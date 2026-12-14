"""Live-model acceptance suite. Never changes the process-wide executor settings."""
from __future__ import annotations
import asyncio
import json
import time
import uuid
from datetime import datetime, timezone
from sqlalchemy import select
from backend.core.config import ROOT_DIR, get_settings
from backend.db.session import session_scope
from backend.models.task import Task
from backend.models.hitl import TaskMessage
from backend.models.runtime import TaskEvent, Artifact
from backend.runtime.agent_loop import run_llm_agent

_eval_lock = asyncio.Lock()


def load_cases() -> list[dict]:
    path = get_settings().eval_dir / "cases.json"
    if not path.is_file():
        path = ROOT_DIR / "evals" / "cases.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def check_result(case: dict, text: str, names: list[str], tools: list[str], seconds: float) -> list[str]:
    failures = []
    if not text.strip():
        failures.append("最终答复为空")
    for word in case.get("contains", []):
        if word not in text:
            failures.append(f"缺少预期内容：{word}")
    if len(text) > case.get("max_chars", 100000):
        failures.append("回答超出长度要求")
    for suffix in case.get("expect_artifacts_suffix", []):
        if not any(n.endswith(suffix) for n in names):
            failures.append(f"缺少 {suffix} 产物")
    if case.get("no_tools") and tools:
        failures.append("不应调用工具")
    if seconds > case.get("max_seconds", 120):
        failures.append("完成时间超出预算")
    return failures


async def run_eval_suite() -> dict:
    if _eval_lock.locked():
        raise ValueError("已有评测正在运行，请等待完成")
    results = []
    async with _eval_lock:
        for case in load_cases():
            task_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc)
            agent = case.get("agent", "Main Agent")
            async with session_scope() as session:
                session.add(Task(id=task_id, name=case["name"], description=case.get("description", ""),
                    agent=agent, execution_mode=case.get("execution_mode", "auto"), status="running",
                    attempt=1, max_attempts=1, created_at=now, updated_at=now))
                await session.flush()
                session.add(TaskMessage(id=str(uuid.uuid4()), task_id=task_id, role="user",
                    content=case["name"] + "\n" + case.get("description", ""), consumed=0, created_at=now))
            start = time.monotonic()
            item = {"id": case["id"], "name": case["name"], "task_id": task_id, "ok": False,
                    "artifacts": [], "error": "", "mode": "live"}
            try:
                async with asyncio.timeout(case.get("max_seconds", 120)):
                    text = await run_llm_agent(task_id, agent, case["name"], case.get("description", ""))
                    if case.get("followup"):
                        async with session_scope() as session:
                            session.add(TaskMessage(id=str(uuid.uuid4()), task_id=task_id, role="user",
                                content=case["followup"], consumed=0, created_at=datetime.now(timezone.utc)))
                        text = await run_llm_agent(task_id, agent, case["name"], "")
                async with session_scope() as session:
                    artifacts = (await session.execute(select(Artifact).where(Artifact.task_id == task_id))).scalars().all()
                    events = (await session.execute(select(TaskEvent).where(TaskEvent.task_id == task_id,
                        TaskEvent.event_type == "tool_call"))).scalars().all()
                    item["artifacts"] = [a.name for a in artifacts if a.size_bytes > 0]
                    tools = [json.loads(e.payload_json).get("tool", e.title) for e in events]
                item["seconds"] = round(time.monotonic() - start, 2)
                item["tools"] = tools
                item["answer_chars"] = len(text)
                errors = check_result(case, text, item["artifacts"], tools, item["seconds"])
                item["ok"] = not errors
                item["error"] = "；".join(errors)
            except Exception as exc:
                item["seconds"] = round(time.monotonic() - start, 2)
                item["error"] = str(exc) or "超出评测时间预算"
            finally:
                async with session_scope() as session:
                    task = await session.get(Task, task_id)
                    task.status = "completed" if item["ok"] else "failed"
                    task.error_message = item["error"]
                    task.finished_at = datetime.now(timezone.utc)
            results.append(item)
    passed = sum(r["ok"] for r in results)
    return {"mode": "live", "passed": passed, "total": len(results),
            "ok": bool(results) and passed == len(results), "results": results}
