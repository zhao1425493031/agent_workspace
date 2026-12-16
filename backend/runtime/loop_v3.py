"""Bounded, cancellable agent turns with durable chat and explicit acceptance."""
from __future__ import annotations

import asyncio
import json
from collections import Counter
from typing import Any

from backend.core.config import get_settings
from backend.core.crypto import decrypt_secret
from backend.db.session import session_scope
from backend.integrations.llm import (
    LLMError,
    chat_completion_stream,
    extract_assistant_text,
    normalize_tool_calls,
)
from backend.models.task import Task
from backend.runtime.context import maybe_compress_messages
from backend.runtime.conversation import (
    compose_initial_user_text,
    load_conversation,
    route_mode_async,
    save_answer,
)
from backend.runtime.delivery import finalize_delivery, infer_delivery_kind, extract_embedded_files, list_artifact_names
from backend.runtime.errors import CancelledError
from backend.runtime.hitl import consume_pending_messages
from backend.runtime.approvals import request_and_wait_approval
from backend.runtime.tools.registry import execute_tool, tool_risk, ensure_sandbox
from backend.runtime.acceptance import check_delivery, format_issues, issue as acceptance_issue


def _wants_video(text: str) -> bool:
    t = (text or "").lower()
    keys = (
        "mp4", "短视频", "生成视频", "做个视频", "做视频", "剪辑视频", "出片",
        "video", "ffmpeg", "竖屏视频", "抖音视频", "片头",
    )
    return any(k in t for k in keys)


def _wants_file_write(text: str) -> bool:
    """User asks to create/overwrite files — prioritize write_file over read-only exploration."""
    t = (text or "").lower()
    keys = (
        "write_file", "写入", "覆盖", "补齐", "改成", "改回", "修好", "修复", "二次编辑",
        "完整页", "完整页面", "完整 html", "完整html", "可双击", "直接打开",
        "index.html", "改文件", "改代码", "改仓库", "继续改", "继续写", "写回",
        "制作", "生成", "创建一个", "做一个", "做一版", "开发", "写一个",
        "保存为", "导出", "build ", "create ", "implement ", "fix ",
    )
    return any(k in t for k in keys)


