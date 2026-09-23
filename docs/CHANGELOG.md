# Changelog

## 当前索引

- 当前事实入口：本文件。
- 2026-09-23：B05 案件核对快照账落地（02 卡 §02-4）：MatterStore schema v11→v12 增量新表 `law_check_snapshots`，新增两个 harness 公开方法 `save_law_check_snapshot`/`read_law_check_snapshot`——CommandKey 幂等（同键同内容重放同快照、同键异内容拒绝）、revision 只追加不覆盖、旧版本永远可回读、跨案件引用一律 `scope_mismatch`、机器快照 `reviewDecisionRef` 恒空、读回三态 `current/stale/unknown` 只报账本可证明的来源状态；字段定义取自主仓 plan-v4.2 运行草案，桥注册与 B03 发布门仍未实现（见下方该日记录）。
- 2026-09-23：3A freshness 裁决落账（草案 A1）：主仓草案补"查无在账记录→unknown"
  语义（主仓 `jusbench-repo` 提交 `bfafaf6`），本仓实现、测试零改动（见下方该日记录）。
- 2026-09-19：0b 步骤与 §3.2 账本机制基线（补记）：HarnessUnits 真持久化、schema v11
  增量迁移（`object_revisions`/`object_dependencies` + `command_tx` 原子提交）、C13
  引用标签门、`seed_dispatch_run` 桥播种与 wheel 修复——该波当时未入账，B05 构建于其上
  （见下方该日记录）。
- 2026-09-17：JusBench v3 数学下游定向修复（H-01～H-06 + B-01）：`render_delivery_docx` 显式 segment→ruling 配对（zip 静默截短改类型化拒绝）、受保护字段按字段身份投影到真实导出、`segment_sha256_prefix` 伪哈希改真 SHA-256 并撤正文预览（schema v2 + 旧 witness 只读识别）、`load_final_contracts` 四态证据（missing/mismatch/verified + 检出固定源 HEAD blob 验证/工作树脏态记录 + 产品内最小合同资产离线解析 + run 35124268367 同主体证据单列登记）、H-05 纯检查接入唯一主链（MatterStore 修订点 P04 聚合 + FinalizationService prepare/commit 检查-交付摘要绑定，不建第二权威）、H-06 双进程真并发定稿/选择竞争与 rename 后崩溃恢复（三个真实竞争窗口修为类型化拒绝：rename FileNotFoundError/PermissionError、staging 消失、迟到者回滚他人已交付文件）（见下方该日记录）。
- 2026-09-14：ROOT07 数学仓契约绑定落地：legal-math-modeling 固定 ref（`5084f25e`，run `34797682659`）接入托管/CAS任务修订/DOCX定稿/并发定稿（`integrations/lmm/` 契约镜像），CI 四 workflow 全绿 + LMM Integration 真跨仓链路通过；同轮修复四类存量 CI 故障（浅克隆基线、生成物 CRLF 漂移、托管守卫测试宿主依赖、fitz 缺依赖）（见下方该日记录）。
- 2026-09-11：Route-1 业务根消费侧落地：CI 历史基线修复、MatterStore schema v10（v9 增量迁移保留旧数据）、I0 宿主保管/选择指针/原子业务终局、类型化 I0 输入、知识包版本不可变+整记录快照+退休 overlay、JC 业务能力协商与 verify-only、双文件交付链、业务结果投影、BUSINESS 复用域、版本元组报告（见下方该日记录）。
- 2026-09-09：SPLIT-LOCAL-3 阶段 B 收口：拆除激活/签章/密钥总闸，回执全面内容哈希化，合同目录与验证/发行工具同步（见下方该日记录）。
- 2026-09-06：v2.3 升级方案 V23-0～V23-8 全波次本地收口（见下方该日记录）。
- 2026-09-06：D 线去重精简十波收口，总净减 5,087 行（见下方该日记录）。
- 2026-08-29：unified v3 U0–U12 本地工程闭合（见下方该日记录）。
- 当前生产状态：本机直连形态（SPLIT-LOCAL-3）无激活/readiness 总闸；机器可用性以本仓验证脚本与测试为准，外部依赖（真实宿主、JC 法源计算）按实际交付补齐。
- 当前代码状态：激活/部署/事故/执行四道闸与全部自建密钥已拆除；真实宿主、外部 provider 交付仍按 open_gaps 如实记录。
- 唯一公共入口：`/legal-harness:legal-harness`，机械入口为 `tools/workflow-tools/harness/public_entry.py`。
- WorkBuddy 暴露面：1 Command / 5 Agents / 0 Skills；内部模块不作为公共路由。
- 运行模式：`FULL_CASE`、`TARGETED_ISSUE`、`FAST_DELIVERY`、`RECOVER_RUN`。
- 当前权威：合同目录、五份 RoleContract、MatterStore/CAS 和 exact package allowlist（确定性普通打包，无签名 envelope）。
- 当前说明书：固定旧快照 938 份来源已闭合为 896 项重写、42 项排除和 66 篇 `manuals/**` 生产正文；Git/package 正文直接生效，不存在确认 ledger 或待审稿状态。
- 唯一保留的历史材料台账：`docs/changelog-archive/external-material-source-ledger-pre-s5.jsonl`；仅用于来源追溯，不是现行运行权威。


## 2026-09-23 — B05 案件核对快照账（harness.save/read_law_check_snapshot）

- schema v11→v12：增量新表 `law_check_snapshots(matter_id,snapshot_id,revision,snapshot_sha256,snapshot_json,created_at)`，主键 `(matter_id,snapshot_id,revision)` 让旧版本无法被覆盖；`snapshot_json` 存提交原文的规范 JSON、`snapshot_sha256` 供读回复核。`MigrationTests` 断言 v9 根升到 `12` 且新表在旧根落地（不只新根），`verify-harness.py`/`verify-s6-qc-finalization.py` 钉值同步 11→12，前者建表探针增列该表。
- 写：入参照主仓 `plan-v4.2-runtime-contracts.json` 的 `SaveLawCheckRequest{scope,key,snapshot}`（该草案是字段唯一定义，本仓不重定义）。幂等属于 CommandKey——同 `requestId`+同内容经 `command_receipts` 重放原结果（同 `snapshotRef`、不增行），同 `requestId`+异内容 `idempotency_conflict`；幂等命令载荷携带快照摘要，"内容"真实参与键判定。revision 只追加（链 `MAX+1`），`expectedRevision` 给了就必须等于链头否则 `revision_conflict`；无 UPDATE/DELETE 路径；`supersedesSnapshotRef` 指向不存在的本案版本即 `ref_not_found`。快照身份由账本给出（`{matterId}-snapshot`/`{matterId}-receipt`，Ref `digest` 返回 null 与草案示例一致），并登记 `object_revisions` 复用既有版本对象模式。
- 铁律：`scope.kind` 非 matter、案件不存在、正文 `matterId` 与 scope 不符、任一 case-owned 引用指向他案 → `scope_mismatch`（读侧在查询前按引用声明的 `matterId` 拒绝，不用"查不到"掩盖跨案）；`owner=harness` 的 Ref 缺 `matterId` → `law_check_ref_scope_missing`。机器快照 `reviewDecisionRef` 非空即 `law_check_review_decision_machine_snapshot`，账本行与读回恒 `null`，`outputLabel` 固定 `候选/待律师核验`、`overallStatus` 只允许 `candidate`/`pending_legal_review`——人工复核仍走既有 `record_human_decision` 权威。快照/assessment/condition/legalBasis/Ref 逐层闭字段校验，未定义字段与越界枚举不得入账。
- 读：不传 Ref 取链最新、传 Ref 取历史，同形返回 `{snapshotRef,snapshot,freshness}`；正文哈希漂移 → `law_check_snapshot_digest_drift`，本案无快照 → `law_check_snapshot_not_found`。`freshness` 只报账本可证明的来源状态、绝不按日期猜：被更高版本取代、或 case-owned 来源**在本案**已前进/离开 `active` → `stale`；case-owned 来源在本案查无记录 → `unknown`；链头且可核来源一致 → `current`。来源是否前进一律按 `matter_id` 查 `case_facts`/`case_issues`/`procedure_events` 的 `MAX(revision)`，不读全局键的 `object_revisions.revision`。外部 provider 归属的规则版本效力不由本仓掌握，故不证实也不证伪。
- 公共面与测试：`HARNESS_PROVIDER_METHODS` 显式绑定两个新方法名（闭 dict 不变，未知名仍 `MethodNotWhitelisted`）；`LawCheckSnapshotTests` 13 项真 store 合成用例覆盖两案件×两法律版本全流程（含重启回读与两案互不可见）、重放同快照、同键换内容拒绝、revision 竞争、跨案读写、复核字段恒空、三态 freshness、字段合同逐项拒绝、悬空 supersedes、注册表绑定；盲审后补三条回归：跨案同名 object_id 不得洗白已前进的来源、超长 version 与枚举位非字符串必须类型化拒绝、被手工改形的存储行报类型错误而非崩，其中"引用谎称本案"一条按 `id`/`matterId` 反向组合写——删掉读 SQL 的 matter 过滤即失败。
- 独立盲审后补的缺陷修（同轮）：① 上面那条来源判定——原实现读 `object_revisions`，而该表按 object_id 全局唯一、两案同名事实互相冲刷 revision，实测能把本案已前进到 v9 的来源被后写案件洗回 `current`（假最新，最坏方向）；`object_revisions` 降为只取 `state` 且须 `matter_id` 匹配，残留偏差只会多报过期。② 契约合法但超 18 位的 `version` 原抛未类型化 `OverflowError`、枚举位塞 list/dict 原抛 `TypeError`，现统一类型化拒绝。③ 读侧 `snapshotRef` 增 `owner==harness` 前置拒绝（`law_check_ref_owner_invalid`）并对存储行做结构复核（`law_check_snapshot_row_invalid`，不再 `KeyError`）。④ `provider_registry` 文档字符串删除"121 方法"计数声明：方法清单与计数的登记权在 01/总控，本仓不钉数字。
- 与草案示例的已知分歧（待 01/总控裁决）：忠实重放 `x-case-examples.synthetic-case-*` 时 `savedResult` 与 `readResult.snapshot` 逐字段一致，只有 `freshness` 本仓返回 `unknown`、示例写 `current`——该向量的 `factRefs` 指向任何账本都不存在的合成事实，按"证据缺失=UNKNOWN、fail-closed"通则不判最新；行为已在测试钉住。
- 受保护面边界：verifier 只动 schema 钉值（不改则门禁硬失败）；首提交往 `verify-harness.py` 建表探针加的 `law_check_snapshots` 属越界，已撤回。
- 边界如实：本仓不落草案 JSON Schema 资产，字段权威在主仓草案；`freshness` 不是法律适用性判断也不是法源效力结论；02 卡 §02-4 的 B03 发布消费门与 01 桥注册未实现，产品可调用前"案件法律核对"只联通到本仓账本；本轮未 push、未打包、未激活。详见 `docs/upgrades/20260923-b05-law-check-snapshot.md`。

## 2026-09-23 — 3A freshness 裁决落账（草案 A1，本仓零代码改动）

- 01/总控裁决选 A1：主仓 `plan-v4.2-runtime-contracts.json` 的 `x-state-rules.snapshot`
  补"case-owned reference absent from the in-ledger case record reports unknown,
  never current (fail-closed)"，同名 md §4.1 读回语义同步（主仓提交 `bfafaf6`，草案
  27 项结构测试绿）。本仓"查无记录报 unknown"即草案语义，实现与测试零改动；
  B05 记录中两处"待 01/总控裁决"就此关闭（见该文档后记）。

## 2026-09-19 — 0b 步骤与 §3.2 账本机制基线（事后补记：该波当时未入账，B05 即构建于此基线）

- `8163f323` 0b steps 1+8+9：HarnessUnits 真持久化（W05–W15f 事实/争点/程序事件/
  机器决定/工时）+ IFC-1 摄入 + 显式 provider registry。
- `b2291852` 0b steps 2/3/6：schema v11 增量迁移（§3.2.2，9→10→11 幂等已验）：
  `object_revisions`（object_id 全局键版本对象）与 `object_dependencies` 两表；
  `command_tx` 原子提交（§3.2.3，六组红绿）。
- `d9213c71` 0b steps 10–15：C13 引用标签门进 commit_formal；V4 lcr.jc-source-packet
  场景映射（assumptions 永不为 facts）等。
- `7a7bb344` `seed_dispatch_run` 公开桥播种（同链起步、就绪节点浮出）；create_matter
  对不存在目标的授权化（§0b.2）；propose_materials 外部 Ref 解析端口。
- `42a86e8f` wheel 组合内 `seed_dispatch_run` 阻塞修复：`_resources.py`（dev 仓 rules
  权威 + 打包快照回退），102 份 rules 随包并同步守卫。
- `b8da88f2` 并发/主链测试文件白名单登记（§1.3）+ pre-commit/pre-push 钩子 GIT_* 消毒。
- `6182d371` M2 渲染发现修复：save_answers fills 字节入 CAS（消除 dangling fillsRef）；
  render_template 的 object_revisions 行用冻结状态词表；C13 formal 扫描透镜改 w:p
  itertext 以覆盖 content control。
- 补记说明：本波落在 2026-09-17（lmm）与 2026-09-23（B05）两条记录之间，当时未写
  CHANGELOG；B05 的 schema v11→v12 与 freshness 判据均以此为基线。行为事实以各提交
  与代码为准。

## 2026-09-17 — JusBench v3 数学下游定向修复（H-01～H-06 + B-01）

