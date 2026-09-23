# Legal Harness 当前交接

本页只回答当前代码做到哪里、还缺什么，以及下一步由谁补齐。

## 当前检查点

- 工作分支为 `master`；unified v3 功能代码已在提交 `8462a825` 合并并推送至 `origin/master`。
- S0–S10 与 unified v3 U0–U12 的本地工程门禁已闭合；详细证据见
  [Unified v3 状态](upgrades/20260828-unified-v3-status.md)与
  [集成认证](upgrades/evidence/unified-v3/unified-integration-certification.json)。
- v2.3 升级方案（20260902）的 V23-0 至 V23-8 波次已本地闭合：最小能力 DAG、`decision_brief`
  交付投影、reuse basis 复用、ManualBundle 交接、反冗余缺陷、request-scoped HostProbe、
  CAS 单次读取、Manual 索引身份复用、来源蒸馏 v5.3（并入 SOP 第五版三审计问题）与
  A/B benchmark 均已落地；文档层（入口合同、AGENTS、用户手册）已同步五类输出口径。
- 唯一公共入口仍为 `commands/legal-harness.md` → `ApplicationService`；公共面保持
  1 Command / 5 Agents / 0 Skills。
- SPLIT-LOCAL-3 起不再有 current-readiness/activation 总闸；机器可用性以本仓验证脚本与测试为准。
- Route-1 业务根消费侧已落地（2026-09-11，`bfcae4d7`）：CI 历史基线修复、MatterStore
  schema v10（v9 增量迁移保留旧数据）、I0 宿主保管与选择指针、类型化业务输入、知识包
  版本不可变/七轴映射/退休 overlay、`jc-business-root/1` 能力协商与 verify-only 交付链、
  业务结果投影、BUSINESS 复用域。差量与边界见
  [Route-1 落地记录](upgrades/20260911-route1-business-consumer.md)。
- ROOT07 数学仓契约绑定已落地并推送（2026-09-14，`bda4c3cb`）：legal-math-modeling
  full-release subject（`5084f25e`，run `34797682659`）以固定 ref 接入托管/CAS任务修订/
  DOCX定稿/并发定稿四条链路（`src/legal_harness/integrations/lmm/`）；CI 四 workflow
  全绿，LMM Integration workflow 在检出的数学仓上跑通真跨仓链路并产出集成证据
  （run `34870213120`）。同轮修复四类存量 CI 故障（浅克隆基线、生成物 CRLF 漂移、
  托管守卫测试宿主依赖、fitz 缺依赖）。差量、证据与边界见
  [ROOT07 落地记录](upgrades/20260914-root07-lmm-integration.md)。
- B05 案件核对快照账已落地（2026-09-23，本地提交）：在 §3.2 账本机制（`command_tx`
  幂等 + `object_revisions` 版本对象 + 增量迁移）上新增 MatterStore schema v12 一张
  `law_check_snapshots` 表和两个 harness 公开方法 `harness.save_law_check_snapshot`/
  `harness.read_law_check_snapshot`——CommandKey 幂等重放、revision 只追加不覆盖、
  历史版本永远可回读、跨案件引用 `scope_mismatch`、机器快照 `reviewDecisionRef` 恒空、
  读回三态 `current/stale/unknown`。字段定义取主仓 `plan-v4.2-runtime-contracts.json`
  草案，本仓不重定义。差量与边界见
  [B05 快照账记录](upgrades/20260923-b05-law-check-snapshot.md)。

## 尚未完成

- B05 只到本仓账本边界：主仓桥（01）对 `harness.save_law_check_snapshot`/
  `harness.read_law_check_snapshot` 的登记与 02 卡 §02-4 的 B03 发布消费门仍未实现，
  产品侧"案件法律核对"在桥登记前不可调用这两个方法。
- B05 留下一条需 01/总控裁决的草案分歧：忠实重放 `plan-v4.2-runtime-contracts.json`
  的 `synthetic-case-*` 向量时，`savedResult` 与 `readResult.snapshot` 逐字段一致，
  只有 `freshness` 本仓返回 `unknown`（该向量的 `factRefs` 指向任何账本都不存在的合成
  事实，按"证据缺失=UNKNOWN、fail-closed"通则不判最新），示例写 `current`。
  要草案补 `freshness` 判定语义，还是要本仓改成"查无记录即视为未变化"，需明示。
- 真实 JC 尚未声明 `jc-business-root/1`：业务求值与 verify-only 的正向生产路径未与真实
  JC 走通，集成测试当前验证显式未支持路径；待第一路 JC 侧任务交付后闭合。
- 双仓安装 wheel 的整机端到端联调（篡改/恢复/并发全套真实日志）待 JC 侧产物就绪后执行。

- 合格 WorkBuddy 宿主、外部 KnowledgeProvider、十类真实 DOCX 模板和用户说明书材料尚未提供。
- 真实业务材料、外部 gold/rubric、独立律师盲审和 44 份 PRE/LIVE 签名报告尚未闭合。
- 生产 signer、最终安装授权和激活授权尚未签发；未执行 release、安装或激活。
- v2.3 方案的 V23-9 代码卫生 backlog 已由《去重精简施工方案 v1.0》（D 线，2026-09-06）
  以十波落地，随后 A 档收尾波（同日）完成 s3 时序偶发根因修复、conformance 基类双收集
  修复、测试 request 工厂全量委托、s6 HMAC 收敛与 `_initialize` DDL 外置；
  D 线总净减 5,087 行且零行为变化，对账与候选清单见
  [D 线收口](upgrades/evidence/dedup-slim/d10-final.json)。

## 下一执行面

换人接手时先读 [zcode 接手点](HANDOFF-zcode-20260923.md)（已验事实、不可顺手改的语义、
待决项与本机坑）。此外：
按 [安装合同](installation-guide.md)完成普通安装；外部依赖（真实宿主、JC 法源计算）按实际交付补齐。
外部证据齐全前，不得以源码推送、本地 Full、fixture 或仓内 example key 替代生产验收。
