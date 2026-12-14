# Agent Workspace v2.2

个人可部署的 **多 Agent Runtime 工作台**：

- **默认真实 LLM**：`EXECUTOR_MODE=auto`（需配置模型）；`demo` 仅显式演示
- **Agent Runtime**：多步 tool-calling + `handoff_to_agent` 编排
- **纵向时间轴 + 产物工作台**：过程看时间线，交付看右侧产物预览
- **真工具**：搜索 / 抓取 / 沙箱读写 / handoff；MCP（HTTP JSON-RPC）基础支持
- SQLite / MySQL / PostgreSQL 可切换（无 Docker）

## 启动

```powershell
cd C:\python\workspace\agent_workspace
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
copy .env.example .env
python run.py
```

打开 http://127.0.0.1:8020

## 首次使用（企业默认路径）

1. 打开「设置」→ 添加 OpenAI 兼容模型（Base URL + API Key）
2. 确认 `.env` 中 `EXECUTOR_MODE=auto`（或 `llm`）
3. 重启服务后，启动任务会真实调用 LLM 做决策与工具编排
4. 仅想看固定演示时，设 `EXECUTOR_MODE=demo`（**不会**调用 LLM）

未配置模型且模式为 `auto`/`llm` 时，任务会失败并提示，**不会**再静默回落到 demo。

## 部署检查

| 项 | 建议 |
|----|------|
| `APP_ENV` | 对外改为 `production` |
| `SECRET_KEY` | ≥24 字符，勿用开发默认值 |
| `RELOAD` | production 必须 `false` |
| `EXECUTOR_MODE` | 生产用 `auto`/`llm` |
| 健康检查 | `GET /api/health`、`GET /api/ready`（DB 失败 503） |

## 关键 API

| 路径 | 说明 |
|------|------|
| `POST /api/tasks` | 启动任务 |
| `GET /api/tasks/{id}/stream` | SSE 时间线 |
| `POST /api/tasks/approvals/{id}/decide?approve=true` | 审批 |
| `GET /api/tasks/artifacts/{id}/download` | 下载产物 |
| `/api/agents` `/api/tools` `/api/models` | 配置 |
