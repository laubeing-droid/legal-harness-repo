# Legal Harness 当前交接

- 当前实现检查点：S7 本地工程完成后待提交；生产状态仍为 `BLOCKED`。
- 唯一公共入口：`commands/legal-harness.md` → `ApplicationService`。
- 唯一运行 Core：同一 SQLite 事务控制 MatterStore/ActivityStore；CAS 保存不可变 artifact。
- 运行身份：5 个 RoleContract / 5 个 Agent 文件；无公共 Skill；真实独立 child session 仍须目标 WorkBuddy 验证。
- 法律数据：外部 KnowledgeProvider 不可用时闭锁，不以仓内 reference 兜底。
- 人工资产：正式说明书 `pending_user_authorship`；十类真实 DOCX 模板和表达语料尚缺。
- 终局：三 QC、DefectRegistry、content-control Word、真实视觉 receipt 和原子 terminal。
- 发布：Git object deterministic ZIP、Ed25519 包外 envelope、SBOM/NOTICE/provenance、signed installer、anti-downgrade ledger。
- 激活：`rules/production-gates.yaml` 的 G-1、WB-0～WB-10、G0～G9 均禁止 skip；当前全部不得折算为 PASS。
- 禁止：自动自进化、旧 decoder/v1、general-purpose 冒充、手改宿主 registry、旧架构 fallback、push、JC、DSH。

S0–S10 本地施工已完成。下一执行面不是继续改代码，而是由对应 owner 补齐
`rules/current-readiness.json` 所列外部证据；全部 44 份 PRE/LIVE 报告签名通过后状态才可到
`ACTIVATION_READY`，用户另行签发绑定最终 envelope hash 的授权后才能激活。
