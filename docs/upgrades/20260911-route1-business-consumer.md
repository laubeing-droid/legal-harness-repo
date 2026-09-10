# Route-1 业务根消费侧落地（H00–H19）

日期：2026-09-11。基线 `61de5c53`。本记录只写实际落地的差量与已验证行为；未执行的生产验收照实列为未闭合。

## 已落地

### H00 CI 历史基线

- `.github/workflows/core-portability.yml`：checkout `fetch-depth: 0`。此前 depth-1 克隆读不到 `1dab9b18`，`git cat-file -e <ref>:verify.ps1` 失败报 `baseline_ref_unverifiable`，后续 core tests 被跳过。
- `tools/contracts/check_breaking.py`：区分"基线 commit 对象缺失"（新增诊断 `baseline_commit_unavailable`，浅克隆时追加 `:shallow_checkout_fetch_full_history`）与"commit 在但文件缺失"（原 `baseline_ref_unverifiable`）。breaking 检查保留，未改为 HEAD、未加 continue-on-error。本地全历史下对 `1dab9b18` 通过。

### H01/H11 I0 宿主保管与原子终局（schema v9 → v10）

- `MatterStore` SCHEMA_VERSION 10。迁移为**增量式**：v9 根打开时按 `SCHEMA_MIGRATIONS` 逐版执行 `CREATE TABLE IF NOT EXISTS` 新表 DDL 并更新 metadata；旧案件/CAS/个人采用记录原样保留（有测试）。v8 及以下仍按既有政策拒绝并给出 reset 指引。迁移中断幂等（IF NOT EXISTS 可重放）。
- 新表四张：`business_input_snapshots`（内容寻址不可变 I0 快照，CAS 存字节）、`business_task_selection`（revision 化选择指针，乐观并发检查）、`business_run_links`（run↔task↔selection↔JC run/checker/结果绑定，密封后不可改）、`business_delivery_checks`（PENDING/VERIFIED/STALE/REJECTED/COMPLETED 状态机）。
- 权限边界：这些表只有 Core 方法可写，NodeResult 通道无法触达；Agent 不能覆盖预期输入、选择指针或核验结论。
- 选择语义：`expected_current_revision` 不匹配即 `business_selection_revision_conflict`（BC04 不允许同版本参数偷换指针）；用户新参数是合法新 revision，旧 revision 与旧结果保留历史可回读（BC05）；进程重启从同一 state root 恢复原 selection（BC06，有测试）。
- `finalize_business_delivery`：单事务内复核 check=VERIFIED、当前 revision 与期望一致、artifact bindings 字节一致方可 COMPLETED。revision 或字节变化时在**独立事务**落 STALE（失败尝试回滚不吞掉裁决）并拒绝（BC27）。COMPLETED 不可改写，重复提交同一 finalize 为幂等 no-op。

### H02 类型化输入（`business/inputs.py`）

- I0 七段闭合结构（context/spec/model/requirement/sources/assets/execution_profile）；20 个 Context 维度闭字段、缺失即错、`not_applicable` 显式；金额/概率/阈值只能是有理数字符串（float/bool/NaN/Infinity/小数点串全拒）；world key 唯一原子且位置映射显式；`expected`/`checker_callback`/`approval` 等答案型字段结构化拒绝；严格 JSON 解码拒重复键与 NaN 常量；encode→decode→encode 结构与字节均等（BC02）。claims 不在此层切片——无 issue 绑定的主张整包上行（BC40）。

### H03/H04/H05 第二三路消费（`knowledge_packs.py`）

- 版本不可变：同 pack+version 再导入内容不同（正文或任何元数据）→ `pack_version_conflict` 拒绝，生产者必须发新版本（BC30）。同内容重导入为 no-op。
- 整记录快照：存储行增加 `record_sha256`（正文+属性+来源合成哈希），search 返回、read_record 校验，漂移即 `record_snapshot_hash_drift`——不再只有 body_sha256 绑定。
- 七轴映射：`normalized_axes` 读 R2 `attributes.route2.axes` 与 R3 `attributes.route3.record.axes`，R3 的 `delivery` 映射为共同 `protected_output` 且原字段保留；SUPPORTED/UNKNOWN/NOT_APPLICABLE 原值透传；外层 `candidate_status` 与内层 `semantic_review` 冲突保留为 conflict 条目，不用高标签覆盖低证据（BC08）。
- 退休 overlay：`retirements.json` 本地可回放；指令必须带 producer/pack_id（可再限定 version/record_id/snapshot_id），producer 与本地导入不符则无本地效果；退休记录从默认检索移出、历史检索显式可见且带 retirement 标记、记录本体仍可读取；不删历史、不解确认个人包（BC31）。
- 版本选择检索：`search` 默认只看各 pack active 版本（personal_practice 为确认版，其余为最新导入），`include_history=True` 显式回看并标 historical。
- 候选消费：`candidates(kind)` 返回工具/规则候选，`wired`/`compiled` 恒为 False/`candidate`——导入不等于接线，外部命令只是资料（BC32）。

