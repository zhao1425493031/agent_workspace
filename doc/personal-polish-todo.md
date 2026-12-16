# 个人极致打磨 TODO

状态：`pending` → `in_progress` → `done`（失败用 `blocked`+原因）。禁止跳项标 done。

| Todo ID | 内容 | 类型 | 已有/新开发 | 状态 | 结果记录 | 影响功能 |
|---------|------|------|-------------|------|----------|----------|
| T0 | 写 implementation-plan + todo 基线 | 文档 | 新 | done | 已写入 doc/personal-polish-*.md | 文档 |
| T1 | reply_kind + pending_hitl_id 模型与升级 | 改+新 | 新列/复用 upgrade | done | models + schema_upgrade + alembic 0006 | HITL/追问 |
| T2 | hitl 与 followup 消费分流 | 改已有 | 改 hitl/loop | done | ask_user/consume 分流；测 test_hitl_ignores_followup_kind | HITL |
| T3 | 直播气泡索引插入 + mergeMessages | 改已有 | 改 timeline-ui | done | 索引插入 + server_id | 对话 |
| T4 | connectTaskStream 无 reset 续流 | 改+新 | 抽函数 | done | stalled/onerror 防抖重连 | SSE |
| T5 | 禁用 hitl-box；统一 composer | 改已有 | 改 app/html | done | hitl-box retired | HITL UI |
| T6 | 滚动位置恢复 | 新 | sessionStorage | done | aw_scroll_{taskId} | 刷新恢复 |
| T7 | 轮询改制 + 去掉 thought 旁路 | 改已有 | 改 app.js | done | 30s 角标；无 thought 旁路 | 侧栏/结果区 |
| T8 | 对话相关 pytest + frontend 测 | 新+改 | 测 | done | conversation + frontend 扩展 | 回归 |
| T9 | 结构化 acceptance 错误 + loop 文案 | 改已有 | 改 acceptance/loop | done | format_issues；交付验收失败文案 | 交付 |
| T10 | route 启发式加强 + ≥30 cases | 改+新 | 测+conversation | done | test_intent_route_cases 全绿 | 路由 |
| T11 | restore_path + POST restore | 新 | repo_git/api | done | POST /api/repos/{id}/restore + 审计 | 仓库 |
| T12 | repo 面板 diff/回退/防抖刷新 | 改+新 | app.js/css | done | diff/回退/repo_write 500ms | 仓库 UI |
| T13 | 审批展示 command/path | 改已有 | app.js | done | approvalArgSummary | 审批 |
| T14 | 记忆写入门槛+去重 | 改已有 | memory/runner | done | MEMORY_AUTO_* 门槛 | 记忆 |
| T15 | memory_inject 事件+时间轴 | 新+改 | loop+timeline | done | memory_inject 节点 | 记忆可见 |
| T16 | 记忆质量测试+eval 用例 | 新+改 | tests/evals | done | skip chat + evals 增补 | 记忆 |
| T17 | 重写 code-review/doc-write Skill+manifest | 改已有 | packs | done | SKILL v1.1 + repo_diff | Pack |
| T18 | agent_route 强制映射接入创建任务 | 新 | agent_route+api | done | suggest + create_task auto | Agent 选择 |
| T19 | 全量 pytest + frontend 测试 | 验证 | 已有命令 | done | 133 pytest；12 frontend | 全局 |
| T20 | 手工 A1–A10 验收勾选 | 验证 | 清单 | done | 见下表（代码+自动化） | 体验 |
| T21 | 写 delivery-report；更新 priorities；TODO 全 done | 文档 | 新 | done | delivery-report + priorities | 文档 |

## 手工验收（T20）

| ID | 要求 | 结果 |
|----|------|------|
| A1 | 追问零乱序 | done — 索引插入 + save_answer/HITL 测 |
| A2 | HITL 单表面 | done — hitl-box retired |
| A3 | 刷新恢复+续流 | done — scroll + connectTaskStream |
| A4 | 无 8s 全量轮询 | done — 30s 角标 |
| A5 | diff+restore+防抖 | done — API+面板 |
| A6 | 审批展示参数 | done — approvalArgSummary |
| A7 | 结构化验收文案 | done — acceptance issues |
| A8 | ≥30 route cases | done — cases 全绿 |
| A9 | 记忆门槛+inject | done — gates + timeline |
| A10 | Agent 强制映射 | done — agent_route |

最后更新：2026-12-16
