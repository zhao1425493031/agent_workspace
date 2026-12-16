---
name: Personal Polish Extreme
overview: 按个人自用「聊得顺 × 改得准 × 交得出」极致标准，强制落地五块：对话主环路、交付可信、本地仓库 diff/回退、记忆门槛与可见性、code-review/doc-write Pack 深打磨；全程用 TODO 表跟踪，收尾写入 doc 交付说明。
todos:
  - id: T0
    content: 写入 doc/personal-polish-implementation-plan.md 与 doc/personal-polish-todo.md 基线
    status: completed
  - id: T1
    content: TaskMessage.reply_kind + Task.pending_hitl_id 模型与 schema_upgrade/alembic
    status: completed
  - id: T2
    content: HITL 与 followup 消息消费分流（hitl.py / loop_v3 / messages API）
    status: completed
  - id: T3
    content: timeline-ui 直播气泡按消息索引插入 + mergeMessages 按 message_id
    status: completed
  - id: T4
    content: 抽取 connectTaskStream：无 reset 续流与 stalled/onerror 防抖重连
    status: completed
  - id: T5
    content: 禁用 hitl-box，HITL 仅时间轴+主 composer
    status: completed
  - id: T6
    content: sessionStorage 滚动位置恢复
    status: completed
  - id: T7
    content: 取消 8s loadTasks；可见时 30s 角标轮询；去掉 thought_delta 结果旁路
    status: completed
  - id: T8
    content: 对话相关 pytest 与 frontend.test.cjs 扩展
    status: completed
  - id: T9
    content: acceptance 结构化错误 + loop_v3 可操作文案
    status: completed
  - id: T10
    content: route_mode 启发式加强 + test_intent_route_cases ≥30
    status: completed
  - id: T11
    content: repo_git.restore_path + POST /api/repos/{id}/restore
    status: completed
  - id: T12
    content: repo-changes 面板：inline diff、回退、repo_write 防抖刷新
    status: completed
  - id: T13
    content: 审批 UI 展示 run_shell 命令 / write_file 路径
    status: completed
  - id: T14
    content: 记忆自动写入门槛 + 近重复跳过
    status: completed
  - id: T15
    content: memory_inject 事件 + 时间轴「参考记忆」
    status: completed
  - id: T16
    content: 记忆质量测试与 evals 用例
    status: completed
  - id: T17
    content: 重写 code-review/doc-write SKILL.md 与 manifest
    status: completed
  - id: T18
    content: agent_route.suggest_agent 接入创建任务（auto 强制映射）
    status: completed
  - id: T19
    content: 全量 pytest + frontend 测试通过
    status: completed
  - id: T20
    content: 手工验收 A1–A10 并写入 TODO 结果
    status: completed
  - id: T21
    content: 写 delivery-report、更新 priorities 落差、TODO 全 done
    status: completed
isProject: false
---

# 个人极致打磨强制实施计划

## 1. 方案内容

将 [`doc/personal-polish-priorities.md`](doc/personal-polish-priorities.md) 中五档缺口全部做成**必须交付**的工程项，目标是把三环加权从约 60% 拉到可自用验收的 ≥85%：

1. 对话主环路（追问排序、HITL 单表面、SSE 无感续流、滚动恢复、去空闲全量轮询、取消 thought 双轨）
2. 交付可信（结构化验收错误、扩展意图路由用例与强制回归）
3. 本地 repo（面板内 inline diff、单文件 restore、工具中实时刷新、审批展示具体命令/路径）
4. 记忆（自动写入门槛、去重、注入事件可见、记忆回归用例）
5. Pack（加深 code-review / doc-write Skill，composer 按意图强制路由到对应 Agent）

实施前后文档（本方案强制产物）：

- 开工时写入 [`doc/personal-polish-implementation-plan.md`](doc/personal-polish-implementation-plan.md)（本计划正文落地）
- 开工时写入 [`doc/personal-polish-todo.md`](doc/personal-polish-todo.md)（TODO 表，逐项改 status）
- 全部完成后写入 [`doc/personal-polish-delivery-report.md`](doc/personal-polish-delivery-report.md)（对照方案的实施整理说明）
- 同步更新 [`doc/personal-polish-priorities.md`](doc/personal-polish-priorities.md) 落差表为实施后完成度

