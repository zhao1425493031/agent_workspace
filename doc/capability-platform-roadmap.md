# 能力平台路线图（已落地）

单组织内网部署：Capability Pack = Tool + Skill + Agent + Policy。

## 部署拓扑

```bash
docker compose up -d --build
```

服务：`api` / `worker` / `media-worker` / `postgres`（pgvector）/ `redis`。

本机开发仍可用：

```powershell
python run.py
# 可选
python -m backend.workers
python -m backend.workers.media
```

## 能力包

目录：`packs/<id>/manifest.json` + `skills/` + `agents/*.json` + `policies.json`

| Pack | 用途 |
|------|------|
| `web-ship` | Web 开发、自检、打包、受控发布 |
| `video-gen` | 分镜 / 外部视频生成 API |
| `video-edit` | ffmpeg 裁切拼接字幕 |
| `data-query` | 只读数据源检索（`db_schema` / `sql_query`） |
| `infra-watch` | SSH 主机白名单巡检（`host_status`） |

API：

- `GET /api/packs`
- `POST /api/packs/install` `{ "pack_id" }` 或 `{ "uri": "local:web-ship" }`
- `POST /api/packs/bootstrap`
- `POST /api/packs/{id}/enable`

启动时若 `AUTO_INSTALL_PACKS=true` 会尝试安装 `packs/` 下全部包。

## 联动

1. Orchestrator / 用户指定 Agent
2. 按 `agent.skill_ids` 注入 Skill（空=全部，兼容旧行为）
3. 按 `tool_allowlist` 调 Tool（含 `deploy_*` / `ffmpeg_edit` / `video_generate`）
4. `handoff_to_agent` / `spawn_agents` 协作
5. 媒体任务可入 `media_jobs` 由 media-worker 认领

## 里程碑对照

| 阶段 | 状态 |
|------|------|
| P0 Compose + Alembic | done |
| P1 Pack + Skill 绑定 | done |
| P2 Docker shell 硬化 | done（`SHELL_BACKEND=docker`） |
| P3 web-ship | done |
| P4 media 工具 + worker | done |
| P5 启用/版本/registry URI + CI eval | done（签名字段 + local/file/https 安装） |

## 生产注意

- `APP_ENV=production` 需强 `SECRET_KEY` / `ADMIN_PASSWORD`，禁止 `CORS_ORIGINS=*`
- 发布目标仅 `DEPLOY_TARGETS_JSON` 预登记路径
- 视频外呼需 `EGRESS_ALLOWLIST` + `VIDEO_GEN_*`
- Compose 默认挂载 docker.sock 供 sandbox 容器；内网可改为独立 runner
