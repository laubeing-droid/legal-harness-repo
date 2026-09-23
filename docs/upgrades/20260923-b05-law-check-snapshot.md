# B05 案件核对快照账（harness.save_law_check_snapshot / read_law_check_snapshot）

日期：2026-09-23。基线 `6182d371`（0b §3.2 账本机制）。本记录只写实际落地的差量与已验证行为；未执行的生产验收照实列为未闭合。

## 已落地

### schema v11 → v12：一张表

- 新表 `law_check_snapshots(matter_id, snapshot_id, revision, snapshot_sha256, snapshot_json, created_at)`，主键 `(matter_id,snapshot_id,revision)` 使旧版本无法被覆盖，`CHECK(revision >= 1)`。`snapshot_json` 保存提交原文的规范 JSON 字节，`snapshot_sha256` 是读回校验基线。
- 迁移仍是**增量式**：v9/v10/v11 根打开时按 `SCHEMA_MIGRATIONS` 逐版 `CREATE TABLE IF NOT EXISTS`，既有行不动；`MigrationTests` 断言 v9 根升到 `"12"` 且新表在旧根上落地。`verify-harness.py`/`verify-s6-qc-finalization.py` 的 schema 钉值同步 11→12，前者的建表探针增列 `law_check_snapshots`。

### 写：`harness.save_law_check_snapshot`

- 入参见冻结草案 `SaveLawCheckRequest{scope,key,snapshot}`（主仓 `contracts/source/plan-v4.2-runtime-contracts.json` 的 `$defs` 是唯一字段定义，本仓不重命名、不扩字段）。
- 幂等属于 CommandKey：同 `requestId` + 同快照内容 → `command_receipts` 直接重放原结果（同 `snapshotRef`、同 revision，账本不增行）；同 `requestId` + 不同内容 → `idempotency_conflict`。幂等命令载荷携带快照摘要，所以"内容"真实参与键判定。
- 版本只追加：revision = 本案快照链 `MAX+1`；`expectedRevision` 给定时必须等于当前链头，否则 `revision_conflict`；写路径只有 INSERT，没有 UPDATE/DELETE。`supersedesSnapshotRef` 必须指向本案已存在的快照版本，否则 `ref_not_found`。
- 快照身份由账本给出：`{matterId}-snapshot`（`owner=harness`、`kind=law-check-snapshot`、`version` 为 revision 十进制串），回执 `{matterId}-receipt`；返回 Ref 的 `digest` 为 null，与草案示例一致。快照链同时登记进 `object_revisions`（与 `_save_versioned` 同一模式），供通用对象视图与 `targetId/expectedRevision` 语义使用。
- 结构校验逐层闭合（快照 / assessment / condition / legalBasis / 每个 Ref）：字段缺失、字段多余、枚举越界、`version` 非 `^[1-9][0-9]*$`、文本为空全部类型化拒绝；未定义字段不得进入账本。

### 两条铁律

- **跨案件直接拒绝**：`scope.kind` 非 matter、案件不存在、快照正文 `matterId` 与 scope 不符、任一 case-owned Ref 的 `matterId` 指向他案 → `scope_mismatch`；`owner=harness` 的 Ref 必须带 `matterId`，否则 `law_check_ref_scope_missing`。读侧在查询之前先按引用声明的 `matterId` 拒绝，他案引用不会被"查不到"掩盖。
- **机器快照的"律师已复核"恒空**：提交 `reviewDecisionRef != null` → `law_check_review_decision_machine_snapshot`；账本行与读回正文该字段均为 `null`；`outputLabel` 固定为 `候选/待律师核验`，`overallStatus` 只允许 `candidate`/`pending_legal_review`。人工复核仍走既有 `record_human_decision` 权威，本账不代它记状态。

### 读：`harness.read_law_check_snapshot`