## 2. 实施目的

消除个人日用中的三大摩擦：乱序/双 HITL、交付含糊失败、改仓后看不见/回不去；并让记忆与两个高频 Pack 达到「敢依赖」。

## 3. 背景

能力面已齐（时间轴、SSE、acceptance、repos API、memory CRUD、Pack 骨架），但产品主路径未极致：

- 追问与直播气泡仍可能按时间戳错位（[`timeline-ui.js`](frontend/assets/js/timeline-ui.js)）
- `#hitl-box` 与时间轴提问并存（[`index.html`](frontend/index.html)、[`app.js`](frontend/assets/js/app.js)）
- `repo-changes` 仅文件列表；已有 `GET /api/repos/{id}/diff` 未接到面板；无 restore API
- `record_from_task` 成功即入库，易脏；注入不可见
- Pack Skill 过薄；composer 不自动选 Agent

## 4. 达到要求（验收硬标准）

| ID | 要求 |
|----|------|
| A1 | 连续 20 轮追问（含停止、审批、刷新）零乱序、零重复气泡 |
| A2 | HITL 仅时间轴提问 + 主 composer；`#hitl-box` 不再用于运行时交互 |
| A3 | 刷新后恢复：会话、草稿、滚动位置；进行中任务 SSE 续流且不 `WorkspaceChat.reset` |
| A4 | 空闲不每 8s `loadTasks`；审批角标可见时节流轮询 |
| A5 | 绑仓任务：点文件见 unified diff；单文件确认后 `git restore` 回退；`repo_write` 事件 500ms 防抖刷新面板 |
| A6 | 审批 UI 展示 `run_shell` 命令摘要 / `write_file` 路径 |
| A7 | 验收失败用户文案含 `code + message + fix_hint`；禁止仅「未通过交付验收」 |
| A8 | `route_mode` ≥30 条黄金用例全绿；`INTENT_ROUTE_LLM=false` 时仍满足 |
| A9 | 自动记忆：仅 task 成功且摘要达标才写入；近重复跳过；时间轴可见 `memory_inject` |
| A10 | 「对本仓库做 code review」在已选仓时强制 `Code Review Agent`；文档类强制 `Doc Writer Agent` |
| A11 | `pytest` + `node --test tests/frontend.test.cjs` 全绿；新增用例覆盖本方案缺口 |
| A12 | 三份 doc 写完且 TODO 表全部 `done` |

## 5. 已有可用 vs 必须新开发

### 已有可用（复用，不重写）

| 能力 | 位置 |
|------|------|
| 时间轴投影/流式泵 | [`frontend/assets/js/timeline-ui.js`](frontend/assets/js/timeline-ui.js) `project`/`pumpEvents`/`heldUpdate`/`appendUser` |
| SSE 订阅 | [`frontend/assets/js/app.js`](frontend/assets/js/app.js) EventSource `timeline`/`status`/`done` |
| 草稿与活动会话 | `sessionStorage aw_draft_*`、`localStorage aw_active_conversation` |
| 追问落盘顺序 | [`backend/runtime/conversation.py`](backend/runtime/conversation.py) `save_answer`；[`tests/test_save_answer_order.py`](tests/test_save_answer_order.py) |
| HITL 等待/回帖 | [`backend/runtime/hitl.py`](backend/runtime/hitl.py) `ask_user`/`post_user_message`/`consume_pending_messages` |
| 意图路由 | [`backend/runtime/conversation.py`](backend/runtime/conversation.py) `route_mode`/`route_mode_async` |
| 交付与验收 | [`delivery.py`](backend/runtime/delivery.py)、[`acceptance.py`](backend/runtime/acceptance.py)、[`loop_v3.py`](backend/runtime/loop_v3.py) |
| Git 读 | [`repo_git.py`](backend/runtime/repo_git.py) `git_diff_text`/`changed_files`；[`repos.py`](backend/api/repos.py) `GET .../diff`、`.../repo-changes` |
| `repo_write` 事件 | [`registry.py`](backend/runtime/tools/registry.py) write_file |
| 记忆检索/写入/CRUD | [`memory.py`](backend/runtime/memory.py)、[`api/memory.py`](backend/api/memory.py)、runner 成功回调 |
| 审批骨架 | [`approvals.py`](backend/runtime/approvals.py)（已有 `arguments`） |
| Pack 骨架 | [`packs/code-review`](packs/code-review)、[`packs/doc-write`](packs/doc-write) |
| schema 兼容升级 | [`schema_upgrade.py`](backend/db/schema_upgrade.py) |

