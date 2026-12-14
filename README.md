# Agent Workspace v2.0

个人 **Agent 工作台**（不是 Skill，也不是纯 CRUD 后台）：

- **Agent Runtime**：多步 tool-calling 循环
- **真工具**：`echo` / `web_search` / `fetch_url` / `list_dir` / `read_file` / `write_file`
- **SSE 时间线**：思考、工具调用、结果、审批、产物实时推送
- **驾驶舱 UI**：目标启动 → 执行现场 → 产物/审批
- **MCP（基础）**：工具类型 `mcp` + `config.url` HTTP JSON-RPC `tools/call`
- SQLite / MySQL / PostgreSQL 可切换（本机数据库，无 Docker）

## 启动

```powershell
cd C:\python\workspace\agent_workspace
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
copy .env.example .env
python run.py
```

打开 http://127.0.0.1:8020（端口见 `.env` 的 `PORT`；若 8000 被旧进程占用请改端口或结束旧 Python）

## 使用

1. **设置**里添加 OpenAI 兼容模型（Base URL + Key）
2. `.env` 中 `EXECUTOR_MODE=auto`（有模型走真实 Agent Loop，否则演示）
3. 在「运行现场」填写目标并启动
4. 写文件等 write 工具会弹出审批（可用 `AUTO_APPROVE_WRITE_TOOLS=true` 自动批准）

## 关键 API

| 路径 | 说明 |
|------|------|
| `POST /api/tasks` | 启动任务 |
| `GET /api/tasks/{id}/stream` | SSE 时间线 |
| `POST /api/tasks/approvals/{id}/decide?approve=true` | 审批 |
| `GET /api/tasks/artifacts/{id}/download` | 下载产物 |
| `/api/agents` `/api/tools` `/api/models` | 配置 |

## 目录

- `backend/runtime/` Agent Loop、事件、审批、产物、工具
- `data/workspace/` 文件沙箱
- `data/artifacts/` 可下载产物