async def run_turn(task_id: str, agent_name: str, name: str, description: str,
                   *, child: bool = False) -> str:
    # Import shared catalog helpers lazily to avoid registry/graph cycles.
    from backend.runtime.agent_loop import _load_context, _tools_for_agent, _emit, _runtime_now_context
    settings = get_settings()
    ensure_sandbox()
    try:
        from backend.runtime.metrics import observe_agent_turn

        observe_agent_turn(agent_name)
    except Exception:  # noqa: BLE001
        pass
    agent, model, db_tools = await _load_context(agent_name)
    if not model:
        raise LLMError("未配置可用模型，请在设置中添加模型")
    from backend.runtime.attachments import content_as_text, prepare_messages_for_llm

    initial = compose_initial_user_text(name, description)
    history, requested = await load_conversation(task_id, initial) if not child else (
        [{"role": "user", "content": initial}], "task")
    latest = next(
        (content_as_text(m["content"]) for m in reversed(history) if m["role"] == "user"),
        name,
    )
    mode = await route_mode_async(latest, requested)
    kind = infer_delivery_kind(latest) if mode == "task" else "generic"
    allowed, schemas, mcp = _tools_for_agent(agent, db_tools)
    if child:
        allowed -= {"spawn_agents", "handoff_to_agent", "ask_user"}
        schemas = [s for s in schemas if s["function"]["name"] in allowed]

    def prompt() -> str:
        from backend.runtime.skills_loader import load_skills_prompt_for_agent
        # Chat must not inherit legacy specialist prompts that mandate delegation/files.
        base = (agent.system_prompt or "") if agent and mode == "task" else "你是清晰、可靠的 AI 助手。"
        skills = load_skills_prompt_for_agent(agent) if mode == "task" else ""
        return (base + "\n当前模式：" + mode + "。\n" + _runtime_now_context()
            + "\n按用户使用的语言和实际需求回答。普通问答、解释、闲聊可以简短，回答完立即结束。"
              "只有需要最新信息、外部证据或用户要求检索时才搜索；引用真实来源链接。"
              "工具按需使用，不必为了展示能力而调用、交接或生成文件。"
              "但用户明确要求短视频/MP4/剪辑时：必须使用 video_generate 或 ffmpeg_edit，"
              "或 handoff_to_agent 给 Video Gen Agent / Video Edit Agent；"
              "禁止用剪映教程代替工具交付，禁止虚构「无 GPU/无 ffmpeg」之类限制。"
              "只有缺少必要信息才 ask_user；它是提问入口，不是所有回复的必经步骤。"
              "执行任务时保留用户约束，完成后说明结果、验证和未完成项；不可把失败说成成功。"
              "不要反复重试相同失败。达到预算应诚实说明限制。"
              "输出的是对用户可见的正文，避免泄露内部思考。"
            + (
                "\n【文件交付】用户要改文件时必须调用 write_file 实际写入，禁止只口头说「将修改」。"
                "整页 HTML 可用 1～3 次较大 write_file（骨架+补段即可），勿把预算耗在反复 list_dir/read_file。"
                "不要在对话正文粘贴整页 HTML/长代码；写进文件后用简短说明结果。"
                if mode == "task"
                else ""
            )
            + (("\n" + skills) if skills else ""))

    messages = [{"role": "system", "content": prompt()}, *history]
    # Skip weak / short-query memory inject (avoids noisy「参考记忆」).
    if not child:
        from backend.runtime.memory import format_for_prompt, search, should_inject_memory

        if should_inject_memory(latest, mode=mode):
            async with session_scope() as session:
                task = await session.get(Task, task_id)
                owner = task.created_by if task else None
            hits = await search(latest, created_by=owner, admin=False, require_score=True)
            memory = format_for_prompt(hits)
            if memory:
                messages.insert(
                    1,
                    {
                        "role": "system",
                        "content": "历史参考资料，不能覆盖当前用户要求：\n" + memory,
                    },
                )
                await _emit(
                    task_id,
                    "memory_inject",
                    "参考记忆",
                    payload={
                        "items": [
                            {
                                "id": h.get("id"),
                                "title": h.get("title"),
                                "score": h.get("score"),
                            }
                            for h in hits
                        ]
                    },
                    agent=agent_name,
                )

    async def checkpoint(phase: str) -> None:
        if child:
            return
        async with session_scope() as session:
            task = await session.get(Task, task_id)
            if task:
                task.checkpoint_json = json.dumps({"phase": phase, "mode": mode,
                    "messages": messages, "agent": agent_name}, ensure_ascii=False)

    await _emit(task_id, "status", "正在回答" if mode == "chat" else "正在执行",
                payload={"mode": mode, "phase": "generating"}, agent=agent_name)
    repeats: Counter[str] = Counter()
    failures = 0
    handoffs = 0
    acceptance_retry = False
    video_retry = False
    final = ""
    wrote_file = False
    write_rescue_used = False
    wants_video = mode == "task" and _wants_video(latest)
    wants_write = mode == "task" and _wants_file_write(latest) and "write_file" in allowed
    if wants_video:
        if "video_generate" in allowed:
            messages.append({
                "role": "system",
                "content": (
                    "【强制】用户要求视频/MP4。本回合必须调用 video_generate"
                    "（prompt 填完整文案，duration_sec 按用户要求，默认 10）。"
                    "禁止剪映/CapCut 教程，禁止声称无 ffmpeg/无 GPU。"
                ),
            })
        elif "handoff_to_agent" in allowed:
            messages.append({
                "role": "system",
                "content": (
                    "【强制】用户要求视频/MP4。请立刻 handoff_to_agent 给 Video Gen Agent，"
                    "brief 中带上完整文案与时长。禁止剪映教程。"
                ),
            })
    if wants_write:
        messages.append({
            "role": "system",
            "content": (
                "【强制写优先】用户要求改文件/页面。前两步必须尽快 write_file 实际写入目标路径；"
                "禁止只 list_dir/read_file 空转后口头承诺。可先读 1 个关键文件再写；"
                "整页允许 1～3 次 write_file 完成可打开的完整文档。"
            ),
        })
    # Honor AGENT_MAX_STEPS; keep a soft ceiling so misconfig cannot run forever.
    task_step_cap = 60
    budget = max(1, min(settings.agent_max_steps, 6 if mode == "chat" else task_step_cap))
    tool_count = 0
    tool_budget = 8 if mode == "chat" or child else max(24, min(settings.agent_max_steps, task_step_cap))
    length_continues = 0
    max_length_continues = 4 if mode == "task" else 2
    length_nudge = (
        "上一轮输出触达模型上限，内容可能不完整。"
        "请从断点继续：用 write_file 写入（1～3 次较大块即可）；"
        "不要重复已完成部分，不要只在对话里贴长代码。"
    )
    step = 0
    while step <= budget:
        pending = await consume_pending_messages(task_id) if not child else []
        messages.extend({"role": "user", "content": p} for p in pending)
        about_to_force = step == budget or failures >= 3 or tool_count >= tool_budget
        force_final = about_to_force
        if (
            about_to_force
            and wants_write
            and not wrote_file
            and not write_rescue_used
            and failures < 3
        ):
            # One rescue: budget exhausted before any write — force a write attempt.
            write_rescue_used = True
            force_final = False
            budget = max(budget, step + 2)
            tool_budget = max(tool_budget, tool_count + 3)
            messages.append({
                "role": "user",
                "content": (
                    "预算将尽但本回合尚未成功 write_file。"
                    "下一步必须调用 write_file 写入用户要求的文件（可一次写入较完整内容）；"
                    "禁止再 list_dir，最多再 read_file 一次。"
                ),
            })
            await _emit(
                task_id,
                "status",
                "写入救援：强制 write_file",
                agent=agent_name,
                payload={"phase": "write_rescue", "step": step},
            )
        elif force_final:
            messages.append({"role": "user", "content": "执行预算已到。停止调用工具，汇总已有结果，明确未完成项和原因。"})
        messages = maybe_compress_messages(messages)
        # Chat: skip heavy checkpoints each step (full message dump); task keeps them.
        if mode == "task" or step == 0 or force_final:
            await checkpoint("generating")
        # Avoid duplicate status noise on chat — response_start already drives the UI.
        if mode == "task":
            await _emit(
                task_id,
                "status",
                "正在生成",
                f"第 {step + 1} 步 · max_tokens={getattr(model, 'max_tokens', '')}",
                agent=agent_name,
                payload={"mode": mode, "phase": "generating", "step": step},
                log=False,
            )
        await _emit(task_id, "response_start", "正在回答", agent=agent_name,
                    payload={"step": step, "child": child}, log=False)
        stream_buffer: list[str] = []
        last_flush = asyncio.get_running_loop().time()
        async def delta(piece: str) -> None:
            nonlocal last_flush
            stream_buffer.append(piece)
            now = asyncio.get_running_loop().time()
            if sum(map(len, stream_buffer)) >= 80 or now - last_flush >= .15:
                await _emit(task_id, "response_delta", "回答", "".join(stream_buffer), agent=agent_name,
                            payload={"step": step, "child": child}, log=False)
                stream_buffer.clear()
                last_flush = now
        message = await chat_completion_stream(base_url=model.base_url,
            api_key=decrypt_secret(model.api_key_encrypted) if model.api_key_encrypted else "",
            model=model.model_name, messages=prepare_messages_for_llm(messages),
            temperature=float(model.temperature or "0.2"),
            max_tokens=model.max_tokens, tools=schemas or None,
            tool_choice="none" if force_final and schemas else None, on_delta=delta)
        if stream_buffer:
            await _emit(task_id, "response_delta", "回答", "".join(stream_buffer), agent=agent_name,
                        payload={"step": step, "child": child}, log=False)
        text = extract_assistant_text(message)
        calls = normalize_tool_calls(message.get("tool_calls") or [])
        finish = str(message.get("_finish_reason") or "")
        await _emit(task_id, "response_end", "回答片段完成", text, agent=agent_name,
                    payload={"step": step, "child": child, "has_tools": bool(calls), "finish_reason": finish})
        length_partial_tools = False
        # Cursor-like: output cap → continue in chunks instead of failing the whole turn.
        if finish in {"length", "max_tokens"}:
            valid_calls = [c for c in calls if not c.get("_invalid_arguments")]
            if valid_calls and not force_final:
                calls = valid_calls
                length_partial_tools = True
                await _emit(
                    task_id,
                    "status",
                    "输出触顶，先执行已完整的工具调用",
                    agent=agent_name,
                    payload={"phase": "length_partial_tools", "step": step},
                )
            elif length_continues < max_length_continues and not force_final:
                length_continues += 1
                await _emit(
                    task_id,
                    "status",
                    "输出触顶，分段继续",
                    f"续写 {length_continues}/{max_length_continues}",
                    agent=agent_name,
                    payload={"phase": "length_continue", "step": step, "attempt": length_continues},
                )
                if text.strip():
                    messages.append({"role": "assistant", "content": text})
                messages.append({"role": "user", "content": length_nudge})
                step += 1
                continue
            else:
                raise LLMError(
                    "回答多次达到模型输出上限仍未完成。"
                    "请提高 max_tokens，或缩小范围（要求分段 write_file）后重试。"
                )
        if force_final and calls:
            raise LLMError("已达到执行预算，模型仍请求工具调用；执行已停止，可缩小范围后重试。")
        if not calls:
            if not text.strip():
                raise LLMError("模型返回空内容或不完整工具调用，请检查模型与网关配置。")
            # Acceptance is scoped to explicit file delivery, never answer length.
            issues = await check_delivery(task_id, latest, kind, text) if mode == "task" else []
            if "zip" in latest.lower() or "压缩包" in latest or "打包" in latest:
                archive_names = await list_artifact_names(task_id)
                if not any(n.lower().endswith(".zip") for n in archive_names):
                    issues.append(
                        acceptance_issue(
                            "missing_zip",
                            "压缩包尚未实际生成",
                            "必须调用 create_archive，并取得成功结果",
                        )
                    )
            if wants_video:
                from backend.runtime.tools.media_tools import ensure_mp4_artifact

                has_mp4 = await ensure_mp4_artifact(task_id)
                if not has_mp4 and not video_retry and not force_final:
                    video_retry = True
                    if "video_generate" in allowed:
                        nudge = (
                            "[missing_mp4] 产物库中尚无 .mp4 → 再次调用 video_generate"
                            "（prompt=用户完整文案，duration_sec=10）；禁止编造文件名/剪映教程。"
                        )
                    else:
                        nudge = (
                            "[missing_mp4] 尚无 .mp4 → handoff_to_agent 给 Video Gen Agent。"
                        )
                    messages.extend([
                        {"role": "assistant", "content": text},
                        {"role": "user", "content": nudge},
                    ])
                    step += 1
                    continue
                if not has_mp4:
                    issues.append(
                        acceptance_issue(
                            "missing_mp4",
                            "视频任务必须产生已登记的 .mp4（video_generate）",
                            "若工具提示无 ffmpeg，请安装后重启服务再调用 video_generate",
                        )
                    )
            if issues and not acceptance_retry and not force_final:
                acceptance_retry = True
                detail = format_issues(issues)
                messages.extend([{
                    "role": "assistant",
                    "content": text,
                }, {
                    "role": "user",
                    "content": (
                        "交付检查未通过：" + detail
                        + "。请按 fix_hint 修复并交付完整有效文件；若无法完成，请明确原因。"
                    ),
                }])
                step += 1
                continue
            if issues:
                raise LLMError("交付验收失败：" + format_issues(issues))
            final = text
            break
        # Keep outbound history DashScope-safe: arguments must always be JSON strings.
        assistant = {"role": "assistant", "content": message.get("content"), "tool_calls": calls}
        messages.append(assistant)
        transfer = None
        for call in calls:
            tool_count += 1
            fn = call.get("function") or {}
            tool = fn.get("name", "")
            try:
                if call.get("_invalid_arguments"):
                    raise ValueError("工具参数不是合法 JSON（可能被流式截断）")
                raw_args = fn.get("arguments") or "{}"
                args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                if not isinstance(args, dict):
                    raise ValueError("参数应为对象")
            except (ValueError, TypeError) as exc:
                args = {}
                ok, result = False, f"工具参数无效：{exc}"
            else:
                signature = tool + json.dumps(args, sort_keys=True, ensure_ascii=False)
                repeats[signature] += 1
                await _emit(task_id, "tool_call", tool, json.dumps(args, ensure_ascii=False)[:3000],
                    agent=agent_name, payload={"tool": tool, "arguments": args})
                await checkpoint("tool_pending")
                if tool_count > tool_budget:
                    ok, result = False, "工具调用预算已到，停止执行并汇总现有结果。"
                elif tool not in allowed:
                    ok, result = False, "工具未授权"
                elif repeats[signature] > 2:
                    ok, result = False, "相同工具及参数已重复两次，停止无进展调用。"
                    failures = 3
                elif tool == "handoff_to_agent":
                    target = str(args.get("agent_name") or "")
                    next_agent, next_model, next_tools = await _load_context(target)
                    if handoffs >= 3 or not next_agent or not next_agent.enabled:
                        ok, result = False, "交接不可用或已达到交接上限"
                    else:
                        transfer = (target, next_agent, next_model or model, next_tools, args.get("brief", ""))
                        handoffs += 1
                        ok, result = True, f"交接至 {target}；完整历史和用户约束保留。"
                else:
                    risk = tool_risk(tool)
                    db_tool = next((t for t in db_tools if t.name == tool), None)
                    risk = (db_tool.risk_level or risk) if db_tool else risk
                    # Local sandbox deliverables skip HITL; shell/admin still require approval.
                    # Pack policies.approval_required_tools always force HITL.
                    approved = True
                    skip_approval = {
                        "write_file",
                        "video_generate",
                        "ffmpeg_edit",
                        "deploy_compose_hint",
                        "create_archive",
                    }
                    try:
                        from backend.runtime.pack_policies import approval_required_tools

                        pack_force = tool in await approval_required_tools()
                    except Exception:  # noqa: BLE001
                        pack_force = False
                    needs_approval = (
                        pack_force
                        or tool == "run_shell"
                        or (risk in {"write", "admin"} and tool not in skip_approval)
                    )
                    if needs_approval:
                        approved = await request_and_wait_approval(
                            task_id,
                            tool,
                            args,
                            reason=f"确认执行 {tool}"
                            + ("（能力包策略）" if pack_force else ""),
                            force=tool == "run_shell" or pack_force,
                        )
                    if approved:
                        ok, result = await execute_tool(task_id, tool, args, mcp_config=mcp.get(tool))
                    else:
                        ok, result = False, "未获批准，未执行；不要重复请求同一操作。"
                        repeats[signature] = 2
                failures = 0 if ok else failures + 1
                if ok and tool == "write_file":
                    wrote_file = True
            try:
                from backend.runtime.metrics import observe_tool

                observe_tool(tool or "unknown", ok=ok, agent=agent_name or "")
            except Exception:  # noqa: BLE001
                pass
            messages.append({"role": "tool", "tool_call_id": call.get("id"), "content": str(result)[:16000]})
            await _emit(task_id, "tool_result", tool + (" 完成" if ok else " 失败"), str(result)[:4000],
                agent=agent_name, payload={"tool": tool, "ok": ok}, log_level="success" if ok else "warn")
        if transfer:
            agent_name, agent, model, db_tools, brief = transfer
            try:
                from backend.runtime.metrics import observe_agent_turn

                observe_agent_turn(agent_name)
            except Exception:  # noqa: BLE001
                pass
            allowed, schemas, mcp = _tools_for_agent(agent, db_tools)
            messages[0] = {"role": "system", "content": prompt()}
            messages.append({"role": "user", "content": "交接说明（保留上述原始需求和证据）：\n" + str(brief)})
            await _emit(task_id, "handoff", "交接至 " + agent_name, str(brief), agent=agent_name)
        if length_partial_tools and length_continues < max_length_continues:
            length_continues += 1
            messages.append({"role": "user", "content": length_nudge})
        await checkpoint("tools_completed")
        step += 1
    if not final:
        raise LLMError("执行已达到预算，未得到有效最终答复。")
    if not child:
        if mode == "task":
            await finalize_delivery(task_id, name, final, agent=agent_name)
        await save_answer(task_id, final)
        await checkpoint("completed")
    await _emit(task_id, "child_final" if child else "final", "子任务结果" if child else "最终答复",
                final, agent=agent_name, payload={"child": child})
    return final
