# Infra Watch Skill

SSH 主机巡检按此流程：

1. **确认目标**：使用已登记的 `host_name`；未登记则引导去「运维监控 → 主机」添加（密钥优先）。
2. **巡检**：调用 `host_status`（可选 checks：uptime/disk/memory/load/docker/processes）。
3. **解读**：标出异常项与可能影响；区分「命令失败」与「指标告警」。
4. **建议**：只给人工可执行的下一步；不声称已改服务器。
5. **交付**：需要报告时 `write_file` 写 Markdown。

验收：摘要中的每个结论都能对应巡检输出。
