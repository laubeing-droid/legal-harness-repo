# 论文研究候选处置与实验索引

> 本文件记录 2026-08-04 回补的 8 篇论文的历史处置。固定论文 registry、fixture、runner、schema、已失去调用方的 `reconciliation.py` 及其已不存在的测试说明均已退出；本文件不承载运行时合同。

## 固定准入规则

- 相关机制有真实消费方：必须登记 owner、consumer、baseline、candidate、fixture、指标和许可证边界。
- 状态只允许：`PROPOSED`、`CONFORMANCE_PROVED`、`SHADOW_PASSED`、`PROMOTED`、`REJECTED`、`BLOCKED_EXTERNAL`。
- “现有机制等价”必须由可执行 conformance fixture 证明，不能以文字“已覆盖”结案。
- 实验只写外置状态根；仓库 tracked/untracked 状态在每个实验前后做快照，出现变化即实验失败。
- 法律正文、案例规则、费率、期限和法源状态不得经论文实验进入本仓。
- 训练方法在本仓无训练面时可拒绝，但须以范围证据固定边界。

## 8 篇论文的可执行处置

| 论文 | 候选 ID | 机制与消费方 | 状态 | 可执行证据 |
|---|---|---|---|---|
| Parthenon Law（arXiv:2606.04602） | `research-parthenon-reconciliation` | 数字/日期对账 → `content_quality` | `REJECTED` | 6 类功能 fixture 全通过，但最终 HEAD 持久回执的 20 轮中位耗时比为 1.063；扩大到每批 25 次后仍出现 1.055，不能稳定满足 1.05。实验实现和回执保留，生产接线已撤销 |
| Parthenon Law（同上） | `research-parthenon-evolution-boundary` | rubric-blind 防泄漏 → evolution scope gate | `CONFORMANCE_PROVED` | 实际调用 `validate_candidate_scope`，受保护内容必须返回 `candidate_contains_protected_content` |
| PLawBench（arXiv:2601.16669） | `research-plawbench-gate-criteria` | 判据级 Gate 输出 → 全部终局 Gate、进度摘要 | `PROMOTED` | `criteria`、`criterion_pass_rate`、`all_pass` 已加法接入；PASS/BLOCK fixture 同时守住旧 `status/basis/rework_target` |
| Judge-R1（arXiv:2605.02011） | `research-judge-r1-traceability` | 引用接地 → `traceability` | `PROMOTED` | locator 与请求知识快照一致时 PASS；缺来源、错来源、locator 漂移均 BLOCK；本仓无训练子系统，GRPO 明确不进入 |
| JurisMA（arXiv:2604.10470） | `research-jurisma-claim-gap-links` | 多争点关联 → `structured_open_gaps` | `CONFORMANCE_PROVED` | 两个 `affected_claim_ids` 经 normalize 与 semantic dedup 后保持不变 |
| MASLegalBench（arXiv:2509.24922） | `research-maslegalbench-agent-isolation` | 角色/会话隔离 → formal_document graph | `CONFORMANCE_PROVED` | 20 类注册身份、20 节点图、会话复用 fail-closed 合同；不建立第二套 MAS。本实验不冒充 Qoder 真实 20 会话验收 |
| AgentRx（arXiv:2602.02475） | `research-agentrx-failure-locator` | 故障定位 → `progress_summary` | `PROMOTED` | 从现有 events/gates/tool-calls/audit-trail 投影统一 `failure_locator`；node/gate/tool/approval 四类 fixture 全覆盖，不建第二套日志 |
| AgentCompass（arXiv:2607.13705） | `research-agentcompass-eval-prod-isolation` | 评测/生产隔离 → research runner | `CONFORMANCE_PROVED` | 每个实验前后比较 Git diff 与未跟踪文件哈希；回执仅写外置状态根。来源仓库无 LICENSE，未复制代码 |
| JuDGE（arXiv:2503.14258） | `research-judge-structure-traceability` | 结构与来源联合缺陷 → `format_delivery` + `traceability` | `CONFORMANCE_PROVED` | 无产物和缺 locator 的联合 fixture 必须同时 BLOCK；未导入外部法律语料 |

## 回归测试入口

```powershell
python -B -m unittest tests.test_research_landing -v
```

已晋升机制的回归测试（PLawBench gate-criteria、AgentRx failure-locator）和 reconciliation 模块的单元测试在 R0 清理后直接由 `verify.ps1` 执行。原 `run_experiments.py` runner、固定 registry 和 fixture 已删除。

## GitHub 研究边界（沿用原审计）

| 仓库 | LICENSE | 处置 |
|---|---|---|
| openai/openai-agents-python | MIT | 仅参考 handoff/session 设计，不引入框架 |
| langchain-ai/langgraph | MIT | 仅对照 interrupt/checkpoint 语义 |
| google/adk-python | Apache-2.0 | 仅参考 session/state 作用域 |
| microsoft/agent-framework | MIT | 不引入第二套 Agent 框架 |
| restatedev/ai-examples | 无 LICENSE | 禁止抄码，仅保留 durable-execution 研究线索 |
| temporalio/samples-python | MIT | 仅参考 replay 幂等设计 |
| open-compass/AgentCompass | 无 LICENSE | 只采用评测隔离思想，不复制实现 |

## 相关文档

- [Changelog](CHANGELOG.md)：查看已晋升机制进入当前代码的时间边界。
- [文档索引](INDEX.md)：返回全部文档入口。