- 不传 `snapshotRef` 读本案链最新；传 Ref 读历史版本；两者同形返回 `{snapshotRef, snapshot, freshness}`。历史读的 SQL 始终带 `matter_id=?`，所以一个谎称本案的引用（`matterId` 写成本案、`id` 是他案链）只会 `law_check_snapshot_not_found`，不会漏出他案行。
- 读回时以 `snapshot_sha256` 复核正文规范哈希，漂移即 `law_check_snapshot_digest_drift`；本案无快照 → `law_check_snapshot_not_found`（不是"空快照"，也不是 unknown）。
- `receiptRef` 是按 `change_events` 序列同事务算出的引用（`{matterId}-receipt`，`version`=revision），账本不为它单列一行；草案 `SavedLawCheck` 只要求这一个字段，回执的可查性走 `audit.read`/`events.poll`。01 若需要按引用直读回执，须由 01/总控先登记该语义。
- `freshness` 只报本账能证明的事，绝不按日期推断：被同链更高版本取代、或 case-owned 来源**在本案账本内**已前进到更高 revision／离开 `active` 状态 → `stale`；case-owned 来源在本案查无记录 → `unknown`；链头且所有可核来源一致 → `current`。
- 来源是否前进一律按 `matter_id` 查业务表（`case_facts`/`case_issues`/`procedure_events` 的 `MAX(revision)`），**不查** `object_revisions` 的 revision：那张表按 object_id 全局唯一，两案可同名，用它会让他案的同名写入把本案已前进的来源谎报成未变。`object_revisions` 只用来取 `state`，且仅当该行 `matter_id` 就是本案时才据此判 `stale`——残留偏差只会多报过期，不会假报最新。外部 provider 归属的规则版本不由本仓掌握效力状态，故既不证实也不证伪。
- **与草案示例的已知分歧（需 01/总控裁决）**：`x-case-examples.synthetic-case-*.saveRequest` 是 transport-only 向量，其 `factRefs` 指向一个任何账本都不存在的合成事实，所以按上条规则忠实重放该向量读回 `unknown`，而示例的 `readResult.freshness` 写的是 `current`。存储侧与 `savedResult` 逐字段一致（有测试），只有这一个字段不一致；把"查无记录"当成"最新"违反本工作区"证据缺失=UNKNOWN、fail-closed"的通则，故本仓保持 `unknown`，并在测试里钉住该行为等待草案澄清。
- 读回时先用 `_validate_law_check_snapshot` 复核存储结构再做来源遍历：被手工改旧/改形的行报 `law_check_snapshot_row_invalid`，不抛 `KeyError`。`snapshotRef` 还要求 `owner=="harness"`，他主归属的引用在查询前即拒（`law_check_ref_owner_invalid`）。

### 公共面

- `provider_registry.HARNESS_PROVIDER_METHODS` 增两个方法名并显式绑定 `HarnessUnits` 实现；注册表仍是闭 dict，未知名保持 `MethodNotWhitelisted`。桥侧（01）的方法登记不归本仓。

## 测试

`tests/test_jusbench_business_contracts.py::LawCheckSnapshotTests`（13 项；真 `MatterStore`/CAS，全合成数据，无 mock）：两案件×两法律版本全流程（含重启回读、两案互不可见）、同键重放返回同快照且账本不增行、同键换内容拒绝、`expectedRevision` 竞争拒绝、跨案读写与不存在案件、机器快照复核字段恒空、`current/stale/unknown` 三态、字段合同逐项拒绝、`supersedes` 悬空引用、注册表绑定与未知名拒绝；另有三条独立盲审后补的回归：跨案同名 object_id 不得把已前进的来源洗成 `current`、契约合法的超长 version 与枚举位塞 list/dict 必须是类型化拒绝而不是 `OverflowError`/`TypeError`、被手工改形的存储行报 `law_check_snapshot_row_invalid` 而不是崩。其中"引用谎称本案"一条按 `id` 与 `matterId` 反向组合写，删掉读 SQL 的 matter 过滤即失败。

## 受保护面与授权记录

AGENTS.md 把 verifier 与测试列为受保护面，本轮只动被迫项：`tools/verify/verify-harness.py`、`tools/verify/verify-s6-qc-finalization.py` 的 schema 钉值 11→12，以及 `tests/test_business_selection.py` 的版本断言（不改则门禁与迁移测试硬失败）。首次提交另两处越界已在复审后处理：往 `verify-harness.py` 建表探针里加 `law_check_snapshots` 已撤回（不属该验证器职责面）；`MigrationTests` 里"v12 新表要在既有 v9 根上落地"的断言保留（它正是本轮迁移本身的验收）。锁文件、`.env`、公共入口、五身份、`manuals/**`、路由、合同与 Git 历史未动。

## 边界如实

- 本仓不落草案的 JSON Schema 资产；字段权威在主仓草案，两侧漂移时以草案为准修本仓（freshness 对草案示例向量的分歧已单列，待 01/总控裁决）。
- `freshness` 不是法律适用性判断，也不是法源效力核对结论；法源正文与效力状态由外部 KnowledgeProvider/codices 维护。
- 02 卡 §02-4 的 **B03 发布消费门仍未实现**，01 的桥注册未做：两个新方法在产品侧可调用之前，"案件法律核对"联通只到本仓账本边界。
- 本轮未 push、未打包、未激活；`rules/current-readiness.json` 保持 `BLOCKED`。

## 后记：草案分歧已裁决（2026-09-23）

01/总控裁决选 A1：主仓草案 `x-state-rules.snapshot` 补"case-owned 引用查无在账
记录报 unknown、不判 current（证据缺失 fail-closed）"语义，同名 md §4.1 读回语义
同步（主仓 `jusbench-repo` 提交 `bfafaf6`，草案 27 项结构测试绿）。本仓实现与该语义
一致，零改动；上文两处"待 01/总控裁决"就此关闭。
