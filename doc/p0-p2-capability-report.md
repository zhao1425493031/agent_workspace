# P0–P2 能力实现说明（v2.4.0）

## 方案目的

在 v2.3 正确性基线上，按业界 Agent 平台能力清单补齐 P0–P2，使本工作台具备流式、并行编排、隔离执行、向量记忆、浏览器、完整 MCP 子集、HITL、RBAC/审计、可观测、Skills、评测、长上下文、多模态与调度触发。

## 已实现对照

| 级别 | 能力 | 实现要点 |
|------|------|----------|
| P0 | 流式输出 | `chat_completion_stream` + `thought_delta` 事件 + 前端结果区 |
| P0 | 图编排 fan-out/join | 工具 `spawn_agents`（最多 4 路，禁止嵌套） |
| P0 | 隔离执行 | shell 白名单；`SHELL_BACKEND=process\|docker` |
| P0 | 向量记忆 RAG | 本地 hashed embedding + cosine 检索 |
| P1 | 浏览器 | Playwright：`browser_navigate/snapshot/click/type` |
| P1 | MCP 增强 | `resources/list` + `resources/read`；`mcp_read_resource` |
| P1 | HITL | `ask_user` + `POST /api/tasks/{id}/messages` + 前端输入框 |
| P1 | RBAC/审计 | 多 token 角色；viewer 只读；`audit_logs`；创建任务写审计 |
| P1 | 可观测 | `/api/metrics` Prometheus 文本；`/api/metrics/json`；token 计数 |
| P2 | Skills | `skills/*/SKILL.md` 注入 system prompt |
| P2 | 评测 harness | `evals/cases.json` + `evals/run_eval.py` |
| P2 | 长上下文 | `maybe_compress_messages` |
| P2 | 多模态 | `TaskCreate.image_urls` → vision content parts |
| P2 | 调度/Webhook | cron `schedules` + `POST /api/hooks/task`；Worker 并发 |

## 配置新增

见 `.env.example`：`LLM_STREAM`、`SHELL_*`、`DOCKER_*`、`WORKER_CONCURRENCY`、`BROWSER_ENABLED`、`SCHEDULER_ENABLED`、`API_TOKENS_EXTRA`、`RATE_LIMIT_PER_MINUTE` 等。

## 使用提示

1. 浏览器工具需：`pip install playwright` 且 `playwright install chromium`。  
2. Docker 后端需本机 Docker，并将 `SHELL_BACKEND=docker`。  
3. Webhook：`POST /api/hooks/task` body 含 `secret`（等于某 API token）。  
4. 评测：`python evals/run_eval.py`（建议 `EXECUTOR_MODE=demo`）。
