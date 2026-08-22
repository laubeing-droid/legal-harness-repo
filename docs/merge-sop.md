# 人工说明书并入 SOP

正式办案方法只进入 `manuals/**`。机器不得生成正式正文。

1. 原材料留在外置 remediation workspace；逐项记录来源哈希、版权、隐私、地域、时间边界和建议层级。
2. 用户本人撰写或逐项确认自然语言 Markdown。正文不得带 frontmatter、机器 ID、hash、状态、Agent/Node/Provider/Tool 字段，不存法律正文或“现行有效”结论。
3. 业务总则、共通方法、五大业务层、具体事项和条件附册的落点只由 `rules/manual-routing.yaml` 决定。
4. 确认回执写外置 `manuals/confirmation-ledger.jsonl`；路径、原始字节 SHA-256 与用户消息哈希必须闭合。
5. 确定性生成索引；搜索返回 locator，消费方必须回读对应原文节并复算哈希。
6. 候选、摘要、外部书籍/仓库正文和未经确认内容不得进入正式目录或生产索引。
7. 修改后运行 `verify.ps1 -Full`，提交代码；测试通过不等于启用。
