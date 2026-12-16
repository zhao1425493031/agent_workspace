# 个人极致打磨强制实施计划（落地版）

> 对照 Cursor 计划 Personal Polish Extreme。目标：三环加权 ≥85%。  
> 跟踪表：[`personal-polish-todo.md`](personal-polish-todo.md)  
> 优先级说明：[`personal-polish-priorities.md`](personal-polish-priorities.md)

## 1. 方案内容

强制落地五块：

1. **对话主环路** — 追问排序、HITL 单表面、SSE 无感续流、滚动恢复、去空闲全量轮询、取消 thought 双轨
2. **交付可信** — 结构化验收错误、扩展意图路由用例与强制回归
3. **本地 repo** — 面板 inline diff、单文件 restore、工具中实时刷新、审批展示命令/路径
4. **记忆** — 自动写入门槛、去重、注入事件可见、记忆回归用例
5. **Pack** — 加深 code-review / doc-write Skill，auto 意图强制路由 Agent

文档产物：本文件、`personal-polish-todo.md`、完成后的 `personal-polish-delivery-report.md`。

## 2. 实施目的

消除日用三大摩擦：乱序/双 HITL、交付含糊失败、改仓后看不见/回不去；记忆与两高频 Pack 达到敢依赖。

## 3. 背景

能力面已齐，主路径未极致：时间戳错位、hitl-box 双表面、repo 仅列表、记忆脏写、Pack Skill 薄。

## 4. 验收硬标准（A1–A12）

见计划原文；实施结束须全部满足并在 TODO 结果列记录。

## 5. 已有 vs 新开发

见计划 §5。核心复用：timeline-ui、SSE、save_answer、hitl、acceptance、repo_git 读接口、memory CRUD、schema_upgrade。

## 6. 强制顺序

P0 文档 → P1 对话 → P2 交付 → P3 repo → P4 记忆 → P5 Pack → P6 回归 → P7 交付报告。

## 7–11

修改对象、影响登记、TODO、代码形状、明确不做：与计划正文一致，实施以 TODO 表为准逐项关闭。

开工日期：2026-12-16