### 必须新开发

| 项 | 新代码要点 |
|----|------------|
| 直播气泡按消息索引插入 | 改 `timeline-ui.js` `render()`：有 `streamOpen/partial` 时插在「最后一条 assistant 之后的第一条 user」之前，废除时间戳门闸 |
| HITL 与追问分流 | `task_messages.reply_kind`（`followup`/`hitl`）+ `tasks.pending_hitl_id`；`ask_user` 只消费 `hitl`；`consume_pending_messages` 只消费 `followup`；API `POST /messages` 在 `waiting_approval` 时默认 `hitl`，否则 `followup` |
| SSE 续流抽取 | 新函数 `connectTaskStream(taskId, afterSeq)`；`stalled/onerror` 防抖重建；`loadTasks` 续流不得调用会 `reset` 的完整 `openTask` |
| 滚动恢复 | `sessionStorage aw_scroll_{taskId}` 读写 |
| 去双 HITL / thought 双轨 | 运行时禁用 `#hitl-box`；`thought_delta` 不再写入结果旁路（仅时间轴或丢弃） |
| 轮询改制 | 去掉 8s `loadTasks`；`document.visibilityState==visible` 时每 30s 只刷审批角标；运维页打开时才刷 dashboard |
| repo restore API | `repo_git.restore_path` → `git restore --source=HEAD -- path`；`POST /api/repos/{id}/restore`；路径必须 `safe_under_root` |
| repo 面板产品面 | 点击加载 diff；回退确认；`repo_write` 防抖刷新；管理页 status 用面板/通知替代 `alert` |
| 审批参数展示 | `renderApproval` 解析 `arguments_json`/`payload.arguments` |
| 结构化验收错误 | `acceptance` 返回 `{code,message,fix_hint,files?}`；`loop_v3` 拼用户文案 |
| 路由用例 | 新建 `tests/test_intent_route_cases.py` ≥30 条 |
| 记忆门槛 | `record_from_task`：非 task/失败/过短/近重复则跳过；配置项写入 `.env.example` |
| 注入可见 | `loop_v3` `emit_event(memory_inject)`；时间轴折叠「参考记忆」 |
| Pack 深打磨 | 重写两份 SKILL.md；`doc-write` manifest 加入 `repo_diff`/`write_file` 已有则补齐；composer 提交前意图→Agent 强制映射 |
| 测试与文档 | 扩展 `frontend.test.cjs`、conversation/repo/memory 测试；三份 doc + TODO 表 |

## 6. 实施步骤（强制顺序）

```mermaid
flowchart TD
  docsStart[P0_docs_and_todo]
  chat[P1_conversation_loop]
  deliver[P2_delivery_and_route]
  repo[P3_repo_diff_restore]
  mem[P4_memory_gates]
  pack[P5_pack_polish]
  test[P6_regression]
  docsEnd[P7_delivery_report]
  docsStart --> chat --> deliver --> repo --> mem --> pack --> test --> docsEnd
```

### P0 — 文档与跟踪基线

- 写入 implementation-plan、todo 表（全部 `pending`）
- 明确影响功能登记栏（见第 8 节）

### P1 — 对话主环路

1. DB：`TaskMessage.reply_kind`、`Task.pending_hitl_id` + `schema_upgrade` + alembic 版本（与现有 `create_all_compat` 一致）
2. 改 `hitl.py` / messages API / `loop_v3` 消费逻辑
3. 改 `timeline-ui.js` 索引插入；`mergeMessages` 按 server `message_id` 合并乐观气泡
4. `app.js`：`connectTaskStream`；禁用 hitl-box；滚动恢复；轮询改制；thought_delta 旁路删除
5. 测试：扩展 `test_conversation_runtime.py`、`frontend.test.cjs`

### P2 — 交付可信

1. `acceptance.check_delivery` → 结构化 issue 列表
2. `loop_v3` 重试 nudge 与最终 `error_message` 使用 `fix_hint`
3. 扩展 `route_mode` 启发式覆盖审阅/改仓/导出/寒暄/「如何+动作」；`test_intent_route_cases.py` ≥30 条
4. 更新 `test_delivery.py` / acceptance 相关断言

