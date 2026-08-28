# Unified v3 施工状态（唯一总状态）

权威方案：《Legal Harness 三线合一全量一次性落地施工总方案 v3.0》。
分支：`refactor/legal-harness-v3-unified`；基线 commit `ac6b044e`，tree `93b3d5e0`。
机器可读状态：`docs/upgrades/20260828-unified-v3-status.json`；证据根：`docs/upgrades/evidence/unified-v3/`。

## 当前状态总览

| Wave | Gate | 状态 | 说明 |
|---|---|---|---|
| U0 | U-0 Baseline Freeze | PASS_LOCAL | 基线 Full 绿（179 tests / 0 blocking）；分支与状态建立；三份 inventory 冻结；readiness 未动 |
| U1 | U-1/U-2/S-1 | PENDING | |
| U2 | RA-1 | PENDING | |
| U3 | RA-2 | PENDING | |
| U4 | RA-3/RA-4/RA-5 | PENDING | |
| U5 | RA-6 import/boundary | PENDING | |
| U6 | S-2/S-3/S-4 | PENDING | |
| U7 | B-1/B-2 | PENDING | |
| U8 | B-3/B-4 | PENDING | |
| U9 | B-5 | PENDING | |
| U10 | S-5 | PENDING | |
| U11 | RA-6/B-6/U-3 | PENDING | |
| U12 | U-4/U-5 | PENDING | |

## 生产状态（不因本工程改变）

`rules/current-readiness.json`：`BLOCKED / releaseable=false / activation_performed=false`。
本工程不 push、不 release、不安装、不激活。

## 外部阻断（保持记录，不伪造）

见 JSON 文件 `external_blockers`；其中 `external_sanitization_protocol` 若在 U1 无法从
权威来源核验 legal-cn-anonymizer 精确公开 schema，S 线相关 Gate 保持 FAIL_CLOSED_BLOCKED，
不编造 schema。

## 提交链

每波一个原子提交；提交信息按 v3.0 方案第 14 节序列。验证证据在 evidence 根。