- H-01（render_delivery_docx 不再 zip 截短）：新 `segment_assumptions` 参数声明 segment→ruling 显式配对（支持一对多与普通无条件工作段；未声明时按严格一对一计数校验，不符即 `delivery_shape_mismatch` 类型化拒绝）；未使用的 ruling、重复 assumption_id、未知配对均为类型化拒绝。断言改为实际 DOCX 读回：`tests/test_lmm_delivery.py` 覆盖 1:2、2:1、0:n、重复、引号/反斜杠、中文/Unicode、空段；`lmm_e2e` 演练链改为声明配对并对实际正文断言两段均在。
- H-02（受保护字段作用于真实导出）：`_export_projection` 按字段身份从 fills 投影中排除 protected_keys；仅当受保护值不被任何允许字段持有时才加入导出禁值扫描（同值普通字段保留）；用户 keyed_fields 与系统保留键（conditional_conclusions 等）冲突显式拒绝；真实 OOXML 全部件（正文/表格/页眉脚/自定义属性）经既有 final_document_check + 禁值扫描验证。
- H-03（伪哈希与审计预览）：`segment_sha256_prefix=segment[:24]` 正文切片改 `segment_sha256` 真 SHA-256；审计记录撤 `rendered` 正文预览；schema 升 `lmm-document-delivery/2`，`read_segment_witness` 只读识别旧 v1 witness（legacy=正文切片语义，不再新产生）；UNFORMALIZED_DELIVERY 等工程状态只留回执元数据，不再向正文注入调试免责声明。
- H-04（证据四态 + 离线资产 + B-01）：`load_final_contracts` 返回 `FinalContractEvidence`（evidence_missing/evidence_mismatch/evidence_verified，逐文件记录 status/subject/run/attempt/摘要；run/attempt 对照 REGISTERED_EVIDENCE 注册集而非单一常量）；`verify_subject` 改验 HEAD blob（固定源，免疫 autocrlf 检出行尾漂移——修复了 Windows 上真检出也 hash_mismatch 的既有缺陷），`worktree_file_status` 另记工作树脏态与盘上摘要；`resolve_subject` 新增产品内最小合同资产路径（`rules/math-subject-evidence.json`，加入 package allowlist）：无 env/无 cache 时离线解析、诚实记 `verification_basis=local_evidence_asset` 且不授 FINAL 契约层。B-01：run `35124268367`（attempt 1，success，artifact zip sha256 `d6b571a8…`）作为同主体补充证据单列登记（代码常量 + JSON 资产），run `34797682659` 原记录与原字节不动，无语义重钉。
- H-05（纯检查接入唯一主链）：新 `integrations/lmm/lmm_main_chain.py`——`check_claim_aggregation`（P04 去重/冲突/排除聚合约束，在 `MatterStore.apply_node_result_to_matter` 真实修订点对活 claims 表集合并同事务记闭字段 activity）、`check_formal_delivery`（真实 fills 工件的透镜律+逐段真摘要分类，入 preparation.json 新增 `document_delivery_check` 字段）、`verify_delivered_payloads`（commit 时对实际交付 DOCX 全部 w:p（含 sdt/表格）读回，检查过的载荷摘要必须全部在交付文件中——"检查A即交付B"绑定）。不建第二 custody/第二导出器；FinalizationService 原模板/默认样式/QC/原子终局保留；`_load_preparation` 兼容无新字段的旧 preparation。公共入口级 spy 测试（wraps 只观察不替换）证明 ApplicationService.accept_host_result/prepare_formal/commit_formal 真实到达检查并绑定真实工件；输入内容字节变化只使相关核验 STALE、无关节点不重跑（业务选择 revision CAS）。
- H-06（双进程真并发 + 崩溃恢复）：`tests/test_lmm_concurrency.py`（multiprocessing spawn；`_spawn_without_main_fixup` 规避 `-m unittest` 下 spawn 子进程重跑 runner 的既有不安全主模块问题）。选择指针 CAS：双进程同 base revision，一胜一 `business_selection_revision_conflict`，迟到者不得盖新版，live revision 重试串行成功，历史不可变——原机制未改。formal commit 竞争暴露三个真实竞争窗口并按最小修：rename 的 FileNotFoundError/PermissionError（Windows 文件占用）改类型化 `output_promoted_by_peer`/`output_promotion_in_progress`；`_load_preparation` 与 final check 的 staging 消失 TOCTOU 改类型化拒绝；回滚仅限本进程自 promotion 且 run 尚未 TERMINAL（迟到者不再回滚他人已交付文件），finalize 事务竞争 ValueError 包装为类型化 FinalizationError。rename 后 kill(70) 崩溃由既有恢复路径完成定稿，DB/CAS/文件摘要一致、唯一 terminal 行。
- 回归：verify.ps1 `$Tests` 增 `tests.test_lmm_delivery/main_chain/concurrency` 三模块；真数学检出（`.local/specifications/legal-math-modeling`@5084f25e）跨仓 subject/e2e 链路全绿。
- 边界如实：lmm_main_chain 的检查是聚合不变式/字节语法分类/检查-交付绑定，不把自然语言法律语义或 Word 视觉升格为已形式验证；资产登记是 CI 观察记录非运行时证明；H-06 修复只覆盖实测竞争窗口，未重设计原子机制。

## 2026-09-14 — ROOT07 数学仓契约绑定（legal-math-modeling 消费端）

- 固定 ref：数学仓 `laubeing-droid/legal-math-modeling` full-release subject（commit `5084f25e`、tree `184a766a`、lean-toolchain `54727eec…`、lake-manifest `7230ea7e…`，run `34797682659`）四要素钉定于 `lmm_source.py`；解析优先 `LH_MATH_MODELING_ROOT`，从检出本身验证 subject，不符即硬错误。数学仓零改动。
- `integrations/lmm/lmm_contracts.py`：B07 身份缓存（换 identity 即失效、陈旧条目永不返回）、P04 证据账本（同 id 不二更、冲突不覆盖、排除无残留）、B02 三道就绪门与构造器分离（lawyerOpinion/courtJudgment 永不互转、未证完成态声明不利效果）、C05 只产 conditional（courtAct 不可达）、DOCUMENT_DELIVERY 字节语法与透镜律（quote/escape 往返、docPut/eraseKey 幂等与交换、受保护观察者、UniqueKeys）。镜像与形式命题的绑定是测试，不是内核证明。
- `lmm_custody.py`：工件携带四要素指纹、追加式接收（同 id 异字节拒绝）、转发前比对 subject（不符抛 CustodyStale）；复用既有 CAS。
- `lmm_revision.py`：门不全 → PENDING 无终局效果；条件裁决必须携带 assumptionId 且拒绝 courtAct。
- `lmm_document.py`：逐段 Plain 判定——语法内段 `parse_render_roundtrip` 记 `FORMAL_VERIFIED_BYTE_GRAMMAR_ONLY`，超语法段记 `UNFORMALIZED_DELIVERY` 并在 DOCX 内加声明（整体状态取最弱）；并发修订按唯一键收敛（重复键拒绝、首定稿胜出、与声明顺序串行执行逐项相等）；真实 DOCX 走 `apply_default_style` + `final_document_check`；渲染器拒绝 courtAct。
- `lmm_e2e.py` + `tools/release/lmm_integration_evidence.py`：托管→CAS修订→DOCX定稿→交付回执一次跑通，证据 JSON（双方 commit、run id、subject/契约指纹、逐环节结果、诚实边界）。E01/法源审核/外部事实单列未关闭。
- CI：新 `lmm-integration.yml`（检出数学仓@`5084f25e` 真跨仓验证，证据 JSON 进 run log，artifact 上传因账号存储配额降级 continue-on-error）；core-portability 增 LMM 离线套件；verify.ps1 `$Tests` 追加三模块。CI（`bda4c3cb`）四 workflow 全绿：Verify `34870213126`、Core Portability `34870213165`、Unified v3 `34870213150`、LMM Integration `34870213120`。
- 同轮存量 CI 修复：verify.yml/unified-v3.yml checkout `fetch-depth: 0`（baseline_commit_unavailable）；`.gitattributes` 补 `src/legal_harness/contracts/generated_contracts.py text eol=lf`（generated_output_drift/role_contract_trace_drift）；`tests/helpers/retirement_fixture.py` 让 u2/s4 不再依赖宿主 `~/.workbuddy`（retired_automation_guard_violation，生产行为未改）；s4 PDF 与 e2e 本地链对 fitz（不在 requirements.lock）加 skipUnless 诚实门控。
- 边界如实：镜像测试不是 CPython 内核证明；受支持语法之外一律 UNFORMALIZED_DELIVERY；数学仓契约文件本体未提交（该仓 gitignore），CI 只钉 subject 指纹；artifact 上传受配额限制。详见 `docs/upgrades/20260914-root07-lmm-integration.md`。

## 2026-09-11 — Route-1 业务根消费侧落地（H00–H19）

- H00：core-portability checkout `fetch-depth: 0`；check_breaking 区分 `baseline_commit_unavailable`（浅克隆提示）与 `baseline_ref_unverifiable`；breaking 检查保留未绕过。本地对 `1dab9b18` 通过。
- H01/H11：MatterStore SCHEMA_VERSION 10，v9 增量迁移（IF NOT EXISTS 新表 + metadata 升版，旧案件/CAS/个人采用保留，v8 以下仍拒绝）；新增 business_input_snapshots / business_task_selection / business_run_links / business_delivery_checks 四表与 Core-only 方法面；选择指针乐观并发（expected_revision 不符即冲突）；业务终局单事务复核 revision+bindings，STALE 裁决在独立事务落库不被回滚吞掉；COMPLETED 不可改写、重复 finalize 幂等。
- H02：`business/inputs.py`——I0 七段闭合、20 维 Context 闭字段、有理数字符串强校验、world key 唯一双射、expected/checker/approval 字段结构化拒绝、严格 JSON（拒重复键/NaN）、编解码往返相等。
- H03/H04/H05：knowledge_packs 版本不可变（同版异内容拒绝）、`record_sha256` 整记录快照绑定、R2/R3 七轴规范化（delivery→protected_output，原字段与状态值透传，状态冲突保留）、退休 overlay（producer 限定、可回放、不删历史不解确认包）、search 默认 active 版本 + include_history 显式回看、candidates 导入不等于接线。
- H07：JCAdapter `business_capabilities()` 只认客户端自declared；`evaluate_business` 未声明能力抛 `JCBusinessUnsupported` 不剥字段重试；`verify_business_delivery` 零求值、只收固定文件名实际 bytes；业务-only 允许空规范查询。
- H08/H15：`business/projection.py` R/C/U 名称锁定、EXACT/INNER/OUTER/PENDING 分级文案、未决不冒充排除、区间端点不称全范围、合成概率强制标注非校准非认定、open_obligations 强制留存、未决项不被吸收。
- H09/H10：`business/delivery.py` 渲染器归 Harness（有理数字符串直排，无浮点）；staging→读实际 bytes→CAS→verify-only→核验落账；finalize 原子门槛后同目录改名并再哈希。
- H12/H13：ReuseBasis 增 BUSINESS scope（选择集合为业务影响基域）；快照/链接/核验跨案读取全部 MatterConflict。
- H14/H16：ApplicationService 增 select/dispatch/render/verify/finalize 业务门面；派发输入只来自 Core 快照；jc_adapter 未组合时 CLOSED_BLOCK 如实报告。
- H17/H18：新增六个业务测试套件（62 例）与真实 JC 能力协商集成测试；CI 增业务套件段与 `tools/release/report_version_tuple.py`（repo commit/schema/合同/能力声明/declared_deployed:false，job/skip/error 分列）。
- 边界如实：真实 JC（e6be0c5）尚未声明 jc-business-root/1，正向生产路径未走通（集成测试当前验证显式未支持）；本轮未触发远端 CI；整机安装产物联调待双仓产物就绪。详见 `docs/upgrades/20260911-route1-business-consumer.md`。

## 2026-09-09 — SPLIT-LOCAL-3 阶段 B 收口：拆除激活/签章/密钥总闸

- 合同目录：删除 activation-authorization/command/state-receipt、authorization-consumption-receipt、implementation/installation-authorization、installation/repository-commit-receipt、sealed-diff-manifest、release-envelope、incident-signal/state-receipt、production-gate-report、host-probe-receipt、visual-check-receipt、manual-index-receipt、acceptance-evidence 共 17 个合同与 workbuddy-probe-receipt 适配器合同；host-event 去 broker_signature、host-evidence 去 core_signature（issued_by→LegalHarnessRuntime）、human-decision-receipt 去 host_signature、回执 receipt_hmac→receipt_sha256、决策 decision_signature→decision_sha256；external-privacy-receipt 去 preparation_hmac；runtime-probe-receipt 去 expires_at/adapter_signature。breaking baseline 按机制重新冻结。
- 运行环境合同：删除 6 个密钥类环境变量（LH_ACTIVATION_PUBLISHER/CORE_SEAL/HOST_BROKER/INCIDENT_AUTHORITY/WORKBUDDY_BROKER/KNOWLEDGE_PROVIDER_VERIFY_KEY），保留 11 个路径类变量；LH_WORD_TEMPLATE_ROOT 默认行为改为 default_style_fallback。
- 验证工具：verify-s2 改断言无闸应用面；verify-s3 改宿主探测信息化语义（缺失→CLOSED_BLOCK 不阻断、绑定式事件校验保留）；verify-s6 改 sha256 回执 + readiness 恒 PASS + 实际交付文件检查；删除 verify-s9-acceptance 与 tools/acceptance/acceptance_runner；doctor 去 current-readiness 检查；affected_checks/verify.ps1 同步（s9/s10 移除，knowledge_packs/jc_adapter 测试纳入）。
- 发行工具：production_release.py 重写为普通确定性打包（git 干净树 + exact allowlist → ZIP + SHA256SUMS + manifest，无签名 envelope/SBOM/provenance）；删除 installer_service.py、repository_commit_broker.py；install.ps1/uninstall.ps1 改普通安装卸载（卸载保留外部状态并打印位置）。
- 测试适配：s2_public_entry/s3_host_adapter/s2_matter_store/s6_qc_finalization/u2/u4/u9/u10/conformance/s1/s4/s7 按新语义重写（主会话执行模式、无上限重试、no_progress 只记 activity、receipt_sha256、默认样式终局链 + 占位符/禁值负用例、确定性打包）；delivery/projection.py 删除首层问题数 5 条硬上限；matter_store host_evidence.core_signature 列改存回执内容哈希（列名遗留，改列名需 SCHEMA_VERSION 迁移，留待主线）。全套 263 tests：1 失败为 breaking baseline 重冻结前预期，冻结后全绿。

