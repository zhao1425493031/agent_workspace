from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote_plus

import httpx

from backend.core.config import DATA_DIR, get_settings
from backend.runtime.artifacts import guess_content_type, save_artifact
from backend.runtime.net_safety import assert_public_http_url

ToolHandler = Callable[[str, dict[str, Any]], Awaitable[str | tuple[bool, str]]]


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {"name":"create_archive", "description":"将当前任务真实交付文件打包为 ZIP 并登记下载。用户要求打包时必须调用此工具，成功后才能称压缩包已就绪。保留原目录。",
     "risk_level":"read", "parameters":{"type":"object","properties":{
         "path":{"type":"string","description":"ZIP 名称，默认 archive/deliverables.zip"},
         "files":{"type":"array","items":{"type":"string"},"description":"可选文件名；省略时打包全部非 ZIP 产物"}}}},
    {
        "name": "echo",
        "description": "回显文本，用于连通性验证。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "要回显的文本"}},
            "required": ["text"],
        },
    },
    {
        "name": "web_search",
        "description": "使用 DuckDuckGo 搜索公开网页信息，返回标题与摘要。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词"},
                "limit": {"type": "integer", "description": "返回条数，默认 5"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "fetch_url",
        "description": "抓取公开 URL 的文本内容（截断到合理长度；禁止内网/本机）。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "http/https URL"},
                "max_chars": {"type": "integer", "description": "最大字符数，默认 6000"},
            },
            "required": ["url"],
        },
    },
    {
        "name": "list_dir",
        "description": "列出工作区目录（未绑定仓库=沙箱；已绑定=本地仓库，自动跳过 node_modules/.venv 等）。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "相对工作区路径，默认 ."}},
            "required": [],
        },
    },
    {
        "name": "read_file",
        "description": "读取工作区文本文件（沙箱或已绑定的本地仓库）。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "相对工作区路径"},
                "max_chars": {"type": "integer", "description": "最大字符数，默认 8000"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": (
            "写入工作区文件。未绑定仓库时写入沙箱并登记下载；"
            "已绑定本地仓库时直接改磁盘上的项目文件（相对仓库根路径）。"
        ),
        "risk_level": "write",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "相对路径，如 src/main.py、README.md",
                },
                "content": {"type": "string", "description": "文件内容"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "run_shell",
        "description": (
            "在工作区根目录执行命令（argv，无 shell 插值）。始终需审批。"
            "绑定仓库后 cwd 为仓库根；git push/reset 等默认拦截。"
        ),
        "risk_level": "admin",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "命令行，如 git status / pytest -q",
                },
            },
            "required": ["command"],
        },
    },
    {
        "name": "repo_status",
        "description": "查看已绑定本地仓库的 git status 与变更摘要（只读）。未绑定仓库时返回提示。",
        "risk_level": "read",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "repo_diff",
        "description": "查看已绑定本地仓库的 git diff（可指定 path）。未绑定仓库时返回提示。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "可选，相对仓库路径"},
                "max_chars": {"type": "integer", "description": "最大字符数，默认 12000"},
            },
            "required": [],
        },
    },
    {
        "name": "handoff_to_agent",
        "description": "把当前任务交接给另一个 Agent 继续执行（多 Agent 编排）。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "agent_name": {
                    "type": "string",
                    "description": "目标 Agent 名称，如 Research Agent / Developer Agent",
                },
                "brief": {
                    "type": "string",
                    "description": "交接说明：已完成什么、接下来要做什么",
                },
            },
            "required": ["agent_name", "brief"],
        },
    },
    {
        "name": "spawn_agents",
        "description": (
            "并行启动多个子 Agent（fan-out），等待全部完成后 join 返回各自摘要。"
            "适用于同时调研+开发等可并行子任务。"
        ),
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "agents": {
                    "type": "array",
                    "description": "子任务列表",
                    "items": {
                        "type": "object",
                        "properties": {
                            "agent_name": {"type": "string"},
                            "brief": {"type": "string"},
                        },
                        "required": ["agent_name", "brief"],
                    },
                },
            },
            "required": ["agents"],
        },
    },
    {
        "name": "ask_user",
        "description": "向用户提问并等待回复（人机协同）。调用后任务进入等待用户输入。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "向用户提出的问题"},
            },
            "required": ["question"],
        },
    },
    {
        "name": "browser_navigate",
        "description": "用无头浏览器打开公开 URL。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
    },
    {
        "name": "browser_snapshot",
        "description": "抓取当前浏览器页面可见文本。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {"max_chars": {"type": "integer"}},
            "required": [],
        },
    },
    {
        "name": "browser_click",
        "description": "点击页面元素（CSS selector）。",
        "risk_level": "write",
        "parameters": {
            "type": "object",
            "properties": {"selector": {"type": "string"}},
            "required": ["selector"],
        },
    },
    {
        "name": "browser_type",
        "description": "向页面输入框填入文本（CSS selector）。",
        "risk_level": "write",
        "parameters": {
            "type": "object",
            "properties": {
                "selector": {"type": "string"},
                "text": {"type": "string"},
            },
            "required": ["selector", "text"],
        },
    },
    {
        "name": "mcp_read_resource",
        "description": "读取已配置 MCP 工具的 resource（需在 arguments 中指定 tool 名与 uri）。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "tool": {"type": "string", "description": "本地 MCP 工具名"},
                "uri": {"type": "string"},
            },
            "required": ["tool", "uri"],
        },
    },
    {
        "name": "deploy_static",
        "description": (
            "将沙箱内静态站点/产物发布到预登记的本地目标（DEPLOY_TARGETS_JSON）。"
            "高风险，需要审批。不会任意 SSH。"
        ),
        "risk_level": "admin",
        "parameters": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "相对沙箱路径，默认 ."},
                "target": {"type": "string", "description": "发布目标名，默认 local-static"},
            },
            "required": [],
        },
    },
    {
        "name": "deploy_compose_hint",
        "description": "生成 docker-compose 草稿到沙箱（不直接连远程集群）。",
        "risk_level": "write",
        "parameters": {
            "type": "object",
            "properties": {
                "service": {"type": "string"},
                "image": {"type": "string"},
                "port": {"type": "integer"},
                "path": {"type": "string"},
            },
            "required": [],
        },
    },
    {
        "name": "ffmpeg_edit",
        "description": "在沙箱内用 ffmpeg 剪辑（cut/concat/subtitles）。可排队到 media-worker。",
        "risk_level": "write",
        "parameters": {
            "type": "object",
            "properties": {
                "op": {"type": "string", "description": "cut | concat | subtitles"},
                "inputs": {"type": "array", "items": {"type": "string"}},
                "output": {"type": "string"},
                "start": {"type": "string"},
                "duration": {"type": "string"},
                "subtitles": {"type": "string"},
            },
            "required": ["op", "inputs"],
        },
    },
    {
        "name": "video_generate",
        "description": (
            "根据脚本/提示生成视频。配置 VIDEO_GEN_* 时调用外部 API；"
            "否则写出分镜 Markdown 供后续剪辑。"
        ),
        "risk_level": "write",
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "script": {"type": "string"},
                "output": {"type": "string"},
            },
            "required": [],
        },
    },
    {
        "name": "db_schema",
        "description": (
            "查看已登记只读数据源的表白名单与列结构。"
            "先 list 清楚再 sql_query。需指定 source_name 或 source_id。"
        ),
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "source_name": {"type": "string", "description": "数据源名称"},
                "source_id": {"type": "string", "description": "数据源 ID"},
            },
            "required": [],
        },
    },
    {
        "name": "sql_query",
        "description": (
            "对已登记只读数据源执行 SELECT/WITH（表白名单内）。"
            "禁止写操作。可经 SSH 隧道访问远端库。"
        ),
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "source_name": {"type": "string"},
                "source_id": {"type": "string"},
                "sql": {"type": "string", "description": "只读 SQL"},
                "limit": {"type": "integer", "description": "最大行数，默认 50"},
                "format": {"type": "string", "description": "tsv|csv，默认 tsv"},
            },
            "required": ["sql"],
        },
    },
    {
        "name": "host_status",
        "description": (
            "对预登记 SSH 主机执行白名单巡检（uptime/disk/memory/load/docker/processes）。"
            "不能执行任意命令。"
        ),
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "host_name": {"type": "string"},
                "host_id": {"type": "string"},
                "checks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选检查项子集",
                },
            },
            "required": [],
        },
    },
]

