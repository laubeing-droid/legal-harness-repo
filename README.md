# Legal Harness

WorkBuddy 法律办案插件。唯一用户入口：`/legal-harness:legal-harness`；唯一机械入口：`tools/workflow-tools/harness/public_entry.py`。

> 当前源码已进入 `master`，但能力仅完成工程闭合。本机直连形态（SPLIT-LOCAL-3）不再设
> 激活/签章/密钥总闸；机器可用性以本仓验证脚本与测试为准，不得视为已发布、已安装或已启用。

## 当前架构

```text
Command / 主会话
  -> ApplicationService + MatterStore/CAS（唯一状态权威）
  -> 动态问题图
  -> LegalHarnessHostBroker
  -> 5 个独立 WorkBuddy Agent
  -> runtime_integrity / substance_qc / document_check
```

五个固定身份：`case-conductor`、`intake-evidence-agent`、`legal-research-agent`、`drafting-agent`、`adversarial-review-agent`。合格宿主在场时节点以独立子会话执行并带回结构校验的事件链；宿主不在场时运行如实记录为 `main_session` 执行模式，事件完整性按 dispatch/票据/时间窗绑定校验，不以内联角色或伪造回执冒充子会话。

## 人工说明书

- 唯一路由：`rules/manual-routing.yaml`。
- 正式内容：当前 Git commit 与生产包中的 `manuals/**` 自然语言 Markdown。
- 共用工具：`search_manuals`、`read_manual_section`；搜索结果必须按路径、文档哈希、标题、字节范围、节哈希回读原文。
- 说明书经内容门、测试、提交、打包和更新后直接生效；不设 draft、确认账本或二次启用。
- 旧 `skills/practice`、taxonomy、experience、persona、routing、registry 和自动 evolution 已退出运行面。

## Provider

材料、法律知识、金额和法定期限均走闭字段 provider receipt。外部知识库、OCR、节假日源或真实模板不可用时登记 `open_gaps`，不使用内置法条、固定期限或旧摘要兜底。

## Observer

Core 只记录脱敏枚举 ObservationEvent。外置 Observer 只能把已导出的事件转成人话建议，状态固定为 `PENDING_USER_DECISION`；用户接受建议也不自动修改或启用任何行为。

## QC 与 Word

- Defect 只有 `OPEN / IN_REPAIR / FIXED / ACCEPTED_GAP`；Agent 只能开单，Core 才能返工或凭新 CAS 证据修复，hard defect 禁止接受缺口。
- 五类法律输出（含 `decision_brief`）均经 `runtime_integrity / substance_qc`；`decision_brief` 不进入正式文档链，正式文书另经 `document_check`。交付冗余与关键结论淹没由反冗余 defect 在现有 QC 平面处理。
- 正式 DOCX 优先使用用户提供的 hash-bound 模板；无模板时如实回退默认样式（`style_source` 标注），终局前对实际交付文件做正文/表格/页眉页脚/文本框/批注/修订/隐藏残留/占位符/禁值检查。
- 十类文书类型与四类表达分组内置；用户模板按 `LH_WORD_TEMPLATE_ROOT` 可选接入，缺项只影响版式不影响终局。

## 统一 v3 架构（runtime 无关化 + 脱敏出域硬门 + v2.3 行为）

```text
Core src/legal_harness（ApplicationService + MatterStore/CAS 唯一状态权威；
  orchestration: GraphCompiler/CapabilityResolver/ReuseBasis/ManualBundle；
  runtime: LHRP-1 RuntimeDispatchService/RuntimeEvidenceImporter；
  sanitization: 信任根/注册链/binding；delivery: DeliveryProjection）
  → Runtime Adapter Port（LHRP-1）
  → legal_harness_adapters/{mock_v1, workbuddy_v1}（统一 Conformance）
  → targets/workbuddy（组合 + 1 Command / 5 Agents / 0 Skills）
```

- 脱敏材料必须经签名 SanitizedBundle 注册链进入 CAS（SANITIZED_SOURCE），
  raw ingest 为 UNSANITIZED_LOCAL_ONLY，出域前由 RuntimeDispatchService 硬门按
  requirement profile 校验 provenance，legacy shim 不可绕过。
- decision_brief 由 case-conductor 终局负责，最小 DAG 按六个能力缺口按需编译；
  正式文书链保持 legacy parity 不变。
- 通用入口：`python -m legal_harness`；WorkBuddy 机械入口为 thin wrapper。

## 文档导航

- [用户手册](docs/USER-MANUAL.md)：入口、五个 Agent、输入边界与阻断条件。
- [安装指南](docs/installation-guide.md)：安装、升级、回滚和外部授权边界。
- [Unified v3 状态](docs/upgrades/20260828-unified-v3-status.md)：U0–U12 本地工程状态与外部阻断。
- [文档索引](docs/INDEX.md)：架构、协议、维护和历史证据的完整阅读入口。

## 本地验证（最快开始）

前提为 Windows PowerShell、Python 3.12+，并按 `requirements.txt` 的 hash 锁安装依赖。
先检查环境，再执行对应门禁；成功结果为 `blocking failures: 0`，但不会改变生产 `BLOCKED` 状态。

```powershell
python -m pip install --require-hashes -r requirements.txt
.\verify.ps1 -CheckEnv
.\verify.ps1 -Targeted
.\verify.ps1 -Full
python -B tools/verify/verify-skill-asset-traceability.py
```

当前 S0–S8 本地施工面已闭合；激活/签章/密钥总闸已按 SPLIT-LOCAL-3 拆除，回执与决策
改为内容哈希（sha256）绑定。外部依赖（真实宿主、JC 法源计算、独立验收）按实际交付补齐。

## 安装边界

发行工具从固定 Git commit 的干净树按 `rules/package-allowlist.json` 构建确定性 ZIP
（manifest + SHA256SUMS，可复现、无签名 envelope）；安装为普通本机安装（pip 安装核心 +
复制插件文件），卸载不删除外置案件状态与个人包。详见 `docs/installation-guide.md`。

许可证：MIT。
