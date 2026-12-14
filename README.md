# Agent Workspace v3.2

个人/单组织可部署的 **多 Agent 企业工作台** + **Capability Pack 能力平台**。

## 能力摘要

- 登录账号（admin/operator/viewer）+ API Token + 可选 OIDC
- 任务/记忆按 `created_by` 隔离；真正 `require_roles`
- **Capability Packs**：`web-ship` / `video-gen` / `video-edit`（Skill↔Agent 绑定）
- 多步 tool-calling / handoff / spawn_agents、流式输出、HITL、向量记忆
- Worker 可拆分（`RUN_MODE`）+ **media-worker**；Redis 限流、出站 allowlist、配额、审计
- Alembic 迁移、Docker Compose（api/worker/media/postgres/redis）、GitHub Actions CI
- SQLite / MySQL / PostgreSQL

## 生产（推荐）

```powershell
# 先配置 .env：API_TOKEN、强 SECRET_KEY、强 ADMIN_PASSWORD、CORS 具体来源
docker compose up -d --build
```

打开 http://127.0.0.1:8020  
能力包：设置侧「能力」页，或 `POST /api/packs/bootstrap`。

## 本机开发

```powershell
cd d:\999_workspace\01_python\agent_workspace
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
# 确认 .env：API_TOKEN、ADMIN_PASSWORD、SECRET_KEY
python run.py
```

拆分：

```powershell
$env:RUN_MODE="api"; python run.py
python -m backend.workers
python -m backend.workers.media
```

## 关键入口

| 能力 | 入口 |
|------|------|
| 能力包 | `GET/POST /api/packs*` |
| 登录 / OIDC | `POST /api/auth/login` · `GET /api/auth/oidc/login` |
| 总览 | `GET /api/dashboard` |
| 审批 | `GET /api/tasks/approvals/pending` |
| 知识库 | `/api/memory` |
| 评测 | `python evals/run_eval.py` |
| 监控 | `GET /api/monitor` · `GET /api/metrics`（需鉴权） |
| 分享 | `/share.html?token=` |
| 定时 | `/api/schedules` |

## 测试

```powershell
python -m pytest tests -q
node --test tests/frontend.test.cjs
```

能力平台说明见 `doc/capability-platform-roadmap.md`。