## 2026-09-06 — B 档续：剩余四个超长函数全部分段（零行为变化，全仓 >110 行函数清零）

- `node_input_refs` 128→70：`_collect_node_input_facts`（连接期事实收集）、`_resolve_node_reuse`（能力域 reuse 决策与记账）、`_collect_direct_business_refs`（直连业务引用与 manifest 段展开）。
- `transition_defect` 129→74：FIXED 分支整体提取为 `_apply_defect_fix_tx`（run 绑定、lineage、修复证明与因果证据校验）。
- `register_sanitized_bundle` 132→26：`_validate_sanitized_bundle_chain`（请求/描述符/签封回执三层校验，附返 `receipt_hash_value` 供 binding 回退）、`_import_sanitized_artifacts`、`_register_sanitized_manifest`、`_import_structured_objects`。
- `prepare_formal` 118→69：`_validate_formal_prepare_inputs`（readiness、phase、合同、QC 关联、fills 归属、隐私守卫）。
- 施工留痕：registrar 首轮两段式字符串替换产生错位重复定义（两度 NameError、漏带模块尾部与列表初始化行），回滚后改为 AST 行号切片 + 顶层定义集合完整性断言，一次成型；该切片法为本波剩余项的标准做法。
- 至此全仓生产代码无 >110 行函数（此前的 apply/decide/finalize/_read_ledger 已于 7586238f 分段）；全套 OK / skipped 10 / 0 blocking；S0 定点同步；本地提交未推送（不默认 push）。

## 2026-09-06 — B 档：四大函数分段（零行为变化）

- 推送前置审计（pre-release-auditor-plus）结论：L1–L5 全 PASS（pip-audit 0、秘密扫描通过、pytest 真实退出 0、140 文档/48 链接通过）；唯一 FAIL 为 GitHub rulesets 读取 403——私有仓库套餐限制，属"需人工补齐的外部权限"（人工入口：所有者确认无分支保护或升级套餐）；审计临时 CodeGraph 已清理。
- 按用户明确授权推送 17 个本地提交（`8462a825..3332dbeb`），pre-push 钩子先执行 Full + 发布脱敏 + S7 全绿。
- 大函数分段（纯提取帮助函数，语句逐字搬移，错误码与顺序不变）：
  - `apply_node_result_to_matter` 193→102：`_validate_node_result_shape`、`_require_dispatched_node_tx`、`_project_decision_brief`、`_require_bound_evidence_tx`；
  - `decide_task_plan` 154→40：`_replayed_task_plan_response_tx`、`_require_decidable_task_plan_tx`、`_apply_task_plan_revision_tx`、`_apply_task_plan_expansion_tx`；
  - `finalize_run_atomic` 162→39：`_validate_terminal_result`、`_require_terminalizable_run_tx`、`_require_passed_qc_tx`（内含 D4 的单次 integrity 快照传递）；
  - activation `_read_ledger` 172→30：`_load_signed_ledger_files`、`_validate_bootstrap_anchor`、`_validate_ledger_seal`、`_validate_monotonic_anchor`、`_validate_ledger_payload`、`_validate_activation_receipts`、`_validate_command_index`、`_validate_incident_receipts`。
- 剩余 >110 行函数（prepare_formal 118、register_sanitized_bundle 132、node_input_refs 128、transition_defect 129）留作后续微波，收益递减。
- 施工事故留痕：本会话工具链向仓库目录写入 147 个 `.mimosa/**` 过程状态文件并被 `git add -A` 误暂存、S0 冻结清单据此写入脏行；已卸载暂存、`.gitignore` 增加 `.mimosa/` 防护、清单脏行清除（425 资产恢复正确计数）。
- 验证：全套 OK / skipped 10 / 0 blocking；S0 定点同步；提交过全量门禁。本地新增提交未推送（不默认 push）。

## 2026-09-06 — 文档 SYNC：索引补 D 线证据入口

- 按 repo-docs-harness SYNC 模式扫描活文档（README/INDEX/HANDOFF/USER-MANUAL/AGENTS）：各波已随手同步，无计数硬编码漂移；唯一缺口是 `docs/INDEX.md` 未覆盖 D 线/A 档证据，补一行导航（[去重精简对账](upgrades/evidence/dedup-slim/d10-final.json)）。历史施工页的当时数字（如 unified-v3 的 296 tests）按历史边界保留不改写。链接门（verify-development-gates）通过。

## 2026-09-06 — A 档收尾波 A5/A6/A7：DDL 外置、文档修复与收口

- A6：`MatterStore._initialize` 的 365 行 DDL 字面量外置为模块级 `_SCHEMA_DDL` 常量（字节等价，executescript 语义不变），方法从 416 行降至 48 行，职责只剩"探测既有版本→拒绝非 8→执行 DDL→补 revision 完整性检查"。
- A7 处置（审计高估更正）：benchmark verifier 与测试的"约 40 行重复"实查为测试侧 15 行平凡 IO 助手（copy/load/save package.json），检查逻辑仅存在于 verifier 侧、测试以负例注入驱动 verifier——无真实重复，按"不强行凑数"放弃。
- A5：修复 D6 CHANGELOG 中被本会话 shell 引号事故吃掉文件名的记录行（`rules/package-allowlist.json` exact_files）。
- A 档七项收口：A1 时序偶发根因、A2 基类双收集、A3 四文件委托、A4 s6 HMAC 收敛、A5 文档修复、A6 DDL 外置完成，A7 有据放弃；全套 OK / skipped 10 / 0 blocking；S0 定点同步；未 push。

## 2026-09-06 — A 档收尾波 A2/A3/A4：测试面卫生（零行为变化）

- A2 conformance 基类双收集修复：`test_runtime_adapter_conformance` 增加 `load_tests` 过滤（展平按类分组后剔除抽象基类用例）——基类 10 个用例此前以 skip 形式被每次 Full 门重复计入，实际语义由具体 env_builder 子类承载；全套 skipped 20→10（剩余为 workbuddy 环境门）。
- A3 四文件 request 委托：test_s2_public_entry/s6/u2/u4 的本地 `request()` 工厂改为委托 `runtime_fixture.baseline_request`（s2_public_entry 保留自有默认 `materials_manifest_ref=None`；s6/u2/u4 保留各自 objective 等差异，全部以显式参数表达）。
- A4 s6 HMAC 收敛：`runtime_fixture.sign_receipt(key, payload)` 新增（canonical HMAC，调用方按各回执自有约定预置签名域），替换 test_s6 全部 7 处内联 `hmac.new(...json.dumps...)`；字节约定逐站点核对不变。
- 施工留痕：批量编辑脚本两次被"逐文件语法守卫"正确拦截（s6 残余字典、u2/s2 的 noqa 注释死导入），均改为行级手修；A2 首版过滤器因套件按类分组未展平而无效，已修正并验证。
- 验证：全套 OK / skipped 10 / 0 blocking（294→284 用例计数，减少的 10 个为永不执行的基类 skip，诚实记账）；S0 定点同步。

## 2026-09-06 — A 档收尾波 A1：s3 时序偶发根因修复

- 根因：`test_late_result_replay_and_child_session_reuse_are_rejected` 的 late importer 时钟锚定在模块导入时刻（`NOW + 31min`），而 late dispatch 的截止时刻按执行时刻开——同模块前置测试在 Full 负载下耗时超过约 61 秒时，"迟到"时钟反而落在截止之前，拒绝路径静默变为接受路径并在 apply 内报错（D2/D4/D7 三次观察到的同一偶发）。
- 修复：late 时钟改为锚定该 dispatch 自身 `created_at + 31min`，与导入/执行间隔无关；断言语义不变。
- 验证：test_s3 12 tests OK；全套 294 tests OK / 0 blocking；S0 定点同步。

## 2026-09-06 — D 线 D10：对账收口

- 十波全部落地（D0–D9 提交链见 `docs/upgrades/evidence/dedup-slim/d10-final.json`）；最终 Full 294 tests / 20 skipped / 0 blocking，golden replay 0 drift，benchmark summary 与 D0 基线一致。
- 对账（git tracked 行数，同口径）：**总净减 5,087 行**。分区：src/legal_harness -110、adapters -86、targets -7、tools/workflow-tools +9、tools/verify -265、tools/release -25、tests -81、rules/contracts schema -189、rules/generated **-4,333**（交互矩阵 4,734→405 行为主项）。
- DoD 偏差（诚实记录，不凑数）：
  - 手写代码净减 -565（目标 ≥1,500）：审计估计含重叠计数；执行中按方案停线将估计项移入候选——D1 部分符号被测试主张、D3 key 加载七处为合法错误域差异、D4 三项属 TOCTOU/防御边界、D8 四文件委托与 s7 参数化、D6 catalog 为生成器输入权威（审计更正）。候选清单如下。
  - 生成 JSON 净减 -4,522（目标 ≥5,000）：差额 478 行对应 node-results 11→5 收敛——需放宽 per-node role const 才能共用文件，违反 fail-closed 语义，按 D6 尾项规则放弃。
  - 测试下限 ≥285：实际 294 ✓；负例删除 0 ✓；公共错误码除 D4 表列项外逐字不变 ✓。
- 候选清单（移交后续波次）：s7 安装器故障注入参数化；四文件 request 委托；shim 层退役（需 major cutover）；node-results 5 文件化（需重审 role const 语义）；Observer 接线；WorkBuddy 5.5.3 环境漂移处置。
- 生产状态不变：`BLOCKED / releaseable=false / activation_performed=false`；未 push、未发布、未安装、未激活。

## 2026-09-06 — D 线 D9：迁移链折叠为"8 或拒绝"（合同内行为变更，方案预授权）

- 依据：仓库从未发布、release envelope 未签、readiness 自始 BLOCKED——野外不存在 v1–v7 状态根；v6→v7→v8 本为纯版本号 bump，v5→v6 的 DDL 与主 schema 逐字重复。
- `_initialize` 收敛：仅接受 `schema_version == 8`；1–7 及未知版本以 `matter_store_schema_unsupported:<v> (legacy state root: reset it per docs/installation-guide.md)` 关闭拒绝且不触碰状态；删除 v1→v4 重建、v5→v6 DDL 重建、`PRAGMA legacy_alter_table` 拉拨与外置 `PRAGMA foreign_keys=OFF` 分支，matter_store 净减约 190 行。
- 测试改写为负例：test_s2 两个迁移正例替换为 `test_legacy_state_roots_are_rejected_not_migrated`（4/5/6/7/9 五个版本逐一拒绝）；test_s4 的 v1 前迁正例替换为拒绝且**冻结旧状态不被改动**的断言（含 999 版本拒后表集合不变）。
- `tools/migrations/archive_s6_legacy_content.py` 删除（唯一消费方为已折叠的迁移链）；`docs/installation-guide.md` 增补"旧版本状态根处理"一节（一次性重置路径）。
- 附带清理：删除 D8 误提交的一次性编辑脚本 d8_edits.py。
- 验证：全套 294 tests OK / 0 blocking；S0 定点同步；提交过全量门禁。

## 2026-09-06 — D 线 D8：测试脚手架收敛（零行为变化，部分候选）

- `tests/helpers/runtime_fixture.py` 新增 `baseline_request()` 二十字段闭式请求工厂；`test_s1_contracts`、`test_s2_matter_store`、`test_s3_host_adapter` 三处本地 `request()` 拷贝改为委托（test_s2 保留其自有默认 `materials_manifest_ref=None`，与通用基线差异以 setdefault 显式表达）。
- `test_workbuddy_yaml` 删除对 legacy shim 源码文本 `sys.modules[__name__] = _impl` 的断言（同测试的模块身份断言已行为化证明转发）。
- 施工事故留痕：批量委托曾误删 test_s3 的 `result/signed_event` 工厂（"return value" 边界跨越多个工厂），已从上一提交按 AST 顶层名集合对账恢复（missing vs HEAD 为空）。
- 保留为候选：其余四文件（test_s2_public_entry/s6/u2/u4）的 request 委托（各文件 import 块格式各异，批量插入曾引入语法回归，需逐文件手改）；s7 安装器十个故障注入用例的参数化（各故障点断言语义独立，抽取有削弱故障隔离表达的风险）。
- 验证：全套 294 tests OK / 20 skipped / 0 blocking；S0 定点同步；提交过全量门禁。

## 2026-09-06 — D 线 D7：标记串 verifier 行为化（零行为变化）

- 四个 verifier 的"生产源码 grep 标记串"断言改为行为/导入探针（同行为本就由同名动态测试在每次 Full 门中覆盖）：
  - `verify-harness`：`"SCHEMA_VERSION = 8"` 等六项 matter_store 源码文本 → 真实创建临时 MatterStore，断言 `SCHEMA_VERSION == 8` 且 sqlite_master 含 observation_events/terminal_results/task_plans/task_plan_decisions/graph_revisions 五表。
  - `verify-s10`：33 个 activation_controller 源码标记 → 模块导入探针（合同常量、ActivationController/IncidentController 行为方法、anchor 文件名、模块级 verify_activation_state/read_verified_activation_ledger）；**禁用标记扫描保留**（PRODUCTION_ACTIVE/def rollback 等负向防插入仍扫源码文本）。
  - `verify-s7`：release/installer/broker 三文件约 50 个源码标记 → 模块导入探针（RUNTIME_STATE_SCHEMA==8、_canonical_envelope/_verify_archive_contract/seal_authorization/_read_ledger 等行为面）；production-gates.yaml 文件级检查保留。
  - `verify-s3`：matter_store 五个业务引用字段标记 → 以生成合同 `PUBLIC_REQUEST_FIELDS` 为权威的超集断言 + direct_business_refs 保留文本锚（无合同对应物）。