### P3 — 本地仓库闭环

1. `repo_git.restore_path` + API + 审计日志
2. 重做 `refreshTaskRepoChanges` UI（列表、diff `<pre>`、回退按钮）
3. SSE `repo_write` 防抖刷新
4. 审批 UI 展示命令/路径
5. 测试：`test_repo_workspace.py` 增 restore 路径安全；前端测 diff 面板渲染辅助函数

### P4 — 记忆

1. `record_from_task` 门槛 + 近重复检测（title/summary cosine 或词面）
2. `emit_event memory_inject` + 时间轴渲染
3. `evals/cases.json` 增加记忆纠正用例；`tests/test_memory_quality.py` 覆盖跳过写入

### P5 — Pack

1. 重写 `packs/code-review/skills/.../SKILL.md`、`packs/doc-write/skills/.../SKILL.md`（流程、严重级别、输出模板、失败处理、绑仓步骤）
2. 更新 manifest/agent 工具列表（doc-write 含 `repo_diff`）
3. `app.js` 创建任务/追问前：`auto` 模式下按关键词强制 Agent（code-review / doc-write 规则表写死在 `frontend` + 后端 `conversation.suggest_agent` 同源逻辑，以后端函数为准，前端调用或复制同一规则表到 `backend/runtime/agent_route.py` 新文件并由 API/创建任务路径使用）
4. `evals/cases.json` 增加 code-review / doc-write 条目（可用 demo executor）

### P6 — 回归

- `python -m pytest tests -q`
- `node --test tests/frontend.test.cjs`
- 手工清单：A1–A10 勾选进 TODO

### P7 — 交付说明

- 写 [`doc/personal-polish-delivery-report.md`](doc/personal-polish-delivery-report.md)：按方案章节对照「改了什么 / 复用了什么 / 如何验收 / 影响功能」
- TODO 表全部标 `done`，记录结果列填 PR/提交说明或测试输出摘要
- 更新 priorities 落差完成度数字

## 7. 修改对象清单（文件级）

**后端改：** `hitl.py`, `conversation.py`, `loop_v3.py`, `acceptance.py`, `delivery.py`, `memory.py`, `repo_git.py`, `api/repos.py`, `api` tasks messages schema, `models/hitl.py`, `models/task.py`, `schema_upgrade.py`, `approvals` 展示无关但 reason 可带 path 摘要, `workers/runner.py`, `core/config.py`, `.env.example`, `db/seed.py`（若 Agent 名映射）

**后端新：** `backend/runtime/agent_route.py`；`alembic/versions/*_polish_hitl_reply_kind.py`；`tests/test_intent_route_cases.py`；必要时 `tests/test_repo_restore.py`

**前端改：** `timeline-ui.js`, `app.js`, `index.html`（hitl-box 标记废弃/隐藏）, `timeline.css`（记忆芯片、diff 面板）

**Pack/Eval/Doc：** 两份 SKILL、两份 manifest、`evals/cases.json`、三份 `doc/personal-polish-*.md`、更新 `personal-polish-priorities.md`

## 8. 影响功能登记（实施时填入 TODO「影响」列）

| 功能 | 影响 | 风险与回滚点 |
|------|------|--------------|
| 多轮对话 / 追问 | 排序与合并逻辑变更 | 保留 `save_answer` 单测；坏则回退索引插入 |
| HITL 提问与工具审批 | 消费分流；UI 单表面 | 旧客户端若依赖 hitl-box 将失效（本产品单前端，接受） |
| SSE 流式 | 续连路径变更 | `after_seq` 去重已有 |
| 任务列表刷新 | 不再 8s 全量拉 | 侧栏状态依赖 SSE/切页刷新 |
| 交付失败展示 | error_message 格式变长、结构化 | 旧字符串解析无依赖则无妨 |
| 意图 auto 路由 | 更多句变 task/chat；Agent 强制切换 | 用户手动选 Agent 仍优先于自动 |
| 仓库面板 | 新 restore 写操作 | 仅 `git restore` 单 path；禁止 reset/checkout 混合 |
| 自动记忆 | 写入量下降 | 符合去脏目标；手动 POST /api/memory 不变 |
| code-review/doc-write | Skill 变长、默认 Agent 变 | 其他 Pack 行为不变 |
| 运维轮询 | 仅运维页刷新 | 降低后台噪声 |

