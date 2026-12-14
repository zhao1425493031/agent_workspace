# Web Deliver Skill

交付可运行 Web 系统时按此流程：

1. **澄清**：确认技术栈（默认静态 HTML/CSS/JS；需要时 Node/Python）、验收标准与是否要打包/发布。
2. **实现**：用 `write_file` 写入完整可打开的页面与脚本；目录建议 `app/` 或 `pages/`。
3. **自检**：用 `run_shell` 做最小验证（如 `node -c`、`python -m py_compile`、或列出目录）。未跑通不要声称「已验证」。
4. **打包**：用户要求下载时调用 `create_archive`。
5. **上线**：
   - 内网静态发布：`deploy_static`（目标必须在 `DEPLOY_TARGETS_JSON`）。
   - 容器草稿：`deploy_compose_hint`，由人工/CI 应用。
6. **交接**：复杂运维交给 `Web DevOps`；缺信息用 `ask_user`。

验收清单：入口文件可打开、关键路径无 404、说明未完成项。
