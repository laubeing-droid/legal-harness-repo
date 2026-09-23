# 交接给 zcode：B05 之后的接手点（2026-09-23）

写于 `legal-harness-repo` 案件账本仓 B05 收口之后。本文只写**已执行验证过**的事实与待办；
每条都给了复验命令。读它的人默认零上下文，所以按 §6 顺序读，不要从记忆推断。

## 0. 一分钟版

- 本仓要做的事已完成并提交：`harness.save_law_check_snapshot` / `harness.read_law_check_snapshot`
  落在既有案件账本上（schema v12 一张表），全量门禁绿，未 push。
- 本仓**没有**剩余实现工作。剩下的四项里，两项不归本仓（01 桥注册、B03 发布门），
  一项要你给上级卡拿裁决（freshness 与草案示例的分歧，§3A），一项是历史欠账（§3C/§3D）。
- 最容易踩的雷：`jusbench-repo/.local/checkouts/**` 是指向各仓真实工作树的 **NTFS junction**，
  不是克隆。你在 `legal-harness开发区` 改的，就是主仓桥 import 的那一份；不存在"另一棵树要同步"。

## 1. 当前事实（全部已执行核对）

| 项 | 值 | 怎么自己验 |
|---|---|---|
| 分支/HEAD | `master` @ `e77963b8`（上一提交 `6bee592a`，再前 `6182d371`） | `git log --oneline -3` |
| 未 push 提交 | 12（`origin/master` 仍在 `f801fe62`） | `git rev-list --count origin/master..HEAD` |
| 全量门禁 | 477 tests、`OK (skipped=13)`、`[SUMMARY] blocking failures: 0` | `powershell -NoProfile -ExecutionPolicy Bypass -File ./verify.ps1 -Full` |
| 定向门禁 | 只要动过 `tests/**` 或 `tools/verify/**`，`-Targeted` 必回落 `-Full` | `tools/verify/affected_checks.py:60` |
| doctor 前置 | 本机需 `cryptography==50.0.0`（与 `requirements.lock` 一致）；装 48 会红 | `python -B tools/verify/doctor.py` |
| 快照测试 | 13 项，全合成、真 MatterStore/CAS、无 mock | `-m unittest tests.test_jusbench_business_contracts.LawCheckSnapshotTests -v` |

## 2. B05 语义：不要"顺手改进"的地方

字段唯一定义在主仓 `jusbench-repo/contracts/source/plan-v4.2-runtime-contracts.json`
（`$defs` 的 SaveLawCheckRequest / CaseCheckSnapshot / SavedLawCheck / ReadLawCheckRequest /
ReadLawCheckResult，以及 `x-state-rules.snapshot|crossScope|humanReview`）。**该文件只读，本仓不重定义、不改名、不加字段。**

- 幂等属于 CommandKey：同 `requestId` + 同快照内容 → 重放原结果（同 `snapshotRef`，账本不增行）；
  同 `requestId` + 异内容 → 拒绝。幂等命令载荷携带快照摘要，所以"内容"真的参与键判定。
- 版本只追加：revision = 本案链 `MAX+1`，只有 INSERT；`expectedRevision` 给了就必须等于链头。
  `supersedesSnapshotRef` 必须指向本案已存在的版本。链头快照 id 固定为 `{matterId}-snapshot`，
  回执 `{matterId}-receipt`，返回的 Ref `digest` 为 null（与草案示例一致）。
- `freshness` 只报账本证得明的事：`stale` = 被同链更高版本取代，或 case-owned 来源**在本案**
  已前进/离开 `active`；`unknown` = case-owned 来源在本案查无记录；`current` = 链头且可核来源一致。
  来源是否前进一律按 `matter_id` 查 `case_facts`/`case_issues`/`procedure_events` 的 `MAX(revision)`
  （`units.py` 的 `_CASE_VERSIONED_SOURCES`），**不许**改回读 `object_revisions.revision`：
  那张表按 object_id 全局唯一，两案同名事实会互相冲刷 revision，实测会把已前进的来源洗成
  "最新"（假最新，方向最坏）。`object_revisions` 现在只用于取 `state` 且要求 `matter_id` 匹配。
