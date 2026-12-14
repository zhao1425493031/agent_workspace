---
name: Workspace Remediation Plan
overview: 基于能力评估结论，闭环落实「正确性修复 + 四项能力补齐 + 回归测试 + doc 交付文档」：无可选分支，每项均有明确改动对象、验收标准与 Todo 跟踪。
todos:
  - id: T0
    content: 建立 doc/todo-tracker.md 与 implementation-report 骨架
    status: completed
  - id: T1
    content: waiting_approval lease 续约 + 过期 reclaim/审批过期恢复
    status: completed
  - id: T2
    content: delivery_kind 推断 + 收紧 is_incomplete_turn
    status: completed
  - id: T3
    content: 强制交付文案按任务类型分支
    status: completed
  - id: T4
    content: 产物登记保留沙箱相对路径
    status: completed
  - id: T5
    content: execute_tool 返回 (ok,text)；handoff 成功 break 同轮 tool_calls
    status: completed
  - id: T6
    content: 移除 llm.py 静默 pop tools 重试
    status: completed
  - id: T7
    content: 新建 net_safety.py 并接入 fetch_url SSRF 防护
    status: completed
  - id: T8
    content: task_events.seq 原子递增 + UNIQUE(task_id,seq)
    status: completed
  - id: T9
    content: CatalogService 拒绝非内置名的 kind=builtin
    status: completed
  - id: T10
    content: 新开发 run_shell（强制审批、沙箱 cwd、超时截断）并 seed
    status: completed
  - id: T11
    content: API_TOKEN 全站鉴权；前端 Header + SSE query token
    status: completed
  - id: T12
    content: MCP tools/list 发现 + HTTP remote_name + stdio 传输
    status: completed
  - id: T13
    content: TaskMemory 表：完成写入、新任务检索注入
    status: completed
  - id: T14
    content: pytest 回归覆盖正确性关键路径
    status: completed
  - id: T15
    content: 更新 .env.example / requirements.txt / README
    status: completed
  - id: T16
    content: 按方案填写 doc/implementation-report.md 并闭环 Todo 结果
    status: completed
isProject: false
---

# Agent Workspace 正确性修复与能力补齐实施计划

## 1. 方案内容（闭环范围）

本方案落实此前能力评估中的**建议优先级全部条目**，外加同次审查列出的全部中/高缺陷与必要低风险修补。以下条目均为**必须实现**，不设可选分支。

**正确性（必须）**

1. `waiting_approval` 崩溃/过期可恢复
2. 强制交付按任务类型分支（禁止一律逼 HTML）
3. 收紧 `is_incomplete_turn` 启发式，降低误判
4. 产物登记保留沙箱相对路径（消除 basename 冲突）
5. 工具失败不得标 `ok: true`
6. handoff 成功后丢弃同轮剩余 `tool_calls`
7. LLM 瞬时错误**不得**静默去掉 `tools` 再重试
8. `fetch_url` 阻断 SSRF（localhost / 私网 / 元数据地址）
9. `task_events.seq` 原子递增 + 唯一约束
10. UI 新建 `kind=builtin` 无 handler 时拒绝创建/启用（仅允许内置名或 `mcp`）

**能力补齐（必须）**

11. 受控 `run_shell` 工具（工作区沙箱 cwd、超时、输出截断、风险审批）
12. API Bearer Token 鉴权（配置 `API_TOKEN`；前端带同一 token）
13. MCP：`tools/list` 发现 + HTTP 调用修正远程工具名；新增 **stdio** 传输
14. 任务记忆：按任务写入摘要；新任务可检索近期记忆注入 system/user 上下文

**工程与文档（必须）**

15. 新增回归测试覆盖上述正确性关键路径
16. 实施完成后在 [`doc/`](doc/) 写入方案整理说明与 Todo 结果表

**明确不在本方案范围（本轮不做）**

- 并行多 Worker / fan-out 图编排
- 浏览器/视觉工具
- LLM token 流式输出