- 保留为候选：verify-s8 的 21 行隔离标记（消费 acceptance/isolation_runner 导入面，收益低）；"general-purpose"四处扫描与退役面清单三处重叠——经查各自扫描**不同文件集**，属分面覆盖而非重复劳动。
- 记录：D6 CHANGELOG 中一处 `rules/package-allowlist.json` 文件名因本会话 shell 引号事故丢失，本波更正留痕；test_s3 在 Full 负载下存在既有单次时序偶发（D2/D4 观察到同例，单独复跑与重跑全套均绿），非 D 线引入。
- 验证：verify-harness/s3/s10/s7 全部退出 0；全套 294 tests OK / 0 blocking；S0 定点同步。

## 2026-09-06 — D 线 D6：合同面登记层收敛（零行为变化，含审计更正）

- **审计更正**：原评估称 `contract-catalog.json`（1,617 行）"把 schema 摘要再抄一遍"属方向性误判——catalog 是生成器 `generate_contracts.py` 的**输入权威**（`catalog["contracts"]` 驱动 schema 生成），`.schema.json` 文件才是派生物（由 `check_generated_clean` 锁定）。catalog 不得按原计划瘦身；真正可去重的是其内部死键与无消费合同。
- 删除死键 `deliverable_owners`（D1 停止产出后全仓零消费方）；删除四个**零运行时消费**的手册家族 schema（`manual-locator/manual-search-request/manual-search-result/manual-read-result`，runtime 仅 `finalization.py:249` 消费 `manual-index-receipt`，保留）：catalog -99 行、schema 文件 -4 个（67 closed schemas）；verify-s1 闭合清单同步、过期输出文案改为"360 pinned routing cases replayed from matrix_policy"。
- 保留为候选：node-results 11→5 收敛（生成器已模板化、哈希锁定，映射改动风险大于收益）；三个授权 schema 的共享 definitions（需生成器支持跨文件 $ref）；catalog 真正的减量路径是"生成器内联规则"，属未来 major cutover。
- 同步 `rules/package-allowlist.json` exact_files 移除四个已删 schema（S7 exact package 门复验通过）。
- 验证：生成器两轮 diff 干净、contract set manifest 108 文件重锁、check_breaking 对 095fd2d6 通过、全套 294 tests OK / 0 blocking；S0 定点同步。

## 2026-09-06 — D 线 D5：交互矩阵去物化（零行为变化，与 D7 互换顺序，二者独立）

- 依据方案 D5 停止线检查：`check_breaking.py:58` 对矩阵有专门分支（case_id 只增不减），且基线刷新即 `--against-git-ref`/`breaking-baseline-ref.txt` 文档化机制，未触发停止线。
- `rules/generated/mode-output-target-interaction-matrix.json` 从 4,734 行物化降为 405 行：路由规则唯一权威保留在 `contract-catalog.json` 的 `matrix_policy`，物化文件只承载**钉住的能力路由面**——360 个 case_id 集合 + 9 条真负例（case_id + reason）+ `policy_sha256` 绑定；351 条 `expected_valid=true/reason="allowed"` 的常量正例行不再物化。
- `verify-s1-contracts` 改为从 `matrix_policy` 实时重放全叉积：校验 case_id 集合与 policy 绑定哈希、逐 case 以 live `validate_target_public_request` 复核期望、allowed 行保留 PASS 注入负例测试；`check_breaking` 分支支持新旧两种格式的 case_id 提取，对基线 `095fd2d6` 通过（case 集合只增不减合同完整保留）。
- 生成器两轮 diff 干净、contract set manifest 重锁；test_s1 `test_matrix_is_complete` 改断言 case_id 集合与负例计数公式 `(targets−targeted_formal_targets)×interactions`。
- 验证：全套 294 tests OK / 0 blocking；S0 定点同步；提交过全量门禁。

## 2026-09-06 — D 线 D4：同栈重复校验收敛（零行为变化）

- `CASStore.read_bytes` 委托 `read_once`：同一文件读两次哈希两次的旧路径消除，每份 CAS 读取 I/O 减半；`_require_cas_ref`/合同加载链随之受益。
- `service._production_readiness` 激活 ledger 完整验证从两遍合一：保留 `verify_activation_state` 单次调用，incident 降级先于宿主门报告、其余 ledger 错误在宿主门通过后报告——四条边界路径（ledger 缺失/降级 × 宿主就绪/未就绪）可观察行为逐一对齐原两遍实现；删除未再使用的 `read_verified_activation_ledger` 导入。
- `finalize_run_atomic` 内 O(全库) 的 `_runtime_integrity_snapshot` 由每 QC 回执一次（×3）改为每次终局一次并在同一事务内传递（事务内不变量，值恒等）。
- `apply_node_result_to_matter` 重叠 CAS 集合去重：artifacts/outputs/claims 引用以 `verified_hashes` 集合各验一次，错误首次命中点不变。
- `next_dispatch` 两次 gate 共享一次 `_run_execution_readiness`（两 gate 间仅有读操作）；start 路径两次 incident gate 之间有 `create_matter/propose_initial_task_plan` 状态变更，属有意复检，保留。
- activation 时间窗解析去重：`_validate_command` 解析一次并返回 `(command_hash, window_starts, window_expires)`，`_validate_consumption` 不再重复解析。
- `_load_preparation` 返回已解析的 `created_at`，`commit_formal` 不再二次解析。
- 保留为候选（按停线判定非冗余或属防御边界）：`prepare_formal` 二次模板加载（TOCTOU：外部模板根可在 readiness 与 apply 之间被替换，且 `apply_external_template` 内部自验）；`providers._snapshot` 三重校验（存储完整性/载荷自绑定/收据绑定是三个不同不变量）；shim 的 key 长度与 bundle 字段前置检查（删除会改变恶意输入的错误命中顺序）。
- 验证：全套 294 tests OK / 20 skipped / 0 blocking；S0 定点同步；提交过全量门禁。

## 2026-09-06 — D 线 D3：原语归一（零行为变化）

- 新增共享原语于两个既有权威家（**零新建生产文件**）：`runtime/protocol.py` 增加 `sha256_hex / canonical_hash / sha256_file / is_sha256_hex / parse_utc / receipt_hmac / atomic_write_bytes`；`governance/keys.py` 继续作为 key/路径原语家。
- 别名化收敛（调用点名称不变、语义逐字等价）：`manuals._hash→sha256_hex`、`reuse._hash→canonical_hash`、`matter_store._hash→canonical_hash`、`word_template._sha256 / finalization._sha256 / adapter._sha256_file→sha256_file`（后两者读整文件改分块，内容哈希等价）、`activation_controller.sha256→sha256_hex`、`_is_hash→is_sha256_hex`。
- 时间解析：matter_store 13 处、finalization 6 处、activation `_datetime` 内部 1 处的 `fromisoformat(str(x).replace("Z","+00:00"))` 内联表达式统一为 `parse_utc(x)`；各站自有的 tz 校验与错误类型/消息逐字保留。
- HMAC：qc 的 receipt HMAC 内联 `hmac.new(...json.dumps...)` → `receipt_hmac(key, payload)`（protocol canonical 域）；**activation_controller 的 8 处 seal 点保留自有实现**——其 `canonical()` 为带尾换行的 ledger 格式，与 protocol canonical 字节不同，二者加互指注释并声明不得合并（历史账本钉住字节）。key 加载的 7 处副本判定为**合法错误域差异**（ValueError/FinalizationError/RuntimeError 各异）保留，仅 adapter 的 `load_protected_key` 改为委托 `keys.read_protected_key`（异常类型映射 HostAdapterUnavailable，消息逐字相同）。
- adapter 两棵树哈希合并为 `_hash_tree(root, serialize)`：plugin 树用 protocol canonical，installer 树保持 `json.dumps+\n` 逐字节兼容 `installer_service._safe_extract`。
- 漂移消除：`contract_validation.LEGAL_OUTPUTS` 手抄五元组 → 从 `generated_contracts.OUTPUT_TYPES` 导入；composition 与 automation_retirement_guard 的 `_has_link_component` 逐字拷贝 → 从 `governance.keys` 导入（retirement_guard 增加 src 路径引导）。
- 施工事故留痕：composition 删除边界曾误吞 `_WORKBUDDY_ENV_PAIRS` 常量，已从上一提交恢复并以定义存在性守卫重放；全套 294 tests 修复后全绿。
- 验证：全套 294 tests OK / 20 skipped / 0 blocking；S0 定点同步；提交过全量门禁。

## 2026-09-06 — D 线 D2：LHRP 端口投机面收缩（零行为变化）

- **D1 更正**：D1 记录中声称已删除的 `success_child_session_of` 与 `PROTOCOL_VERSION_LHRP` 实际未删除（当时 workbuddy adapter 的 cancel/shutdown 删除脚本断言失败、整段未写盘，而 CHANGELOG 先行写入；`success_child_session_of` 的 verify-s3 标记已先行移除导致该函数变为无锚死代码）。本波补删二者及 `workbuddy_v1/__init__` 导出，过程偏差在此留痕。
- 端口面收缩（全部经 grep 证明零生产消费）：删除 `RuntimeMetadata`、`RuntimeOutboundEnvelope`、`AdapterAttestation` 三个数据类与 `metadata()`、`encode_dispatch()` 两个抽象方法；`verify_and_normalize` 返回从三元组改为 `(canonical_events, verified)` 二元组，两个 adapter 与 legacy shim、conformance 同步。attestation 的唯一消费点均以 `_attestation` 丢弃；`mapping_version` 绑定改由模块常量 `MAPPING_VERSION` 锚定（test_u4 断言等价替换）。
- conformance 同步：`adapter_conformance._accept` 二元组解包；删除 `test_mock_metadata_declares_lhrp1`（被测 API 已删，LHRP-1 版本锚定由 dispatch 响应的 `protocol_version` 与模块常量承接）。
- mock 死 kind（`mock.node_fail/node_cancel/dispatch_timeout`）在 D1 已随词表移除；本波修复 D1 脚本吞掉的 `build_mock_success_bundle/build_mock_result` 模块函数（从上一提交恢复，cancel/shutdown 不恢复）。`CanonicalRuntimeEvent` 的 `NODE_CANCELLED/DISPATCH_TIMEOUT` 枚举保留并加注"当前无可达 raw 生产者、保留为 fail-closed 词表"。
- 保留为候选：`CanonicalDispatchRequest.canonical_request` 响应字段（test_u2:86-92 断言其内容，非死代码）。
- 验证：conformance 22 tests OK（10 skipped 为 workbuddy 环境门）、test_u2/u3/u4 全绿、全套 294 tests OK；S0 定点同步；提交过全量门禁。

## 2026-09-06 — D 线 D1：死代码清除（零行为变化）

- 全部删除均经波内 grep 证明零生产调用方（`符号 → 命中数`）：`CASStore.put_stream→1`、`artifact_links_for_run→1`、`artifact_refs_for_run→1`、`artifact_refs_for_node_type→1`、`defect_affected_nodes→2`、`defects_matter_id→2`、`CompiledGraph.as_dict→1`、`ManualBundle.sorted_reads→1`、`.frozen→2`、`read_frontmatter→1`、`load_validation_matrix→1`、`RuntimeResult→4(定义+导出+mock import)`、`CANONICAL_RESULT_STATUSES→1`、`PROTOCOL_VERSION_LHRP→1`、`list_slots→3`、`VisualInspector→2(定义+别名)`、mock 死 kind `node_fail/node_cancel/dispatch_timeout→各2(仅mock自身)`、`AgentContract.connectors/owner/execution_mode→0读取`、`DELIVERABLE_OWNERS→仅生成器自写`、`finalize_formal→2(仅测试)`、`FORBIDDEN_EXTERNAL_FIELDS 分支→不可达(PUBLIC_REQUEST_FIELDS 与禁用名交集为空,已运行验证)`。
- R-1 裁决（carry_over_recover_nodes + defect_affected_nodes + defects_matter_id，共 92 行）：RECOVER_RUN 编译路径为 `recover_` 前缀全量重编译，"只重跑受影响节点"的 v2.3 V23-3 DoD 由已接线的 U8 reuse-basis 机制（scoped invalidation，`node_input_refs`）达成；carry_over 为未接线的重复实现，按"接线即新行为、违反 D 线零行为变化"判定删除。
- 标记钉住符号协调：`success_child_session_of`（verify-s3:102 源码字符串标记续命）→ verify-s3 删除该标记、新增 adapter 模块行为面探针（`WorkBuddyHostAdapter/child_session_of/terminal_state_of/verify_raw_events` 可调用断言），随后删除函数及导出；`RuntimePort.cancel/shutdown` 删除并同步 test_u2 端口名单。
- 委托收敛：`artifact_refs_for_node_output` 委托 `_node_output_refs_tx`（同一 SQL 语义）；composition 的 `local_knowledge_provider` 死分支（被后一条件覆盖）删除。
- 测试适配（断言语义不放宽）：test_u2 端口名单、test_u8 删除 `U8TargetedReopenTests`（仅测被删助手）、test_u8 `frozen` 改读 store 状态、test_word_template `list_slots`→`load_template_map`、test_s6 `finalize_formal` 两处改为 prepare/commit 路径——`visual_inspector` 负例改在成功 prepare 后断言 `commit_formal({}) → visual_receipt_fields_invalid`（生产等价拒绝路径）。
- 生成器同步：`generate_contracts.py` 停止产出 `DELIVERABLE_OWNERS`，`generated_contracts.py` 再生成，`check_generated_clean` 两轮 diff 干净，contract set manifest 112 文件重锁。
- 保留为候选（测试主张其必要，停线 7.6）：`propose_expansion_task_plan`、`add_issue`、sanitization 查询/撤销三方法、`list_slots` 之外的观察 API；LHRP 端口 `encode_dispatch/metadata/AdapterAttestation` 留待 D2。
- 验证：受影响模块 83 tests OK；全套 295 tests（3 个被删/合并）；S0 定点同步；提交过全量门禁。

