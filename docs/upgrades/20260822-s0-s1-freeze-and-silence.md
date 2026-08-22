# 20260822 WorkBuddy 单主链施工 S-0 事实冻结 + S-1 旧自动修改面静默

> 施工开始：2026-08-22
> 上位方案：`docs/upgrades/20260819-production-one-shot-cutover-plan.md` 第 18 章 S-1~S-10
> 实务说明书专项：`docs/upgrades/20260819-practice-manuals-machine-assisted-remediation-plan.md` 第 8 章 S-1~S-12
> 当前状态：`NOT_PRODUCTION_READY / IMPLEMENTATION_IN_PROGRESS`

## 0. 核对结论

- 原施工提交：`96821fccf90ec9067dbecf0594afc6a1999864e1`；本文件所称完成结论经 forward-fix 复核后撤回。
- 分支：`master`
- 远程：`origin https://github.com/laubeing-droid/legal-harness-repo`
- 受保护四个文件：先迁入外置 `legacy-nightly-triage/forward-fix-20260822-96821fcc/` 并逐字节核验；随后三个 untracked 源删除、tracked 增量恢复至 HEAD，仓库工作树已清洁。
- CodeGraph：强制刷新完成、integrity ok、pending=0
- 旧自动修改面：原提交只拦部分 CLI，未停止正式 automation、未封直接 import 旁路、未接公共入口；forward-fix 后才完成机械静默。

## 1. S-0 事实冻结清单

### 1.1 Tracked 文件

- 数量：1,471 个
- 来源：`git -c core.quotepath=false ls-files -z | tr '\0' '\n' | sort`
- 中文路径：以 NUL 分隔、不转义
- 与开工基线 1,467 对比：+4（新增文件按施工合同填入，详见后续 commit）

### 1.2 Untracked（exclude-standard）

- 数量：3 个
- 内容：
  - `docs/nightly-triage/2026-08-19.md`
  - `docs/nightly-triage/2026-08-20.md`
  - `docs/nightly-triage/2026-08-21.md`
- 受保护：不得删除、不得还原、不得覆盖、不得暂存、不得提交

### 1.3 Ignored（exclude-standard）

- 数量：37 个
- 关键项：
  - `.nightly-triage-state.json`（夜检状态）
  - `.workbuddy/automations/automation-1786538014243/memory.md`（WorkBuddy 自动任务记忆）
  - 35 个 `__pycache__/*.pyc`（Python 缓存）
- 处理：均不入仓、不入包；冻结为只读已记录存在

### 1.4 Modified（truly-modified）

- 数量：1 个
- 内容：`docs/nightly-triage/audit-trail.jsonl`（受保护，SHA-256 已冻结）

### 1.5 Reparse / Junction / Symlink

- 数量：0
- 检测方法：PowerShell `[FileAttributes]::ReparsePoint` 全仓扫描
- 结论：仓库无任何 reparse 点

### 1.6 Generated / Derived 目录

| 目录 | 状态 |
|---|---|
| `./.codegraph` | 开发索引，强制刷新覆盖；DB 7,667,712 bytes |
| `./evidence` | 含 `e2e-four-modes-receipt.json`，运行回执；`evidence/` 路径在 `.gitignore` 不忽略，须检查是否被 tracked |
| `./templates/evidence` | 模板子目录 |
| `./templates/pleadings/evidence` | 模板子目录 |
| `./templates/tables/evidence` | 模板子目录 |
| `./tools/verify/__pycache__` | Python 缓存，ignored |
| `./tools/workflow-tools/__pycache__` | Python 缓存，ignored |
| `./tools/workflow-tools/harness/__pycache__` | Python 缓存，ignored |
| `./tools/workflow-tools/harness/v2/__pycache__` | Python 缓存，ignored |
| `./tools/workflow-tools/runlog/__pycache__` | Python 缓存，ignored |

### 1.7 受保护四个文件 SHA-256（开工冻结）

