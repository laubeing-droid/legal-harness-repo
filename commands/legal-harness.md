---
description: 启动 Legal Harness 唯一公共入口
argument-hint: [具体法律任务、材料路径和交付要求]
allowed-tools: Read, Bash
disable-model-invocation: true
---

# 法律办案入口

原始任务：

$ARGUMENTS

当前主会话仅作薄桥：读取 `${WORKBUDDY_PLUGIN_ROOT}/skills/legal-harness/ENTRY_CONTRACT.md`，构造 closed public request 并调用 `skills/legal-harness/run_harness.py --request-json`。不得由主会话分析材料、研究、起草、审查或补写法律结果。

运行图只能由 Core 生成。叶子节点只能由 `LegalHarnessHostBroker` 按票据中的五个插件 Agent 真名派发；主会话不得调用中间编排 Agent，不得以任何内置通用 Agent 类型替代插件 Agent，不得接受叶子自报的 session、PASS 或宿主证据。

当前 Host probe 不满足生产条件时，原样返回 `CLOSED_BLOCK/no_qualified_workbuddy_host` 与 probe evidence；不得创建伪 dispatch。未来 probe 合格时，主会话只转交 broker 的进度、失败终态、三 QC 控制面和最终成果引用。

`$ARGUMENTS` 未展开或为空时返回 `CLOSED_BLOCK/arguments_missing`。
