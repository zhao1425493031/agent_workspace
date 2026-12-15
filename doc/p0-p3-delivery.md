# P0–P3 落地说明（跳过 pgvector）

个人/单组织场景：向量检索继续使用进程内 cosine；其余能力按评价清单落地。

## P0

| 项 | 状态 | 入口 |
|----|------|------|
| LLM chat/task 路由 | done | `INTENT_ROUTE_LLM=true` → `route_mode_async` |
| CI Postgres 冒烟 | done | `.github/workflows/ci.yml` job `postgres-smoke` |
| Pack 依赖体检 | done | `GET /api/packs/diagnose`；安装返回 `dependencies` |

## P1

| 项 | 状态 | 入口 |
|----|------|------|
| 运维巡检闭环 | done | 探针写 `host_probe_history`；定时 `job_kind=host_probe`；`maybe_fire_host_alerts` |
| SQL CSV | done | `sql_query format=csv`；`POST /api/data-sources/{id}/query` |
| web-ship 发布状态/回滚/预览 | done | `DeployRelease`；`GET /api/deploys`；`POST /api/deploys/{id}/rollback` |
| 视频队列可观测 | done | `GET /api/media-jobs`；模板 `packs/video-edit/templates/e2e-pipeline.json` |
| 评测扩展 | done | `evals/cases.json` 增补 doc/sql/host 用例 |

## P2

| 项 | 状态 | 入口 |
|----|------|------|
| 工作空间 RBAC | done | `/api/workspaces*`；任务字段 `workspace_id` |
| 审批策略矩阵 | done | Pack `approval_required_tools` 强制 HITL；`GET /api/approval-matrix` |
| 密钥轮换/导出 UI | done | 设置页「导出 / 重加密 / 审批矩阵」；reencrypt 含连接器 |
| docker.sock 收紧 | done | Compose 默认无 sock + `process`；overlay `docker-compose.docker-sandbox.yml` |
| 生产 env 推荐 | done | `.env.example` 限流/配额/egress/OTel/审批注释 |

## P3

| 项 | 状态 | 入口 |
|----|------|------|
| 首次引导 | done | 设置页「首次引导」；登录后未配置模型自动弹出 |
| 新 Packs | done | `doc-write`、`code-review` |
| 前端测 | 既有 | `tests/frontend.test.cjs`（Markdown/时间轴） |

## 跳过

- **pgvector**：个人量级不必要；见知识记忆页说明。
