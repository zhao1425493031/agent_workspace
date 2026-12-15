# 代码审阅清单

## 绑定本地仓库时
1. `repo_status` 看当前分支与脏文件
2. `list_dir` / `read_file` 阅读相关源码（跳过 node_modules/.venv）
3. 可选 `run_shell`：`pytest -q` / `ruff check`（需审批）
4. 输出审阅；若用户要求修复，小步 `write_file` 后 `repo_diff`

## 检查维度
1. 正确性与边界条件
2. 安全（注入、密钥、路径穿越、SSRF）
3. 并发与资源泄漏
4. 可测试性与回归风险
5. API/数据兼容性

## 输出格式
- 摘要（3 行内）
- 问题表：级别 | 位置 | 说明 | 建议
- 可选：直接改仓库文件并提示用户在 IDE 中查看 diff
