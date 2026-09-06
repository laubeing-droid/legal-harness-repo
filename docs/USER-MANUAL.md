# 用户手册

> 版本：2026.8.22
> 状态：BLOCKED（未安装、未发布、未启用）
> 公共面：1 Command / 5 Agents / 0 Skills

## 唯一入口

用户只调用：`/legal-harness:legal-harness`。

主会话启动 Harness、转交票据并接收结果；法律节点由 Host broker 分派给五个独立 Agent。正式运行要求真实 child session、NodeTicket、RoleContract、结果和 transcript，缺少合格宿主时关闭阻断。

具体入口合同见[公共命令说明](../commands/legal-harness.md)。

## 五个生产 Agent

- `case-conductor`
- `intake-evidence-agent`
- `legal-research-agent`
- `drafting-agent`
- `adversarial-review-agent`

初始任务和运行中新发现的任务都保持 `proposed_task`，直到用户决定。Agent 只能提交 `OPEN` Claim；Core 负责状态、缺陷和终局。

五个 Agent 是按需调用的能力池，不是每次都经过的固定流水线。系统按本次任务真正缺失的能力调用一个或多个 Agent：已有且仍有效的事实底稿、法律研究和策略成果直接复用，不重复生成；正式复杂任务仍会扩展到完整链条。

## 决策稿与完整分析

评审提纲、案件策略摘要、庭审重点、上诉方向、合同核心风险摘要等非正式决策稿，默认由 `case-conductor` 交付约三页的自然语言主文：总判断、最多五个关键问题、下一步行动和会改变判断的条件。正常通过的各项检查不在正文逐项罗列；完整分析保留在内部底稿中，证据明细、法源清单、金额期限计算和低影响问题按需展开或形成附录。

需要正式 Word 文件时请明确说明，系统才会进入起草、模板、视觉检查和正式交付链；正式文书的质量门禁不因快速交付而放宽。

## 使用边界

材料、法源、期限规则、真实模板和授权都来自外置 provider 或外置权威根。缺失、未确认或 hash 漂移时返回对应 `CLOSED_BLOCK`，不使用 fixture、旧摘要或内置法律正文兜底。

费用/期限计算、OCR、格式转换、结构检查、清单整理和基础 PDF/DOCX 解析可走工具面，但不得直接作出事实判断、法律取舍或风险结论；这些任务必须回到 Harness 主链。

正式文书必须具有已接受的法律研究、全部适用 QC PASS、无未决 hard defect，并通过真实 DOCX 模板的结构、隐私、外链、占位符及 Word/WPS 视觉检查。

## 当前状态

仓库当前权威状态见 [rules/current-readiness.json](../rules/current-readiness.json)。`BLOCKED` 不因本地测试通过而自动变为可发布或可启用；安装、发布和启用均需另行授权与外部签封证据。