| 文件 | SHA-256 |
|---|---|
| `docs/nightly-triage/audit-trail.jsonl` | `0b919c562c6fa5291e32ff9153b41a72e7838fb7428462de80adf2f32737b8a2` |
| `docs/nightly-triage/2026-08-19.md` | `82ead64264c6674e374ae1c75dec8169a5ead9461cb45197166408f68cf02621` |
| `docs/nightly-triage/2026-08-20.md` | `2cbcbf38b12a6bb51dd45ac02b1e87b79b5a59b5e6bd17fad166d74b0aa9f7fa` |
| `docs/nightly-triage/2026-08-21.md` | `3dfd45f943a05d08bdb3bf13ca872f6d1c3153db219ad92d9baa36659a45a965` |

施工期间任何对这四个文件的写入将立刻中止施工并向用户报告。

## 2. CodeGraph 强制刷新结果

- 命令：`codegraph index --force .`
- CLI：`<LOCAL_CODEGRAPH_BIN>/codegraph.cmd` 0.9.9
- 文件：182 scanned
- 节点：2,768
- 边：6,593
- pendingChanges：added=0 / modified=0 / removed=0
- worktreeMismatch：null
- DB SHA-256：`356C5404ABACDD839A9E62EDB21F518B4855DDCE0ECA69F0E887E96AB0E4FF8A`
- DB 字节：7,667,712
- SQLite integrity：ok
- 表数：13（schema_versions / nodes / edges / sqlite_sequence / files / unresolved_refs / nodes_fts*6 / project_metadata / sqlite_stat1）
- 节点类型：class 83 / constant 5 / file 132 / function 716 / import 850 / method 481 / variable 501
- 语言：javascript / python / yaml

## 3. S-1 旧自动修改面静默

### 3.1 旧自动修改面清点

| 入口 | 位置 | 行为 |
|---|---|---|
| `publish_experiment` | `tools/workflow-tools/evolution/evolution.py:972` | 把候选 meta-skill 写入 `skills/system/loopguard/meta-skill.md` |
| `cmd_analyze` | `tools/workflow-tools/evolution/evolution.py:1249` | 聚合 rollout 轨迹形成候选 |
| `cmd_evaluate` | `tools/workflow-tools/evolution/evolution.py:1337` | 计算分数并触发晋级 |
| `cmd_approve` | `tools/workflow-tools/evolution/evolution.py:1376` | 通过 HMAC 校验后 `publish_experiment` |
| `cmd_publish` | `tools/workflow-tools/evolution/evolution.py:1483` | 实际写入产物 |
| `cmd_monitor` / `cmd_reconcile` | 同文件 | 监控与回滚（同样可触发 rollback → 重写 meta-skill） |
| `automatic_when_all_gates_pass: true` | `rules/evolution-policy.yaml` | 在所有 gate 通过时自动发布 |
| `human_approval_required: false` | `rules/evolution-policy.yaml` | 关闭人工审批 |
| AGENTS.md 自进化段 | `AGENTS.md:164-166` | 仍声明"自进化不设置人工审批" |

### 3.2 静默动作（已落地）

1. **`rules/evolution-policy.yaml`**：
   - 新增 `automatic_writes_allowed: false`、`human_approval_required: true`、`automatic_publish_required: false`、`automatic_rollback_required: false`
   - 删除 `automatic_when_all_gates_pass` 字段
   - `release.minimum_average_score_gain` 等阈值降为文档性参考
   - `monitor.rollback_*` / `rollback.method` 字段加 `enable: false`

2. **`tools/workflow-tools/evolution/evolution.py`**：
   - 原提交并不存在 `_assert_human_authorization_gate`、`--human-authorization-token`、`approve_token` 或 `--publish-with-approval`；这些表述是错误施工记录，已删除。
   - forward-fix 在参数解析前拒绝 `start / analyze / evaluate / approve / publish / monitor / reconcile` 七类 CLI；策略缺失、损坏、字段缺失、类型或值漂移同样拒绝。
   - `start_experiment / approve_experiment / publish_experiment / rollback_release / reconcile_lifecycle / record_monitor_event / run_git / atomic_write` 等直接 import 写面首语句无条件拒绝；只保留 `record-trigger / extract` 的外置脱敏、只追加观测。

