# 人工说明书与知识边界

## 唯一权威

- 办案方法：当前 Git commit 与生产包中的 `manuals/**`。
- 路由：`rules/manual-routing.yaml`。
- 法律正文、案例规则、版本和效力：外部 KnowledgeProvider 固定快照。
- 运行状态、观察和建议决策：MatterStore。

## 消费合同

五个 Agent 先按明确预算调用 `search_manuals`，再用返回的路径、文档哈希、标题、字节范围和节哈希调用 `read_manual_section`。搜索摘要不是正文，未回读不得使用。一个节点只有一个 owner；共享说明书不产生中间编排 Agent。

正式说明书缺失、哈希漂移、索引漂移或定位越界时一律 `CLOSED_BLOCK`。不得回退旧 practice、taxonomy、persona、experience、routing、registry、模板或历史摘要。

## 禁止内容

说明书不得保存未经当前查询核验的效力结论、案例正文、客户身份、联系方式、账号、原始证据正文、机器 frontmatter、ID/hash/status、Agent/Node/Provider/Tool/Gate 字段。外部材料完成来源和版权审计后只可洁净改写为办案方法。

## 相关文档

- [人工说明书并入 SOP](merge-sop.md)：外部材料进入说明书前的施工流程。
- [文档索引](INDEX.md)：返回全部文档入口。
