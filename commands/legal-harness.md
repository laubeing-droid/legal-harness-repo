---
description: 启动 Legal Harness 唯一公共入口
argument-hint: [具体法律任务、材料路径和交付要求]
allowed-tools: Read, Bash
disable-model-invocation: true
---

# 法律办案入口

原始任务：

$ARGUMENTS

## 模式

用户没有说明时，先问一句：本次先看主攻路线，还是直接形成完整预审稿？

- 只看路线/分步确认 → `GUIDED`（初始计划仍需用户确认）。
- "直接给完整预审稿"/一次性完成 → `RUN_TO_COMPLETE`：初始计划自动确认，用户这句指令就是任务依据，不再要求第二次确认。
- 执行中可切换模式；切换不自动改变已确定的正式主张。

## 执行方式

主会话把任务映射为 `rules/contracts/public-request.schema.json` 闭字段请求并调用
`skills/legal-harness/run_harness.py --request-json`。

- 有合格宿主（子会话可用）时：节点按票据派发给五个插件 Agent 子会话执行，主会话只转交进度与结果。
- 无合格宿主时：**主会话就是执行者**。逐个取 `--next-run` 的派发单（含角色指令、输入引用、个人层方法/persona 描述符），按角色合同完成节点工作，把真实结果经 `--host-event-bundle/--result-json` 交回 Core。执行方式如实记录为 `main_session`，不伪称独立子会话。
- 不伪造 PASS、HostEvidence、FIXED 或 active；不确定就如实标注，交由 Core 状态权威记账。

## 材料、方法与个人包

- 材料放在案件材料根目录下，经 `tool_artifact` 请求（MATERIAL_INGEST）真实解析入库。
- 蒸馏包（目录或 ZIP：manifest.json + records.jsonl）经导入命令入库；个人执业包经用户一句"就用这一版"整包确认后，其总纲/persona/范例按角色注入。
- 未确认个人包时如实按通用方法工作，不宣称"按本人经验完成"。

## 出稿

- 预审稿/简报在对话中交付；用户明确要求成文件才落正式文书链（真实文件检查后交付）。
- 合同原件不覆盖；修订意见出在副本。

`$ARGUMENTS` 未展开或为空时返回 `CLOSED_BLOCK/arguments_missing`。
