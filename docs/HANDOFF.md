# Legal Harness 当前交接

本页只回答当前代码做到哪里、还缺什么，以及下一步由谁补齐。

## 当前检查点

- 工作分支为 `master`；unified v3 功能代码已在提交 `8462a825` 合并并推送至 `origin/master`。
- S0–S10 与 unified v3 U0–U12 的本地工程门禁已闭合；详细证据见
  [Unified v3 状态](upgrades/20260828-unified-v3-status.md)与
  [集成认证](upgrades/evidence/unified-v3/unified-integration-certification.json)。
- v2.3 升级方案（20260902）的 V23-0 至 V23-8 波次已本地闭合：最小能力 DAG、`decision_brief`
  交付投影、reuse basis 复用、ManualBundle 交接、反冗余缺陷、request-scoped HostProbe、
  CAS 单次读取、Manual 索引身份复用、来源蒸馏 v5.3（并入 SOP 第五版三审计问题）与
  A/B benchmark 均已落地；文档层（入口合同、AGENTS、用户手册）已同步五类输出口径。
- 唯一公共入口仍为 `commands/legal-harness.md` → `ApplicationService`；公共面保持
  1 Command / 5 Agents / 0 Skills。
- 生产状态仍以 [`rules/current-readiness.json`](../rules/current-readiness.json) 为唯一权威：
  `BLOCKED / releaseable=false / activation_performed=false`。

## 尚未完成

- 合格 WorkBuddy 宿主、外部 KnowledgeProvider、十类真实 DOCX 模板和用户说明书材料尚未提供。
- 真实业务材料、外部 gold/rubric、独立律师盲审和 44 份 PRE/LIVE 签名报告尚未闭合。
- 生产 signer、最终安装授权和激活授权尚未签发；未执行 release、安装或激活。
- v2.3 方案的 V23-9 代码卫生 backlog 已由《去重精简施工方案 v1.0》（D 线，2026-09-06）
  以十波落地，随后 A 档收尾波（同日）完成 s3 时序偶发根因修复、conformance 基类双收集
  修复、测试 request 工厂全量委托、s6 HMAC 收敛与 `_initialize` DDL 外置；
  D 线总净减 5,087 行且零行为变化，对账与候选清单见
  [D 线收口](upgrades/evidence/dedup-slim/d10-final.json)。

## 下一执行面

对应 owner 逐项补齐 [`rules/current-readiness.json`](../rules/current-readiness.json) 中的外部阻断，
再按 [安装合同](installation-guide.md)和 `rules/production-gates.yaml` 生成真实签封证据。
外部证据齐全前，不得以源码推送、本地 Full、fixture 或仓内 example key 替代生产验收。
