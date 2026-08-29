# Legal Harness 当前交接

- 当前实现检查点：S0–S10 与 unified v3 U0–U12 本地工程已闭合；生产状态仍为 `BLOCKED`。
- 唯一公共入口：`commands/legal-harness.md` → `ApplicationService`。
- 唯一运行 Core：同一 SQLite 事务控制 MatterStore 及活动日志；CAS 保存不可变 artifact。
- 运行身份：5 个 RoleContract / 5 个 Agent 文件；无公共 Skill；真实独立 child session 仍须目标 WorkBuddy 验证。
- 法律数据：外部 KnowledgeProvider 不可用时闭锁，不以仓内 reference 兜底。
- 人工资产：`manuals/**` 随当前 commit/package 直接生产；十类真实 DOCX 模板和表达语料尚缺。
- 终局：三 QC、DefectRegistry、content-control Word、真实视觉 receipt 和原子 terminal。
- 发布：Git object deterministic ZIP、Ed25519 包外 envelope、SBOM/NOTICE/provenance、signed installer、anti-downgrade ledger。
- 激活：`rules/production-gates.yaml` 的 G-1、WB-0～WB-10、G0～G9 均禁止 skip；当前全部不得折算为 PASS。
- 禁止：自动自进化、旧 decoder/v1、general-purpose 冒充、手改宿主 registry、旧架构 fallback、JC、DSH。

S0–S10 本地施工已完成。unified v3（U0–U12，分支 `refactor/legal-harness-v3-unified`）
已完成运行时无关化、脱敏准入与出域硬门、v2.3 行为升级的本地工程：Core 在
`src/legal_harness`（LHRP-1 Runtime Port、CapabilityResolver 最小 DAG、ReuseBasis、
ManualBundle、DeliveryProjection），Adapter 在 `src/legal_harness_adapters`（mock/workbuddy
统一 Conformance 与 legacy parity），Target 在 `targets/workbuddy`；脱敏材料必须经签名
SanitizedBundle 注册链，出域前 RuntimeDispatchService 硬门按 requirement profile 校验
CAS provenance。合同、replay、breaking、benchmark、release 组件清单见
`docs/upgrades/20260828-unified-v3-status.json` 与 `docs/upgrades/evidence/unified-v3/`。

下一执行面仍是由对应 owner 补齐外部证据（qualified WorkBuddy、外部 KnowledgeProvider、
十类真实模板、外部 gold/rubric、独立盲审、44 份 PRE/LIVE 签名报告、生产 signer 授权、
最终激活授权）；这些未闭合前生产保持 BLOCKED，不得以本地工程结论替代。
