---
name: Enterprise Hardening Roadmap
overview: 按单组织企业内部部署目标，分四个里程碑把 Agent Workspace 从「可自托管工作台」补齐为可内网落地的企业平台：数据归属与 RBAC、部署/HA、OIDC/合规、可观测与质量门禁。不引入多租户 SaaS。
todos:
  - id: m1-ownership
    content: "M1: Task/Memory created_by + API/检索隔离 + 旧数据归属策略"
    status: completed
  - id: m1-rbac
    content: "M1: 实现 require_roles 并挂到用户/密钥/敏感写接口"
    status: completed
  - id: m1-security
    content: "M1: metrics 鉴权、CORS 生产硬失败、分享审计、弱口令拒绝"
    status: completed
  - id: m1-alembic
    content: "M1: 引入 Alembic，首迁基线，SQLite+PG 验收"
    status: completed
  - id: m1-audit-compose
    content: "M1: 审计扩面第一批 + Dockerfile/compose + 归属隔离测试"
    status: completed
  - id: m2-worker-split
    content: "M2: RUN_MODE 拆分 api/worker + 多实例租约测试"
    status: completed
  - id: m2-redis-egress-quota
    content: "M2: Redis 限流、EGRESS_ALLOWLIST、用户配额、shell 收紧"
    status: completed
  - id: m3-oidc
    content: "M3: OIDC SSO + 角色映射 + 前端企业登录"
    status: completed
  - id: m3-crypto-compliance
    content: "M3: 密钥版本轮换、导出/删除、审计保留、安全头、告警 webhook"
    status: completed
  - id: m4-otel-pgvector
    content: "M4: OpenTelemetry + pgvector/embedding provider"
    status: completed
  - id: m4-approval-fe-ci
    content: "M4: 多级审批、前端模块拆分、多模态上传、分享回放、CI/评测门禁、路由与压缩升级"
    status: completed
isProject: false
---

# 单组织企业加固全量路线图

## 目标与边界

- **目标**：单组织内网可部署、可审计、可扩缩的多 Agent 工作台。
- **不做**：多租户 `org/workspace` SaaS、跨租户计费、公有云 marketplace。
- **已锁定方案**：OIDC SSO（Authlib）+ 本地账号并存；任务/记忆按 `created_by` 隔离；DB 租约多 Worker（不新引消息队列）；PostgreSQL + pgvector 为生产推荐；Compose 含 api/worker/postgres/redis；前端拆 ES 模块、不重写成 React。

```mermaid
flowchart LR
  subgraph m1 [M1_SecurityBaseline]
    Own[TaskMemoryOwnership]
    RBAC[RealRBAC]
    Mig[Alembic]
    Compose[DockerCompose]
  end
  subgraph m2 [M2_RuntimeHA]
    Worker[SplitWorker]
    Net[EgressAllowlist]
    Quota[UserQuotas]
  end
  subgraph m3 [M3_IdentityCompliance]
    OIDC[OIDC_SSO]
    Audit[FullAudit]
    KeyRot[KeyVersioning]
    Privacy[ExportDelete]
  end
  subgraph m4 [M4_PlatformQuality]
    OTel[OpenTelemetry]
    Vec[pgvector]
    Appr[MultiStepApproval]
    FE[FrontendModules]
    CI[GitHubActions]
  end
  m1 --> m2 --> m3 --> m4
```

---

## M1 — 安全与数据基线（优先落地）

### 1.1 任务/记忆归属与 API 过滤

- 在 [`backend/models/task.py`](backend/models/task.py) 增加 `created_by`（可空兼容旧数据）；[`backend/models/memory.py`](backend/models/memory.py) 增加 `created_by`。
- [`TaskService.list_tasks` / `get_task`](backend/services/task_service.py)：非 admin 仅本用户；admin 全量；API Token 按角色同样规则（service admin token 全量）。
- [`memory.search` / `record_from_task`](backend/runtime/memory.py)：写入带 `created_by`；检索强制 `created_by` 过滤（admin 可查全库）。
- 创建任务时从 `request.state.user_id` 或 token actor 写入归属；旧任务 `created_by IS NULL` 仅 admin 可见，提供一次性「认领/归属迁移」管理接口。

### 1.2 真正 RBAC

- 重写 [`require_roles`](backend/api/deps_auth.py)（当前空壳直接 `return auth`）：校验 `auth["role"] in allowed`。
- 挂载策略：
  - **admin**：用户管理、模型密钥 CRUD、全局设置、审计导出、归属迁移
  - **operator**：创建/执行任务、审批、自己的记忆与调度
  - **viewer**：只读（已有写禁保留）
