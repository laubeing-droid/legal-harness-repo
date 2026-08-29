# Unified v3 施工状态（唯一总状态）

权威方案：《Legal Harness 三线合一全量一次性落地施工总方案 v3.0》。
施工分支：`refactor/legal-harness-v3-unified`；基线 commit `ac6b044e`，tree `93b3d5e0`。
U0–U12 完成后已合并至 `master`，源码集成提交 `8462a825` 已推送至 `origin/master`。
机器可读状态：`docs/upgrades/20260828-unified-v3-status.json`；证据根：`docs/upgrades/evidence/unified-v3/`。

## 当前状态总览

| Wave | Gate | 状态 | 说明 |
|---|---|---|---|
| U0 | U-0 Baseline Freeze | PASS_LOCAL | 基线 Full 绿（179 tests / 0 blocking）；分支与状态建立；三份 inventory 冻结；readiness 未动 |
| U1 | U-1/U-2/S-1 | PASS_LOCAL | ADR、统一合同集、breaking checker 与外部脱敏协议精确副本锁定完成 |
| U2 | RA-1 | PASS_LOCAL | LHRP-1 Runtime Port、canonical evidence 与 runtime-neutral Core 完成 |
| U3 | RA-2 | PASS_LOCAL | synthetic-only Mock Adapter 与共享 Conformance 负例矩阵完成 |
| U4 | RA-3/RA-4/RA-5 | PASS_LOCAL | WorkBuddy Adapter、legacy parity 与 Target 隔离完成 |
| U5 | RA-6 import/boundary | PASS_LOCAL | Core 迁入 `src/legal_harness`，旧路径仅保留受约束 shim |
| U6 | S-2/S-3/S-4 | PASS_LOCAL | SanitizedBundle 注册、MatterStore v7 binding 与出域硬门完成 |
| U7 | B-1/B-2 | PASS_LOCAL | decision brief 六能力缺口解析与最小 DAG 完成 |
| U8 | B-3/B-4 | PASS_LOCAL | scoped ReuseBasis、targeted reopen 与 immutable ManualBundle 完成 |
| U9 | B-5 | PASS_LOCAL | DeliveryProjection、反冗余缺陷与热路径优化完成 |
| U10 | S-5 | PASS_LOCAL | 外部签名 privacy receipt 与终局 binding 完成，视觉回执硬门保留 |
| U11 | RA-6/B-6/U-3 | PASS_LOCAL | replay、breaking、benchmark、CI 与 272 组件候选清单完成；未签 envelope |
| U12 | U-4/U-5 | PASS_LOCAL | Windows Full 296 tests / 0 blocking；本地集成认证完成 |

## 生产状态（不因本工程改变）

`rules/current-readiness.json`：`BLOCKED / releaseable=false / activation_performed=false`。
源码推送只完成仓库集成，不构成生产 release；未签 release envelope，未安装、未激活。

## 外部阻断（保持记录，不伪造）

见 JSON 文件 `external_blockers`。legal-cn-anonymizer 公开 schema 已在 U1 精确副本锁定；
生产 signer、trust root 授权及其他真实外部证据仍未闭合，不得以仓内 example key 替代。

## 提交链

每波原子提交及其验证结论见
`docs/upgrades/evidence/unified-v3/unified-integration-certification.json`；详细状态以同名 JSON
状态文件为准，验证证据在 evidence 根。
