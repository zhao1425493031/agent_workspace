# Agent Workspace v3.1

个人/单组织可部署的 **多 Agent 企业工作台**（企业加固全量路线图已落地）。

## 能力摘要

- 登录账号（admin/operator/viewer）+ API Token + 可选 OIDC
- 任务/记忆按 `created_by` 隔离；真正 `require_roles`
- 总览、工作台、审批（可多级）、知识库、评测、运营监控
- 多步 tool-calling / handoff / spawn_agents、流式输出、HITL、Skills、向量记忆
- Worker 可拆分（`RUN_MODE`）、Redis 限流、出站 allowlist、配额、审计保留
- Alembic 迁移、GitHub Actions CI
- SQLite / MySQL / PostgreSQL

## 启动（本机）

```powershell
cd d:\999_workspace\01_python\agent_workspace
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
# 确认 .env：API_TOKEN、ADMIN_PASSWORD、SECRET_KEY
python run.py
```

打开 http://127.0.0.1:8020

拆分 Worker：

```powershell
$env:RUN_MODE="api"; python run.py
# 另一终端
python -m backend.workers
```

生产注意：禁止弱 `ADMIN_PASSWORD`、禁止 `CORS_ORIGINS=*`、建议 PostgreSQL + Redis。

## 关键入口

| 能力 | 入口 |
|------|------|
| 登录 / OIDC | `POST /api/auth/login` · `GET /api/auth/oidc/login` |
| 总览 | `GET /api/dashboard` |
| 审批 | `GET /api/tasks/approvals/pending` |
| 知识库 | `/api/memory` |
| 评测 | `python evals/run_eval.py` |
| 监控 | `GET /api/monitor` · `GET /api/metrics`（需鉴权） |
| 分享 | `/share.html?token=` |
| 定时 | `/api/schedules` |
| 认领无主任务 | `POST /api/tasks/claim-orphans`（admin） |

## 测试

```powershell
python -m pytest tests -q
node --test tests/frontend.test.cjs
```

实现跟踪见 `doc/enterprise-roadmap.md`。
