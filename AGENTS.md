# Legal Harness 项目规则

## 当前运行面

- `/legal-harness:legal-harness` 是唯一用户 Command。
- `commands/legal-harness.md` 是唯一公共入口说明；`tools/workflow-tools/harness/public_entry.py` 是唯一机械入口。
- 主会话只启动 Harness、转交票据、接收结果和终局，不执行法律节点，不启动中间编排 Agent。
- `agents/` 物理上只允许五个生产身份：`case-conductor`、`intake-evidence-agent`、`legal-research-agent`、`drafting-agent`、`adversarial-review-agent`。五个身份是按需调用的最大能力池，不是固定流水线：每个 task 只有一个终局所有者，运行图由六个能力缺口（need_fact/law/strategy/draft/review/document_check）组成最小 DAG；风险只决定独立复核、人工授权和正式化门禁，不直接决定 Agent 数量。`FAST_DELIVERY` 复用仍有效的事实、法源和策略成果，只执行本次终局缺失的能力；通过 QC 且 basis 未变的产物按 reuse basis 复用，basis 变化只失效受影响范围。
- `decision_brief`（评审提纲、策略摘要、庭审重点等非正式决策稿）的终局所有者固定为 `case-conductor`，默认不启动 drafting 和 document check；完整内部分析留在内部底稿，用户正文只呈现改变判断、行动、风险和需用户决定的内容，正常通过检查保持静默。交付冗余、关键结论淹没与附录泄漏由现有 QC 平面的反冗余 defect 处理，不新增第四 QC 平面。
- 动态节点必须由 Host broker 派给对应真实插件 Agent，并绑定独立 child session、NodeTicket、RoleContract、结果和 transcript。通用 Agent、Python 子进程或单会话换角色不算完成。
- 宿主证据不足时返回 `CLOSED_BLOCK/no_qualified_workbuddy_host` 或 `BLOCK/no_real_agent_runtime`，不得伪造 dispatch、PASS、HostEvidence 或生产完成。

## Core 与状态

- `ApplicationService + MatterStore + CAS` 是唯一运行状态权威。
- 旧 state/runlog/evolution writer、旧 taxonomy/routing/registry、practice、experience、persona 和 loopguard 已终局退出，不得恢复兼容 reader、旁路或第二状态库。
- Agent result 不得提交 `PASS / HostEvidence / FIXED / active`；Core 计算状态和终局。
- 初始任务与新发现任务在用户决定前均为 `proposed_task`。
- attempt 上限、无进展停止和截止预留由 Core 机械执行，Agent 不得覆盖。
- 外置权威根为 `LH_LEGAL_STATE_ROOT`，默认 `~/.workbuddy/state/legal-harness`。安装、更新、卸载不得删除该根。

## 人工说明书

- `rules/manual-routing.yaml` 是唯一说明书路由，只表达四层业务结构、五个 L3 业务层、L4 具体事项和条件附册；不得含客户、matter、node、agent、consumer 或法律结论维度。
- 正式内容是当前 Git commit 与生产包中的 `manuals/**` 自然语言 Markdown；经内容门、测试、提交、打包和更新后直接生效。正文不得带 frontmatter、机器 ID、hash、status、Agent/Node/Provider/Tool/Gate 字段，不得保存法律正文或未经当前查询核验的效力结论。
- 五个 Agent 共享 `search_manuals` 与 `read_manual_section`。搜索必须有明确预算；结果必须用路径、文档 hash、标题、字节范围和节 hash 回读原文，摘要不能替代正文。
- 正式说明书缺失时返回 `CLOSED_BLOCK/manuals_missing`；路径、内容、索引或 locator hash 漂移时关闭拒绝，不得回退旧资产。
- 说明书不设 draft、候选确认账本或独立启用开关；修改正文后必须重新验证、提交、打包和更新。
- 新增、修改或并入说明书前，先读 `docs/merge-sop.md` 与 `docs/reference-protocol.md`。

## Provider 与法律知识

- 材料、知识、金额和法定期限只走闭字段 provider receipt，并由 MatterStore 接受。
- 法律正文、案例规则、版本和效力状态由外部 KnowledgeProvider 固定快照维护；本仓只维护办案方法和运行机制。
- 外部知识库、OCR/parser、节假日 provider 或真实模板不可用时写 `open_gaps`，不得以内置法条、固定期限、旧摘要或 fixture 兜底。
- 事实、法律规则、司法实践、监管口径、学理观点和基于材料的推论必须分层表达；默认中国内地法律语境，优先核验福建高院、漳州中院相关实践。

## Observer 与人工治理