---

## 2. 实施目的

消除 Runtime 已知正确性漏洞，补齐个人工作台落地所需的**执行、安全、扩展、记忆**能力，使任务可恢复、交付类型正确、工具结果可信，并留下可复查的文档与测试。

## 3. 背景

当前系统（v2.2.2）已具备多 Agent Loop、SSE 时间线、沙箱读写、审批闸门与 demo/llm/auto 模式，但审查发现：审批中崩溃会卡死任务；强制交付与 incomplete 启发式偏向网页；产物路径冲突；工具/handoff/LLM 降级语义错误；缺少 shell、鉴权、完整 MCP、跨任务记忆。`doc/` 目录尚不存在，实施后必须新建并归档。

## 4. 达到要求（验收标准）

| ID | 验收 |
|----|------|
| A1 | 进程在 `waiting_approval` 退出后，lease 过期可将任务 reclaim 或将过期 pending 审批标记 expired 并恢复 `running`/`pending` 可继续；不得永久卡住 |
| A2 | 非网页任务强制交付提示为 markdown/代码文件；网页任务才要求 `pages/index.html` |
| A3 | 含「我将/接下来」但已有结构化产物或明确终稿时，不再误触发 nudge/强制交付 |
| A4 | `pages/index.html` 与 `reports/index.html` 可并存为不同产物；下载路径与名称一致 |
| A5 | 工具返回「失败/未知」时事件 `payload.ok=false`，日志级别 warn/error |
| A6 | handoff 成功后同轮后续 tool_call 不再执行 |
| A7 | LLM 503/429 仅重试原 payload（含 tools），不 pop tools |
| A8 | `fetch_url` 对 `127.0.0.1`、`10/8`、`192.168/16`、`169.254.169.254` 等返回拒绝文案 |
| A9 | 同任务事件 seq 唯一；并发 emit 不撞号 |
| A10 | 创建非内置名的 `builtin` 工具返回 4xx |
| B1 | Agent 可调用 `run_shell`；默认需审批；命令在沙箱 cwd 执行；超时与输出上限生效 |
| B2 | 未带 `Authorization: Bearer <API_TOKEN>` 的 `/api/*`（health/ready 除外）返回 401；前端可配置并携带 token |
| B3 | MCP 工具配置支持 `transport=http|stdio`；启动/同步时可 `tools/list`；调用使用远程 `remote_name` |
| B4 | 任务完成后写入记忆；新任务启动时能注入命中的近期记忆摘要 |
| C1 | `tests/` 下关键单测全部通过 |
| C2 | [`doc/implementation-report.md`](doc/implementation-report.md) 与 [`doc/todo-tracker.md`](doc/todo-tracker.md) 已按实际结果更新 |

---

## 5. 已有可用代码 vs 必须新开发

### 已有可用（复用/改造，不重写）