## 2026-09-06 — D 线去重精简开工：D0 基线冻结

- 依据《Legal Harness 去重精简施工方案 v1.0》（20260906，D 线）开工；D 线与 v2.3 的 B 线方向相反：每一波证明零行为变化的纯减法。基线证据写入 `docs/upgrades/evidence/dedup-slim/d0-baseline.json`（commit `ca42d2ec`：Full 297 tests / 20 skipped / 0 blocking，golden replay 0 drift，benchmark summary 与 `u11-behavior-benchmark.json` 一致）。
- 行数台账（git tracked）：src/legal_harness 34 文件 9,968 行；adapters 5 文件 760；targets 4 文件 191；tools/workflow-tools 18 文件 560；tools/verify 24 文件 3,565；tools/release 4 文件 1,830；tests 42 文件 10,490；rules/contracts 100 个 schema 共 8,622 行；rules/generated 4 文件 4,982。
- DoD 目标：手写代码净减 ≥1,500 行、生成 JSON 净减 ≥5,000 行、测试方法数 ≥285 且负例零删除、replay 0 drift、benchmark 逐字段一致、零新建生产文件。

## 2026-09-06 — v2.3 行为升级方案 V23-0～V23-8 收口与文档同步

- 对照《Legal Harness 全量升级改造方案 v2.3》逐波核对：V23-0 固定 DAG 行为基线、V23-1 `decision_brief`、V23-2 CapabilityResolver 与最小 DAG、V23-3 reuse basis 复用、V23-4 ManualBundle 与交接压缩、V23-5 交付投影与反冗余 QC、V23-6 热路径、V23-8 A/B benchmark 已随 unified v3 U7–U9/U11 落地并持有认证证据（B-1～B-6）；本轮补齐两处剩余缺口并同步文档层。
- 补齐 V23-6 唯一未落地项——Manual 索引身份复用：`ManualService` 以 routing hash 加手册文件清单（路径、大小、mtime_ns）作快探针，`search/readiness` 在同一不可变身份下直接复用 state 根中的现有索引；身份或索引完整性变化时仍全量重建并重算内容哈希，内容哈希保持唯一正式身份，不单靠 mtime。真实 66 册语料单次 search 由约 0.21s 降至约 0.03s，满足 DoD"Manual 索引不在每次 search 中全量重建"；新增索引复用与完整性自愈回归测试。
- 补齐 V23-7 来源蒸馏 v5.3：包内并入 SOP 升级为第五版——书籍按争点线程闭合（汇集同争点全书位置、区分说话者身份与转述/支持/反驳/采纳/限定/例外、确定作者最终立场），被作者否定的观点保留为反方与核验方法，临时争点线程与观点谱系不进生产包和 MatterStore，每条方法收口前回答三个审计问题（何种条件激活、正常通过是否静默、何种异常进入正文/附录/升级任务），来源/现行法/Harness 用法三层分开；`docs/merge-sop.md` 同步指向第五版。
- 业务总则新增方法激活与呈现层级规则：方法按写明的触发条件进入当前事项并复用仍有效结果，正常通过只在底稿记录，命中异常按影响层级进入正文、附录或升级为独立事项；coverage 中该册哈希按字节级替换同步（2 处）。
- 文档层同步五类输出口径：入口合同增加 `decision_brief` 终局所有者、默认不启动文档链、三页主文与五个关键问题预算、最小 DAG 与 reuse 复用及 `FAST_DELIVERY` 定义；AGENTS.md 运行面增加能力池、终局所有者、最小 DAG、复用与反冗余 QC 边界，QC 行改为五类输出；README、用户手册同步；HANDOFF 记录 V23-9 代码卫生 backlog 按方案 18.1 保持暂缓，待真实 benchmark 复核行为基线后作为独立波次施工。
- S0 冻结清单按本波 12 个变更文件的 index blob 哈希定点更新（host probe 保持 2026-08-29 冻结观测）；重建演练发现本机 WorkBuddy 已升级至 5.5.3（冻结事实为 5.3.14），宿主不合格结论不变，该环境漂移作为候选观察记录，不在本波扩大处置。
- 边界：不新增 Agent、公共入口、状态库或 QC 平面；不新增生产文件，全部修改落在既有 allowlist 文件；生产状态保持 `BLOCKED / releaseable=false / activation_performed=false`；未 push、未发布、未安装、未激活。

## 2026-08-29 — master 源码集成与文档状态同步

- unified v3 功能代码已快进合并至 `master`，源码集成提交 `8462a825` 已推送至 `origin/master`；该动作不等于生产 release、安装或激活。
- 同步 README、HANDOFF 与 Unified v3 状态页，明确区分施工分支、源码仓库集成和生产 readiness；历史施工结论保持原时间边界。
- 文档索引补齐工具绕过白名单与研究候选处置入口；动态生产状态继续只以 `rules/current-readiness.json` 为权威。

## 2026-08-29 — 发布前文档语义自愈

- 修正 unified v3 人类可读状态页仍把 U1–U12 标为 `PENDING` 的漂移；状态严格回填自同名 JSON、集成认证和现有提交链，生产 readiness 未改变。
- 将 HANDOFF 检查点同步为 S0–S10 与 U0–U12 本地闭合；README 增加明确 `BLOCKED` 警告、最快本地验证和按读者任务组织的文档导航。
- 新增 `docs/INDEX.md` 作为文档单一导航页并刷新 S0 跟踪清册；未新增第二状态库，动态生产状态仍只以 `rules/current-readiness.json` 为权威。
- 修复 S3 测试夹具沿用模块导入时钟导致长时 Full 运行误报 `host_event_outside_dispatch_window`；每个测试在 `setUp` 获取独立当前时钟，生产验收窗口未放宽。

## 2026-08-29 — 两份独立审计整改闭环

- 收口只读代码审计的确定项：核心 canonical JSON 与路径 link 检查各归一到单一实现；删除 runtime errors、ActivityStore、无主 dashboard/vault/benchmark/research 工具；pyproject 只保留四个直接依赖；WorkBuddy composition 复用单一 local knowledge provider。
- 把 v2.3 的 ReuseBasis、ManualBundle、DeliveryProjection 接入真实 production path：MatterStore schema 升至 v8，持久化 scoped node/artifact reuse basis、首次 manual read 与冻结 bundle、decision_brief projection；终结只接受 QC 通过且 CAS 绑定的投影，不接受内部 decision basis 冒充交付物。
- installer/repository commit broker 的安全原语、LHRP-1 compatibility shims 与 runtime-neutral MatterStore aliases 按边界有意保留：前者属于不同授权域，后两者仍被现行协议、入口、allowlist 和 conformance 合同锚定，只能在 future major cutover 同步移除。
- 联网核查报告已改用官方法源，并按 2026-03-01 已施行的修订《仲裁法》第七十一条、第七十六条纠正旧法条号与“即将施行”时态；66 篇生产 manuals 正文无需改动。
- Windows Targeted 因系统级变更自动升级 Full，296 tests / 20 skipped / 0 blocking；显式 Full 复验同样通过。生产状态仍为 `BLOCKED / releaseable=false / activation_performed=false`，未执行发布、安装、激活或 push。

## 2026-08-29 — unified v3 三线合一全量落地（U0–U12 本地工程闭合）

- 分支 `refactor/legal-harness-v3-unified` 连续 13 个原子提交完成运行时无关化（Core/Adapter/Target、LHRP-1 Runtime Port、Mock+WorkBuddy 统一 Conformance 与 legacy parity）、脱敏准入与出域硬门（schema v7、签名 SanitizedBundle 注册链、CAS provenance、RuntimeDispatchService 硬门）与 v2.3 行为升级（decision_brief、六能力缺口最小 DAG、reuse basis、ManualBundle、DeliveryProjection、反冗余缺陷、external signed privacy receipt）。
- 契约面新增 LHRP/runtime、workbuddy raw、behavior、sanitization 与 exact-copy 锁定的 anonymizer 公开 schema；breaking checker 以 095fd2d6 为基线，矩阵扩至 360 行仅允许增量。
- 本地验证：Windows Full 全绿（296 tests + 全部 verifier，含 golden replay 与 A/B benchmark）；Linux core-portability 与 unified-v3 CI 工作流就绪；272 组件确定性候选清单已生成，release envelope 按边界不签署。
- 生产状态不变：`BLOCKED / releaseable=false / activation_performed=false`；外部证据（qualified WorkBuddy、外部知识源、真实模板、gold/rubric、盲审、44 份 PRE/LIVE、生产 signer、激活授权）未闭合前不得视为可投产。

## 2026-08-24 — 外部书籍与技能包统一并入 SOP 第四版

- 从旧仓库 Git 对象恢复原始完整协议栈：`ab34f999` 的 `docs/repo-merge-workflow.md`、`a85e5220` 快照中的映射 SOP 与 BOOK-011～033 全流程、`384e5727` 的外部技能并库重审计提示词；确认当前 12 行书籍 SOP 不是原始并库 SOP。
- 重写包内 `skills/legal-harness/manual-merge-sop.md`：统一处理 Markdown 书籍与技能包，补齐 18 项具体办案方法提取矩阵、五类业务不同判断主轴、全文/逐文件覆盖、技能包代码与测试分流、净室信息隔离、中国法独立审计、同题合并和真实 search/read 验收。
- 在既有 `docs/merge-sop.md` 内加入最小来源登记和中国 AI 复核提示词，固定 `名称｜类型｜来源或版本｜实际读取范围｜处理结果｜并入位置`；登记四家中国 AI 审计与陈石文章，不增加新 JSON、评分、知识单元、候选台账或额外 SOP 文件。
- 入口合同和开发 SOP 同步指向第四版，未增加公共入口、运行 Agent、状态库或自动化。

## 2026-08-24 — 人工说明书第四版全量重写：文书与程序收口波

- 逐份回读上诉、再审、起诉、答辩、文书起草与定点修订、法律文书复核、交付前复核、裁判路径预演和金额复核 9 册绑定的 127 份历史 source blob；至此固定覆盖表中的 938 份来源已经全部逐份回读，66 册均完成第四版实质重写。
- 9 册重写为 1,473 行、135 个业务标题：上诉与再审分别围绕原裁判错误和监督事由；起诉与答辩形成请求—事实—证据—现行规则—金额攻防；起草、法律复核和交付复核分开管理语义修改、实质缺陷和最后一公里；裁判路径改为条件分支与决定性变量；金额复核形成原始数据、规范明细、参数公式、情景和独立复算链。
- 拒收来源中的固定法条、期限、费率、统计值、胜率评分、旧机器编排、通用民事答辩内的刑事材料、固定交付件数量和未经当前查询核验的案例结论；只保留可执行的事实、证据、计算、攻防、程序、写作和复核方法。
- 同步更新 coverage 中 127 条来源绑定和 9 个正文 hash；9 册 frontmatter、机器字段、本机路径和旧运行术语扫描为 0。全量门禁和真实 search/read 回读结果见本次提交验证记录。

## 2026-08-24 — 人工说明书第四版全量重写：证据与庭审准备波

- 逐份回读文字识别结果复核、证据目录与证明对象、质证准备、庭审提纲准备和庭审模拟 5 册绑定的 93 份历史 source blob；对证据管理、诉讼攻防、庭审策略、可视化、调查令和书籍净室材料分别完成取舍。
- 5 册实质重写为 904 行、98 个业务标题：文字识别建立原页映射和高风险字段复核；证据目录贯通证明对象、原始载体、证据链和补强；质证形成单项审查、整组效果、当庭发问和庭后更新；庭审提纲贯通请求、争点、证明责任、证据、发问、法庭追问和临场动作；庭审模拟形成基础、不利、意外三类场景及缺口修复。
- 拒收旧材料中的固定法条、期限、证据强弱排行、外国证据制度、角色脚本、自动评分、工具格式和未经核验个案结论；保留可执行的原件核对、事实证据映射、攻防、程序、表达和停止条件，现行法与地方规则在具体案件中重新核验。
- 同步更新 coverage 中 93 条来源绑定和 5 个正文 hash；5 册 frontmatter、机器字段、本机路径和旧运行术语扫描为 0，whitespace 检查通过，完整门禁结果见本次提交验证记录。

## 2026-08-24 — 人工说明书第四版全量重写：刑事波

- 全量重写范围固定为现有 66 份 `manuals/**`，按刑事、行政/仲裁/执行、民商事、共通方法与总则分波施工；保持现有路径、五个业务层、路由和运行架构不变，不以抽样或统一模板代替全量重写。
- 从固定 coverage 回读刑事层 15 个历史 source blob：一般刑辩恢复四阶段交付链；经济犯罪恢复罪名簇分层、四流还原、单位/个人职责切分、五节点证据映射、专项追问、强制措施、退赔整改与现行法重查方法；刑事质证以既有正文为方法基线补齐分证据类型审查、证明体系和庭上处理链。
- 重写 `刑事辩护.md`、`刑事质证.md`、`经济犯罪辩护.md`，正文由 128 行增至 266 行；未写入固定法条、固定期限、机器字段、旧运行架构或本机路径。同步更新既有 coverage 中 15 条来源绑定和 3 个正文 hash，不增设登记系统。
- 刑事层机器字段、路径、旧运行词、空泛库存句与 whitespace 扫描通过；S5 verifier 退出 0，`tests.test_s5_manuals_observer` 12 tests 全部通过，938 条来源、66 份正文、非机械模板和 search/read 合同保持闭合。

## 2026-08-24 — 人工说明书第四版全量重写：行政、仲裁与执行波

