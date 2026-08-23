# 人工说明书并入 SOP

包内执行权威为 `skills/legal-harness/manual-merge-sop.md`。收到书籍时用户只提供 `.md`；工程 Agent 全文读取后直接合并或改写 `manuals/**`，不得增加 JSON、知识单元、候选包或确认台账。

正式办案方法只进入 `manuals/**`，以当前 Git commit 和生产包为运行权威。

1. 原材料先完成来源、版权、隐私、地域和时间边界检查；正文只保留可复用办案方法。
2. 直接写入自然语言 Markdown。正文不得带 frontmatter、机器 ID、hash、状态、Agent/Node/Provider/Tool/Gate 字段，不存法律正文或未经当前查询核验的效力结论。
3. 业务总则、共通方法、五大业务层、具体事项和条件附册的落点只由 `rules/manual-routing.yaml` 决定。
4. 同主题合并；只有适用条件、判断顺序、证据重点或停止条件明显不同才拆册，来源覆盖证据不得写入正文。
5. 确定性生成索引；搜索返回 locator，消费方必须回读对应原文节并复算哈希。
6. 修改后依次通过内容门、Targeted、Full、提交、生产包和安装更新；新 package 生效后不得静默读取其他版本正文。