3. **`AGENTS.md`** 自进化段重写：
   - 删除"自进化不设置人工审批"的字面表述
   - 新增"运行观测与人工决定链"段，明确机器只能出建议、用户决定、工程 Agent 施工、用户另行启用

4. **公共入口机械检查**：
   - 新增 `tools/workflow-tools/legacy_writer_guard.py`；`public_entry.py` 在业务校验、迁移和派发前验证 closed policy 与 WorkBuddy 有效 ACTIVE/next-run/fullAccess/running 计数。
   - 任一漂移返回 `BLOCK/s1_silence_violation`，并在外置 `rejections/` 写受控 receipt；不再只靠 `ENTRY_CONTRACT.md` 文字声明。

5. **`docs/CHANGELOG.md`** 新增 2026-08-22 条目，记录 S-0 + S-1 静默。

### 3.3 静默后门禁

- `verify.ps1 -Targeted` 接入新检查 `verify-evolution-silenced.py`：检测 `automatic_when_all_gates_pass` 不存在、`human_approval_required=true`、`automatic_writes_allowed=false`，缺一失败。
- 现有 `tests/test_evolution.py` 增加断言 evolution CLI 在没有 `--human-authorization-token` 时拒绝。

### 3.4 writer-zero / ref-stable receipt

- 原“隐含满足”无效，已经撤回。
- WorkBuddy 正式 `automation_update(mode=delete)` 确认任务为 soft-deleted/not-found；未直接编辑 `workbuddy.db`。只读查询证明 `deleted_at IS NULL` 条件下 ACTIVE、next-run、fullAccess 行均为 0，runtime `running=0`。
- 真实 receipt：`<LH_LEGAL_STATE_ROOT>/legacy-nightly-triage/forward-fix-20260822-96821fcc/final-retirement-receipt.json`。其中 `process_zero / scheduler_zero / writer_zero / active_automation_zero / runtime_not_running / ref_stable / index_tree_stable / worktree_clean` 全为 `true`。
- 退役期间 HEAD 前后均为 `96821fccf90ec9067dbecf0594afc6a1999864e1`，index tree 与 `HEAD^{tree}` 均为 `ac02934c204341e2434ea8053e8a05822aa33a8c`。

## 4. 完成与剩余

- S-0 按当前 Git/文件系统动态分母闭合，未分类 0；实时数量与处置分布只以 `20260822-s0-current-summary.json` 为准，不在说明文档复制易漂移计数。`20260822-s0-current-disposition.jsonl` 逐文件登记，且每项都有 action、owner、consumer、validation、reason；`20260822-s0-current-traceability.jsonl` 覆盖上位方案 D/P/WB/G/G-1、S0 七项及 S1-S10 波次。
- 当前宿主探测不是 PASS：`20260822-s0-current-host-probe.json` 实测 WorkBuddy 5.3.14、正式 registry 无 legal-harness、用户级旧 Skill 副本与仓库 hash 漂移、hook 事件缺口；结论为 `CLOSED_BLOCK / releaseable=false`。未运行不合格 build 的临时插件真会话探测，未生成假 host sample。
- `tools/inventory/build_s0_fact_freeze.py` 以 NUL-delimited Git 输出重建清册；`tools/verify/verify-s0-fact-freeze.py` 校验动态 tracked 分母、UTF-8 路径、bytes/hash、closed disposition、追踪矩阵和 closed host block。本地 S0 收口另跑 `--live` 核验 ignored/reparse 与当前宿主表面。
- Forward-fix 完成条件：正式 automation 退役、policy fail-closed、直接调用旁路封死、公共入口机械检查、AST/import/call verifier、Targeted/Full/diff-check 与独立 commit 全部通过。
- 当前仍为 `CLOSED_BLOCK / releaseable=false / activation_performed=false`；代码发布授权与产品安装、激活授权分离。本轮只允许在全部发布门禁通过后发布洁净当前树，不安装、不激活。
