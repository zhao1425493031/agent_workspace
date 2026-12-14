# Implementation Report — Agent Workspace 正确性修复与能力补齐

> 状态：**已实施完成**  
> 版本：v2.3.0  
> 测试：`python -m pytest tests/ -q` → **24 passed**

## 1. 方案内容（已落实）

落实能力评估建议优先级全部条目：

**正确性**

1. `waiting_approval` 崩溃/过期可恢复  
2. 强制交付按任务类型分支  
3. 收紧 `is_incomplete_turn`  
4. 产物登记保留沙箱相对路径  
5. 工具失败不得标 `ok: true`  
6. handoff 成功后丢弃同轮剩余 `tool_calls`  
7. LLM 瞬时错误不静默去掉 `tools`  
8. `fetch_url` SSRF 防护  
9. `task_events.seq` 原子递增 + 唯一约束  
10. `kind=builtin` 仅允许内置工具名  

**能力补齐**

11. 受控 `run_shell`（强制审批）  
12. API Bearer Token 鉴权（development/production 均要求 `API_TOKEN`）  
13. MCP `tools/list` + HTTP `remote_name` + stdio 传输  
14. 任务记忆写入与新任务注入  

**工程与文档**

15. pytest 回归  
16. `doc/` 交付文档  

**本轮不做（按计划排除）**：并行 Worker / 图编排、浏览器视觉工具、LLM token 流式输出。

## 2. 实施目的

消除 Runtime 正确性漏洞，补齐执行、安全、扩展、记忆能力，使任务可恢复、交付类型正确、工具结果可信，并留下可复查文档与测试。

## 3. 背景

v2.2.x 审查发现：审批中崩溃卡死、强制 HTML、产物 basename 冲突、工具/handoff/LLM 语义错误，以及缺少 shell、鉴权、完整 MCP、跨任务记忆。

## 4. 达到要求对照

| ID | 验收 | 结果 |
|----|------|------|
| A1 | waiting_approval 可恢复 | **通过** — lease 续约含 waiting_approval；过期 reclaim 并 expire pending 审批 |
| A2 | 强制交付按类型 | **通过** — `forced_delivery_prompt` |
| A3 | incomplete 误判降低 | **通过** — 强意图 markers；单测覆盖 |
| A4 | 相对路径产物并存 | **通过** — `pages/index.html` vs `reports/...` |
| A5 | 失败 ok=false | **通过** — `execute_tool` → `(ok, text)` |
| A6 | handoff break | **通过** — 成功后 `break` |
| A7 | 不 pop tools | **通过** — llm.py 已删该分支 |
| A8 | SSRF | **通过** — 单测阻止 127.0.0.1/私网/元数据 |
| A9 | seq 唯一 | **通过** — UNIQUE + 升级去重 |
| A10 | builtin 校验 | **通过** — CatalogService 422 |
| B1 | run_shell | **通过** — 工具+强制审批+沙箱 cwd |
| B2 | API Token | **通过** — 启动强制；401；前端设置页 |
| B3 | MCP list/stdio | **通过** — client + discover |
| B4 | 记忆 | **通过** — 完成写入 / 启动注入 |
| C1 | pytest | **通过** — 24 passed |
| C2 | doc 闭环 | **通过** — 本文件 + todo-tracker |

## 5. 实际改动文件清单

### 修改

- `backend/runtime/agent_loop.py`
- `backend/runtime/delivery.py`
- `backend/runtime/artifacts.py`
- `backend/runtime/approvals.py`
- `backend/runtime/events.py`
- `backend/runtime/tools/registry.py`
- `backend/repositories/task_repo.py`
- `backend/workers/runner.py`
- `backend/integrations/llm.py`
- `backend/core/config.py`
- `backend/db/seed.py`
- `backend/db/schema_upgrade.py`
- `backend/db/session.py`
- `backend/services/catalog_service.py`
- `backend/models/runtime.py`
- `backend/models/__init__.py`
- `backend/main.py`
- `backend/api/tasks.py`
- `backend/api/catalog.py`
- `frontend/assets/js/app.js`
- `frontend/index.html`
- `.env.example`、`.env`、`requirements.txt`、`README.md`