- 两条铁律：跨案的 scope / 正文 `matterId` / 任一 case-owned 引用 → 查询前 `scope_mismatch`；
  `read` 还要求 `snapshotRef.owner=="harness"`。机器快照 `reviewDecisionRef` 非空即拒，
  读回恒 `null`；人工复核只走既有 `record_human_decision`，本账不代记状态。
- 具名错误码（都是 `UnitsError`，`str(e)` 即码；改动时保持具名，不要退化成裸异常）：
  写入与校验 `law_check_snapshot_invalid`、`law_check_schema_version_invalid`、
  `law_check_output_label_invalid`、`law_check_overall_status_invalid`、
  `law_check_review_decision_machine_snapshot`、`law_check_supersedes_kind_invalid`、
  `law_check_assessment_invalid`、`law_check_assessments_invalid`、`law_check_condition_invalid`、
  `law_check_conditions_invalid`、`law_check_condition_state_invalid`、`law_check_decision_invalid`、
  `law_check_review_status_invalid`、`law_check_presentation_invalid`、`law_check_citation_use_invalid`、
  `law_check_reasoning_steps_invalid`、`law_check_legal_basis_invalid`、`law_check_basis_support_invalid`、
  `law_check_basis_url_invalid`、`law_check_ref_fields_not_closed`、`law_check_ref_version_invalid`、
  `law_check_ref_scope_missing`、`law_check_snapshot_invalid`；账本冲突 `idempotency_conflict`、
  `revision_conflict`、`ref_not_found`、`scope_mismatch`、`ref_owner_unknown`、`fields_not_closed`、
  `fields_missing`；读回 `law_check_snapshot_not_found`、`law_check_snapshot_digest_drift`、
  `law_check_snapshot_row_invalid`、`law_check_ref_kind_invalid`、`law_check_ref_owner_invalid`。
- 已故意留下的两个不对称，别当 bug 顺手"修"：`supersedesSnapshotRef` 做存在性检查而 `factRefs`
  不做（事实查无记录 → 读回 `unknown`，不是写入拒绝）；`receiptRef` 是按 `change_events` 序列
  同事务算出的引用，账本不为它单列一行。

## 3. 待办与待决

### 3A. 需要 01/总控裁决：freshness 与草案示例差一个字段（**卡住，不是本仓能定的**）

忠实重放 `x-case-examples.synthetic-case-*`：`savedResult` 与 `readResult.snapshot` 逐字段一致，
但 `freshness` 本仓返回 `unknown`，示例写 `current`——该向量的 `factRefs` 指向任何账本都不存在的
合成事实。本仓按工作区通则（证据缺失=UNKNOWN、fail-closed）保持 `unknown`，并用
`test_freshness_states_current_stale_unknown` 钉住。复现：把示例的 `saveRequest`/`readRequest`
喂进 `HarnessUnits` 即可，我用的脚本逻辑在 `docs/upgrades/20260923-b05-law-check-snapshot.md` §读。

要拿的结论二选一：草案补 `freshness` 判定语义（推荐，说明"查无记录"该报什么）；
或明示本仓改成"查无记录视为未变化"。后者要同时改实现、测试和这两份文档，且属于放宽 fail-closed，**必须留字**。

### 3B. 不归本仓：01 桥注册与 B03 发布消费门

`jusbench-repo/bridge` 全量 grep `law_check_snapshot` 当前 0 命中 → 两个方法在产品侧不可调用。
草案 `x-methods` 里这两条仍是 `"status": "pendingImplementation"`、`"active": false`。
本仓**不得**为了"看着通了"去建第二状态库、改主仓草案、或在 `tools/workflow-tools/harness/**`
（公共入口，受保护面）里加旁路。本仓方法面枚举也不钉方法计数（`provider_registry.py` 文档字符串
已删"121 方法"，计数登记权在 01/总控）。

### 3C. 打包残留会给出旧行为（本仓 hygiene，动之前问用户）

