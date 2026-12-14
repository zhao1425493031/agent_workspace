# Agent Workspace v2.7

## 对话与执行改进（P0–P2）

工作台现在以多轮对话为主入口，支持自动判断 / 对话 / 执行任务三种方式。
简短回答直接结束；只有需要外部信息时检索。会话消息持久化，完成后可继续追问，
执行中也可追加要求。文件侧栏按需展开，回答支持 Markdown、表格和代码复制。

- 停止会取消当前模型请求及在途工具协程；超时和失败不会静默重跑整个任务。
- 重复工具调用、连续失败、交接和总工具调用都有预算；文件交付单独验收。
- 会话使用独立沙箱，并行子任务使用子目录；交接保留原始要求和工具证据。
- 流式连接支持事件游标续传，连接异常会显示；进程中断保留检查点，手动继续时注入已有工具证据。
- 旧数据库启动时自动添加 execution_mode 字段；已有任务与文件保留。

代码更新后需要重启 `python run.py`，再刷新浏览器，使后端状态机和数据库升级生效。

### 验证

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
node --test tests/frontend.test.cjs
# 使用当前模型配置、临时数据库运行真实验收；会消耗模型额度
.\.venv\Scripts\python.exe evals/verify_isolated.py
```

真实评测覆盖简短问答、多轮记忆、用户更正、表格和 HTML 文件交付。
结果写入 `doc/live-eval-results.json`；不修改当前任务、审批、调度或模型配置。
实现与验收范围见 `doc/p0-p2-upgrade.md`。

个人可部署的 **多 Agent 企业工作台**：

- 登录账号（admin/operator/viewer）+ API Token 双通道
- 总览 Dashboard、工作台、审批、知识库、评测、运营监控
- 多步 tool-calling / handoff / spawn_agents、流式输出、HITL、Skills、向量记忆
- 任务备注与只读分享、定时调度、审计、CPU/内存监控
- SQLite / MySQL / PostgreSQL

## 启动

```powershell
cd C:\python\workspace\agent_workspace
python -m venv .venv
# 若 Activate.ps1 报「禁止运行脚本」，先执行下一行，或改用 activate.bat
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
.\.venv\Scripts\Activate.ps1
# 备选：.\.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
python -m playwright install chromium   # 可选
# 确认 .env：API_TOKEN、ADMIN_PASSWORD
python run.py
```

打开 http://127.0.0.1:8020

1. 用 `admin` / `.env` 中 `ADMIN_PASSWORD`（默认 `admin123`）登录
2. 在「设置」配置模型服务
3. 到「工作台」发起任务

机器调用仍可使用 `Authorization: Bearer <API_TOKEN>`。

## 关键入口

| 能力 | 入口 |
|------|------|
| 登录 | `POST /api/auth/login` / 前端登录层 |
| 总览 | 导航「总览」· `GET /api/dashboard` |
| 审批 | 导航「审批」· `GET /api/tasks/approvals/pending` |
| 知识库 | 导航「知识库」· `/api/memory` |
| 评测 | 导航「评测」或 `python evals/run_eval.py` |
| 监控 | 运营中心 → 监控 · `GET /api/monitor` |
| 分享 | 工作台「生成分享链接」· `/share.html?token=` |
| 定时 | 运营中心 → 定时 · `/api/schedules` |
| Skills | `skills/*/SKILL.md` |

## 测试

```powershell
python -m pytest tests/ -q
```
