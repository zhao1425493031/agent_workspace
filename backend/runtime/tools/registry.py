from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote_plus

import httpx

from backend.core.config import DATA_DIR, get_settings
from backend.runtime.artifacts import save_artifact

ToolHandler = Callable[[str, dict[str, Any]], Awaitable[str]]


TOOL_DEFINITIONS: list[dict[str, Any]] = [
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
        "description": "抓取公开 URL 的文本内容（截断到合理长度）。",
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
        "description": "列出工作区沙箱目录中的文件。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "相对沙箱路径，默认 ."}},
            "required": [],
        },
    },
    {
        "name": "read_file",
        "description": "读取工作区沙箱中的文本文件。",
        "risk_level": "read",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "相对沙箱路径"},
                "max_chars": {"type": "integer", "description": "最大字符数，默认 8000"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "写入工作区沙箱文件，并登记为任务产物。高风险，可能需要审批。",
        "risk_level": "write",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "相对沙箱路径，如 notes/out.md"},
                "content": {"type": "string", "description": "文件内容"},
            },
            "required": ["path", "content"],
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
]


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
    settings = get_settings()
    root = Path(settings.workspace_sandbox_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _safe_path(relative: str) -> Path:
    root = _sandbox_root()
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
    limit = max(1, min(int(args.get("limit") or 5), 10))
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        resp = await client.get(url, headers={"User-Agent": "AgentWorkspace/2.0"})
        resp.raise_for_status()
        html = resp.text
    # Lightweight parse of result blocks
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
    if not results:
        # Fallback to DuckDuckGo instant answer API
        api = f"https://api.duckduckgo.com/?q={quote_plus(query)}&format=json&no_html=1"
        async with httpx.AsyncClient(timeout=20.0) as client:
            data = (await client.get(api)).json()
        abstract = data.get("AbstractText") or data.get("Heading") or ""
        related = data.get("RelatedTopics") or []
        lines = [f"摘要：{abstract}"] if abstract else ["未解析到网页结果，返回 Instant Answer。"]
        for item in related[:limit]:
            if isinstance(item, dict) and item.get("Text"):
                lines.append(f"- {item['Text']}")
        return "\n".join(lines)
    return f"搜索「{query}」结果：\n\n" + "\n\n".join(results)


async def _fetch_url(_task_id: str, args: dict[str, Any]) -> str:
    url = str(args.get("url", "")).strip()
    if not url.startswith(("http://", "https://")):
        return "仅允许 http/https URL"
    max_chars = max(500, min(int(args.get("max_chars") or 6000), 20000))
    async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as client:
        resp = await client.get(url, headers={"User-Agent": "AgentWorkspace/2.0"})
        resp.raise_for_status()
        text = resp.text
    text = re.sub(r"(?is)<script.*?>.*?</script>", " ", text)
    text = re.sub(r"(?is)<style.*?>.*?</style>", " ", text)
    text = re.sub(r"(?s)<.*?>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars]


async def _list_dir(_task_id: str, args: dict[str, Any]) -> str:
    path = _safe_path(str(args.get("path") or "."))
    if not path.exists():
        return "目录不存在"
    if not path.is_dir():
        return "不是目录"
    entries = []
    for child in sorted(path.iterdir())[:200]:
        kind = "dir" if child.is_dir() else "file"
        entries.append(f"{kind}\t{child.relative_to(_sandbox_root())}")
    return "\n".join(entries) or "(空目录)"


async def _read_file(_task_id: str, args: dict[str, Any]) -> str:
    path = _safe_path(str(args.get("path") or ""))
    if not path.exists() or not path.is_file():
        return "文件不存在"
    max_chars = max(500, min(int(args.get("max_chars") or 8000), 50000))
    data = path.read_text(encoding="utf-8", errors="replace")
    return data[:max_chars]


async def _write_file(task_id: str, args: dict[str, Any]) -> str:
    rel = str(args.get("path") or "").strip()
    content = str(args.get("content") or "")
    if not rel:
        return "缺少 path"
    path = _safe_path(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    # Register as downloadable delivery artifact (upsert by filename)
    from backend.runtime.artifacts import guess_content_type

    await save_artifact(task_id, Path(rel).name, content, guess_content_type(rel))
    return f"已写入沙箱文件：{path.relative_to(_sandbox_root())}（{len(content)} chars）"


async def _mcp_http_call(task_id: str, tool_name: str, args: dict[str, Any], config: dict[str, Any]) -> str:
    """Minimal MCP-over-HTTP bridge: POST {jsonrpc tools/call} to configured URL."""
    endpoint = str(config.get("url") or "").strip()
    if not endpoint:
        return "MCP 工具缺少 config.url"
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": args},
    }
    headers = {"Content-Type": "application/json"}
    token = config.get("token")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(endpoint, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
    if "error" in data:
        return f"MCP 错误：{data['error']}"
    result = data.get("result", data)
    return json.dumps(result, ensure_ascii=False)[:12000]


HANDLERS: dict[str, ToolHandler] = {
    "echo": _echo,
    "web_search": _web_search,
    "fetch_url": _fetch_url,
    "list_dir": _list_dir,
    "read_file": _read_file,
    "write_file": _write_file,
}


async def execute_tool(
    task_id: str,
    name: str,
    arguments: dict[str, Any],
    *,
    mcp_config: dict[str, Any] | None = None,
) -> str:
    if mcp_config:
        return await _mcp_http_call(task_id, name, arguments, mcp_config)
    handler = HANDLERS.get(name)
    if handler is None:
        return f"未知工具：{name}"
    try:
        return await handler(task_id, arguments)
    except Exception as exc:  # noqa: BLE001
        return f"工具执行失败：{exc}"


def ensure_sandbox() -> None:
    _sandbox_root()
    readme = _sandbox_root() / "README.md"
    if not readme.exists():
        readme.write_text(
            "# Agent Workspace Sandbox\n\nAgent 只能读写此目录内的文件。\n",
            encoding="utf-8",
        )
    DATA_DIR.mkdir(parents=True, exist_ok=True)