| 模块 | 路径 | 用途 |
|------|------|------|
| Agent Loop | [`backend/runtime/agent_loop.py`](backend/runtime/agent_loop.py) | 改造强制交付、handoff continue、ok 标记 |
| 交付启发式 | [`backend/runtime/delivery.py`](backend/runtime/delivery.py) | 改造 `is_incomplete_turn`；复用 `extract_embedded_files` / `finalize_delivery` |
| 工具注册 | [`backend/runtime/tools/registry.py`](backend/runtime/tools/registry.py) | 复用 `_safe_path` / `execute_tool`；扩展 `write_file`、新增 `run_shell`、SSRF、MCP |
| 产物 | [`backend/runtime/artifacts.py`](backend/runtime/artifacts.py) | 改造 `save_artifact` 支持相对路径名 |
| 审批 | [`backend/runtime/approvals.py`](backend/runtime/approvals.py) | 复用审批等待；配合 lease 恢复 |
| 任务认领 | [`backend/repositories/task_repo.py`](backend/repositories/task_repo.py) | 改造 `claim_next` / `renew_lease` |
| Worker | [`backend/workers/runner.py`](backend/workers/runner.py) | 复用心跳；必要时在 claim 前清理过期审批 |
| LLM | [`backend/integrations/llm.py`](backend/integrations/llm.py) | 删除「去 tools 重试」分支 |
| 配置 | [`backend/core/config.py`](backend/core/config.py) | 追加 `api_token`、shell 超时/输出上限、记忆条数等 Settings |
| 目录/种子 | [`backend/db/seed.py`](backend/db/seed.py)、[`backend/api/catalog.py`](backend/api/catalog.py)、[`backend/services/catalog_service.py`](backend/services/catalog_service.py) | 种子工具 + 校验 builtin |
| 前端 | [`frontend/assets/js/app.js`](frontend/assets/js/app.js) | 请求头带 token；设置页展示鉴权说明 |
| Schema 升级 | [`backend/db/schema_upgrade.py`](backend/db/schema_upgrade.py) | 追加表/唯一索引迁移 |
| 加密 | [`backend/core/crypto.py`](backend/core/crypto.py) | 记忆无额外加密需求时不改；token 明文配置即可 |

### 必须新开发

| 新代码 | 职责 |
|--------|------|
| `backend/runtime/net_safety.py` | URL/IP SSRF 判定 |
| `backend/runtime/tools/shell.py` | `run_shell` 实现（subprocess、cwd=沙箱、timeout、截断） |
| `backend/runtime/mcp/client.py` | MCP HTTP + stdio JSON-RPC（`tools/list`、`tools/call`） |
| `backend/runtime/mcp/discover.py` | 从 Tool.config_json 发现并回写/缓存远程工具 schema |
| `backend/runtime/memory.py` | 记忆读写与检索（SQLite/现有 DB） |
| `backend/models/memory.py`（或并入 runtime models） | `TaskMemory` 表模型 |
| `backend/api/deps_auth.py` | FastAPI Bearer 依赖 |
| `backend/api/memory.py`（若需列表 API） | 只读列出近期记忆（受鉴权保护） |
| `tests/test_delivery.py` 等 | 回归测试 |
| `doc/implementation-report.md` | 实施后对照方案整理说明 |
| `doc/todo-tracker.md` | Todo 结果表（实现过程与最终状态） |
| `.env.example` 增补项 | `API_TOKEN`、`SHELL_*`、`MEMORY_*` |

---

## 6. 架构与数据流（实施后）

```mermaid
flowchart TD
  UI[Frontend_with_Bearer] --> API[FastAPI_Auth]
  API --> Queue[Task_pending]
  Queue --> Worker[TaskWorker]
  Worker --> Loop[run_llm_agent]
  Loop --> Tools[execute_tool]
  Tools --> Sandbox[Workspace_Sandbox]
  Tools --> Shell[run_shell]
  Tools --> MCP[MCP_HTTP_or_stdio]
  Loop --> Approve[Approval_Gate]
  Approve -->|waiting_approval| Lease[Lease_Heartbeat]
  Lease -->|process_crash| Reclaim[claim_or_expire_recover]
  Loop --> Artifacts[save_artifact_relpath]
  Loop --> Memory[TaskMemory_write]
  Memory -->|next_task| Loop
```

---

## 7. 实施步骤（严格顺序）

### 阶段 0 — 基线与 Todo 台账

1. 创建 [`doc/todo-tracker.md`](doc/todo-tracker.md)，写入下表全部 Todo，状态先为 `pending`
2. 确认当前分支可启动（只读核对，不改业务逻辑）

### 阶段 1 — 正确性修复

**1.1 审批崩溃恢复**

- 改 [`task_repo.py`](backend/repositories/task_repo.py)：`renew_lease` 允许 `waiting_approval`
- 改 `claim_next`：可认领「`waiting_approval` 且 lease 过期」的任务；认领时将该任务下仍 `pending` 的 Approval 置 `expired`，status 置回 `running`（或 `pending` 再 claim，统一为 reclaim 后 `running` 并 `attempt+1`）
- 改 [`approvals.py`](backend/runtime/approvals.py)：等待循环中持续依赖 heartbeat；文档化行为
- **影响功能**：审批、取消、超时重试、Worker 认领

