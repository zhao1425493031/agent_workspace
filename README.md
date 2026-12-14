# Agent Workspace v2.4

个人可部署的 **多 Agent Runtime 工作台**（P0–P2 业界能力对齐版）：

- 多步 tool-calling + handoff + **spawn_agents 并行编排**
- **流式输出**、任务中途 **HITL**、Skills、向量记忆 RAG
- 工具：搜索 / 抓取 / 沙箱 / **run_shell（白名单/Docker）** / 浏览器 / MCP
- API Token **RBAC**、审计、metrics、cron / webhook 触发
- SQLite / MySQL / PostgreSQL

## 启动

```powershell
cd C:\python\workspace\agent_workspace
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
# 浏览器工具（可选但推荐）
python -m playwright install chromium
copy .env.example .env
# 编辑 .env：API_TOKEN 必填
python run.py
```

打开 http://127.0.0.1:8020 ，在「设置」粘贴同一 `API_TOKEN`。

## 关键能力入口

| 能力 | 入口 |
|------|------|
| HITL | 时间线审批区下方输入框，或 `POST /api/tasks/{id}/messages` |
| Metrics | `GET /api/metrics`（无需鉴权文本） |
| 审计 | `GET /api/audit` |
| 调度 | `GET/POST /api/schedules` |
| Webhook | `POST /api/hooks/task`（body.secret = token） |
| 评测 | `python evals/run_eval.py` |
| Skills | `skills/*/SKILL.md` |
| 文档 | [`doc/p0-p2-capability-report.md`](doc/p0-p2-capability-report.md) |

## 测试

```powershell
python -m pytest tests/ -q
```