- [`api/auth.py`](backend/api/auth.py) 用户 CRUD、[`api/catalog.py`](backend/api/catalog.py) 模型密钥写操作改为 `Depends(require_roles("admin"))`。

### 1.3 安全收紧

- [`GET /api/metrics`](backend/api/ops.py) 加 `require_api_token`（与 `/api/metrics/json` 一致）。
- production 下 `CORS_ORIGINS=*` 改为启动失败（当前仅 warn）。
- 分享：保留公开只读，但补撤销审计、结果字段脱敏配置、过期强制；artifact 下载保持鉴权。
- `.env.example` 补齐 `ADMIN_PASSWORD`；生产启动拒绝默认弱口令。

### 1.4 Alembic 迁移

- 新增 `alembic/` + `alembic.ini`；首迁基线对齐现有表；后续列变更只走 revision。
- [`schema_upgrade.py`](backend/db/schema_upgrade.py) 收敛为「仅开发 SQLite 急救」或逐步废弃；`init_db` 改为 Alembic upgrade（或显式 `alembic upgrade head` 进 Compose entrypoint）。
- 在 SQLite + PostgreSQL 各跑通一次迁移验收。

### 1.5 审计扩面（第一批）

- 扩展 [`write_audit`](backend/runtime/audit.py) 调用点：login/logout、审批决策、模型密钥变更、用户增改、分享创建/撤销、shell 批准、设置变更。

### 1.6 Docker Compose（应用部署）

- 新增 `Dockerfile`、`docker-compose.yml`：`postgres`、`redis`、`api`、`worker`（scheduler 随 worker 或独立 service）。
- Compose 默认 `DB_DIALECT=postgresql`、`SHELL_BACKEND=docker`（worker 容器需挂载 docker.sock 或改用 process + 收紧 allowlist——**选定：worker 使用 process + 收紧 allowlist，避免套娃 docker.sock；生产文档说明可选强隔离**）。
- README 增加 Compose 启动与备份说明。

### 1.7 测试

- API TestClient：归属隔离、viewer 写禁、require_roles、metrics 401、审计写入。

---

## M2 — 运行时拆分与资源治理

### 2.1 Worker / Scheduler 进程外置

- [`backend/main.py`](backend/main.py) lifespan：由 `RUN_MODE=api|worker|all`（默认 `all` 兼容本机）控制是否启动 `TaskWorker` / `SchedulerLoop`。
- 新增 `python -m backend.workers`（或 `run_worker.py`）入口；Compose 中 api 与 worker 分服务。
- 依赖现有 [`task_repo` 租约 + SKIP LOCKED](backend/repositories/task_repo.py) 支持多 worker；补并发认领测试。

### 2.2 限流与会话共享

- Redis（Compose 已含）：限流从进程内 deque 改为 Redis 滑动窗口；无 `REDIS_URL` 时回退内存（开发）。
- 配置项写入 [`config.py`](backend/core/config.py) / `.env.example`。

### 2.3 出站网络策略

- 在 [`net_safety.py`](backend/runtime/net_safety.py) 增加企业域名 allowlist（`EGRESS_ALLOWLIST`）；空=仅现有 SSRF 黑名单；非空则必须匹配 allowlist。
- `fetch_url` / browser 导航共用校验。

### 2.4 用户/角色配额

- 表或设置：每用户每日任务数、每月 token 预算（读现有 metrics 计数落库）。
- 创建任务 / LLM 调用前强制检查；超限 429 + 审计。

### 2.5 Shell 默认策略

- production 默认收紧 `SHELL_ALLOWLIST`（去掉 pip/npm 等）；文档推荐 Docker 沙箱镜像用于敏感环境。
- Windows 取消孙进程问题：文档强制建议非 Windows 生产或 Docker 后端。

---

## M3 — 身份、密钥与合规

### 3.1 OIDC SSO

- 配置：`OIDC_ISSUER`、`CLIENT_ID`、`CLIENT_SECRET`、`REDIRECT_URI`。
- 流程：`/api/auth/oidc/login` → IdP → callback 建/链本地 `User`（按 email/sub），发现有 session token。
- 角色映射：IdP group → `admin|operator|viewer`（配置映射表）；无映射则默认 operator。
- 前端登录层增加「企业登录」按钮；本地密码可关（`LOCAL_LOGIN_ENABLED`）。

### 3.2 密钥版本与轮换

- [`crypto.py`](backend/core/crypto.py)：Fernet 多密钥（`SECRET_KEY` + `SECRET_KEY_PREVIOUS`）；加密带 key id；解密尝试当前再 previous。
- 管理接口：轮换后批量 re-encrypt 模型密钥（admin）。