**1.2 任务类型感知的强制交付 + incomplete**

- 在 [`delivery.py`](backend/runtime/delivery.py) 抽出 `infer_delivery_kind(task_hint) -> page|code|doc|generic`
- 收紧 markers：仅在「无产物且无 fenced 交付」且命中**强意图未完成**短语（口头 handoff、请确认、执行前规划）时判定 incomplete；删除对单独「我将/接下来/马上」的一刀切
- 改 [`agent_loop.py`](backend/runtime/agent_loop.py) 强制交付文案：按 `delivery_kind` 要求 `write_file` 到对应路径（page→`pages/index.html`；code→`src/main.py` 或任务暗示扩展名；doc→`reports/final.md`；generic→允许 md 或代码块）
- **影响功能**：Agent Loop 结束条件、交付归档

**1.3 产物相对路径**

- 改 [`artifacts.py`](backend/runtime/artifacts.py)：`name` 允许 `pages/index.html` 形式（规范化 `/`、禁止 `..`）；磁盘仍落在 `data/artifacts/{task_id}/` 下镜像相对路径
- 改 [`registry._write_file`](backend/runtime/tools/registry.py)：`save_artifact(task_id, rel_posix, ...)` 不再 `Path(rel).name`
- 前端产物列表已按 `name` 展示，需验证长路径 chip 可用
- **影响功能**：下载、预览、去重 upsert

**1.4 工具 ok 标记 / handoff / LLM tools**

- `agent_loop`：根据结果前缀或 `execute_tool` 改为返回 `(ok, text)` 结构（**选定**：`execute_tool` 返回 `tuple[bool, str]`，所有调用点同步改）
- handoff 成功：`break` 出 `for call in tool_calls`（不是 `continue`），进入下一 step
- [`llm.py`](backend/integrations/llm.py)：删除 pop tools 分支；瞬时错误只退避重试完整 body
- **影响功能**：时间线、工具编排、Bedrock 网关容错表现（503 将显式失败或重试，不再静默失工具）

**1.5 SSRF / seq / builtin 校验**

- 新 `net_safety.py`；`_fetch_url` 解析前调用
- `emit_event`：同事务内 `SELECT MAX(seq) FOR UPDATE`（SQLite 用事务+唯一索引兜底）；`schema_upgrade` 加 `UNIQUE(task_id, seq)`
- `CatalogService.create_tool` / `update_tool`：`kind=builtin` 时 name 必须 ∈ `TOOL_DEFINITIONS`
- **影响功能**：抓取工具、事件流、工具管理 API

### 阶段 2 — 能力补齐

**2.1 `run_shell`**

- 新 [`backend/runtime/tools/shell.py`](backend/runtime/tools/shell.py)：`asyncio.create_subprocess_exec`，`cwd=_sandbox_root()`，禁止改目录逃逸；Windows 用 `cmd`/`powershell` 由 Settings `shell_executable` 固定为列表 argv 模式（不使用 `shell=True`）；超时 `SHELL_TIMEOUT_SEC`；stdout+stderr 合并截断
- 注册进 `TOOL_DEFINITIONS` + `HANDLERS`；`risk_level=admin`（必经审批，除非已有 `AUTO_APPROVE_WRITE_TOOLS`——**本方案要求 shell 始终走审批**，在 `request_and_wait_approval` 前对 `run_shell` 强制审批，忽略 auto_approve）
- seed 更新；DevOps/Main allowlist 纳入 `run_shell`
- **影响功能**：工具列表、审批频率、DevOps Agent

**2.2 API 鉴权**

