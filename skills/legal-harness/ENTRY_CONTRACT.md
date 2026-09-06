---
name: legal-harness-entry-contract
description: Legal Harness 主会话薄桥、closed request 与真实 WorkBuddy 宿主边界
connectors:
  upstream:
    - user
  downstream:
    - core-application-service
    - legal-harness-host-broker
---

# Legal Harness 入口合同

## 唯一入口

`commands/legal-harness.md` 是唯一用户 Command；`tools/workflow-tools/harness/public_entry.py` 是唯一机械入口。主会话只负责把用户任务映射为 `rules/contracts/public-request.schema.json` 的闭字段请求并转交 Core，不执行法律节点。

## 请求与模式

- 模式仅为 `FULL_CASE / TARGETED_ISSUE / FAST_DELIVERY / RECOVER_RUN`。
- 输出为 `fact_inventory / legal_research / material_analysis / formal_document / decision_brief`；纯工具请求使用 `tool_artifact` 并走 provider 端口。
- `decision_brief`（评审提纲、策略摘要、庭审重点等非正式决策稿）的终局所有者固定为 `case-conductor`；默认不启动 drafting-agent、正式 DOCX 模板、document_check 与 Word/WPS 视觉终局，用户明确要求正式 Word 文件时才进入文档链。主文约三页，一级关键问题默认不超过五个；正常通过检查保持静默，完整内部分析留在内部底稿按需展开。
- 每次 task 只有一个终局所有者；Agent 由六个能力缺口（need_fact/law/strategy/draft/review/document_check）按需组成最小 DAG，不作为固定流水线。`FAST_DELIVERY` 复用仍有效的事实、法源和策略成果，只执行本次终局缺失的能力；通过 QC 且 basis 未变的产物按 reuse basis 复用，basis 变化只失效受影响范围。
- `TARGETED_ISSUE` 必须绑定 target；正式文书定点修改还必须绑定 base artifact 与 DocumentContract。
- `RECOVER_RUN` 必须绑定父 run/output/document contract；恢复不得重置 matter×issue×capability attempt。
- 初始事项和新增事项都只能形成 `proposed_task`，用户未决定前不得执行。

## 工具 Provider

纯工具请求固定 `FAST_DELIVERY/GUIDED/tool_artifact`，必须带白名单 `tool_operation` 与 CAS `tool_input_ref`。ProviderHub 只提供材料覆盖、知识查询、金额和法定期限四端口；receipt 与 Activity 写 MatterStore 同一 Core。外部 KnowledgeProvider、OCR/parser 或节假日 provider 缺失时明确 BLOCK/open_gaps，不以内置法条、固定期限或旧 fixture 兜底。

## WorkBuddyHostAdapter 与 Host broker

1. `WorkBuddyHostAdapter` 只接受 hash-backed 当前 Host probe。build、正式 registry、全部必要 Hook、异常/超时 fail-closed 或受限叶子边界任一缺失，返回 `CLOSED_BLOCK/no_qualified_workbuddy_host`。
2. 只有专用 `LegalHarnessHostBroker` 可取得 dispatch。每张票据绑定 node、capability、五个插件 Agent 真名、RoleContract hash、leaf policy、结果要求和不可重用 capability lease。
3. 每个 accepted node 必须绑定不同 child session；Agent 类型必须与 role_id 完全相等。任何内置通用 Agent、叶子自报身份、无受保护事件、缺 transcript 或缺 ticket/result/transcript 三角绑定均拒绝。
4. `PreToolUse / SubagentStart / SubagentStop / PostToolUse` 由 broker 签名导入；成功序列才形成 Core-sealed HostEvidence。Pre 拒绝、setup 失败、运行失败、cancel、timeout、Desktop restart、迟到、重复事件和 session 重用按真实终态保存，不补造不存在的 SubagentStop。
5. 叶子只能读票据引用，只能写 broker 分配的输出根；工具 allow/deny、禁网、禁止再派 Agent 由 leaf policy 机械绑定。AppContainer/service principal/pipe ACL 未取得 S7 外部安装证据前保持 closed BLOCK。

## 结果权威

Agent result 不得携带 `PASS / HostEvidence / FIXED / active`。Core 只在 broker 签名、事件序列、角色、RoleContract、ticket、result、transcript、session 和时限全部验证后，事务式消费 HostEvidence 并写 MatterStore。测试专用 contract mode 不得作为生产证据。

三 QC 控制面固定为 `runtime_integrity / substance_qc / document_check`。Defect 由唯一 Core Registry 执行 `OPEN → IN_REPAIR → FIXED`；hard defect 禁 `ACCEPTED_GAP`。正式文书还须外置 content-control 模板、Word/WPS 无修复打开、render/视觉 HMAC 和原子 TerminalResult。十类真实模板与四类表达语料缺失时保持 `CLOSED_BLOCK`。

## 失败关闭

- 无合格宿主：`CLOSED_BLOCK/no_qualified_workbuddy_host`。
- 宿主无法提供真实独立 Agent：`BLOCK/no_real_agent_runtime`。
- provider、模板、人工说明书或验收材料缺失：记录对应 closed BLOCK，继续其他不依赖施工。
- 主会话不得补做法律结果，不得把离线 fixture、测试签名或旧回执升级为 production evidence。

## 人工说明书

`rules/manual-routing.yaml` 是唯一说明书路由。五个 Agent 共用 `search_manuals` 与 `read_manual_section`，每次搜索必须带预算，并以路径、文档哈希、标题、字节范围和节哈希回读原文。当前 Git commit/package 中的 `manuals/**` 直接构成运行权威；缺失时返回 `CLOSED_BLOCK/manuals_missing`，路径、内容、索引或 locator 漂移时关闭拒绝，不得回退旧 taxonomy、practice、persona、experience、routing 或 registry。

工程 Agent 收到待蒸馏书籍或外部技能包时执行 [外部法律材料统一并入人工说明书 SOP（第五版 · 来源蒸馏 v5.3）](manual-merge-sop.md)：用户只提供材料本身，书籍全文和技能包全部相关文件按争点线程闭合拆解、洁净重写并合并进 `manuals/**`，每条方法收口前回答激活、静默与升级三个审计问题；不得要求 JSON、知识单元或候选复核包。

## 观察与改进建议

公共入口在请求校验和任何状态推进前只读验证已退役 WorkBuddy automation；拒绝回执写入唯一 MatterStore。旧 evolution、runlog 和 state writer 已删除。Core 只记录闭字段脱敏 ObservationEvent，Observer 只读其导出并形成 `PENDING_USER_DECISION` 人话建议；接受建议只表示可交工程 Agent 评估，不修改代码、参数、路由、说明书或启用状态。
