# Enterprise Hardening Roadmap — 实施跟踪

版本目标：单组织企业内部部署（v3.1.0）

| 里程碑 | 内容 | 状态 |
|--------|------|------|
| M1 | 归属隔离、RBAC、metrics 鉴权、CORS/弱口令、Alembic、审计 | done |
| M2 | RUN_MODE Worker 拆分、Redis 限流、EGRESS_ALLOWLIST、配额、shell 收紧 | done |
| M3 | OIDC、密钥轮换、导出/禁用、审计保留、安全头、告警 webhook | done |
| M4 | OTel、pgvector 钩子、多级审批、前端模块、CI、上传多模态、路由/压缩开关 | done |

本地：`python run.py`（`RUN_MODE=all`）  
拆分：`RUN_MODE=api` + `python -m backend.workers`