- Settings 增加 `api_token`（必填于 production；development 若为空则生成警告但仍允许本地空 token 关闭鉴权——**修正为无可选**：development 与 production **一律要求** `.env` 设置 `API_TOKEN`；未设置则启动失败，与 production `SECRET_KEY` 校验同级）
- 新依赖注入挂到 tasks/catalog/memory 路由；`/api/health`、`/api/ready`、`/`、`/assets/*` 放行
- 前端：`localStorage` 存 token；设置页必填；`api()` 与 `EventSource` 无法自定义 header——**EventSource 鉴权采用查询参数 `?access_token=`**，后端同时接受 Header 或 query（仅 SSE）
- **影响功能**：全部管理/任务 API、SSE

**2.3 MCP 发现 + stdio**

- 新 MCP client：HTTP 复用现有 POST；stdio 子进程读写 JSON-RPC（一行一个 message）
- `config_json` 规范：`{transport, url|command, args, token, remote_name}`
- 工具保存或显式「同步」时调用 `tools/list`，把描述/parameters 写入 DB 或缓存字段
- `_mcp_http_call` / stdio call 使用 `remote_name or name`
- **影响功能**：工具管理、Agent 可用 schema

**2.4 任务记忆**

- 表 `task_memories(id, task_id, title, summary, tags_json, created_at)`
- 任务 `completed` 时由 Worker 成功路径调用 `memory.record_from_task(...)`（摘要=最终答复截断 + 产物名列表）
- `run_llm_agent` 启动时 `memory.search(query=name+description, limit=N)` 注入 user 消息附录
- **影响功能**：任务完成写库、新任务提示词长度

### 阶段 3 — 测试

- 使用 `pytest` + `pytest-asyncio`（写入 requirements）
- 必须覆盖：delivery_kind / incomplete、SSRF、artifact 相对路径、execute_tool ok 元组、claim waiting_approval 过期、builtin 校验、shell 拒绝沙箱外路径（通过 cwd 约束单测）
- 命令：`python -m pytest tests/ -q`

### 阶段 4 — 文档固化（实施后必须）

在 [`doc/`](doc/) 写入并与 Todo 终态一致：

1. **`doc/implementation-report.md`**：方案内容、目的、背景、达到要求对照、实际改动文件清单、已有 vs 新开发对照、功能影响表、验收结果
2. **`doc/todo-tracker.md`**：下方 Todo 表每项最终 `done/blocked`、负责人（Agent）、完成说明、关联文件

---

## 8. 修改对象清单（文件级）

| 操作 | 文件 |
|------|------|
| 改 | `backend/runtime/agent_loop.py` |
| 改 | `backend/runtime/delivery.py` |
| 改 | `backend/runtime/tools/registry.py` |
| 改 | `backend/runtime/artifacts.py` |
| 改 | `backend/runtime/approvals.py` |
| 改 | `backend/runtime/events.py` |
| 改 | `backend/repositories/task_repo.py` |
| 改 | `backend/workers/runner.py` |
| 改 | `backend/integrations/llm.py` |
| 改 | `backend/core/config.py` |
| 改 | `backend/db/seed.py` |
| 改 | `backend/db/schema_upgrade.py` |
| 改 | `backend/services/catalog_service.py` |
| 改 | `backend/main.py`（挂载鉴权/路由） |
| 改 | `frontend/assets/js/app.js` |
| 改 | `frontend/index.html`（token 设置控件，若结构需要） |
| 改 | `.env.example`、`requirements.txt`、`README.md` |
| 新 | `backend/runtime/net_safety.py` |
| 新 | `backend/runtime/tools/shell.py` |
| 新 | `backend/runtime/mcp/__init__.py`、`client.py`、`discover.py` |
| 新 | `backend/runtime/memory.py`、`backend/models/memory.py` |
| 新 | `backend/api/auth.py`（或 `deps_auth.py`） |
| 新 | `tests/*.py` |
| 新 | `doc/implementation-report.md`、`doc/todo-tracker.md` |

---

## 9. 追加代码要点（实现约束，避免漏洞）

