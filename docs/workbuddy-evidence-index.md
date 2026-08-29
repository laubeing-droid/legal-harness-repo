# WorkBuddy 历史运行记录脱敏证据索引

> 本文件是 WorkBuddy 旧宿主真实运行记录的脱敏证据索引与核验结论，随 2026-08-04 联合审计轮次固化。全部 session_id 以 SHA-256 前 12 位表示；不含案件正文、当事人姓名、原始 prompt 或完整轨迹；`.workbuddy` 目录未被修改。WorkBuddy 记录只证明旧宿主行为，不作为当前 Qoder 独立 Agent 运行证明。

## 来源与完整性

| 目录 | 文件数 | 日期范围 | 内容 |
|---|---|---|---|
| `~/.workbuddy/audit-log/` | 15 | 2026-07-16 ~ 08-03 | 哈希链 JSONL 段 13 个（983 条事件）+ manifest；抽查 3 段 Get-FileHash 与 manifest 的 fileSha256 一致，哈希链未被篡改 |
| `~/.workbuddy/projects/` | 215 | 2026-07-16 ~ 08-04 | 61 个 workspace 目录的会话 JSONL（正文未读取） |
| `~/.workbuddy/traces/` | 1210 | 2026-07-16 ~ 08-04 | 243 个 worker 目录；trace{traceId,status,totalTokens}+spans |
| `~/.workbuddy/tasks/` | 91 | 2026-07-16 ~ 08-03 | 28 个会话目录的编号任务卡 |
| `~/.workbuddy/state/` | 108 | 2026-07-30 ~ 08-01 | legal-harness 会话状态 14 份 + receipts |
| `~/.workbuddy/skills-disabled/legal-harness-20260731-023323/` | 1304 | 2026-07-30 ~ 07-31 | 旧插件整体快照（agents×6、skills、templates） |

## 运行台账（state，14 条）

- 结局分布：BLOCK 11、PASS 1、残留 running 2（僵尸）。
- 较重 BLOCK：`9D0DD8C3833F`（formal_document，open_gaps=30）、`8F51A851C8DD`（gaps=19）、`C0270F38F137`（gaps=17）；`9FB16AA75357`（fact_inventory，gaps=6）。
- 唯一 PASS：`FCE8D59C52A6`；僵尸 running：`E317BE516832`、`73620CC85942`。

## 工具与 Agent 聚合（traces 1210 条，约 3.51 亿 tokens）

- 工具调用：Bash 1670、Read 792、Write 265、Edit 255（30 次 error）、Grep 182、Glob 127、TaskUpdate 111、present_files 108、Skill 45、WebSearch 41、WebFetch 41、Agent 25。
- 独立子会话 Agent（21 条回执全 ok）：intake-evidence×5、case-conductor×4、legal-research×3、advocacy-strategy×3、risk-review×3、drafting×3。
- harness-lifecycle-agent 在迁移前夕出现 9 次 span，其中 5 次 error。
- trace 结局：ok 1127 / error 81 / cancelled 2；span 残留 running 277。
- 审批事件（audit-log）：allowed 944、approved 12、failed 11（全部 WebFetch）、blocked 4；同一 run finalize/abort 的批量删除审批循环 8+8 条。

## 八方向核验结论

1. **被真实会话消费的 Skill/方法**：公共入口 legal-harness 8 次；formal_document 与 fact_inventory 各 6 次经 run_harness 消费；Skill 工具调用 45 次。其余具名 practice skill 无调用记录（间接推断，trace 不记录 Skill 参数）。
2. **独立子会话 Agent**：intake-evidence、case-conductor、legal-research、advocacy-strategy、risk-review、drafting 共 6 个，含 deepseek-v4-pro/auto/mimo 模型标记（直接记录）。
3. **产生实际成果的工具**：Write/Edit 520 次、present_files 108 次、任务卡 79/91 完成、检索 82 次、finalize 终态 14 份（直接记录）。
4. **故障节点**：交付收口（finalize 触发 safe-delete 阈值，4 轮审批循环后 abort，30 条 open_gaps 滞留）；gap 重复注册（同一 gap 3-5 个版本）；外部权威源不可达（单日 WebFetch 10 连失败）；状态丢失（277 残留 running span、2 僵尸 running、12 挂起任务）；超大上下文（单 trace 最高 11.3M tokens）。
5. **长期无消费者资产**：旧快照约 60 个 practice skill 中 grill-case、scan-risks、write-appeal/complaint/defense、60-case-causes 与 50-trial-judgment 全系在两个半月内零调用记录（间接推断）。
6. **旧模块名存续**：grill-case 两侧均存；scan-risks 为 practice 副本与 system/scan-risks 并存的半迁移态；case-research 已退役；loopguard 两侧均在。
7. **已被当前 Harness 闭合的失败模式**：BLOCK 死锁（resume_blocked + 终态文件备份恢复）、审批失控（WAITING_USER + pause/resume）、gap 重复（structured_open_gaps + semantic_dedup）、非关键 gap 误判 BLOCK（终态逻辑修正）、数值错断（content_quality Gate）。对应 33+ 项测试与 CHANGELOG 2026-08-03 条目。
8. **可转化 fixture 的失败模式**（匿名模式级）：finalize 审批死锁、gap 重复注册、外部权威源不可达致 research 空转、关键附件不可解析跨轮滞留、中断残留三处 running、超大上下文退化、Edit 高频失败重试、数值复核差异。其中 1-7 已由当前 Harness 合同与测试闭合；模式 8（数值复核差异）登记为延期 lead——当前依赖 review 链 LLM 捕获且实证有效，若未来出现漏捕数字错误的可归因轨迹，升格为 content_quality Gate 机械对账候选。

## 处置结论

- 本索引不含案件正文；脱敏口径满足"session_id 哈希 + 聚合统计 + 模式级描述"。
- 旧宿主记录不证明当前 Qoder 独立 Agent 运行；真实 20 会话验收仍保持 BLOCK_EXTERNAL（宿主未开放插件自定义 Agent 派发面）。
- 无消费者资产不等于应删除资产：28 项个人技能按现行合同保留在 skills/practice/ 并由 owner/触发条件消费，不因 WorkBuddy 时代零调用记录停用。

## 相关文档

- [当前交接](HANDOFF.md)：查看现行检查点和下一执行面。
- [文档索引](INDEX.md)：返回全部文档入口。