- Core 只记录闭字段、脱敏、枚举化 ObservationEvent；不得记录客户身份、材料正文、transcript、说明书正文或法律 gold。
- Observer 只读 Core 导出并输出人话建议，状态固定 `PENDING_USER_DECISION`；不得修改仓库、参数、路由、Prompt、Schema、Agent、QC、说明书、Git 或启用状态。
- 唯一闭环：运行观测 → 人话建议 → 用户决定 → 工程 Agent 施工 → 独立验证 → 用户另行决定启用。
- 用户接受建议只允许进入工程评估，不等于自动修改或启用。
- 发布后退化只允许停止新任务或人工接管；禁止自动调参、修复、提交、发布、回滚或恢复旧架构。
- 公共入口每次只读验证已退役 WorkBuddy automation 不再有效；拒绝证据写 MatterStore，不建独立 rejection 文件。

## QC 与终局文书

- `MatterStore` 中的 DefectRegistry 是唯一缺陷权威。Agent 只能提交 `OPEN`；Core 依次执行 `IN_REPAIR / FIXED`，FIXED 必须绑定新 CAS artifact 与证据。只有 NOTE 可凭宿主签封决定进入 `ACCEPTED_GAP`，hard defect 不得洗白。
- 五类法律输出（含 `decision_brief`）由 `rules/qc-policy.json` 控制；`decision_brief` 走 runtime_integrity 与 substance_qc 两平面，不进入正式文档链；formal document 必须取得三 QC PASS。任何未决缺陷、材料/法源/期限关键缺口或模板失败均阻断终局。
- 仓库不保存正式模板、Markdown 模板库或个人表达画像。`rules/document-types.json` 只保存十类文书与四类表达组的静态分类；真实 DOCX、表达语料、说明书回执和用户授权均须外置并在每次 prepare/commit 动态复验，缺失或 hash 漂移即关闭阻断。
- Word 只允许在 hash-bound content control 内生成段落、run、列表和表格行；content control 外结构、style、numbering、section、header/footer、隐私、外链、placeholder、source/output/hash/HMAC 或 Word/WPS 视觉检查任一失败即关闭阻断。

## 工程纪律

- 先读 `docs/CHANGELOG.md` 当前索引和近期记录；只有涉及旧决策或历史根因时才按索引读 `docs/changelog-archive/`。
- 外科手术式修改；不做无关重构。根因修复，不留无 owner 半成品。
- 不修改锁文件和 `.env`，除非用户明确授权。
- 改动后先跑 `verify.ps1 -Targeted`，提交前跑 `verify.ps1 -Full`。环境自检用 `verify.ps1 -CheckEnv`。
- 每波完成后更新 `docs/CHANGELOG.md` 并本地提交；不默认 push，不使用 hard reset。
- `AGENTS.md`、公共入口、五身份、`manuals/**`、路由、合同、verifier、测试、Git 历史和凭证是受保护面；只能由用户决定后工程 Agent 施工。测试通过不等于启用。
- 法律交付优先先有 `.md`；正式文书按任务要求交付 `.docx`，计算交付 `.xlsx`，金额精确到分并保留公式依据。

## 发布与激活

- 唯一 production builder 从固定 Git commit/tree blob 读取 `rules/package-allowlist.json`，生成 canonical ZIP、manifest、SHA256SUMS、SBOM、NOTICE 和 provenance；私钥不得进入仓库或包。
- 包外 Ed25519 release envelope 必须绑定 package、commit/tree、release epoch、previous envelope、state schema、gate registry 和 key ID；旧合法 epoch 也必须被 install ledger 拒绝。
- 安装、卸载和 commit 只接受外部 host-sealed 单次授权。禁止手改 WorkBuddy registry；正式 marketplace CLI 与 Windows SCM broker service 未经目标 build/隔离 VM 实测时保持 `CLOSED_BLOCK`。
- G-1、WB-0～WB-10、G0～G9 在 PRE/LIVE 共需 44 份签名报告，全部 `skip_allowed=false`。报告全绿但没有绑定最终 envelope hash 的用户授权时最多是 `ACTIVATION_READY`。
- 当前权威状态为 `rules/current-readiness.json` 的 `BLOCKED`；合同测试中的激活回执不构成生产激活证据。

## 材料与期限

- 材料多时先做清单、时间线、主体关系、证据目录、争点表或处理路径，不直接泛泛总结。
- 事实主张尽量绑定具体证据位置；页码不明时用占位符，禁止猜测。
- 出现起诉状副本、应诉通知书、举证通知书、判决书、裁定书、保全裁定或执行裁定时，主动提示起算点、期限和再次核验要求。
- 原始案卷、已签署合同和历史归档不得不可逆修改。

## 白名单工具请求

费用/期限计算、OCR、格式转换、结构与完整性检查、引用/脱敏检查、材料或证据清单、PDF/DOCX 基础解析、模板套版、编码修复和表格字段映射可走 provider 工具面，但不得直接输出法律结论。事实判断、法律取舍、研究、起草、审查或风险判断必须回到 Harness 主链。
