# 文档索引

本页是 Legal Harness 文档导航。

## 用户与运行

- [用户手册](USER-MANUAL.md)：入口、五个生产 Agent、使用边界和阻断条件。
- [安装指南](installation-guide.md)：安装、升级、回滚、卸载及外部授权边界。
- [公共命令说明](../commands/legal-harness.md)：唯一用户 Command 的输入与返回约束。
- [人工说明书路由](../rules/manual-routing.yaml)：四层业务结构与具体事项路由。

## 架构与协议

- [Unified v3 状态](upgrades/20260828-unified-v3-status.md)：U0–U12 本地工程状态和外部阻断。
- [ADR 目录](architecture/adr/)：Core、Runtime、Adapter、脱敏、行为与合同集决策。
- [参考协议](reference-protocol.md)：法律依据、来源与适用性核验规则。
- [模板协议](template-protocol.md)：真实 DOCX 模板、content control 与视觉检查边界。
- [材料并入 SOP](merge-sop.md)：外部书籍和技能包并入人工说明书的工程流程。
- [工具绕过白名单](tool-bypass-whitelist.md)：仅允许工具直接处理的非法律判断任务及硬边界。

## 维护与审计

- [工程规则](../AGENTS.md)：受保护面、验证命令和发布边界。
- [当前 Changelog](CHANGELOG.md)：现行事实索引和近期变更。
- [当前 HANDOFF](HANDOFF.md)：检查点、外部阻断和下一执行面。
- [zcode 接手点](HANDOFF-zcode-20260923.md)：B05 收口后的已验事实、不要顺手改的语义、
  四条待办待决（含一条需 01/总控裁决的草案分歧）与本机实测坑。
- [Route-1 业务根消费侧落地](upgrades/20260911-route1-business-consumer.md)：I0 宿主保管、
  schema v10 迁移、业务交付链与能力协商的本轮差量和未闭合项。
- [ROOT07 数学仓契约绑定](upgrades/20260914-root07-lmm-integration.md)：legal-math-modeling
  固定 ref 接入托管/CAS修订/DOCX定稿/并发收敛的差量、跨仓验收证据与诚实边界。
- [B05 案件核对快照账](upgrades/20260923-b05-law-check-snapshot.md)：schema v12
  `law_check_snapshots`、`save/read_law_check_snapshot` 的幂等追加语义、跨案与人工复核
  铁律、三态 freshness 的判定边界。
- [集成认证](upgrades/evidence/unified-v3/unified-integration-certification.json)：U0–U12 本地门禁证据与禁止声明。
- [去重精简对账](upgrades/evidence/dedup-slim/d10-final.json)：D 线十波与 A 档收尾波的行数对账、提交链与 DoD 偏差。
- [WorkBuddy 脱敏证据索引](workbuddy-evidence-index.md)：历史运行记录的来源、范围和处置结论。
- [研究候选处置](research-candidate-disposition.md)：论文机制的历史实验结论与运行时边界。

历史施工页位于 [`upgrades/`](upgrades/)；它们记录当时结论，不覆盖当前代码、机器状态或本页列出的现行权威。