- **Shell**：禁止 `shell=True`；argv 数组；cwd 固定沙箱 resolve；环境变量最小化；`run_shell` **永不** auto-approve
- **SSRF**：先 URL parse → hostname → DNS/解析 IP（对字面 IP 与解析后 IP 双重检查）；阻断 link-local、私网、localhost
- **产物名**：`posix` 相对路径，`normpath` 后拒绝 `..` 与绝对路径
- **鉴权**：production/development 均要求非空 `API_TOKEN`；与 `SECRET_KEY` 启动校验一起失败快
- **MCP stdio**：子进程生命周期按调用或短连接；超时杀掉；stderr 记入工具错误返回
- **记忆**：仅注入摘要文本，不注入原始 API Key；limit 默认 5；单条 summary ≤ 2000 字

---

## 10. 功能影响记录（实施时逐项勾验）

| 功能 | 影响 | 回归点 |
|------|------|--------|
| 任务创建/列表/取消/重试 | API 需 Bearer | 前端带 token 后 CRUD |
| SSE 时间线 | query token | 进行中任务事件不断流 |
| 审批批准/拒绝 | 需鉴权；lease 行为变 | 批准后工具继续 |
| 写文件产物 | 名称含路径 | 预览/下载 HTML |
| 网页类任务 | 强制交付仍偏 HTML | 主页任务产出 index.html |
| 调研类任务 | 强制交付改 md | 不再被逼 HTML |
| web_search/fetch | fetch 拒内网 | 公网 URL 仍可用 |
| 工具管理 | builtin 校验变严 | 仅能加 mcp 或改已有 |
| DevOps Agent | 新工具 run_shell | 审批弹窗出现 |
| MCP 工具 | 配置字段扩展 | list+call 成功 |
| 跨任务 | 提示词变长 | 新任务能看到旧摘要 |
| 健康检查 | 无鉴权 | `/api/health` 仍 200 |

---

## 11. Todo 表（实现过程必须维护）

实施开始即写入 `doc/todo-tracker.md`，每完成一项更新状态与结果说明。

| Todo ID | 内容 | 类型 | 状态 | 结果记录 |
|---------|------|------|------|----------|
| T0 | 建立 doc/todo-tracker 与报告骨架 | 文档 | pending | |
| T1 | waiting_approval lease/reclaim | 改已有 | pending | |
| T2 | delivery_kind + incomplete 收紧 | 改已有 | pending | |
| T3 | 强制交付按类型分支 | 改已有 | pending | |
| T4 | 产物相对路径 | 改已有 | pending | |
| T5 | execute_tool 返回 ok + handoff break | 改已有 | pending | |
| T6 | 移除 LLM 静默去 tools | 改已有 | pending | |
| T7 | SSRF net_safety | 新开发 | pending | |
| T8 | event seq 唯一/原子 | 改已有 | pending | |
| T9 | builtin 工具创建校验 | 改已有 | pending | |
| T10 | run_shell 工具 | 新开发 | pending | |
| T11 | API_TOKEN 鉴权 + 前端 | 新开发+改已有 | pending | |
| T12 | MCP list + stdio | 新开发+改已有 | pending | |
| T13 | TaskMemory 记忆 | 新开发+改已有 | pending | |
| T14 | pytest 回归 | 新开发 | pending | |
| T15 | 更新 .env.example / README | 改已有 | pending | |
| T16 | 填写 implementation-report 对照验收 | 文档 | pending | |

---

## 12. 实施完成后的整理说明（强制交付物）

全部 Todo 达 `done` 且测试通过后，必须生成：

- [`doc/implementation-report.md`](doc/implementation-report.md)：按本计划第 1–4、7–10 节结构，改为**已实施事实**（含文件列表、验收表实测、功能影响结论）
- [`doc/todo-tracker.md`](doc/todo-tracker.md)：Todo 终态与每项结果说明

以上两份文档是方案闭环的一部分，缺一不可。