BUILTIN_TOOL_NAMES = {t["name"] for t in TOOL_DEFINITIONS}


def openai_tools_schema(names: set[str] | None = None) -> list[dict[str, Any]]:
    items = []
    for tool in TOOL_DEFINITIONS:
        if names is not None and tool["name"] not in names:
            continue
        items.append(
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool["description"],
                    "parameters": tool["parameters"],
                },
            }
        )
    return items


def tool_risk(name: str) -> str:
    for tool in TOOL_DEFINITIONS:
        if tool["name"] == name:
            return str(tool.get("risk_level", "read"))
    return "admin"


def _sandbox_root() -> Path:
    """Effective work root: bound local repo or per-task sandbox."""
    from backend.runtime.workspace_scope import active_work_root, in_repo_mode

    settings = get_settings()
    root = active_work_root(Path(settings.workspace_sandbox_dir))
    if not in_repo_mode():
        root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _safe_path(relative: str) -> Path:
    from backend.runtime.repo_workspace import safe_under_root
    from backend.runtime.workspace_scope import in_repo_mode

    root = _sandbox_root()
    if in_repo_mode():
        return safe_under_root(root, relative or ".")
    candidate = (root / (relative or ".")).resolve()
    if root != candidate and root not in candidate.parents:
        raise ValueError("路径越出工作区沙箱")
    return candidate