### 新建

- `backend/runtime/net_safety.py`
- `backend/runtime/tools/shell.py`
- `backend/runtime/mcp/__init__.py`
- `backend/runtime/mcp/client.py`
- `backend/runtime/mcp/discover.py`
- `backend/runtime/memory.py`
- `backend/models/memory.py`
- `backend/api/deps_auth.py`
- `tests/test_delivery.py`
- `tests/test_net_safety.py`
- `tests/test_artifacts.py`
- `tests/test_tools_ok.py`
- `tests/test_shell_cwd.py`
- `tests/test_builtin_validation.py`
- `pytest.ini`
- `doc/todo-tracker.md`
- `doc/implementation-report.md`

## 6. 已有 vs 新开发对照

| 类别 | 说明 |
|------|------|
| 已有改造 | Agent Loop、delivery、registry、artifacts、approvals、task_repo、worker、llm、config、seed、catalog、frontend |
| 新开发 | net_safety、shell、mcp 包、memory 模型与服务、deps_auth、pytest、doc |

## 7. 功能影响表

| 功能 | 影响 | 回归结论 |
|------|------|----------|
| 任务 CRUD | 需 Bearer | 前端带 Token 后可用 |
| SSE | `?access_token=` | 已接 |
| 审批 | lease 可续；崩溃可 reclaim | 逻辑已实现 |
| 写文件产物 | 名称含相对路径 | 单测 normalize |
| 网页/调研任务 | 强制交付分流 | 单测 kind/prompt |
| fetch_url | 拒内网 | 单测 SSRF |
| 工具管理 | builtin 校验变严 | 单测内置名集 |
| DevOps/Developer | 可用 run_shell | seed 白名单已更新 |
| MCP | HTTP/stdio + list | 创建/更新时同步 |
| 跨任务记忆 | 提示词注入摘要 | worker 完成写入 |
| 健康检查 | 仍无鉴权 | `/api/health` 保持开放 |

## 8. 验收结果

- 启动校验：缺少 `API_TOKEN` 时 `RuntimeError` 快速失败。  
- 应用导入：`backend.main.app` 正常，`app_version=2.3.0`。  
- 自动化测试：**24 passed**。  
- Todo：**T0–T16 全部 done**（见 `doc/todo-tracker.md`）。

## 9. 使用注意

1. `.env` 必须设置非空 `API_TOKEN`，与前端「设置」中 Token 一致。  
2. `run_shell` **始终**需要人工审批（忽略 `AUTO_APPROVE_WRITE_TOOLS`）。  
3. MCP `config_json` 示例：  
   - HTTP：`{"transport":"http","url":"https://example/mcp","remote_name":"search","token":"..."}`  
   - stdio：`{"transport":"stdio","command":"npx","args":["-y","some-mcp"],"remote_name":"tool"}`  
4. 升级已有库时，`schema_upgrade` 会为 `task_events(task_id,seq)` 建立唯一索引（必要时先去重）。

---

## 10. v2.7 企业产品层（补充）

已补齐：

| 能力 | 说明 |
|------|------|
| 登录账号 | `User`/`UserSession`，`admin` 种子用户；Bearer 会话 + API_TOKEN 双通道 |
| 协作 | 任务备注 `TaskComment`；只读分享 `TaskShare` + `/share.html` |
| 资源监控 | `psutil` → dashboard/monitor CPU/内存/磁盘 |
| 审批中心 | 前端独立「审批」页 |
| 知识库 | `/api/memory` 列表/检索/增删 + UI |
| 评测控制台 | `/api/evals/cases|run` + UI；CLI 复用 `eval_service` |

默认登录：`admin` / `ADMIN_PASSWORD`（缺省 `admin123`）。版本：**2.7.0**。