`build/lib/**` 与 `src/legal_harness_core.egg-info/` 是 2026-09-23 01:13 那次打包的产物，
未被 `.gitignore` 覆盖（`git status` 里是 `??`）。里面含 B05 首提交的方法名，但
`build/lib/legal_harness/business/units.py:3117` 仍是**修好之前**的 freshness 判据——
谁从 `build/` 或 egg-info 路径 import，就拿到会谎报 `current` 的那一版。
可选处置：重跑打包刷新、或删掉这两个产物目录、或加进 `.gitignore`。三者都改工作树外的东西或
改仓库规则，**先要用户点头**（我不主张"清理就是好的"）。

### 3D. 一段没有波次记录的历史基线

`docs/CHANGELOG.md` 在 `6182d371` 之前的最近一条是 2026-09-17（lmm 波次），而
`0b steps 1–15`、`§3.2` 账本机制、`units.py`（2860 行）、v11 迁移、`seed_dispatch_run` 等
在本仓 CHANGELOG/HANDOFF/INDEX 中 **0 记录**。B05 是踩在这段未记录基线上做的，
我在 HANDOFF 里只写清了自己这一波的边界，没有替 0b 补史（那是越权叙事）。
若要补，属独立文档波次，需用户授权，别混进功能提交。

## 4. 环境和工具的坑（都在这台机器上真实发生过）

- 在 Windows 上用 Python 整文件改写代码会 `write_text` 把 LF 换成 CRLF，`git diff --check` 立刻
  报几百行"trailing whitespace"。改完必须 `write_bytes` 还原，或一开始就按字节读写。
- `grep ... | head -5` 截断过一次跨仓归属判断，据此下的结论是错的。凡"谁依赖 X"这类断言，
  把 head 去掉或显式计数。
- `cryptography` 的 `Ed25519PublicKey.verify(签名, 数据)` **签名在前**。写反会得到
  `InvalidSignature`，看起来像库坏了（本仓 `sanitization/trust.py:101` 与脱敏仓的调用都是对的）。
- 独立盲审子代理会给出正确缺陷也会给出过强判断：本轮 build/ 那条就被我转述错过一次
  （见 §3C 的实测更正）。任何"发现"先最小复现再动手。
- 子代理类型 `review-agent` 在本机不可用（可用：general-purpose / Explore / Plan）。
- 主仓桥工作的既定环境（02 卡 §五要素）：`PYTHONPATH=<jusbench-repo>/bridge`、`PYTHONUTF8=1`、
  用 `.local/dev/rendering-venv` 而不是系统 Python，否则缺依赖的跳过会被当成绿。

## 5. 边界（可自由做 / 不可做）

可自由：本地构建、测试、修复、复跑；按既有身份本地提交；测试一律合成材料。
不可（除非用户明示）：push、PR、公开发布、生产 tag、打包/安装/激活；改锁文件与 `.env`；
改受保护面（AGENTS.md、公共入口、五身份、`manuals/**`、路由、合同、verifier、测试、Git 历史、凭证）；
动 `LH_LEGAL_STATE_ROOT` 外的真实案卷；用 fixture 或本地绿灯冒充生产验收。
每波完成后更新 `docs/CHANGELOG.md` 并本地提交；提交钩子会跑门禁，红就别提。

## 6. 建议阅读顺序

1. 工作区根的 `AGENTS.md`（本仓上两级目录）：工作区地图、真安全边界、四仓只经主仓 Python 桥
2. 本仓 `AGENTS.md` → `README.md`
3. 本文
4. `jusbench-repo/specs/construction/plan-v4/02-harness卡.md` §02-4（B05 冻结设计 + B03 未实现）
5. `jusbench-repo/contracts/source/plan-v4.2-runtime-contracts.json`（`$defs`、`x-state-rules`、`x-case-examples`）
6. `docs/upgrades/20260923-b05-law-check-snapshot.md`（本轮差量与诚实边界）
7. 代码：`src/legal_harness/business/units.py`（`save_law_check_snapshot` /
   `read_law_check_snapshot` / `_law_check_freshness`）、`state/command_tx.py`、
   `state/matter_store.py`（`SCHEMA_MIGRATIONS`）、`business/provider_registry.py`