- 逐 blob 回读第二波 100 份绑定来源，全量重写行政与国家赔偿 6 册、商事仲裁与司法审查 1 册、执行 2 册；保持既有路径、路由和运行架构，不新增并库机制或公共入口。
- 行政层恢复强拆行为链、征补项目全周期、信息公开申请/答复链、行政争议双层审查与六因素、复议申请方全流程及机关答辩五栏案卷结构；仲裁层恢复条款、多合同、程序保全、专项争议、裁决执行与司法审查闭环；执行层分开一般执行和执行异议，并恢复金额、财产、控制续行、处置分配、和解、终本恢复和实际受偿台账。
- 对旧来源中的固定旧法条、期限、金额阈值、自动评分、插件运行机制和未经核验追刑结论全部拒收，只保留可执行办案方法与当前法源重查触发；同步更新 coverage 中 100 条来源绑定和 9 个正文 hash。
- 9 册机器字段、本机路径、旧运行术语和 whitespace 扫描通过；S5 verifier 退出 0，`tests.test_s5_manuals_observer` 12 tests 全部通过，938 条来源、66 份正文、非机械模板和 search/read 合同保持闭合。

## 2026-08-24 — 人工说明书第四版全量重写：民商事低来源专项波

- 全量回读道路交通事故、房地产开发、律师函、融资租赁、商标、农村集体资产和租赁合同 7 册绑定的 24 份历史 source blob；来源仅含旧运行包装的，明确以现有正文为业务基线，不虚构书籍或技能包内容。
- 7 册全部实质重写为 652 行、80 个业务标题：恢复主体与保险赔偿、房地产项目全周期与重整交叉、律师函目标和转序、融资租赁真实物与三方交易、商标全生命周期、集体资产五线清查、租赁履行与腾退装修及抵押执行接口。
- 对旧来源中的机器路由、固定法条、固定期限、程序状态和自动判断全部拒收；同步更新 coverage 中 24 条来源绑定和 7 个正文 hash，不新增台账、模板或运行机制。
- 7 册 frontmatter、机器字段、本机路径和旧运行术语扫描为 0，whitespace 检查通过；完整门禁结果见本次提交验证记录。

## 2026-08-24 — 人工说明书第四版全量重写：婚家人格波

- 全量回读抚养、继承、离婚和名誉权 4 册绑定的 44 份历史 source blob；大文件整包输出发生截断时改为逐 blob 补读，未把截断输出计作来源已读。
- 4 册实质重写为 396 行、51 个业务标题：抚养形成子女生活、照护、费用、探望和安全五线；继承形成时间、主体、析产、遗嘱、债务、管理和分割链；离婚拆开身份安全、子女、财产债务、协议与诉讼；名誉权形成表达、识别、传播、事实基础、场景、损害和救济链。
- 拒收旧材料中的固定抚养比例、年龄线、登记等待期、程序数字、法条和未经当前检索核验的案例结论；案例库只保留争点发现方法，具体案例身份和可迁移规则必须当次重查。
- 同步更新 coverage 中 44 条来源绑定和 4 个正文 hash；4 册 frontmatter、机器字段、本机路径和旧运行术语扫描为 0，whitespace 检查通过，完整门禁结果见本次提交验证记录。

## 2026-08-24 — 人工说明书第四版全量重写：商事争议波

- 逐份回读公司、买卖、民间借贷、破产和建设工程施工合同 5 册绑定的 65 份历史 source blob；对书籍提炼、外部技能包、个案经验、旧流程包装和文书字段分别按第四版完成洁净取舍。
- 5 册实质重写为 419 行、57 个业务标题：公司形成沿革、资格、资本、决议、股权融资、关联责任和清算链；买卖形成交易、分批交付、质量、价款及商品房接口；借贷形成合意、交付、资金流、本息费用、担保及夫妻债务链；破产贯通申请、接管、申报会议、重整和解、清算分配及诉讼执行；建工形成九步审查、价款质量工期三线、鉴定与跨案污染核查、房地产执行破产接口。
- 拒收来源中的特定个案名称和金额、固定条号与期限、未经核验裁判结论、旧式多角色编排及运行字段；只保留可复用的事实、证据、计算、攻防和程序方法，现行法与地方规则均留作案件提交时重查。
- 同步更新 coverage 中 65 条来源绑定和 5 个正文 hash；5 册 frontmatter、机器字段、本机路径和旧运行术语扫描为 0，whitespace 检查通过，完整门禁结果见本次提交验证记录。

## 2026-08-24 — 人工说明书第四版全量重写：企业服务波

- 逐份回读常年法律顾问、法律顾问、尽职调查和数据合规审查 4 册绑定的 92 份历史 source blob；发生大输出风险时按原 blob 顺序分段读取，未用来源清单或旧摘要替代正文回读。
- 4 册实质重写为 430 行、49 个业务标题：常年顾问形成服务基线、事项分诊、风险关闭和周期复盘；法律顾问形成接案冲突、委托指令、六段会谈、专业分流及终止移交；尽调形成底稿驱动、十类专题、行业覆盖和交易措施；数据合规形成字段清单、真实数据流、供应商、员工、出境、权利请求、事件及复测链。
- 对旧来源中的兼容壳、运行编排、模板正文、固定法律结论、旧期限阈值、外省政策和默认高低分全部拒收；只保留客户服务、证据、事实核验、专业协作和可执行整改方法，现行法、地方规则及其他专业判断均在具体事项中重新核验。
- 同步更新 coverage 中 92 条来源绑定和 4 个正文 hash；4 册 frontmatter、机器字段、本机路径和旧运行术语扫描为 0，whitespace 检查通过，完整门禁结果见本次提交验证记录。

## 2026-08-24 — 人工说明书第四版全量重写：劳动与知识产权波

- 逐份回读劳动争议 42 份、知识产权诉讼 26 份历史 source blob；来源含书籍净室提炼、外部技能包、旧案由资料、域外规则及固定法律结论，均按第四版逐项取舍，未以目录或旧摘要代替正文。
- 劳动争议重写为 179 行、26 个业务标题，恢复实际用工关系定性、全周期时间线、双侧攻防、分类型事实、证据责任、金额复算及仲裁诉讼衔接；知识产权诉讼重写为 217 行、27 个业务标题，恢复权利链、六类分型、实物电子取证、专利逐要素与稳定性双轨、函件平台应答及程序救济。
- 拒收固定期限、倍数与金额公式、书中案号和裁判说理、美国及其他域外实体规则、旧运行包装、模板正文和未经当前核验的权利效力；只保留可复用的事实采集、证据比对、攻防、检索和程序方法。
- 同步更新 coverage 中 68 条来源绑定和 2 个正文 hash；2 册 frontmatter、机器字段、本机路径和旧运行术语扫描为 0，whitespace 检查通过，完整门禁结果见本次提交验证记录。

## 2026-08-24 — 人工说明书第四版全量重写：合同审查波

- 逐份回读合同审查绑定的 124 份历史 source blob，共约 879KB；完整覆盖书籍净室提炼、外部合同技能包、专项检查清单、旧规则卡和标题壳，未以来源目录或旧正文替代逐份读取。
- 合同审查实质重写为 381 行、37 个业务标题，形成接案与版本地图、交易链、商业与法律双轨、十三组核心条款、立场反审、九类专项合同、当前规则查询、争议反推、谈判版本和签后履约证据闭环。
- 拒收固定法条、期限、倍数、风险颜色自动决策、域外规则、旧运行配置、模板正文及空标题壳；保留可执行的事实、条款、证据、谈判、退出和专项分流方法，所有现行法律与地方行业口径均在具体交易中重新核验。
- 同步更新 coverage 中 124 条来源绑定和合同审查正文 hash；frontmatter、机器字段、本机路径和旧运行术语扫描为 0，whitespace 检查通过，完整门禁结果见本次提交验证记录。

## 2026-08-24 — 人工说明书第四版全量重写：接案治理波

- 逐份回读案件接收、客户目标、客户沟通、办案分工、综合方法、风险扫描、压力测试和业务总则 8 册绑定的 73 份历史 source blob；已退出工作树的来源按 coverage 固定 blob 从 Git 对象库回读，没有用目录、旧摘要或文件名代替正文。
- 8 册实质重写为 742 行、75 个业务标题：形成七面接案底稿、冲突授权与范围边界、目标—事实—证据—方案链、八段客户沟通、问题化分工交接、综合案件统一问题图、双向风险扫描和最强反方压力测试；业务总则汇总为全部法律事项共同办理底线。
- 拒收旧运行角色、票据、路由字段、固定期间、收费比例、胜诉概率、未经核验的刑事合规结论和域外保全做法；只保留可执行的事实、证据、研究、沟通、协作、风险和复核方法，具体法律与职业规则均在当前事项中重新核验。
- 同步更新 coverage 中 73 条来源绑定和 8 个正文 hash；8 册 frontmatter、机器字段、本机路径和旧运行术语扫描为 0，whitespace 检查通过，完整门禁结果见本次提交验证记录。

## 2026-08-24 — 人工说明书第四版全量重写：研究论证波

- 逐份回读判断行文、法律咨询、资料检索、研究前置与迭代、主张论证链、引用核验、裁判提取和裁判缺口分析 9 册绑定的 71 份历史 source blob；发生合并输出截断时不计为已读，改按单册和单个大 blob 重新全文回读。
- 9 册实质重写为 795 行、101 个业务标题：形成目标倒推与争点压缩、咨询事实归一、发现材料与正式依据分层、研究问题前置、单缺口迭代和实质停止、请求—规则—事实—证据—适用链、全类型引用核验、分审级裁判提取及裁判缺口结果影响分析。
- 拒收旧材料中的固定研究轮数和案例数量、平台与接口配置、运行矩阵、机器字段、固定法源层级结论、旧条号、特定个案和证明概率；只保留能够直接执行的问题拆解、正反检索、原文回读、冲突处理、适用论证和用途分层方法。
- 同步更新 coverage 中 71 条来源绑定和 9 个正文 hash；9 册 frontmatter、机器字段、本机路径和旧运行术语扫描为 0，whitespace 检查通过，完整门禁结果见本次提交验证记录。

## 2026-08-23 — Markdown 书籍直接并入说明书 SOP

- 新增包内 `skills/legal-harness/manual-merge-sop.md`：用户只提供 `.md`，工程 Agent 全文读取后直接合并或改写 `manuals/**`。
- 明确禁止为书籍蒸馏增加 JSON、知识单元、候选复核包或确认台账；同题先合并，只有实际办理差异才新增手册。
- 入口合同、开发 SOP 与 package allowlist 同步指向该包内流程；未增加脚本、Schema、第二状态库或公共 Skill 路由。

## 2026-08-23 — 人工说明书直接生产切换

### 正文重写纠偏

- 撤回此前仅凭 938 条 coverage 闭合和旧 verifier 通过即认定“正文完成”的错误结论：旧 66 篇正文存在机械模板、重复段落和旧机器片段，覆盖台账不能替代人工正文质量。
- 固定来源仍为 938 份：逐条解析后 896 项进入同题合并重写，42 项 obsolete 排除；其中 14 份来源只有机器包装内容，逐条记录 `machine_wrapper_only`，不得虚构可复用正文。
- 66 篇 `manuals/**` 已逐篇重写为面向办案人员的自然语言说明书，并重新绑定 coverage 中的实际 SHA-256；未写入固定法律结论、固定期限、机器字段或本机路径。
- 新增回归与 S5 阻断门：要求来源路径唯一、896 项重写均有实际内容处置、每条来源绑定当前正文 hash、标题结构不机械同构、篇内无大段重复、全库无大面积库存句复用。新增 3 项 focused tests 与增强后的 S5 verifier 均退出 0。
- 修正 5 处通用诉讼术语触发发布脱敏规则的问题后，publication sanitizer 检查 313 个 tracked/untracked 文件通过；CheckEnv 通过，Targeted 按验证系统级变更自动升级 Full，19 个 verifier 与 179 项单测全部通过，`blocking failures: 0`。

- 固定输入为 commit `723137d74b7fbd4d3dbc5555c71784e651e31eae`、tree `626298739aba3fe853c801fd7f57baeb9a2106dc`。逐 blob 对账 938 份来源：896 项重写全部进入 66 篇自然语言说明书，42 项机器/路由旧资产排除，0 未对账；完整 source→manual/merged/excluded 记录写入 `docs/upgrades/20260823-manuals-direct-production-coverage.json`。
- 删除 routing、runtime、合同、测试和 verifier 对 confirmation ledger、candidate slot 与 `pending_user_authorship` 的依赖；当前正文通过路径、UTF-8、标题、实质内容、机器字段、本机路径、隐私、placeholder 和 hash 漂移检查后直接进入 `ManualService` 索引。
- 唯一机械入口增加 `--search-manuals-json` 与 `--read-manual-section-json`；搜索 locator 绑定 schema、文档 hash、标题、字节范围和章节 hash，回读逐项复验。
- 66 篇说明书全部作为 exact file 加入 `rules/package-allowlist.json`；release builder 新增 tracked manuals 与 allowlist 全等门，拒绝漏包或未列入正文。
- 删除仓库内旧 remediation 方案、回执、候选合同和 workspace builder；正文扫描结果为旧草稿/机器标签 0、固定期限与固定效力表述 0。focused S2/S5/S6 共 37 tests、S7 共 27 tests 全部通过；`rules/current-readiness.json` 和 `requirements.lock` 未修改。
- 环境自检、Targeted 和显式 Full 均退出 0；Full 包含 19 个 verifier 与 176 项单测，publication sanitizer 检查 313 个 tracked/untracked 文件，`blocking failures: 0`。
- WorkBuddy 5.3.14 自带 CLI 实测发现旧候选 marketplace 清单缺少 `source`；生产清单已改为当前目录源并补齐版本和描述，删除候选 schema/status 标记，插件与 marketplace 清单均由真实 `plugin validate` 通过。

## 2026-08-23 — R7 依赖锁环境门禁与用户文档

