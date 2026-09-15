# ROOT07 数学仓契约绑定（legal-math-modeling 消费端）

日期：2026-09-14。基线 `a679aaf6`，落地面 `fad5a29c` + `0a681763` + `bda4c3cb`。本记录只写实际落地的差量与已验证行为；未闭合的外部义务照实列出。

本页回答一个问题：legal-math-modeling 数学仓的出口契约如何进入 Harness，哪些环节按哪些形式命题核验，证据在哪里，边界是什么。

## 绑定对象：固定 ref 的数学仓 subject

- 数学仓 `laubeing-droid/legal-math-modeling` full-release subject（run `34797682659`，MATH_BUILD_COMPLETE）：
  commit `5084f25e69ae27332404dc9f341a61d46ef0fc53`、tree `184a766a2d22b1c4be31bb119e4b82b76f0be540`、
  lean-toolchain sha256 `54727eec…`（`proofs/lean/juris_lean/lean-toolchain`）、lake-manifest sha256 `7230ea7e…`（`proofs/lean/juris_lean/lake-manifest.json`）。
- 四要素常量钉在 `src/legal_harness/integrations/lmm/lmm_source.py`；解析顺序为环境变量
  `LH_MATH_MODELING_ROOT`（本机/CI 检出）→ 公开远仓克隆缓存钉同一 commit。subject 从检出本身
  重新验证（HEAD/tree/两文件哈希），任一不符即硬错误，不降级为警告。
- 数学仓的 `work/full-math/FINAL/*.json` 未提交（该仓 gitignore），因此 CI 只验证 subject 指纹；
  本机检出额外把契约文件字节指纹（EXPORT_CONTRACT `b1e386cb…`、MATH_COMPLETION `4405301a…`）
  记入集成证据，并与钉定常量比对一致。
- 数学仓零改动：本轮只读消费，不改其语义、契约或 BINDINGS。

## 已落地：`src/legal_harness/integrations/lmm/`

每个公开对象在 docstring 标注其镜像的 Lean 定理（`JurisLean.FullMath`）。镜像与形式命题的绑定
关系是**测试**，不是内核证明——数学仓自己的证据口径即"Lean 内核证明声明契约 + 参考测试，
非 CPython 的内核证明"。

### lmm_contracts.py — 契约镜像（纯 stdlib）

- `MathIdentity` 四要素指纹 + `cache_key`/`fingerprint`；`cache_hit`、`IdentityBoundCache`：
  换 identity 咨询缓存即 `IdentityInvalidated`，陈旧条目永不返回（B07 `version_change_invalidates`、
  `cache_hit_only_same_version`）。
- `Obs(id, value)`（`Fraction`，永不走 float）、`dedup`（首见接受）、`EvidenceLedger`：
  同 id 重复记 `DUPLICATE_NOT_APPLIED`、冲突记 `CONFLICT_NOT_OVERWRITTEN`、
  `total_excluding`/`derived_feature_excluding` 保证排除后派生聚合无残留
  （P04 `dedup_no_double_update`、`dedup_conflict_not_overwrite`、`exclusion_no_langer_top`）。
- `Gate`/`terminal`/`terminal_effect`：任一门 false 即无终局效果；`Finding` 四构造器分离，
  `as_court_judgment` 恒抛错（B02 `no_terminal_when_incomplete`、`opinion_not_judgment`）；
  `adverse_of`：未证完成态声明不利效果，未完成态声明 nothing（`unproven_declares_adverse`）。
- `run_chain` 只产 `conditional(assumptionId, policy)`，courtAct 构造器不可达
  （C05 `chain_carries_ids`、`chain_generates_no_court`、`policy_is_the_only_domain_input`）。
- 字节语法：`quoteByte='"'`/`escapeByte='\\'`、`render_l`/`parse_l`/`is_plain`、
  `parse_render_roundtrip`（`root_DOCUMENT_DELIVERY`）；键值文档 `doc_get`/`doc_put`/`erase_key`
  与透镜律（`docPut_docPut`、`eraseKey_idem`、`eraseKey_docPut`、`observer_outside_closure`）、
  `unique_keys`/`reject_duplicate_key`。

### lmm_custody.py — 托管

- 工件按 artifact id 追加式接收：同字节重收为 no-op，同 id 异字节拒绝（更正走新 id）；
  记录携带 math identity 指纹。转发前比对当前 subject，不符抛 `CustodyStale`（B07）。
- 证据增量经 `EvidenceLedger`；subject 重绑定时缓存清空并记录失效事件。
- 状态持久化在 `custody.json` + 复用既有 CAS（内容寻址、哈希校验）。

### lmm_revision.py — CAS 任务修订

- `TaskRevision.revise()`：门不全 → `PENDING`、`terminal_effect: null`；门全且未证完成 →
  终局记录带 `declared_adverse_effect` 与 `adverse_semantics: declared_effect_not_historical_negation`；
  条件裁决必须携带 assumption id 且不得出现 courtAct，违者拒绝。