### H07 JC 适配（`integrations/jc_adapter.py`）

- `business_capabilities()`：只认客户端自declared的 `business_capabilities()`；真实 JC（e6be0c5）与测试替身都如实返回不支持。不从旧调用成功推断能力。
- `evaluate_business`：未声明 `jc-business-root/1` 即抛 `JCBusinessUnsupported`（类型化），**不剥字段重试**（BC10）；`business_results` 缺失或 task 缺项按合同违例拒绝。业务-only 请求允许空规范查询。
- `verify_business_delivery`：verify-only，零求值；artifacts 只收固定两个文件名的实际 bytes，拒绝路径字符串与任意文件名。
- 旧 `evaluate`/`JCTestDouble` 行为不变；替身显式声明业务能力为 False。

### H08/H15 结果投影（`business/projection.py`）

- R/C/U 名称锁定渲染（原始带符号/非负可主张/非负超付）；EXACT/INNER/OUTER/PENDING 各自文案；INNER 只说"已找到子集"，区间端点不称合法全范围；pending 世界显示为"未决不是被排除"；`empirical_status` 非 calibrated 必然出现"合成/未校准推演，不等于法院认定，不是真实胜率"；open_obligations/assumptions 强制保留在正文中；run 级汇总显示未决项"不会被已决项吸收"。冻结主例数值逐字透传（BC13–16、BC20 有测试）。

### H09/H10 交付链（`business/delivery.py` + 门面）

- Harness 拥有渲染器：`conditional_principal.txt`/`calculation.json` 由存储的 JC 结构结果确定性渲染（数值不经浮点，直接有理数字符串排版）。
- `stage_and_verify`：写 staging → 逐文件读**实际磁盘 bytes** → CAS 存 bytes → `record_business_delivery_check` → JC verify-only。核验决定写入 check（VERIFIED/REJECTED 附原因）。
- `finalize_delivery`：先按当前字节重建 bindings 提交 `finalize_business_delivery`（原子门槛），随后 staging→final 同目录改名，改名后**再哈希**交付文件。BC22/23 的完整字节级检查语义在真实 JC checker 一侧，本仓保证提交给它的就是实际 bytes。

### H12/H13 复用与边界

- `ReuseBasis` 新增 `BUSINESS` scope：basis = 该案全部当前业务选择的 (task, revision, snapshot_ref)。输入换版只失效业务依赖结果，无关事实/法源/策略复用不受影响（有测试）。
- 跨案隔离：快照/链接/核验读取全部要求 matter 匹配，异案读取 `MatterConflictError`（有测试）。未新增全局门禁或密钥。

### H14/H16 编排门面（`application/service.py`）

- `select_business_input` / `dispatch_business_task` / `render_business_delivery` / `verify_business_delivery` / `finalize_business_delivery`。派发时输入只能来自 Core 快照（调用方不能塞 expected）；`jc_adapter` 未组合时返回 `CLOSED_BLOCK/jc_adapter_not_composed`，不伪造求值。业务任务身份带 issue_id/requirement_id（trace 锚点）；134 项需求与三领域流程仍按原任务逐项扩展，当前落地的是这条输入→求值→交付链本身。

### H17/H18 测试与 CI

- 新套件六份：`test_business_inputs`(12)、`test_business_selection`(14)、`test_business_packs`(15)、`test_business_projection`(11)、`test_business_delivery`(8)、`test_business_delivery_integration`(2，真实 JC)。旧 `test_u8_reuse` 的 scope 词汇断言按计划内扩展更新（+BUSINESS）。
- workflow 增设 Route-1 业务套件 job 段与 `tools/release/report_version_tuple.py` 版本元组输出（repo commit、schema 10、合同版本、能力声明、`declared_deployed:false`；job/skip/error 分别可辨，BC35）。

## 未闭合（如实）

- 真实 JC 尚未声明 `jc-business-root/1`：正向求值/verify-only 生产路径未与真实 JC 走通，集成测试当前验证的是显式未支持路径。JC 侧交付后，同一套件自动覆盖正向路径。
- 整机 H17 联调（安装 wheel、仓外目录、篡改/恢复/并发全套真实日志）需双仓安装产物就绪后执行；本轮未运行，也未声称通过。
- 本轮本地未触发远端 CI；workflow 变更以待运行记录为准。真实胜率/校准、DOCX 纳入数学根、134 项逐项语义验收等均按原任务保留未动。

## 升级与回滚

- schema v10 为增量迁移，老 v9 根直接打开即自动升级，无需 reset；回滚到旧代码（schema 9）遇 v10 根会按既有政策拒绝——先备份 `state/` 再降级。
- 个人包确认、退休 overlay、选择历史全部是可回放普通记录；无新密钥、无审批平台、无全局开关。