### 3.3 合规最小集

- 用户数据导出（本人任务/记忆/审计摘要 JSON）。
- 用户删除/禁用流水线：禁用账号、吊销 session、可选匿名化任务文本（admin）。
- 审计日志保留天数配置 + 定时清理任务（scheduler）。
- 安全响应头中间件：`X-Content-Type-Options`、`Referrer-Policy`、`frame-ancestors` 等。

### 3.4 审计第二批 + 告警

- 监控阈值（现前端 localStorage）改为服务端配置；超阈值 POST 到 `ALERT_WEBHOOK_URL`。

---

## M4 — 平台质量、RAG、审批与工程化

### 4.1 OpenTelemetry

- FastAPI / SQLAlchemy / httpx 埋点；导出 OTLP（可关）。
- 日志与 span 关联 `request_id` / `task_id`。

### 4.2 向量检索升级

- PostgreSQL：`embedding` 列 + pgvector；迁移与检索路径分支。
- SQLite 开发环境保留 JSON + cosine。
- 可选 `EMBEDDING_PROVIDER=local|openai_compatible`（配置 base_url/model）；默认仍可用 local hash，生产文档推荐真实 embedding。

### 4.3 多级审批

- 敏感工具（`run_shell` 等）支持 `approval_chain`（角色序列，如 operator→admin）。
- 扩展 [`approvals.py`](backend/runtime/approvals.py) / HITL：逐级 pending；前端审批中心展示链状态。

### 4.4 前端工程化（不换框架）

- 拆分 [`frontend/assets/js/app.js`](frontend/assets/js/app.js) 为 `auth.js` / `run-view.js` / `ops-view.js` / `settings-view.js` 等 ES modules。
- 静态资源加 `?v=app_version` 防缓存；分享页回放对话时间轴（复用 timeline-ui）。
- 多模态：工作台支持图片选择 → `image_urls`（本地上传到沙箱或 data URL 策略二选一——**选定：上传到任务沙箱并由 API 返回可给模型的受控 URL/路径**）。
- 告警阈值改打服务端 API。

### 4.5 CI / 评测门禁

- `.github/workflows/ci.yml`：pytest、frontend `node --test`、Alembic check、可选 compose build。
- `evals` demo 模式进 CI；live eval 保持手动。
- 依赖：Dependabot 或周更 workflow（lock 范围已在 requirements）。

### 4.6 Agent 质量

- 意图路由：轻量模型分类（可关）+ 用户模式覆盖；替换纯关键词。
- 上下文压缩：LLM 摘要路径（预算内）。
- 交付验收钩子扩展点（插件函数注册，默认保持现有 acceptance）。

---

## 关键文件（跨里程碑）

| 区域 | 文件 |
|------|------|
| 鉴权 | [`backend/api/deps_auth.py`](backend/api/deps_auth.py)、[`backend/api/auth.py`](backend/api/auth.py)、[`backend/services/auth_service.py`](backend/services/auth_service.py) |
| 任务/记忆 | [`backend/models/task.py`](backend/models/task.py)、[`backend/services/task_service.py`](backend/services/task_service.py)、[`backend/runtime/memory.py`](backend/runtime/memory.py) |
| 入口/部署 | [`backend/main.py`](backend/main.py)、[`run.py`](run.py)、新建 Dockerfile/compose/alembic |
| 安全 | [`backend/runtime/net_safety.py`](backend/runtime/net_safety.py)、[`backend/core/crypto.py`](backend/core/crypto.py)、[`backend/api/ops.py`](backend/api/ops.py) |
| 前端 | [`frontend/assets/js/app.js`](frontend/assets/js/app.js)、[`frontend/index.html`](frontend/index.html)、[`frontend/share.html`](frontend/share.html) |
| 文档 | [`README.md`](README.md)、[`doc/`](doc/) 新增 `enterprise-roadmap.md` 跟踪里程碑 |

---

## 验收标准（总）

- 非 admin 无法列/读他人任务与记忆；admin 角色接口 403 对 operator 生效。
- Compose 一键起 api+worker+postgres+redis；多 worker 不重复执行同一任务。
- OIDC 登录可用；审计覆盖登录/审批/密钥/分享/shell。
- CI 绿；production 拒绝弱密钥与 `CORS=*`。
- pgvector 路径在 PostgreSQL 下可检索且仍按用户隔离。

## 实施顺序约定

严格按 M1 → M2 → M3 → M4；每一里程碑合并前该里程碑测试全绿，再开下一里程碑。版本号建议 M1 后 `2.8`、M2 `2.9`、M3 `3.0`、M4 `3.1`。