async def _echo(_task_id: str, args: dict[str, Any]) -> str:
    return str(args.get("text", ""))


async def _web_search(_task_id: str, args: dict[str, Any]) -> str:
    query = str(args.get("query", "")).strip()
    if not query:
        return "缺少 query"
    # Ground time-sensitive searches (weather / "tomorrow") with today's date.
    try:
        from zoneinfo import ZoneInfo
        from datetime import datetime as _dt

        today = _dt.now(ZoneInfo("Asia/Tokyo")).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001
        from datetime import datetime as _dt

        today = _dt.now().strftime("%Y-%m-%d")
    q_lower = query.lower()
    if today not in query and any(
        k in query or k in q_lower
        for k in ("天气", "気温", "気温", "forecast", "weather", "明天", "明日", "tomorrow")
    ):
        query = f"{query} {today}"
    limit = max(1, min(int(args.get("limit") or 5), 10))
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        resp = await client.get(url, headers={"User-Agent": "AgentWorkspace/2.3"})
        resp.raise_for_status()
        html = resp.text
    titles = re.findall(
        r'class="result__a"[^>]*>(.*?)</a>',
        html,
        flags=re.I | re.S,
    )
    snippets = re.findall(
        r'class="result__snippet"[^>]*>(.*?)</(?:a|td|div)>',
        html,
        flags=re.I | re.S,
    )
    results = []
    for idx, title in enumerate(titles[:limit]):
        clean_title = re.sub(r"<.*?>", "", title).strip()
        snippet = ""
        if idx < len(snippets):
            snippet = re.sub(r"<.*?>", "", snippets[idx]).strip()
        results.append(f"{idx + 1}. {clean_title}\n   {snippet}")
    header = f"搜索「{query}」结果（查询锚定日期 {today}）：\n\n"
    if not results:
        api = f"https://api.duckduckgo.com/?q={quote_plus(query)}&format=json&no_html=1"
        async with httpx.AsyncClient(timeout=20.0) as client:
            data = (await client.get(api)).json()
        abstract = data.get("AbstractText") or data.get("Heading") or ""
        related = data.get("RelatedTopics") or []
        lines = [f"摘要：{abstract}"] if abstract else ["未解析到网页结果，返回 Instant Answer。"]
        for item in related[:limit]:
            if isinstance(item, dict) and item.get("Text"):
                lines.append(f"- {item['Text']}")
        return header + "\n".join(lines)
    return header + "\n\n".join(results)