- `forbid_opinion_to_judgment`：任何构造器转换尝试恒抛错。

### lmm_document.py — DOCX 定稿与并发收敛

- 内容级检查 `check_document_delivery`：逐段判 Plain——语法内段 `parse_render_roundtrip`
  核验通过记 `FORMAL_VERIFIED_BYTE_GRAMMAR_ONLY`；含引号/反斜杠的段记 `UNFORMALIZED_DELIVERY`
  并在 DOCX 中加未形式化交付声明。整体状态取最弱（任一段超语法即 UNFORMALIZED_DELIVERY）。
- 透镜律逐条核查；`_protected_observer` 演示受保护观察者对被擦除键不可见。
- 并发定稿 `converge_revisions`：同工件并发修订按唯一键收敛，重复键拒绝（首定稿胜出），
  结果与"声明顺序的同规则串行执行"逐项相等（列表级对账），收敛文档必须 unique keys。
- 真实 DOCX 走既有 `word_template.apply_default_style` + `final_document_check`（真实 OOXML
  解析、占位/隐藏/批注/修订/禁值检查）；渲染器拒绝 courtAct。
- 诚实边界：验证范围只有引号段字节语法与键值透镜律；自由中文正文与 Word 视觉语义是
  未形式化交付，不因本改造获得形式验证地位。

### lmm_e2e.py + tools/release/lmm_integration_evidence.py — 证据

`run_integration_chain` 一次跑完 托管 → CAS 修订 → DOCX 定稿 → 交付回执，产出
`lmm-integration-evidence/1` 证据 JSON：双方 commit、数学 run id、subject 指纹、契约文件指纹
（本地存在时）、逐环节结果与镜像定理名、诚实边界清单。E01 真实数据、法源真实审核、外部事实
真值单列于 `not_closed_by_this_integration`，不由本集成关闭。

## CI 与测试

- 新 workflow `.github/workflows/lmm-integration.yml`：检出数学仓@`5084f25e`（fetch-depth 0）→
  离线套件 → 真跨仓链路 → 证据 JSON 内容断言并全文进 run log；artifact 上传因账号存储配额
  降级为 `continue-on-error` 尽力而为（验收记录是日志内证据，不是上传物）。
- `core-portability.yml` 增 LMM 离线套件段；`verify.ps1` `$Tests` 追加三个 lmm 测试模块。
- 测试：`tests/test_lmm_contracts.py`（逐定理性质测试）、`tests/test_lmm_source.py`
  （钉定常量 + 拒绝不符检出；真跨仓层无 `LH_MATH_MODELING_ROOT` 时显式 skip）、
  `tests/test_lmm_e2e.py`（离线链路 + 真跨仓链路双层）。

### 同轮 CI 存量修复（非 ROOT07 引入；上次全绿为 2026-08-22）

- `verify.yml`、`unified-v3.yml` supply-chain checkout 加 `fetch-depth: 0`
  （`baseline_commit_unavailable`：浅克隆读不到 breaking 基线）。
- `.gitattributes` 补 `src/legal_harness/contracts/generated_contracts.py text eol=lf`
  （Windows 检出 CRLF 与生成器 LF 字节不一致 → `generated_output_drift`/`role_contract_trace_drift`）。
- `tests/helpers/retirement_fixture.py`：u2 CLI 子进程与 s4 进程内 `public_service` 改注入空
  fixture WorkBuddy DB + 显式 policy env，不再依赖开发者机器 `~/.workbuddy`（生产行为未改）。
- fitz（PyMuPDF，不在 requirements.lock）依赖的 s4 PDF 测试与 `test_e2e_local_chain` 加
  `skipUnless` 诚实门控：装了该依赖的机器照常实跑。

## 验收

- 本地（`LH_MATH_MODELING_ROOT` 指向本机数学仓检出）：38/38 lmm 测试通过（含真跨仓链路），
  `verify.ps1 -Full` 全绿（383 tests）。`work/harness-integration/integration-evidence.json`
  已产出（gitignore，不入库）。
- CI（`bda4c3cb`）四 workflow 全绿：Verify `34870213126`、Core Portability `34870213165`、
  Unified v3 `34870213150`、**LMM Integration `34870213120`**。LMM job 在 CI 检出的数学仓上
  验证 subject 四要素后跑通全链，证据 JSON 全文在 run log。

## 边界与未闭合（照实）

- 本集成不关闭任何外部义务：E01 真实数据验证、法源真实审核、外部事实真值、无限制自然语言
  契合度维持单列未关闭（`PRESERVED_NOT_CLOSED_BY_MATH`）。
- 镜像测试不是 CPython 的内核证明；受支持语法之外的任何内容一律 `UNFORMALIZED_DELIVERY`。
- 数学仓契约文件本体未提交（gitignore），CI 只能钉 subject 指纹；数学仓后续升级时按同一机制
  换钉新 subject（只改 `lmm_source.py` 常量并重跑）。
- artifact 上传受账号存储配额限制；验收记录以 run log 内证据为准。
