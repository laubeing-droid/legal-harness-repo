---
name: legal-harness-entry-contract
description: Legal Harness 主会话入口、模式语义与真实执行边界（SPLIT-LOCAL-3）
connectors:
  upstream:
    - user
  downstream:
    - core-application-service
    - runtime-dispatch
---

# Legal Harness 入口合同

## 唯一入口

`commands/legal-harness.md` 是唯一用户 Command；`tools/workflow-tools/harness/public_entry.py` 是唯一机械入口。主会话把用户任务映射为 `rules/contracts/public-request.schema.json` 的闭字段请求并转交 Core。

## 模式与确认

- 交互模式 `GUIDED / RUN_TO_COMPLETE / BENCHMARK`；工作模式 `FULL_CASE / TARGETED_ISSUE / FAST_DELIVERY / RECOVER_RUN`。
- 用户未说明模式时先问"先看主攻路线，还是直接完整预审稿"；说清了就直接做。
- `RUN_TO_COMPLETE`：初始任务计划自动确认（响应含 `task_plan_auto_confirmed: true`）——"直接给完整预审稿"本身就是任务依据，不再卡第二次确认。`GUIDED` 仍返回 `NEEDS_TASK_DECISION` 等用户决定。
- 输出为 `fact_inventory / legal_research / material_analysis / formal_document / decision_brief`；纯工具请求 `tool_artifact` 走 provider 端口。
- `TARGETED_ISSUE` 必须绑定 target；正式文书定点修改绑定 base artifact 与 DocumentContract；`RECOVER_RUN` 绑定父 run。

## 执行边界（无自建密钥，无激活）

- 宿主探测是**信息性**的：有合格宿主 → `execution_mode="host_subsession"`，节点按票据派发子会话；无合格宿主 → `execution_mode="main_session"`，主会话按派发单执行节点工作并如实记录，不伪造五个身份的运行日志。
- 事件按绑定校验（dispatch、票据、角色、序列、时间窗、单调性）；回执为内容哈希（无 HMAC、无密钥、无 TTL）。
- Agent result 不得携带 `PASS / HostEvidence / FIXED / active`；Core 事务式消费结果并写 MatterStore。
- 失败与缺口是局部的：无全局 readiness 阻断，缺项只影响依赖它的部分，且必须如实记录，不得编造。

## 个人经验与 persona

- 确认后的个人执业包提供总纲（首个理解任务节点）、persona 与本人认可范例（起草节点）与按案由/争点/用途选择的具体方法；未确认包如实按 EMPTY 工作。
- 派发单输入含 `personal_layer_inputs` 描述符（PERSONAL_PACK 溯源）；正文按 `read_pack_record` 按需读取。
- 起草硬约束见角色合同：不得把"不足以支持"改为"不存在"；不得把条件备位删为无条件断言；不得把法条改写后冒充原文；不得把禁止对外的己方口径塞进正文或修订批注。

## 人工说明书与蒸馏包

- `rules/manual-routing.yaml` 保留案由/业务分类映射；仓内 `manuals/**` 可为空（空树照常启动）。
- 蒸馏包（目录或 ZIP，最小 `manifest.json` + `records.jsonl` + 被引用正文）经 `KnowledgePackService` 普通导入：安全解压、正文内容寻址去重、坏记录跳过并报告、更新只影响相关内容；个人包整包确认是普通工作状态记录，新版未确认不偷换。
- 工具候选/规则候选保持候选身份：未接线不进默认上下文，导入不等于成为 JC 法律规则。
- 共用工具：`search_manuals / read_manual_section / search_packs / read_pack_record`。

## QC 与终局

- 三控制面 `runtime_integrity / substance_qc / document_check`；同一稿一次四项综合审查（法律判断、引用、事实证据、文字结构含 persona）由 substance_qc 承担，机械检查并行，不拆四套长流程。审稿记录即评审节点结果与缺陷账本，不是签章许可证。
- 正式文书：用户模板可用则用并逐字节核验；缺项回落默认样式并如实标注 `style_source`。`prepare` 返回 `NEEDS_FINAL_CHECK`；`commit` 对**实际交付文件**做真实检查（正文/表格/页眉页脚/文本框/批注/修订/隐藏残留/占位符/禁值），rename 前后各一次。检查 A 稿交付 B 稿不可能发生。
- 合同原件不覆盖；副本上出审查意见/红线稿/清洁稿。系统提醒与内部金额不进成品；真实案件依法必要的当事人信息不被一刀切删除。

## 观察与改进建议

公共入口在请求校验前只读验证已退役 WorkBuddy automation；Observer 只读导出的脱敏事件并形成 `PENDING_USER_DECISION` 建议，接受建议不自动修改任何行为。