- F10：`doctor.py` 现解析 `requirements.lock` 全部 7 个规范化 project name 与精确 pin，拒绝非精确、重复、缺失和版本漂移，只忽略 lock 外无关包；`verify.ps1 -Full` 在 disposable temp/state 准备后把同一 doctor 作为 blocking gate。启动时全局 Python 3.12.5 的 4 个版本漂移由新门禁退出 1；本机 bundled Python 3.12.13 的 7 个版本逐项匹配，doctor 退出 0。
- F11：用户手册改为版本 `2026.8.22`、唯一 `/legal-harness:legal-harness`、`1 Command / 5 Agents / 0 Skills` 与当前 `BLOCKED` 边界；删除退役双核心/loopguard 说明和断链。development gate 现在固定核对 manifest、surface、手册标记、退役命令，并检查仓库 Markdown 相对链接存在。
- 回归先行证据：首轮 `tests.test_runtime_environment` 退出 1，缺失 lock API 产生 2 个 error，旧手册版本断言失败；修复后 10 tests 全部通过，并覆盖版本漂移、缺包、无关额外包、非精确/重复 lock、退役命令与断链。
- 门禁证据：`doctor.py`、`verify-development-gates.py`、`verify-publication-sanitization.py` 均退出 0；受影响路径检查及 `powershell -NoProfile -ExecutionPolicy Bypass -File .\verify.ps1 -Targeted` 均因验证系统级变更 fail-safe 升级 Full，19 个 verifier 与 171 tests 全部通过，`blocking failures: 0`。
- 边界：`requirements.lock` SHA-256 仍为 `f252acba50eade4b445fa38b44a5a604d28f09d740ed06acf261957060192c62`；未安装依赖、未联网、未修改 lock/.env，`rules/current-readiness.json` 继续为 `BLOCKED`。R3/F06 仍缺真实本地权威 provider 快照与验收证据。

## 2026-08-23 — R6 DOCX 语义级隐私、外链与占位符检查

- F09：临时 DOCX 内每个 `.xml/.rels` 现由标准库 `xml.etree.ElementTree` 解析；坏 XML 关闭阻断。relationship 的 `TargetMode` 按属性局部名和大小写无关值识别，不再依赖引号、命名空间前缀或属性顺序。
- 文本检查按 XML 文档顺序聚合 `itertext()` 并统一 Unicode NFC，再检查 forbidden values 与 `{{...}}`/`【...】` placeholder；敏感值、placeholder 跨多个 run/text element 或使用 NFC/NFD 等价编码均无法绕过。
- 回归先行证据：最初 3 个测试方法产生 8 个失败，单引号 External、拆分 `SECRET-LEAK`、NFD 敏感值、拆分 placeholder 和 malformed XML 均未阻断；修复后 `python -B -m unittest tests.test_word_template tests.test_s6_qc_finalization` 退出 0，25 tests 全部通过，合法 Internal relationship 与合法拆分文本仍可生成且既有 fingerprint 门禁不变。
- 门禁证据：`verify-s6-qc-finalization.py` 退出 0；`affected_checks.py` 与 `powershell -NoProfile -ExecutionPolicy Bypass -File .\verify.ps1 -Targeted` 均退出 0，19 个 verifier 与 167 tests 全部通过，`blocking failures: 0`。
- 边界：所有 DOCX 均为临时 synthetic fixture；未读取真实模板、未调用 Word/WPS、未宣称视觉或正式文书验收；`rules/current-readiness.json` 继续为 `BLOCKED`。R3 真实 provider 阻断仍在，R7 未完成。

## 2026-08-23 — R5 安装防降级与原子恢复

- F07：bootstrap 同时建立独立于 target/ledger 的 host-HMAC 单调 anchor sidecar；anchor 固定绑定 target/ledger 绝对路径 hash、事件 sequence、最高 epoch、当前 envelope、已安装 tree 和前一 anchor hash。安装写入前同时复验 target、ledger、anchor；旧合法 ledger 回滚、anchor 删除/旧链回滚、ledger+anchor 搬到另一绝对路径均关闭拒绝且 target bytes 不变。
- F08：提交点明确为新 target、ledger 与 anchor 全部持久化成功。extract、promotion、ledger write、anchor write 的提交前 fault injection 均恢复旧三者；提交点后的 backup 部分删除异常只返回 `cleanup_pending=true` 并保留剩余 backup，不再用残缺目录覆盖完整新 target。下一次安装先复验三者，再清理限定的 `.previous` 路径。
- 合同：installation receipt 增加必填布尔 `cleanup_pending`，合同目录、生成 schema/hash manifest 与 S7 verifier 同步；未增加第二安装器或通用事务框架。
- 回归先行证据：最初两项回归退出 1，旧合法 ledger 实际完成降级路径、partial cleanup 抛出 `OSError` 并进入错误回滚；修复后 `python -B -m unittest tests.test_s7_release` 退出 0，26 tests 全部通过，其中所有安装均位于 `TemporaryDirectory` 且使用 synthetic release/fault injection。
- 门禁证据：`verify-s1-contracts.py`、`verify-s7-release.py` 均退出 0；`affected_checks.py` 与 `powershell -NoProfile -ExecutionPolicy Bypass -File .\verify.ps1 -Targeted` 均退出 0，19 个 verifier 与 164 tests 全部通过，`blocking failures: 0`。
- 边界：未调用 `install.ps1`，未写真实 target、ledger、anchor、WorkBuddy registry 或 SCM，未安装/卸载/启用；`rules/current-readiness.json` 继续为 `BLOCKED`。R3 真实 provider 阻断仍在，R6-R7 未完成。

## 2026-08-23 — R4 Host 失败收敛与 MatterStore schema v6

- F05：Host `REJECTED` 原子收敛为 node `FAILED`、run `STALLED_RECOVERABLE`；首次 `CANCELLED/TIMED_OUT` 在 attempt 上限内原子回到 `PENDING/RUNNING`，可由同一 broker 重新派发，第二次失败则进入 `FAILED`。dispatch、event、session、node、run 和 activity 在同一 MatterStore 事务更新，完全相同的终态回执只幂等回读，冲突回放关闭拒绝。
- schema v6：`graph_nodes` 增加 `FAILED`；移除 `host_dispatches(run_id,node_id)` 唯一约束以保留每次派发历史。v1-v4 先完成既有封存结果/graph revision 迁移，再统一升 v6；v5 的孤儿 `DISPATCHED` node 或 active dispatch/node 冲突拒绝自动迁移。release envelope 的唯一运行 state-schema 上下限同步固定为 6。
- 回归先行证据：首轮 4 项最小回归退出 1，原始失败分别为 node 仍为 `DISPATCHED`、TIMEOUT 后仍为 `DISPATCHED`、metadata 仍为 `5`；实现后 S2/S3/S7 相关 65 tests 退出 0。首次 Targeted 另暴露三处旧 v5 静态门禁/测试断言，均同步到 v6 后重跑。
- 门禁证据：`powershell -NoProfile -ExecutionPolicy Bypass -File .\verify.ps1 -Targeted` 最终退出 0，19 个 verifier 与 161 tests 全部通过，`blocking failures: 0`。
- 边界：迁移与安装测试只使用临时 SQLite/目录；未触碰外置状态、真实安装或 WorkBuddy/SCM，未修改 `rules/current-readiness.json` 的 `BLOCKED`。R3 的真实 provider 阻断仍未解除；R5-R7 尚未完成。

## 2026-08-23 — R3 本地 KnowledgeProvider 与法定期限规则绑定（PARTIAL）

- F04：期限工具输入缩减为 `rule_claim_ref / knowledge_snapshot_ref / trigger_event_ref`；天数、计日口径、起算偏移、边界包含性和时区全部来自 Core 已接受的当前规则快照，起算时间只从同 matter 的 `procedural-event` CAS 中读取。跨 matter 事件、调用方夹带参数、非当前规则、未接受快照和未知事件时间均关闭阻断。
- F06 本地实现：公共入口从 `LH_KNOWLEDGE_PROVIDER_ROOT/snapshot.json` 与 `LH_KNOWLEDGE_PROVIDER_VERIFY_KEY` 装配同一个只读本地知识/节假日 provider；固定快照绑定 provider/version/有效期/辖区/规则/日历并验 HMAC，坏签名、过期、异辖区和未知效力状态关闭阻断。NodeTicket 固定绑定同 matter 最新 Core-accepted knowledge CAS handle。
- 回归先行证据：首轮最小回归分别以 `deadline_input_fields_not_closed` 和公共入口返回 `external_knowledge_provider_unavailable` 复现 F04/F06；修复后 `python -B -m unittest tests.test_s1_contracts tests.test_s2_public_entry tests.test_s3_host_adapter tests.test_s4_providers tests.test_runtime_environment -v` 退出 0，48 tests 全部通过。期限算法 fixture 覆盖闰日、月末/排他边界、周末与节假日顺延；本地文件协议测试明确 `mock=false / external_service=false`，但其中法律内容仍是 synthetic fixture。
- 验证证据：`python -B tools/verify/affected_checks.py ...` 退出 0，101 targeted tests；`powershell -NoProfile -ExecutionPolicy Bypass -File .\verify.ps1 -Targeted` 退出 0，19 个 verifier 与 159 tests 全部通过，`blocking failures: 0`。
- 现实阻断：启动时 `LH_KNOWLEDGE_PROVIDER_ROOT` 与 `LH_KNOWLEDGE_PROVIDER_VERIFY_KEY` 均未配置，本机没有可识别的真实权威法源/期限/节假日固定快照可供非 mock 回放。因此 F06 不标关闭，R3 总体为 `PARTIAL`，缺配置时公共入口继续 `CLOSED_BLOCK`；未修改 `rules/current-readiness.json` 的 `BLOCKED`。

## 2026-08-23 — R2 正式文书法律研究硬门禁

- F03：`FULL_CASE`、`FAST_DELIVERY`、`TARGETED_ISSUE` 和 `RECOVER_RUN` 的每条正式文书图均强制包含唯一 `LEGAL_RESEARCH` 节点；编译结束另行验证，避免后续分支遗漏。
- Core 在 dispatch、advance、prepare 和原子终局四处共用同一事实：正式文书的法律研究必须存在、取得 `RESULT_ACCEPTED` 且结果不含关键 `open_gaps`；缺失、取消或关键法源缺口分别关闭阻断。截止预留取消研究时，run 收敛为 `FINALIZATION/STALLED_RECOVERABLE`，不再错误放行下游或交付带保留正式文书。
- 回归先行证据：新增/改写的最小回归最初分别暴露“无 RULE 争点正式图缺少研究”“研究取消后仍为 RUNNING 并可继续”“终局不识别缺失研究”；修复后 `python -B -m unittest tests.test_s2_matter_store tests.test_s2_public_entry tests.test_s6_qc_finalization` 退出 0，45 tests 全部通过，并覆盖研究结果自身关键缺口。
- 门禁证据：`powershell -NoProfile -ExecutionPolicy Bypass -File .\verify.ps1 -Targeted` 退出 0，19 个 verifier 与 155 tests 全部通过，`blocking failures: 0`。
- 边界：测试使用本地 fixture/CAS，不冒充真实法律研究或真实 KnowledgeProvider；未改变 `rules/current-readiness.json` 的 `BLOCKED`。R3-R7 仍未完成。

## 2026-08-23 — R1 案件材料隔离与 Claim 证据来源

- F01：`MATERIAL_INGEST` 删除调用方 `allowed_root`，只从外置 `LH_LEGAL_MATERIAL_ROOT/<matter_id>` 读取相对路径；绝对路径、越界、symlink/junction 和跨 matter manifest 均关闭拒绝。入口建图前与 NodeTicket 取用前复验同一 Core-accepted manifest 的 `provider_receipts.matter_id` 和正文 `matter_id`。
- F02：Agent Claim 合同只允许 `OPEN` 且 `source_refs` 非空；NodeResult 接受事务只允许 NodeTicket 明示可读的 CAS 引用或当前结果实际产生的 CAS，并在任一无根/不可读引用时整体回滚。
- 回归先行证据：新增三条最小回归最初分别以 “VERIFIED 未拒绝”“不可读 Claim 未拒绝”“ApplicationService 无 material_root 装配”失败；修复后 `python -B -m unittest tests.test_s1_contracts tests.test_s2_matter_store tests.test_s2_public_entry tests.test_s4_providers tests.test_runtime_environment -v` 退出 0，52 tests 全部通过。
- 门禁证据：`python -B tools/verify/verify-runtime-environment.py` 退出 0，10 个运行环境变量闭合；`powershell -NoProfile -ExecutionPolicy Bypass -File .\verify.ps1 -Targeted` 退出 0，19 个 verifier 与 153 tests 全部通过，`blocking failures: 0`。
- 边界：未读取真实客户材料；未调用外部服务；未改变 `rules/current-readiness.json` 的 `BLOCKED`。后续 R2-R7 未完成，不再沿用历史“全量已关闭”口径。

## 2026-08-22 — 发布前 L1-L4 审计与修复固定点

### 范围与发布边界

- 用户授权：完成发布前审计和修复固定点后，用本地 `master` 覆盖远端 `master`。
- 仓库发布与产品激活分离。该授权允许 Git 分支发布，不构成 WorkBuddy 安装、启用、真实案件运行或生产 gate 签署授权。
- 远端只发布经脱敏验证的当前树；旧提交仅保留本地归档引用，不发布归档引用或 tags。
- 仓库快照继续由 `rules/current-readiness.json` 保持 `BLOCKED`；`rules/production-gates.yaml` 只登记 22 个 gate 的 owner/phase/不可跳过属性，不保存动态 PASS/BLOCKED。真实运行态只能来自外置、签封、release/tree-bound activation ledger；离线测试通过不得改写生产状态。

### L1 供应链与发布完整性