async def _fetch_url(_task_id: str, args: dict[str, Any]) -> str:
    url = str(args.get("url", "")).strip()
    try:
        assert_public_http_url(url)
    except ValueError as exc:
        return str(exc)
    max_chars = max(500, min(int(args.get("max_chars") or 6000), 20000))
    async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as client:
        resp = await client.get(url, headers={"User-Agent": "AgentWorkspace/2.3"})
        resp.raise_for_status()
        # Re-check final URL after redirects
        try:
            assert_public_http_url(str(resp.url))
        except ValueError as exc:
            return f"重定向目标被拒绝：{exc}"
        text = resp.text
    text = re.sub(r"(?is)<script.*?>.*?</script>", " ", text)
    text = re.sub(r"(?is)<style.*?>.*?</style>", " ", text)
    text = re.sub(r"(?s)<.*?>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars]


async def _list_dir(_task_id: str, args: dict[str, Any]) -> str:
    from backend.runtime.repo_workspace import is_ignored_name
    from backend.runtime.workspace_scope import in_repo_mode, repo_ignore

    path = _safe_path(str(args.get("path") or "."))
    if not path.exists():
        return "目录不存在"
    if not path.is_dir():
        return "不是目录"
    root = _sandbox_root()
    extra = list(repo_ignore.get()) if in_repo_mode() else []
    entries = []
    for child in sorted(path.iterdir())[:300]:
        if in_repo_mode() and is_ignored_name(child.name, extra):
            continue
        kind = "dir" if child.is_dir() else "file"
        try:
            rel = child.relative_to(root).as_posix()
        except ValueError:
            rel = child.name
        entries.append(f"{kind}\t{rel}")
        if len(entries) >= 200:
            break
    mode = "仓库" if in_repo_mode() else "沙箱"
    return (f"[{mode}] " + ("\n".join(entries) if entries else "(空目录)"))


async def _read_file(_task_id: str, args: dict[str, Any]) -> str:
    path = _safe_path(str(args.get("path") or ""))
    if not path.exists() or not path.is_file():
        return "文件不存在"
    max_chars = max(500, min(int(args.get("max_chars") or 8000), 50000))
    data = path.read_text(encoding="utf-8", errors="replace")
    return data[:max_chars]


async def _write_file(task_id: str, args: dict[str, Any]) -> str:
    from backend.runtime.workspace_scope import artifact_prefix, in_repo_mode, repo_id

    rel = str(args.get("path") or "").strip().replace("\\", "/")
    content = str(args.get("content") or "")
    if not rel:
        return "缺少 path"
    path = _safe_path(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    rel_posix = path.relative_to(_sandbox_root()).as_posix()
    if in_repo_mode():
        try:
            from backend.runtime.events import emit_event

            await emit_event(
                task_id,
                "repo_write",
                title=f"写入仓库文件 {rel_posix}",
                content=f"{len(content)} chars",
                payload={
                    "path": rel_posix,
                    "repo_id": repo_id.get() or "",
                    "bytes": len(content.encode("utf-8")),
                },
                log_level="success",
            )
        except Exception:  # noqa: BLE001
            pass
        return f"已写入本地仓库文件：{rel_posix}（{len(content)} chars）"
    artifact_name = artifact_prefix.get() + rel_posix
    await save_artifact(task_id, artifact_name, content, guess_content_type(rel_posix))
    return f"已写入沙箱文件：{rel_posix}（{len(content)} chars）"


async def _repo_status(_task_id: str, _args: dict[str, Any]) -> str:
    from backend.runtime.workspace_scope import in_repo_mode

    if not in_repo_mode():
        return "当前任务未绑定本地仓库。请在创建任务时选择仓库，或先在「知识与记忆 → 本地仓库」登记。"
    from backend.runtime.repo_git import git_status_text

    return await git_status_text(_sandbox_root())


async def _repo_diff(_task_id: str, args: dict[str, Any]) -> str:
    from backend.runtime.workspace_scope import in_repo_mode

    if not in_repo_mode():
        return "当前任务未绑定本地仓库。"
    from backend.runtime.repo_git import git_diff_text

    path = str(args.get("path") or "").strip()
    max_chars = max(500, min(int(args.get("max_chars") or 12000), 80000))
    return await git_diff_text(_sandbox_root(), path=path, max_chars=max_chars)


HANDLERS: dict[str, ToolHandler] = {
    "echo": _echo,
    "web_search": _web_search,
    "fetch_url": _fetch_url,
    "list_dir": _list_dir,
    "read_file": _read_file,
    "write_file": _write_file,
    "repo_status": _repo_status,
    "repo_diff": _repo_diff,
}


def _looks_like_failure(text: str) -> bool:
    prefixes = (
        "缺少 ",
        "未知工具",
        "工具执行失败",
        "仅允许 ",
        "禁止访问",
        "重定向目标被拒绝",
        "文件不存在",
        "目录不存在",
        "不是目录",
        "路径越出",
        "MCP 错误",
        "MCP HTTP",
        "MCP stdio",
        "可执行文件不存在",
        "启动失败",
        "命令超时",
        "命令解析失败",
        "命令为空",
    )
    t = (text or "").strip()
    return any(t.startswith(p) for p in prefixes)


async def execute_tool(
    task_id: str,
    name: str,
    arguments: dict[str, Any],
    *,
    mcp_config: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    if mcp_config:
        from backend.runtime.mcp.client import mcp_call_tool

        remote = str(mcp_config.get("remote_name") or name)
        return await mcp_call_tool(mcp_config, remote_name=remote, arguments=arguments)

    if name == "run_shell":
        from backend.runtime.tools.shell import run_shell

        return await run_shell(task_id, arguments)

    if name.startswith("browser_"):
        from backend.runtime.tools import browser as browser_tools

        fn = getattr(browser_tools, name, None)
        if fn is None:
            return False, f"未知浏览器工具：{name}"
        return await fn(task_id, arguments)

    if name == "spawn_agents":
        from backend.runtime.graph import spawn_agents

        return await spawn_agents(task_id, arguments)

    if name == "create_archive":
        from backend.runtime.archive import create_archive
        return await create_archive(task_id, arguments)

    if name == "deploy_static":
        from backend.runtime.tools.deploy import deploy_static

        return await deploy_static(task_id, arguments)

    if name == "deploy_compose_hint":
        from backend.runtime.tools.deploy import deploy_compose_hint

        return await deploy_compose_hint(task_id, arguments)

    if name == "ffmpeg_edit":
        from backend.runtime.tools.media_tools import ffmpeg_edit

        return await ffmpeg_edit(task_id, arguments)

    if name == "video_generate":
        from backend.runtime.tools.media_tools import video_generate

        return await video_generate(task_id, arguments)

    if name == "db_schema":
        from backend.runtime.tools.db_tools import db_schema

        return await db_schema(task_id, arguments)

    if name == "sql_query":
        from backend.runtime.tools.db_tools import sql_query

        return await sql_query(task_id, arguments)

    if name == "host_status":
        from backend.runtime.tools.host_tools import host_status

        return await host_status(task_id, arguments)

    if name == "ask_user":
        from backend.runtime.hitl import ask_user

        return await ask_user(task_id, arguments)

    if name == "mcp_read_resource":
        from backend.runtime.mcp.client import mcp_read_resource
        from backend.db.session import session_scope
        from backend.models.agent import Tool
        from sqlalchemy import select

        tool_name = str(arguments.get("tool") or "")
        uri = str(arguments.get("uri") or "")
        async with session_scope() as session:
            row = (
                await session.execute(select(Tool).where(Tool.name == tool_name, Tool.kind == "mcp"))
            ).scalar_one_or_none()
            if row is None:
                return False, f"未找到 MCP 工具：{tool_name}"
            try:
                cfg = json.loads(row.config_json or "{}")
            except json.JSONDecodeError:
                return False, "MCP config_json 无效"
        return await mcp_read_resource(cfg, uri)

    handler = HANDLERS.get(name)
    if handler is None:
        return False, f"未知工具：{name}"
    try:
        result = await handler(task_id, arguments)
        if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], bool):
            return result[0], str(result[1])
        text = str(result)
        return (not _looks_like_failure(text), text)
    except Exception as exc:  # noqa: BLE001
        return False, f"工具执行失败：{exc}"


def ensure_sandbox() -> None:
    from backend.runtime.workspace_scope import in_repo_mode

    root = _sandbox_root()
    if not in_repo_mode():
        readme = root / "README.md"
        if not readme.exists():
            readme.write_text(
                "# Agent Workspace Sandbox\n\nAgent 只能读写此目录内的文件。"
                "绑定本地仓库后将改为操作登记路径。\n",
                encoding="utf-8",
            )
    DATA_DIR.mkdir(parents=True, exist_ok=True)
