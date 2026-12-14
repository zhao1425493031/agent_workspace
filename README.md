# Agent Workspace v1.0

单用户 Agent 工作台：原生前端 + FastAPI，支持 **SQLite / MySQL / PostgreSQL** 切换，带可靠后台 Worker（租约、取消、重试、超时）。

## 环境

- Python 3.10+
- Chrome / Edge

## 本地启动（默认 SQLite）

```powershell
cd C:\python\workspace\agent_workspace
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
copy .env.example .env
python run.py
```

浏览器打开：http://127.0.0.1:8000

## 切换数据库

通过 `.env` 切换，**重启进程**后生效（不支持运行时热切换）。

### PostgreSQL

```env
DB_DIALECT=postgresql
DB_HOST=127.0.0.1
DB_PORT=5432
DB_USER=agent
DB_PASSWORD=agent
DB_NAME=agent_workspace
```

或：

```env
DATABASE_URL=postgresql+asyncpg://agent:agent@127.0.0.1:5432/agent_workspace
```

### MySQL 8+

```env
DB_DIALECT=mysql
DB_HOST=127.0.0.1
DB_PORT=3306
DB_USER=agent
DB_PASSWORD=agent
DB_NAME=agent_workspace
```

或：

```env
DATABASE_URL=mysql+asyncmy://agent:agent@127.0.0.1:3306/agent_workspace?charset=utf8mb4
```

### Docker Compose

```powershell
docker compose --profile postgres up --build
# 或
docker compose --profile mysql up --build
```

## API

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 存活检查 |
| GET | `/api/ready` | 就绪检查（含 DB） |
| GET | `/api/tasks` | 任务列表 + 统计 |
| POST | `/api/tasks` | 创建任务 |
| GET | `/api/tasks/{id}` | 详情 + 日志 |
| POST | `/api/tasks/{id}/cancel` | 取消 |
| POST | `/api/tasks/{id}/retry` | 重试失败/超时任务 |

## v1.0 能力

- 配置外置（`.env`），方言可切换
- SQLAlchemy 2.0 async 统一模型；启动时建表 + 旧库增量补列
- DB 租约 Worker：进程崩溃后可回收过期 `running` 任务
- 任务取消 / 重试 / 超时与自动重入队
- 前端任务详情支持取消与重试

## 当前限制

- 执行器仍为安全演示模式（`EXECUTOR_MODE=demo`），未接真实 LLM
- 无登录（单用户自用）；Agent / 工具 / 设置页仍为占位
- 未接 Redis 外部队列（当前用 DB 轮询 + 租约，足够单机）

## 下一步

接入模型配置与真实 Agent；MCP 工具管理；可选单管理员登录。
