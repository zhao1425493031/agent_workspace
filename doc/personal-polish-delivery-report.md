# 个人极致打磨 — 实施交付说明

对照 [`personal-polish-implementation-plan.md`](personal-polish-implementation-plan.md) 与计划 Personal Polish Extreme。  
完成日期：2026-12-16。

## 1. 改了什么（按方案章节）

### P1 对话主环路
- `TaskMessage.reply_kind`（`followup`/`hitl`）+ `Task.pending_hitl_id`；`schema_upgrade` + Alembic `20261216_0006`
- `ask_user` 只消费 `hitl`；`consume_pending_messages` 只消费 `followup`
- 时间轴直播气泡按消息索引插入；`mergeMessages` 支持 `server_id`
- `connectTaskStream`：无 `WorkspaceChat.reset` 的续流；`stalled`/`onerror` 防抖重连
- `#hitl-box` 运行时停用；HITL 走时间轴提问 + 主 composer
- `sessionStorage aw_scroll_{taskId}` 滚动恢复
- 取消 8s `loadTasks`；可见时 30s 只刷审批角标（运维页才刷任务/看板）
- `thought_delta` 不再写入结果旁路

### P2 交付可信
- `acceptance.check_delivery` → `{code,message,fix_hint,files?}`；`format_issues`
- `loop_v3` 重试/失败文案带 fix_hint（禁止仅「未通过交付验收」）
- `route_mode` 加强寒暄/如何问句；`tests/test_intent_route_cases.py` ≥30 条

### P3 本地仓库
- `repo_git.restore_path` + `POST /api/repos/{id}/restore`（审计）
- 面板：点文件看 diff、确认回退、`repo_write` 500ms 防抖刷新
- 审批 UI 展示 `run_shell` 命令 / `write_file` 路径摘要

### P4 记忆
- `MEMORY_AUTO_MIN_CHARS` / `DEDUPE_THRESHOLD` / `TASK_ONLY` 门槛与近重复跳过
- `memory_inject` SSE + 时间轴「参考记忆」折叠
- evals / 单测覆盖跳过写入与纠正用例

### P5 Pack + Agent 路由
- 重写 `code-review` / `doc-write` SKILL；manifest v1.1；doc-write 含 `repo_diff`
- `backend/runtime/agent_route.py` + `GET /api/agents/suggest`；创建任务 `auto` 强制映射
- 前端创建对话时在 auto 下调用 suggest

## 2. 复用了什么

时间轴/`pumpEvents`/`heldUpdate`、SSE `after_seq`、`save_answer`、既有 repos diff API、`record_from_task`/`search`、Pack 安装骨架、`schema_upgrade` 兼容升级。

## 3. 如何验收

| ID | 要求 | 结果 |
|----|------|------|
| A1 | 追问排序/索引插入 | 代码+frontend/conversation 测 |
| A2 | HITL 单表面 | hitl-box retired；composer 统一 |
| A3 | 刷新草稿/滚动/续流 | `aw_scroll_*` + `connectTaskStream` |
| A4 | 无 8s 全量轮询 | 30s 角标；运维页才 loadTasks |
| A5 | diff+restore+防抖 | API+面板+repo_write 防抖 |
| A6 | 审批参数展示 | `approvalArgSummary` |
| A7 | 结构化验收文案 | acceptance + loop_v3 |
| A8 | ≥30 route cases | `test_intent_route_cases` 全绿 |
| A9 | 记忆门槛+inject | memory gates + timeline |
| A10 | Agent 强制映射 | agent_route + create_task |
| A11 | 回归 | **133 pytest passed**；**12 frontend passed** |
| A12 | 文档 | plan/todo/本报告 + priorities 更新 |

命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
node --test tests/frontend.test.cjs
```

## 4. 影响功能

| 功能 | 影响 |
|------|------|
| 多轮/追问 | 排序与 HITL 分流 |
| HITL UI | hitl-box 停用 |
| SSE | 续流路径变更 |
| 任务列表 | 不再空闲 8s 全量拉 |
| 交付失败 | error_message 结构化更长 |
| auto 路由/Agent | 审阅/文档句强制专用 Agent |
| 仓库面板 | 新增 restore 写操作 |
| 自动记忆 | 写入量下降（去脏） |

## 5. 明确未做（范围外）

pgvector、OIDC/多租户 UI、video/web-ship 深打磨、agent shell 内 checkout/reset、记忆人工确认弹窗。