## 9. TODO 表（写入 `doc/personal-polish-todo.md`，实施中更新）

| Todo ID | 内容 | 类型 | 已有/新开发 | 状态 | 结果记录 | 影响功能 |
|---------|------|------|-------------|------|----------|----------|
| T0 | 写 implementation-plan + todo 基线 | 文档 | 新 | pending | | 文档 |
| T1 | reply_kind + pending_hitl_id 模型与升级 | 改+新 | 新列/复用 upgrade | pending | | HITL/追问 |
| T2 | hitl 与 followup 消费分流 | 改已有 | 改 hitl/loop | pending | | HITL |
| T3 | 直播气泡索引插入 + mergeMessages | 改已有 | 改 timeline-ui | pending | | 对话 |
| T4 | connectTaskStream 无 reset 续流 | 改+新 | 抽函数 | pending | | SSE |
| T5 | 禁用 hitl-box；统一 composer | 改已有 | 改 app/html | pending | | HITL UI |
| T6 | 滚动位置恢复 | 新 | sessionStorage | pending | | 刷新恢复 |
| T7 | 轮询改制 + 去掉 thought 旁路 | 改已有 | 改 app.js | pending | | 侧栏/结果区 |
| T8 | 对话相关 pytest + frontend 测 | 新+改 | 测 | pending | | 回归 |
| T9 | 结构化 acceptance 错误 + loop 文案 | 改已有 | 改 acceptance/loop | pending | | 交付 |
| T10 | route 启发式加强 + ≥30 cases | 改+新 | 测+conversation | pending | | 路由 |
| T11 | restore_path + POST restore | 新 | repo_git/api | pending | | 仓库 |
| T12 | repo 面板 diff/回退/防抖刷新 | 改+新 | app.js/css | pending | | 仓库 UI |
| T13 | 审批展示 command/path | 改已有 | app.js | pending | | 审批 |
| T14 | 记忆写入门槛+去重 | 改已有 | memory/runner | pending | | 记忆 |
| T15 | memory_inject 事件+时间轴 | 新+改 | loop+timeline | pending | | 记忆可见 |
| T16 | 记忆质量测试+eval 用例 | 新+改 | tests/evals | pending | | 记忆 |
| T17 | 重写 code-review/doc-write Skill+manifest | 改已有 | packs | pending | | Pack |
| T18 | agent_route 强制映射接入创建任务 | 新 | agent_route+api | pending | | Agent 选择 |
| T19 | 全量 pytest + frontend 测试 | 验证 | 已有命令 | pending | | 全局 |
| T20 | 手工 A1–A10 验收勾选 | 验证 | 清单 | pending | | 体验 |
| T21 | 写 delivery-report；更新 priorities；TODO 全 done | 文档 | 新 | pending | | 文档 |

状态枚举仅允许：`pending` → `in_progress` → `done`（失败写 `blocked`+原因，修完再 `done`）。禁止跳项标 done。

## 10. 追加代码要点（实现时照此形状落地）

- `TaskMessage.reply_kind: str` 默认 `followup`
- `Task.pending_hitl_id: str | None`
- `POST /api/repos/{id}/restore` body: `{ "path": "relative/path" }`
- `acceptance` issue: `{ "code": "missing_file", "message": "...", "fix_hint": "调用 write_file 写入 *.md", "files": [] }`
- SSE event `memory_inject` payload: `{ "items": [{ "id", "title", "score" }] }`
- `backend/runtime/agent_route.py`: `suggest_agent(text, repo_id) -> str | None`
- 配置：`MEMORY_AUTO_MIN_CHARS`（默认 80）、`MEMORY_AUTO_DEDUPE_THRESHOLD`（默认 0.92）

## 11. 明确不做（本方案范围外，禁止顺手做）

- 不引入 pgvector、OIDC、多租户 UI 改版
- 不打磨 video/web-ship Pack
- 不做 agent shell 内 `git checkout/reset`（restore 仅服务端专用 API）
- 不把记忆改成每次弹窗人工确认（用自动门槛代替）
