# Todo Tracker — Agent Workspace 正确性修复与能力补齐

负责人：Agent  
最后更新：v2.4.0 P0–P2 完成（pytest 29 passed）

| Todo ID | 内容 | 类型 | 状态 | 结果记录 | 关联文件 |
|---------|------|------|------|----------|----------|
| T0 | 建立 doc/todo-tracker 与报告骨架 | 文档 | done | 已建骨架并终态回填 | doc/todo-tracker.md, doc/implementation-report.md |
| T1 | waiting_approval lease/reclaim | 改已有 | done | renew_lease 含 waiting_approval；过期可 reclaim 并 expire pending 审批 | backend/repositories/task_repo.py, backend/runtime/approvals.py |
| T2 | delivery_kind + incomplete 收紧 | 改已有 | done | 新增 infer_delivery_kind；强意图 markers；页面无 HTML 仍 incomplete | backend/runtime/delivery.py |
| T3 | 强制交付按类型分支 | 改已有 | done | forced_delivery_prompt(page/code/doc/generic) | backend/runtime/delivery.py, backend/runtime/agent_loop.py |
| T4 | 产物相对路径 | 改已有 | done | normalize_artifact_name；write_file 用相对 posix 名登记 | backend/runtime/artifacts.py, backend/runtime/tools/registry.py |
| T5 | execute_tool 返回 ok + handoff break | 改已有 | done | 返回 tuple[bool,str]；handoff 成功 break 同轮 | backend/runtime/tools/registry.py, backend/runtime/agent_loop.py |
| T6 | 移除 LLM 静默去 tools | 改已有 | done | 瞬时错误仅退避重试完整 payload | backend/integrations/llm.py |
| T7 | SSRF net_safety | 新开发 | done | assert_public_http_url；fetch 前后校验 | backend/runtime/net_safety.py, registry._fetch_url |
| T8 | event seq 唯一/原子 | 改已有 | done | UNIQUE(task_id,seq)；emit 重试 IntegrityError；升级去重 | backend/runtime/events.py, schema_upgrade.py, models/runtime.py |
| T9 | builtin 工具创建校验 | 改已有 | done | kind=builtin 名必须在 BUILTIN_TOOL_NAMES | backend/services/catalog_service.py |
| T10 | run_shell 工具 | 新开发 | done | argv 模式、沙箱 cwd、超时截断、强制审批；seed 更新 | backend/runtime/tools/shell.py, registry, seed, agent_loop |
| T11 | API_TOKEN 鉴权 + 前端 | 新开发+改已有 | done | 启动强制 API_TOKEN；Bearer；SSE/下载 query；设置页 | deps_auth.py, main.py, tasks/catalog, frontend |
| T12 | MCP list + stdio | 新开发+改已有 | done | HTTP/stdio client；create/update 时 tools/list；remote_name | backend/runtime/mcp/*, catalog_service |
| T13 | TaskMemory 记忆 | 新开发+改已有 | done | 完成写入；启动检索注入 | models/memory.py, runtime/memory.py, worker, agent_loop |
| T14 | pytest 回归 | 新开发 | done | 24 passed | tests/*, pytest.ini, requirements.txt |
| T15 | 更新 .env.example / README | 改已有 | done | API_TOKEN/SHELL/MEMORY 文档化 | .env.example, README.md, requirements.txt |
| T16 | 填写 implementation-report 对照验收 | 文档 | done | 见 implementation-report.md | doc/implementation-report.md |
| P0–P2 | 业界能力补齐（流式/并行/隔离/RAG/浏览器/MCP/HITL/RBAC/metrics/Skills/评测/上下文/多模态/调度） | 新开发+改已有 | done | 见 p0-p2-capability-report.md；pytest 29 passed | doc/p0-p2-capability-report.md |