- 根因：依赖闭包未全部按 hash 锁定；CI runner 与 Actions 引用可漂移；package allowlist 使用目录前缀；发布包校验没有把 Git mode、NUL 路径解析、包内清单和逐文件 hash 完整闭合。
- 修复：`requirements.lock` 固定 7 个运行依赖及全部下载 hash；其中 `tzdata==2026.3` 为 Windows `zoneinfo` 提供 IANA 时区数据。不入发布包的 `requirements-audit.lock` 固定 29 个 `pip-audit` 工具链依赖及 hash。
- 修复：CI 固定 `windows-2025`；`checkout`、`setup-python` 两种外部 Action 均锁定完整提交对象；运行依赖与隔离审计环境都使用 `--require-hashes`，漏洞审计严格失败关闭，不再调用第三方 pip-audit Action。
- 修复：发布清单改为 133 个排序、去重、大小写无碰撞的 exact files；`prefixes=[]`。测试、文档、Git 元数据、审计工具锁、迁移器和 verifier 不入生产包；72 个闭合 schema、生产 YAML reader、host/activation/incident/acceptance 合同均进入精确闭包。
- 修复：发布器只从固定 commit/tree blob 构建 canonical ZIP；清理继承的 `GIT_*` 与 replace/config 影响，使用绝对 Git executable，复核 Git mode、NUL 路径、Win32 drive/ADS/device/trailing-dot-space/case alias、包内 manifest、SHA256SUMS、SBOM、provenance、依赖闭包和 Ed25519 envelope。`key_id` 为真实公钥指纹，envelope 绑定 gate registry hash。
- 修复：安装服务先固定不可变 package bytes，再校验压缩条目数/大小、canonical envelope、host-sealed 单次授权、operation/path/state、授权期限、nonce、anti-downgrade、原子替换与外置 HMAC ledger；bootstrap anchor、单调 anchor、严格 previous-envelope/epoch 链和双目录锁使删除、截断、回放、降级、并发与硬退出均失败关闭。
- 修复：RepositoryCommitBroker 使用隔离 index 与 `commit-tree`，禁用 hooks 和继承 Git 配置；授权绑定解析后的 repo root、branch、ledger、base ref、sealed diff、Git mode、blob object id、staged bytes、nonce 和 anti-replay，最终 `update-ref` 使用 CAS。授权及 ledger 不得跨 repo/branch/path 复用。
- 修复：pre-push 只接受一次 `checked-out master -> remote master` 更新，并在 outgoing commit 的独立 detached worktree 执行 Full、发布脱敏和 S7；本地、pre-commit、pre-push 与 CI 共用同一全量门禁。
- 修复：S0 对 tracked 文件的 bytes/hash 改为读取 Git index blob，拒绝 checkout 的 `core.autocrlf`/EOL 表现影响发布事实；回归覆盖 CRLF 工作树与 LF blob 不同而清册仍绑定待发布对象。
- 修复：GitHub `windows-2025` 回验暴露两项环境差异：运行锁补齐 `tzdata`；安装回滚测试的 backup 故障注入改用解析后路径，确保 runner 路径别名不使注入漏命中。安装器状态机未放宽。

### L2 隐私、凭证与历史清理

- 根因：跟踪树和历史说明含个人绝对路径、外部运行状态、过时宿主脚本、nightly triage、CodeGraph 数据库及旧执行面；普通发布包路径排除不足以阻止 Git 历史泄漏。
- 修复：删除 `.codegraph/**`、旧 hook/cleanup 脚本、nightly triage、旧升级报告及不再消费的 changelog 历史卷；`.gitignore` 阻止 CodeGraph 回流。
- 修复：删除无消费者的 `tools/legal-data/**` 旧数据库、蒸馏队列、参考文档和清单；材料、知识、计算与期限只经当前 provider port，法律正文不在本仓库静默兜底。
- 修复：上位施工方案中的本机路径改为语义占位符；当前 Changelog 只保留无个人标识的现行结论。
- 修复：新增 publication sanitizer，扫描 tracked 与未忽略 untracked 文件，拒绝个人绝对路径、UNC/扩展 UNC、私网拓扑、邮箱、手机号、身份证号、案件当事人标题、常见 token、五类 PEM 私钥头、明文凭证、未知二进制和退役运行标记；本机 named pipe 与文件路径分型，不保留无条件二进制豁免。
- 发布策略：以洁净单根提交发布当前树，阻断旧远端提交继续出现在分支历史；远端对象最终物理回收仍由托管端 GC 决定。

### L3 语义、权限与运行时真实性

- 根因：初始任务可在用户确认前编图；新任务建议缺少同 run 决策闭环；HostEvidence、视觉回执和测试旁路存在由调用方自报或注入的空间；运行时 YAML 解析器放在 verifier 目录。
- 修复：MatterStore schema v5 新增 task plan、用户决定、历史和 graph revision。初始法律请求先公开规范化 `task_items` 与可复算的 `proposed_tasks_hash`，返回 `NEEDS_TASK_DECISION`；签名决定后才建 run/graph。
- 修复：初始决定支持确认、拒绝、修改；执行中 proposed task 保持同 run 等待用户决定，接受后编译含交付链与 QC 的完整最小分支，并递增 graph revision。
- 修复：任务决定绑定 plan、matter、run、revision、任务 hash、用户消息 hash、subject、nonce、期限和固定受保护密钥；重放、过期、跨 matter/run 和篡改均拒绝。
- 修复：WorkBuddyHostAdapter 只接受外置状态根中的签名、限时 host probe 和受保护宿主事件；probe 绑定当前 executable/plugin tree，成功轨迹必须只有一个 child session，事件时间在 dispatch 窗口内单调递增；五个生产 Agent 身份、ticket、session、transcript、result 和 broker signature 必须一致。
- 修复：NodeResult 不再接受测试模式或调用方直传结果；每个节点按严格 schema 提交精确 `outputs[{output_kind,artifact_sha256}]`，必须与节点 `required_outputs` 完全相等并逐项 CAS 复核。dispatch 使用可直接回读的 CAS 业务引用，包含请求目标、问题、主张、缺陷、已确认任务及依赖结果/产物；旧未封存结果迁移失败关闭。
- 修复：新 RULE 争点会生成同 run 的签封 task plan 并原子进入 `WAITING_USER`；确认后才扩出完整法律研究/交付/QC 分支。人工决定、缺陷修复和 gap 接受均绑定 source run 或可验证的 `RECOVER_RUN` 后代，不得跨 matter、兄弟 run 或祖先反向解锁。
- 修复：运行时路径必须为绝对目录并拒绝 symlink/junction、状态根与插件根重叠、受保护密钥逃逸；测试 fixture 不能改变生产路径合同。
- 修复：YAML reader 移入生产 harness；wrapper 从已安装插件根解析入口并运行 preflight；9 个运行环境变量由 `rules/runtime-environment.json` 闭合集合约束。
- 修复：测试 fixture 生成真实 HMAC TaskPlan、host probe、事件和 broker/importer 证据；生产代码中测试旁路标记为零。

### L4 激活、验收与失败关闭

- 根因：激活命令、授权消费、host receipt、终局回执和 ledger 的字段及 hash 绑定不足；完成图会被提前标为 TERMINAL；formal fills 可由 CLI 任意注入；安装目标、状态根与 ledger 可形成危险路径关系；验收分母可与 readiness blocker 漂移。
- 修复：ActivationController 闭合命令、receipt、authorization consumption、时间窗、release/tree/profile/manual bundle、publisher、状态迁移和幂等语义；publisher key 与 authorization key 必须独立。
- 修复：激活 ledger 使用显式 bootstrap、整账 HMAC、单调 anchor 和跨进程目录锁；44 份 gate report 按 owner 使用独立 key，绑定 release/evidence/有效期及 PRE→LIVE 时序。删除、回滚、篡改、重复 nonce/命令、未来/过期报告和状态跳跃均拒绝。
- 修复：安装授权闭合 13 字段，安装树、状态根、ledger 必须是互不包含的绝对路径；卸载前必须存在持久状态，且授权同时绑定三个路径。
- 修复：图完成只进入 `FINALIZATION/RUNNING`；MatterStore 从 output type 内生三 QC 分母，复算 HMAC `qc_basis_hash`，并在唯一原子终局入口重验当前 graph、节点、CAS、缺陷、QC、期限取消活动、accepted gap、时间顺序和产物归属。旧 QC、调用方伪报 PASS、伪 DocumentReceipt、无因果 FIXED 和省略保留项均不能 terminalize。
- 修复：正式文书改为 prepare/commit 两段式；fills 必须来自当前 `document_check_and_delivery` 节点的 CAS 产物并出现在 PASS receipt 中。十类模板、四类表达语料、manual receipt、用户授权和视觉 key 均为外置 hash-bound readiness，prepare 与 commit 两次复验。Win32 文件名、唯一正式产物、DocumentReceipt HMAC/时间/QC/合同绑定全部关闭；签封 promotion intent 支持 FS promotion 后硬退出幂等恢复，且首份 intent 原子获胜，预存或并发覆盖均拒绝。
- 修复：公共入口补齐 QC、非正式终局、正式 prepare/commit 命令；非正式交付也只能引用适配交付节点的受管产物。
- 修复：S9 默认 `CLOSED_BLOCK`；只有 release/package-bound 的 44 份报告、五类业务、性能、成本和独立律师审查由不同 owner 签封并完整通过时才可 PASS。`security_contracts` 不再固定 PASS，raw gold/rubric/evaluator payload 禁止进入运行包。
- 修复：非 Benchmark 法律运行在 start、dispatch、result、advance、QC、非正式终局、正式 prepare/commit 每步复验 host/manual/finalization/activation；纯白名单工具保持前置旁路。签封 IncidentSignal 只能把 `ACTIVATED_OBSERVING` 降为 `DEGRADED`，停止新任务并要求人工接管；不得自动恢复、调参、修复、提交、发布或回滚。
- 结果：控制器可验证，不代表已激活；本轮未安装插件、未写 WorkBuddy registry、未创建真实 activation ledger、未消费最终激活授权。

### 本轮验证记录

- 主 Agent 聚焦复验：105 项高风险单测通过；完整离线单测分母 149 项，全部通过。
- 合同与运行面：72 个闭合 schema、5 份 RoleContract、288 条正负矩阵；S2/S3/S6/S7/S9/S10、运行环境、开发门禁和 publication sanitizer 全部通过。sanitizer 检查 251 个当时 tracked/untracked 路径，0 findings。
- 供应链独立复算：22 个包内 Python 文件 AST/内部导入 0 缺口，96 个包内 JSON 0 解析错误；运行依赖 7 项、审计工具依赖 29 项均 exact pin + hash；删除面没有存活 runtime/config 消费引用。
- 发布门禁：S7 verifier 和 23 项 release 单测通过，覆盖确定性双构建、canonical envelope、签名/篡改/撤销、授权、ledger 回放/降级/删除/并发、Git mode/object/config/env、Win32 路径、checkout EOL 独立性及 state 保留。
- 最终 S0 重建、两轮无变更 Full、最终根提交双构建、远端覆盖和 fresh-clone 回验属于提交/发布固定点，精确 SHA、tree、包 hash 与远端结果写入本次外部发布回执；Changelog 不自引用尚未生成的 commit hash。

### 当前外部阻断

以下输入或验收尚未取得，不能由本地实现或离线 fixture 替代：

- 合格 WorkBuddy 宿主及真实插件发现、五身份 child session 证据；
- 外部现行法知识 provider；
- 十类真实 DOCX 模板；
- 用户本人确认的四层实务说明书；
- 脱敏真实业务材料；
- evaluator-only gold 与 rubric；
- 独立律师盲审；
- 22 个 gate 的 PRE/LIVE 共 44 份有效签名报告；
- 目标 Windows build 上的 marketplace 安装面与 SCM commit broker service/ACL 实测；
- 最终激活授权。

### 口径修正

- 【修改位置】当前结论、历史索引和发布口径。
- 【修改内容】删除已退役架构及含个人环境信息的历史叙述；将“禁止 push”的旧施工期口径改为“本轮允许发布洁净当前树，但仍禁止安装和激活”。
- 【修改原因】用户已明确授权覆盖远端；同时必须区分代码发布授权与生产启用授权，并消除旧 Git 历史中的敏感信息。

## 2026-08-22 — S0-S10 当前架构收敛摘要

- S0-S1：以动态处置清册、closed schemas、生成物 hash 和五份 RoleContract 建立单一事实与合同权威。
- S2：MatterStore、CAS、Issue/Claim/Defect、attempt、NodeResult 和 Activity 在单一事务面闭合；旧多文件状态核和兼容执行器退役。
- S3：WorkBuddy adapter、broker、importer 和 HostEvidence 失败关闭；通用 Agent 不得冒充五个生产身份。
- S4：材料页覆盖、知识、金额、期限四类 provider 均以 receipt 入账；外部知识不可用时返回 open gap，不用仓库旧法源兜底。
- S5：旧 practice/persona/evolution/runlog 多权威退役；个人经验只通过用户确认的外置四层说明书选择性读取。
- S6：三 QC、Defect 状态机、外置 Word 模板、视觉回执和原子终局闭合；缺真实模板时不宣称生产可用。
- S7：确定性包、签名 envelope、安装器、commit broker、SBOM、依赖锁和生产 gate 注册表闭合。
- S8-S9：隔离演练、性能/恢复/隐私/验收框架完成本地部分；真实宿主、真实业务材料和独立验收保持外部阻断。
- S10：激活只能由签名授权进入观察态；独立签封 incident 只能降级并停新任务。自动启用、恢复、回滚和修复均不存在。

## 长期有效工程决策

- 机器观察、人工决定、工程施工、独立验证、人工启用。
- 初始任务必须确认；运行中新问题保持 `proposed_task`，用户决定后才扩图。
- Lifecycle 独占节点状态、派发、返工和终止；case-conductor 不拥有机械调度状态。
- 一个节点一个真实 session；仅允许五个生产 Agent 身份；中间编排 subagent 禁止。
- 个人实务经验与现行法知识分离；法律正文、案例规则和法源状态由外部固定版本知识库提供。
- 自动自进化已取消。观察器只能记录脱敏信号并生成人话建议，不能改代码、合同、路由、参数或发布状态。
- verifier 证明合同与运行事实，不冻结不可用状态；迁移 verifier 完成后可退役，生产成果 verifier 按真实消费者保留。
- 发布、安装、激活是三种独立授权；测试绿灯只证明门禁通过，不等于安装或启用。
