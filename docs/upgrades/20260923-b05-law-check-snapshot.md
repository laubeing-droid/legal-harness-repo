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

- 不传 `snapshotRef` 读本案链最新；传 Ref 读历史版本；两者同形返回 `{snapshotRef, snapshot, freshness}`。
- 读回时以 `snapshot_sha256` 复核正文规范哈希，漂移即 `law_check_snapshot_digest_drift`；本案无快照 → `law_check_snapshot_not_found`（不是"空快照"，也不是 unknown）。
- `freshness` 只报本账能证明的事，绝不按日期推断：被同链更高版本取代、或 case-owned 来源在账本内已前进到更高 revision／离开 `active` 状态 → `stale`；case-owned 来源在 `object_revisions` 无记录可核 → `unknown`；链头且所有可核来源一致 → `current`。外部 provider 归属的规则版本其效力状态不由本仓掌握，故既不证实也不证伪（草案 `synthetic-case-*` 示例在此情形下即为 `current`）。

### 公共面

- `provider_registry.HARNESS_PROVIDER_METHODS` 增两个方法名并显式绑定 `HarnessUnits` 实现；注册表仍是闭 dict，未知名保持 `MethodNotWhitelisted`。桥侧（01）的方法登记不归本仓。

## 测试

`tests/test_jusbench_business_contracts.py::LawCheckSnapshotTests`（9 项；真 `MatterStore`/CAS，全合成数据，无 mock）：两案件×两法律版本全流程（含重启回读、两案互不可见）、同键重放返回同快照且账本不增行、同键换内容拒绝、`expectedRevision` 竞争拒绝、跨案读写与不存在案件、机器快照复核字段恒空、`current/stale/unknown` 三态、字段合同逐项拒绝、`supersedes` 悬空引用、注册表绑定与未知名拒绝。

## 边界如实

- 本仓不落草案的 JSON Schema 资产；字段权威在主仓草案，两侧漂移时以草案为准修本仓。
- `freshness` 不是法律适用性判断，也不是法源效力核对结论；法源正文与效力状态由外部 KnowledgeProvider/codices 维护。
- 02 卡 §02-4 的 **B03 发布消费门仍未实现**，01 的桥注册未做：两个新方法在产品侧可调用之前，"案件法律核对"联通只到本仓账本边界。
- 本轮未 push、未打包、未激活；`rules/current-readiness.json` 保持 `BLOCKED`。
