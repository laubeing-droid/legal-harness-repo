# Legal Harness WorkBuddy 单主链全量切换与生产投产施工方案（P0–P2）

> 日期：2026-08-19
> 审计基线：`master@158dcdb86e1c66602c19518501f36e5d967ebc5f`
> 当前结论：`NOT_PRODUCTION_READY / WORKBUDDY_CUTOVER_PLAN_READY / IMPLEMENTATION_NOT_STARTED`
> 本轮宿主：WorkBuddy Desktop；DeepSeek Harness 不在本轮生产施工范围。
> 切换原则：无灰度、无双轨、无旧架构恢复；全部施工和验收闭合后一次激活。失败先停受影响任务并保全证据，由用户决定修复或撤回方向，工程 Agent 通过新的正常提交施工。

## 0. 结论与决策修正

当前仓库有四模式、动态图、五身份、三 QC、经验 reader、知识 provider、Word 模板函数和
大量方法资产，但生产声明不成立。核心缺口不是“再加几个模块”，而是 fixture、派发令牌、
prompt 纪律和文件存在检查把未真实发生的 WorkBuddy 独立 Agent 执行、动态扩图、法源绑定、
缺陷闭环和正式 Word 交付记成了可交付。

本次目标：

```text
用户
  → /legal-harness:legal-harness
  → WorkBuddy 主会话（只编排，不做法律工作）
  → Legal Harness Core（唯一状态/图/QC 权威）
  → WorkBuddy Agent 工具真实派发
  → 5 个业务身份的独立子会话
  → 材料/法源/实务说明书/计算/三 QC/Word
  → DRAFT_READY / DRAFT_READY_WITH_RESERVATIONS / STALLED_RECOVERABLE
```

【修改位置】原草案的宿主决策、S3、G4、G9、切换步骤和完成定义。
【修改内容】撤销“本次直接 DSH-only”；改为“先完成 WorkBuddy 生产适配，DSH 只冻结未来接缝”。
【修改原因】用户明确要求先完成 WorkBuddy 适配；同时
`<EXTERNAL_JURIS_CALCULUS_PLAN_PATH>`
已锁定顺序为“JC V4 单主链闭合 → `cn-official` → DSH formal profile/plugin”
（第 13–16、672–678、846–860 行；SHA-256
`34856EFB11F85A2820A86DD82B28C5EDA2E19BA497EDA87DFDE700C66EEB5EBF`）。
DSH 是末段外置适配，不是当前仓库跳过 WorkBuddy 投产的理由。

本方案是施工合同，不是施工完成报告。本文通过不等于 P0/P1/P2 已解决。

## 1. 已锁定决策

| ID | 决策 | 施工约束 |
|---|---|---|
| D-01 | WorkBuddy 是本次唯一生产宿主 | 保留并做真一个 Command、五个 Agent 身份、Agent 工具派发和宿主回执 |
| D-02 | Legal Harness Core 是唯一业务权威 | 主会话、Agent、hook、驾驶舱都不能编图、改状态、洗白缺陷或签终局 |
| D-03 | 一个公共入口 | 仅 `/legal-harness:legal-harness`；内部 practice/system 不注册公共按钮 |
| D-04 | 五身份不可合并 | 五份物理 Agent、独立上下文；每次 `subagent_type/agent_type` 必须是五个插件 Agent 名之一，禁止 `general-purpose + 角色提示词` 冒充 |
| D-05 | 一个 node attempt 一个真实 WorkBuddy 子会话 | session 不复用；UUID 本身不算证明；普通 Python 进程不算 Agent |
| D-06 | 主会话只做确定性运输 | 规范化请求、调用 core、调用 Agent、原样运输结果和显示进度；禁止补做法律分析 |
| D-07 | Schema-first | 请求、票据、结果、claim、issue、defect、宿主证据、终局来自单一 closed schema |
| D-08 | 适配层与内核分离 | `HostRuntimePort` 宿主中立；本轮仅 `WorkBuddyHostAdapter` 是生产实现 |
| D-09 | 法律正文只来自唯一 KnowledgeProvider | 仓内 reference 只能提供方法、线索和查询问题 |
| D-10 | 律师实务判断只进入纯自然语言说明书 | 不收集隐藏思维过程；不保留独立 experience/persona/PERSONAL_SKILL 运行库，不把机器字段写入 Markdown |
| D-11 | 说明书不是单 consumer 资产 | 五个 Agent 可按需检索任何相关说明书；具体运行节点才有唯一责任 Agent，文件存在、索引登记或 fixture 仍不能证明真实使用 |
| D-12 | P0、P1、P2 全部本次清零 | 优先级只决定施工顺序，不代表 P1/P2 延后 |
| D-13 | 一次施工、一次激活 | 本地可有多个 green commit，但不存在可投产中间态；切换后任何修复或撤回都须用户决定、工程 Agent 新提交、重新封板和验证 |
| D-14 | 无 WorkBuddy↔DSH 双轨 | 本次不实现 DSH adapter、WSL/Cordis、SDK 或 ACP，也不留宿主开关 |
| D-15 | 案件恢复不等于部署回滚 | `RECOVER_RUN`、数据备份和事故取证保留；不能恢复旧插件/旧运行链 |
| D-16 | 单操作者本机生产 | 当前 Windows OS 用户是唯一主体；远程/多人部署另立认证、授权和数据合同 |
| D-17 | 当前 5.3.14 不是已批准生产 build | 其实测安全 hook 异常会放行；目标 build 还须支持 leaf restricted token/AppContainer 与受保护 host event channel，否则 G-1 BLOCK；不保留 generic wrapper 替代路径 |
| D-18 | Gate 只能由机器判定 | `rules/production-gates.yaml` 是 G0–G9 唯一登记表；人工文字、空命令、跳过项不能生成 PASS |
| D-19 | 合法旧包也不得降级 | release epoch 单调递增并链到 previous envelope；broker install ledger 和 state minimum runtime epoch 双重拒绝旧版本 |
| D-20 | 法律层和运行层物理分离 | 法律层由用户维护纯自然语言；运行层只自动重建确定性索引、追加脱敏轨迹和回执；合同只执行用户决定、工程 Agent 施工并由用户启用的版本，不要求用户维护机器字段 |
| D-21 | 四层说明书取代旧业务资产结构 | L1 业务总则＋L2 共通办案方法＋L3 五类主业务＋L4 具体案由/罪名/行政行为/仲裁事项/执行事项；条件附册叠加读取，不构成第五层 |
| D-22 | 不再建设自动“自进化” | 自动化只做确定性索引构建和留轨迹；机器只提人话建议，用户决定，工程 Agent 施工，用户另行决定启用；初始任务清单先确认，新问题只提议，参数和任务拆解均不得自动修改 |

## 2. 投入生产的定义

两层证据必须同时在隔离 WorkBuddy 配置根通过，才进入同一个正式切换窗口。隔离环境同时设置并核验
`CODEBUDDY_CONFIG_DIR`、`WORKBUDDY_CONFIG_DIR`、state root 和 workspace root；不得假设一个环境变量
覆盖全部插件、session、settings 和 model 路径：

| 证据层 | 必须成立 | 禁止宣称 |
|---|---|---|
| WorkBuddy Runtime Ready | 插件真实安装/发现；唯一 Command；五身份；独立子会话；宿主事件、票据、结果、state/sandbox 闭合 | 不得据此宣称法律业务成果可用 |
| Legal Business Ready | 材料、法源、四层实务说明书与 Agentic Search、计算、三 QC、真实 Word、五类主业务真实场景和运维闭环 | 不得用 fixture、测试法源、空模板、索引存在或 Agent 自报代替 |

发布状态单向变化：`NOT_PRODUCTION_READY → CUTOVER_LOCKED → ACTIVATION_READY →
ACTIVATED_OBSERVING → PRODUCTION_COMPLETE`。LIVE 全绿只到 `ACTIVATION_READY`；顶层 verifier 无权
改变生产状态。用户查看 sealed commit/package/installed tree/全部 LIVE report 后签发一次性启用授权，
Publisher 消费后只向 Core 交付回执；Core 复核并原子进入 `ACTIVATED_OBSERVING`、开放新任务。只有 observation exit receipt 通过
顶层复核后才能写“已投入生产/完成”。

### 2.1 唯一拓扑

```mermaid
flowchart LR
    U[用户] --> C[WorkBuddy Command]
    C --> M[WorkBuddy 主会话\n确定性编排桥]
    M --> P[PublicEntry / ApplicationService]
    P --> S[SQLite MatterStore + CAS]
    S --> I[IssueEngine + GraphCompiler\n生成人话初始任务清单]
    I --> U
    U -->|TaskPlanDecisionReceipt| D[Lifecycle TaskDecision]
    D --> G[ActiveGraph\n仅含已确认任务]
    G --> W[WorkBuddyHostAdapter]
    W --> A[WorkBuddy Agent tool\none dispatch per attempt]
    A --> L[5 identities\nindependent sessions]
    L --> MS[Manual Router + Agentic Search]
    MS --> MD[四层自然语言说明书\nread-only]
    L --> R[HostEvidence + NodeResult]
    R --> X[ResultAcceptor transaction]
    X -->|只更新已确认节点状态| G
    X --> N[proposed_task\n新问题及证据]
    N --> U
    X --> Q[Knowledge / Calculation / 3-QC]
    Q --> F[FinalizationService]
    F --> T[TerminalResult + DOCX + receipts]
    T --> O[运行观察器\n轨迹和证据]
    O --> J[人话改进建议]
    J --> U
```

主会话是 Agent 工具调用者，不是法律节点执行者；Core 是唯一 lifecycle owner。ResultAcceptor
只能推进已确认节点状态；新增任务必须绕经用户决定。运行观察器没有回写 Core、参数、路由、代码或
说明书的边，只能把建议交给用户。

## 3. 当前事实基线

| 项目 | 当前事实 | 不能证明 |
|---|---|---|
| Git tracked | 1,467 文件 | 全部有生产 owner/consumer |
| CodeGraph | 182 文件扫描、2,768 nodes、6,591 edges | 非索引资产已消费 |
| `verify.ps1 -CheckEnv` | exit 0 | 插件、权限、模板、知识库、真实 Agent |
| `verify.ps1 -Full` | blocking failures 0，211 项核心测试通过 | 真实 WorkBuddy E2E |
| 四模式回执 | `host_agent_dispatch=NOT_EXERCISED` | 五个独立宿主会话 |
| asset trace | 被 Full 排除；实测 exit 1 / 90 failures | active 资产可达 |

1,467 只是开工基线。最终必须同时证明：

```text
baseline_manifest(1467) = keep + rewrite + migrate + archive + delete
sealed_release_manifest = git ls-files at sealed release commit
```

G7 使用封板提交动态分母；production package 另有 exact allowlist manifest。

### 3.1 当前主要阻断

- 生产入口默认 `harness_dispatch_token`；随机/显式 UUID 和缺轨迹降级可得保留通过。
- result 没有以单事务驱动 issue/material/defect/graph/checkpoint。
- no-progress 错轮次且信任 Agent 自报；output 不控图；required outputs 未机器验收。
- hard failure 可被洗成 reservation；三 QC 没有 Defect OPEN→FIXED。
- KnowledgeProvider、材料/OCR、Word Finalization 没有真实主链 consumer。
- 本机 `~/.workbuddy/plugins/installed_plugins.json` 无 legal-harness；仍存在旧
  `~/.workbuddy/skills/legal-harness`，其 manifest 还是固定 10 节点/九 Gate 旧口径。
- `install.ps1` 查找并不存在的 `installed_plugins_v2.json` 且只打印“注册”；仓库仍用根
  `plugin.json`，尚未按目标 WorkBuddy build 的实际 `.codebuddy-plugin/plugin.json` 协议封板。
- hook 硬编码个人路径、部分未接线、异常 fail-open、字符串前缀判路径。
- 本机 WorkBuddy 5.3.14 的 `PreToolUse` hook 进程异常/超时/内部错误由宿主捕获后
  返回 `allowed:true`；当前 build 不能满足生产安全 hook 的失败关闭要求。
- 插件/home/session 读取 `CODEBUDDY_CONFIG_DIR`，部分 settings/model 才读取
  `WORKBUDDY_CONFIG_DIR`；只设置后者会污染默认 `~/.workbuddy`。
- `general-purpose` 派发在宿主证据中仍是 `agent_type=general-purpose`，不能证明五个插件 Agent
  被执行；生产必须以五个真实插件 Agent 名作为 `subagent_type`。
- 当前 role hash 取 `skills/practice/10-agents/**/_SKILL.md`，入口却声称绑定 `agents/*.md`；
  transcript marker、真实 child session 和 sealed result UUID 也没有三角相等校验。
- 234 个模板零 active；707 个名义 active method 基本没有 runtime projection。

## 4. WorkBuddy 生产适配合同

### 4.1 发现面

封板后实际发现必须是：

```text
Commands = 1: legal-harness
Agents   = 5: case-conductor, intake-evidence-agent, legal-research-agent,
             drafting-agent, adversarial-review-agent
Skills   = 0 public
```

内部 practice/system/ENTRY_CONTRACT 不注册公共 Skill。安装证明必须来自新 WorkBuddy 会话：
实际加载根、build/version、manifest hash、Command 可调用、五身份可发现、旧用户级 Skill 不可发现。

### 4.2 HostRuntimePort

Core 只依赖：

```text
prepare_dispatch(ticket) -> DispatchEnvelope
record_pre_dispatch(host_event) -> DispatchReceipt
record_attempt_terminal(event_set, outcome, response_or_error_bytes) -> HostEvidenceReceipt
cancel_attempt(attempt_id, reason) -> CancellationReceipt
query_attempt(attempt_id) -> HostAttemptStatus
```

`WorkBuddyHostAdapter` 是本轮唯一实现。Python 不伪装启动 Agent；主会话按 envelope 调用原生
Agent 工具，adapter 通过宿主 hook、transcript 和 tool event 完成绑定。

### 4.3 派发、结果与 HostEvidence

票据绑定：

```text
run/matter/node/attempt/dispatch IDs
owner_role / role_contract_sha256 / result_schema_sha256
input_projection_sha256 / allowed_tools / read_roots / write_root
deadline / result_nonce / parent_session_binding
```

目标 build 的真实事件链必须冻结为：

```text
Core ticket
→ PreToolUse(matcher=Agent)
→ Agent tool call(subagent_type=五个真实插件 Agent 之一)
→ SubagentStart（仅当冻结 build 实际提供）/ child lifecycle + transcript
→ success: SubagentStop + PostToolUse(matcher=Agent, exact response bytes)
  failure/cancel: available child lifecycle/transcript + PostToolUseFailure or cancellation event
→ Core 复核 host event/transcript/result
→ ResultAcceptor 单事务接收
```

不得使用不存在的 `Pre-Agent`/`Post-Agent` 名称。若目标 build 不提供 `SubagentStart`，child 创建、
child session 和终态必须由宿主管理的 lifecycle/transcript 证明，不能由 Agent 自报补齐。

终态按实际发生阶段闭合，不能强求失败路径伪造成功事件：

| outcome | child/transcript | 必须宿主证据 | Core 动作 |
|---|---|---|---|
| `PRE_DISPATCH_REJECTED` | 无 child | PreToolUse 拒绝决定、parent/tool call、错误码 | 记录未派发失败，不扣 attempt 执行结果 |
| `SETUP_OR_INVOCATION_FAILED` | 可无 child | accepted pre-event、PostToolUseFailure 或等价 host failure | 记录失败；缺终态证据则 runtime BLOCK |
| `RUNNING_FAILED_OR_CANCELLED` | child 已创建即必有 lifecycle/transcript | child identity/session、可得 transcript、failure/cancel event；SubagentStop 可缺 | 记录失败/取消，不接收 NodeResult |
| `SUCCEEDED` | 必有 child/transcript | SubagentStop + PostToolUse exact response | 进入 ResultAcceptor |

字段来源固定如下；同一字段的多个来源必须相等：

| HostEvidence 字段 | 唯一允许来源 |
|---|---|
| parent session | parent `SessionStart`/`PreToolUse` 的宿主字段 |
| Agent tool call ID | parent tool event；目标 build 不提供则 WB-0 BLOCK |
| requested role | Agent `tool_input.subagent_type`；Agent input 没有 `agent_id`，不得虚构 |
| actual `agent_id/agent_type` | child lifecycle/transcript，且与 requested role、五身份闭集相等 |
| child session | 宿主管理的 child lifecycle/transcript；禁止取 leaf response 自报值 |
| transcript path/digest | child 创建后由宿主 lifecycle/failure event 与 transcript root 提供；成功须与 `SubagentStop` 相等，失败不强求 SubagentStop |
| result bytes/hash | 成功取 `PostToolUse` exact response bytes；5.3.14 实际字段为 `tool_response`，不得按过时文档改读 `tool_result`；失败取 `PostToolUseFailure` exact error bytes |
| role/ticket/input hash | Core 签发的 DispatchEnvelope + nonce consumption row |
| installed source | 已安装 tree/manifest/package/source commit hashes |

每个 HostEvidence 还含 WorkBuddy build、事件单调序号、起止/终态、实际 tool names、usage、
raw-event digest。成功与失败链都逐字段校验 parent session、tool call、requested role、actual role、
child session、transcript、result/error；不能把失败变成缺回执重试。Core 只能生成
`core-sealed HostEvidenceReceipt`，不能把自己封存的数据叫“WorkBuddy 签名证明”。

信任根采用一条明确机制：`LegalHarnessHostBroker` 以专用 Windows service principal 运行，只独占
host-event inbox、broker nonce ledger 和 broker signing key；不得写 matter/graph/defect/artifact 等
业务状态。每个 leaf 在独立 restricted token/AppContainer 中运行，不能访问 broker pipe、host
transcript root 或 control state。WorkBuddy host bridge 获得 non-inheritable one-shot broker handle；
broker 原子分配 event sequence、登记 evidence nonce 并写 immutable、可按 receipt ID 幂等重取的
HostEvidenceReceipt。Core 在 MatterStore 的 `apply_node_result_to_matter` 同一事务内以 receipt ID +
result nonce unique constraint 完成最终消费和业务状态写入；若 broker 写入后 Core 崩溃，重取同一
receipt 再执行事务，不丢结果、不形成双 writer。目标 WorkBuddy
build 必须实际支持这条身份隔离和 fail-closed 调用；否则 WB-0 BLOCK。DACL 仅是该身份隔离后的
附加控制，不能用“同一 Windows 用户下的 DACL”冒充 host/leaf 边界。无宿主签名时 receipt 明示
`host_signature=unavailable`，可信性来自冻结 build、broker、受保护事件和独立 leaf token。

生产删除 token、`--host-session-id`、test runtime、人工 transcript 和“缺轨迹仍保留通过”。
缺真实 child session/tool event 直接 `BLOCK/no_real_agent_runtime`。

### 4.4 Hook、权限、配置根与路径

- 配置由 installed plugin root 动态生成，零个人路径。
- 安全事件链只使用目标 build 实际支持并冻结的 `PreToolUse`、`SubagentStart`（如有）、
  `SubagentStop`、`PostToolUse`、`PostToolUseFailure`、`SessionStart`、`SessionEnd`；matcher、
  stdin/stdout、`tool_response/error`、错误码和超时逐字段实测。
- 真实性/权限/结果 hook 必须 fail-closed；显示/告警 hook 才可 fail-open。当前 5.3.14 已证实
  hook 异常放行，故不是已批准 build。不得 patch WorkBuddy 安装二进制；必须升级到同时满足
  fail-closed hook 与 broker/AppContainer 合同的正式 build，不保留未登记的 OS wrapper 备用路径。
- hook event 写外置状态根，不写 leaf 可改的 workspace control files。
- 对 Read/Write/Edit/Bash/Web/Agent 全部实施 RoleContract allowlist。
- 每 attempt 只读 input projection、只写 output；graph/policy/accepted/key/sibling/state root 不可读写。
- Bash 默认拒绝；必要 helper 只允许固定 executable+argv，拒绝 shell 拼接。
- resolved containment 覆盖 junction/symlink/reparse/hardlink/UNC/`..`/Unicode/大小写别名。
- secret 不进入 ticket、prompt、transcript、环境、artifact 或 stderr。
- 原始 transcript 按案件保密级别分类并分 matter 加密；key 与 artifact/release key 分离。读取必须
  记录 subject/purpose/time；G-1 固定最小必要保留期，到期在无 legal hold 时删除密文并加密擦除
  matter key。legal hold 的依据、owner、起止和解除也入审计，不能用“append-only”无限期保存案情。
- 隔离/生产 profile 同时固定 `CODEBUDDY_CONFIG_DIR` 与 `WORKBUDDY_CONFIG_DIR` 的独立子根，
  并固定 state/workspace/transcript roots；演练前后对默认 `~/.workbuddy` 做 tree hash，必须零变化。

S0 必须实测当前 WorkBuddy 能否提供 child session、tool call、输入和结果事件。若宿主不能提供
或不能 fail-closed 限权，本次投产 BLOCK；不得回退 prompt 纪律。

### 4.5 Marketplace、安装与更新

- S0 固定目标 WorkBuddy build 支持的 marketplace/install、manifest、discovery 和 CLI JSON 协议。
- sealed 本地 marketplace 的 catalog 固定为 `<marketplace>/.codebuddy-plugin/marketplace.json`；
  `plugins[].source` 必须是相对 marketplace root 的显式目录（如 `./plugins/legal-harness`），
  机械规范化后禁止 absolute/UNC/`..`/symlink/reparse 越界，插件 manifest 位于
  `<resolved-source>/.codebuddy-plugin/plugin.json`。catalog、resolved source tree 和 manifest 都由
  release envelope 绑定；catalog 只索引唯一插件坐标/版本，根旧 manifest 删除。
- S0 把下列操作数和 JSON 回执字段按目标 build 实测后写入 installer，不留占位猜测：
  `plugin validate <plugin-path>` →
  `plugin marketplace add <sealed-marketplace-source> --name <frozen-marketplace-name>` →
  `plugin install <frozen-plugin-name>@<frozen-marketplace-name> --scope user` →
  `plugin list --json`。回执至少核对 marketplace name/source hash、plugin name/version/scope、
  install path/enabled/manifest hash。然后完全重启并由新 Desktop 会话发现验收。禁止直接改
  `installed_plugins.json`，不能只打印下一步。
- 删除旧 `~/.workbuddy/skills/legal-harness` 前按 ownership/hash 证明受管；用户修改先导出分类。
- 安装树 hash 等于 release manifest；旧 plugin/cache/Skill/hook 在 LIVE-G9 为零。
- uninstaller 真实、幂等、保留 state；本次正式切换不把它作为回滚动作。
- 发布包由外置固定 Ed25519 公钥验签；信任锚不能放在待验包内。记录 key ID、吊销清单、
  canonical ZIP 排序/时间戳/mode/compression；两个隔离 clean build 必须字节一致。wheel、插件和其他
  依赖均离线闭包并校验 hash，构建/安装禁用网络和全局包。
- release 不只有 user-scope 插件：同一 envelope 还包含 Authenticode + Ed25519 双验的 broker binary/
  service installer、预声明的 `NT SERVICE\LegalHarnessHostBroker` service SID、最小 SCM privileges、
  AppContainer/restricted-token profiles、named-pipe SDDL、health/uninstall contracts。管理员提权只由
  sealed installer 请求；主会话/Agent 永不持有 SCM、service key 或 profile 管理权限。
- broker 安装账由 service principal 保存在插件外受保护根，记录 monotonic `release_epoch`、
  `previous_release_envelope_hash`、state schema min/max 和 installed tree hash；epoch 不递增、前链不匹配、
  runtime 低于 state `minimum_runtime_epoch` 或 schema 不兼容均拒绝，签名有效也不能安装旧包。

### 4.6 WorkBuddy 适配完成定义（WB-0～WB-10）

| Gate | 机器证据 |
|---|---|
| WB-0 宿主协议冻结 | 目标 WorkBuddy build、成功/失败事件及字段、manifest、Agent tool、hook input/output、registry、transcript layout、broker/restricted-leaf 能力均有样本和 hash；当前 5.3.14 fail-open，未知/不满足版本直接 BLOCK |
| WB-1 插件包 | 唯一真实 manifest、SemVer、五 Agent 路径、一个 Command、plugin-local hook、source/build/package hash、exact allowlist、外置签名和两次可复现构建 |
| WB-2 一次安装 | 官方 marketplace CLI 真安装并启用唯一版本；不直改 registry；旧用户级 Skill/hook 清理；完全重启；tree hash 对账 |
| WB-3 公共入口 | 新会话实际执行 `/legal-harness:legal-harness`；plugin path 位于 sealed package；主会话只编排 |
| WB-4 五真 Agent | `subagent_type/agent_type` 逐次属于五个插件 Agent 名；每 attempt 新子会话；高风险 FULL 覆盖五身份；`general-purpose` 运输冒充与子 Agent 再派 Agent 均拒绝 |
| WB-5 宿主证明 | 受保护原始 host event、tool call、dispatch、attempt、角色合同、真实 child session/transcript、result/artifact 三角绑定；Core receipt 不冒充宿主签名；伪造/重放全拒 |
| WB-6 角色权威 | runtime hash 来自实际 `agents/<role>.md` 或其唯一生成源；`skills/practice/10-agents` 不再定义 runtime owner/tools |
| WB-7 权限机械化 | 专用 service principal broker + 每 leaf restricted token/AppContainer；经批准 build 的 tool policy/hook 拒绝 run control、跨 attempt、Agent/SendMessage、角色外网络/工具；安全 hook 异常/超时 fail closed |
| WB-8 真实四模式 | 隔离 profile 同时固定两个 config roots；hashed CLI driver 跑协议，Desktop 新会话另验发现；FULL/TARGETED/FAST/RECOVER dispatch 全 EXERCISED |
| WB-9 生产门禁 | 独立 `ProductionWorkBuddy` gate 执行 install→restart→discover→Command→live E2E→tree verify；离线 Full 不冒充生产 |
| WB-10 唯一终态 | registry 唯一启用版本、1 Command/5 Agents/0 Skills；旧 Skill/Qoder/v1/token/fixture 生产路径为零 |

WB-0～WB-10 全部进入 `rules/production-gates.yaml`，每项产生 PRE 和 LIVE JSON report；WB-0/1
在 LIVE 阶段重验 envelope/build/package hash，WB-2～10 重验实际安装实例。顶层 verifier 同时要求
`PRE-WB0..10`、`LIVE-WB0..10`、`PRE-G0..G9`、`LIVE-G0..G9`，不得把 WB 表当说明文字。

## 5. 唯一业务权威

| 领域 | 唯一权威 | 删除的第二权威 |
|---|---|---|
| 公共请求 | `PublicRequest` schema | Command/README/Python 各写字段 |
| 模式 | `ModePlan` normalizer | conductor 重猜、恢复时重算 |
| 输出 | `OutputContract + DocumentContract` | graph/verification 两份 owner 表 |
| 角色 | 五个 `RoleContract` | agents、`_SKILL`、internal specs 分写职责 |
| 宿主 | `WorkBuddyHostAdapter` | token、UUID、环境字符串、fixture |
| 问题 | `IssueLedger` | graph status 代替 issue 状态 |
| 图 | `GraphCompiler` | v1 `compile_graph`、batch 反推 |
| 状态 | SQLite MatterStore + CAS | 多份 JSON 分别当权威 |
| 缺陷 | `DefectRegistry` | 九 Gate、Agent 自由字符串、QC 多枚举 |
| 法源 | `KnowledgeProviderSnapshot` | practice reference、WebSearch、LLMWIKI 兜底 |
| 律师实务方法 | `manuals/**` 纯自然语言 Markdown；详细合同见 `docs/upgrades/20260819-practice-manuals-machine-assisted-remediation-plan.md` | experience、persona、PERSONAL_SKILL、旧 Skill/playbook/gate/CASE 运行壳 |
| 交付 | `FinalizationService` | Agent 自称套版、任意 artifact fallback |
| 发布 | sealed manifest + deterministic package | 整仓复制、破损 open-source builder |

## 6. 全仓表面与处置

S0 生成逐文件 disposition manifest；封板前按动态 NUL-delimited
`git -c core.quotepath=false ls-files -z` 重算，禁止以会转义中文路径的行文本计数。tracked、
untracked、ignored、generated、reparse/symlink 都纳入清册；每项记录
`commit/exclude/keep/rewrite/migrate/archive/delete`、owner、consumer、测试和理由。当前计划快照除
1,467 tracked 外另有 4 个 untracked、35 个 ignored；这些只是开工快照，封板分母必须重算并为零
未分类。

| 表面 | 当前事实 | 本次动作 |
|---|---|---|
| `AGENTS.md` | WorkBuddy 规则仍允许 token/prompt 边界 | 重写为生产 WorkBuddy 当前事实；未来 DSH 只放冻结接口 |
| `README.md` | 安装/hooks/运行声明漂移 | 重写真实安装、唯一入口、支持边界、验证命令 |
| `LICENSE` | MIT | 保留；另做 NOTICE/授权 |
| 根 `plugin.json` | 旧 schema/版本 | 迁到目标 WorkBuddy 实际 manifest `.codebuddy-plugin/plugin.json`，只保留一份 |
| `benchmark-scenarios.jsonl` | 4 个内联 fixture 包 | 迁为 execution manifests + evaluator-only gold；旧单文件删除 |
| 根 `SKILL.md` | 固定节点/九 Gate 旧权威 | 删除 |
| `commands/` | 1 入口 | 保留并薄化，只做 HostBridge |
| `agents/` | 5 身份，合同手写 | 由五 RoleContract 生成/校验；物理仍仅 5 文件 |
| `install.ps1/uninstall.ps1` | 未真实安装/卸载 | 重写并跑 clean profile E2E |
| `requirements.txt` | 范围依赖、无 hash | production/build/test locks 全传递 hash |
| `.codegraph/` | 开发索引 | 保留开发；排除生产包 |
| `.githooks/.github` | 缺 release/host/security | 重建 required jobs；Actions 锁 digest |
| `docs/` | 30 文件，多份旧口径 | current docs 全改 WorkBuddy 事实；历史仅 Git/archive |
| `evidence/` | fixture E2E 含路径 | 移测试 fixture 或删；真实回执落 state |
| `experience/` | 4 MD；20 无消费、30 空、有隐私风险 | 有用判断经用户改写进入四层说明书；随后删除独立 reader 和目录，不留双权威 |
| `experts/internal/agent-role-specs` | 4+5 文件，角色重复 | 内容迁 RoleContract；无 consumer 删除 |
| `playbooks/profile` | 旧监督/persona/expression 混存 | 规则迁 core；persona 删除；expression 末端消费 |
| `rules/contracts` | schema 不全、代码镜像 | closed schema 集和生成器 |
| 其他 `rules` | 多登记/summary | active 资格归唯一已批准合同；summary 仅由 sealed build 确定性派生、非权威且不能触发激活；无此必要则删除 |
| `scripts` | 9 hooks/cleanup | hooks 重写；不删取证；无 owner 脚本删 |
| `skills/practice/README.md` | 旧内部模块说明 | 随旧结构退出；当前说明书边界只写入新手册和用户文档 |
| `skills/practice/00-core-workflows` | 216 tracked | 有用法律方法由用户改写进 L1/L2；机器协议和固定 DAG 壳删除 |
| `skills/practice/00-persona` | 6，和其他经验重复 | 有用判断由用户改写后删除，不保留 persona 运行面 |
| `skills/practice/10-agents` | 25，角色定义重复 | 法律方法改写进说明书；runtime 身份只在五 RoleContract/agents |
| `skills/practice/20-drafting` | 81 | 写作方法改写进 L2/条件附册；文书机器合同仍归 DocumentContract |
| `skills/practice/30-evidence-research` | 95 | 方法改写进 L2；法条正文删除，检索问题和关键词可保留 |
| `skills/practice/40-review-delivery` | 45 | 人工复核方法改写进 L2；机器 QC/Finalization 规则归运行层 |
| `skills/practice/50-trial-judgment` | 77 | 办案方法改写进 L2/L3/条件附册，不要求唯一 consumer |
| `skills/practice/60-case-causes` | 377、31 案由包 | 按现行中国分类重写 L3/L4；旧 94/72 taxonomy、routing 和十领域重点退出 |
| `skills/system/loopguard` | 自动自进化壳 | 退役自动修改；可复用轨迹能力迁为运行观测和改进建议，任务拆解不得自动改变 |
| `skills/legal-harness` | 入口合同冲突 | 有效合同迁 schema/RoleContract；内部薄壳不作 Skill |
| `templates` | 237 文件、234 catalog、零 active | production/reference/archive/delete；真实 Word consumer 才 active |
| `tests` | 38 文件，fixture 假覆盖 | 删除 token/v1 假 E2E；新增宿主/业务/安全 |
| `tools/README.md` | 工具说明 | 更新生产/开发/外部边界 |
| `tools/workflow-tools/state.py` | 状态辅助 | 并入 MatterStore/ActivityStore |
| `tools/workflow-tools/harness` | 35+v2，多权威 | 唯一 core + WorkBuddy adapter |
| `tools/workflow-tools/dashboard` | 3 | 只读 projection |
| `tools/workflow-tools/evolution` | 1 | 重构为运行观测、证据包和人话建议；删除自动候选、调参、发布、撤回和提交 |
| `tools/workflow-tools/expression` | 6 | document_type 末端表达 |
| `tools/workflow-tools/ingestion` | 4 | 并入 MaterialsManifest/source ledger |
| `tools/workflow-tools/playbook` | 6 | 仅保留有 consumer 的编译结果 |
| `tools/workflow-tools/runlog` | 5 | 统一 events/retention/privacy |
| `tools/workflow-tools/vault` | 3 | 受控材料读取，不作法源 |
| `tools/external-engines` | provider 未接线 | 接主链；snapshot/历史时点 |
| `tools/legal-data` | 无消费者旧数据面 | 删除；材料、知识、计算和期限只经受治理 provider port |
| `tools/benchmark` | 场景工具 | 按五类主业务、条件附册、运行能力和文书风险组织真实验收；gold 与运行输入物理隔离 |
| `tools/release` | publisher 空、builder 破损 | 唯一 production builder；旧 builder 删除 |
| `tools/nightly-triage/research` | 个人路径/discovery | 参数化、明确非生产 |
| `tools/verify` | 30 文件、90 debt、旧 verifier | 重建 G0–G9；0 excluded blocker |
| `verify.ps1` | Full 可绿但 publisher 空 | 真命令、fail-fast、blocking summary |

`tools/release/build-open-source.py` 本次删除；如以后需要公开源码视图，只能由同一 sealed
manifest 派生并明确标为不可安装，不能留第二生产发布面。

## 7. P0：任一未闭合不得切换

| ID | 阻断 | 必须完成 | 验收 |
|---|---|---|---|
| P0-01 | 插件未真实安装/发现 | 真 marketplace package；1 Command/5 Agents/0 Skills | 新会话实际发现、tree hash 匹配 |
| P0-02 | token/UUID 冒充 Agent | 删除 token、explicit session、test runtime 生产路径 | 伪 UUID/token/人工 trace 全拒 |
| P0-03 | 宿主证据不闭合 | success/failure/cancel/pre-reject 四终态、tool call、child session、transcript、response/error 和受保护事件信任根绑定 | 每 attempt 唯一 terminal HostEvidenceReceipt；仅 success 可接收 NodeResult |
| P0-04 | 控制面靠 prompt且当前 build fail-open | 经批准 fail-closed WorkBuddy build、RoleContract policy、attempt jail | hook 异常/超时与 leaf 改 graph/key/sibling/state 全失败 |
| P0-05 | 结果/案件事实合同松散 | 每 node closed schema；Matter/Party/Representation/Procedure 与 required output/ref 真验收 | 缺/多字段、悬空 ref、错 owner、Agent 猜身份/日期全拒 |
| P0-06 | Issue/Graph 不消费结果且任务可被机器擅自扩展 | 初始任务清单经用户确认后激活；单事务 result→claim/issue/material/defect/proposed_task/checkpoint/event；新问题经用户决定才更新活动图 | 未确认初始图不运行；新问题只提议、重复不提议；接受/拒绝/改写精确生效 |
| P0-07 | Matter 顺序运行冲突 | SQLite revision CAS；同 key 冲突/异 key 合并 | FULL→TARGETED 正常 |
| P0-08 | no-progress 错轮次 | 完整 dispatch round 的 before/after 差分 | 正常节点不误杀；空轮才停 |
| P0-09 | output 不控图 | ModePlan×OutputContract×IssueLedger；唯一 terminal owner | 4×4 矩阵/精确节点通过 |
| P0-10 | 法源 provider 未接线 | research 强制唯一 KnowledgeProvider snapshot | 空/伪/脏/时际/地域错误阻断 |
| P0-11 | 材料/OCR 不入主链 | MaterialsManifest、类型化 coverage、解析/OCR、原始位置图 | bytes/hash/accounted 恒等且 decisive usable coverage=100% |
| P0-12 | hard failure 可洗白 | 按输出/主张/材料关键性定义矩阵 | 决定性缺口耗尽仍 BLOCK |
| P0-13 | 三 QC 无闭环 | 唯一 DefectRegistry；OPEN→返工→FIXED | hard defect 禁 ACCEPTED_GAP |
| P0-14 | Word 只诊断 | document_type/template/slot；Finalization 真套版 | 十类 DOCX 结构/hash/HMAC 过 |
| P0-15 | Recovery 预算重置 | fingerprint/route、artifact 重验、跨 run cap | 篡改/错 fingerprint/预算满拒绝 |
| P0-16 | 法律说明书和机器协议混层 | 923 个 practice 文件及 experience/persona/PERSONAL_SKILL 逐文件处置；用户确认后重写四层纯自然语言说明书 | 0 未处置、0 机器字段、0 未确认正式说明书、0 旧 reader 可达 |
| P0-17 | 资产激活概念混乱 | 说明书不绑定唯一 consumer；机器合同/工具/模板仍须 owner 和真实 runtime consumer；每个节点唯一责任 Agent | 机器 active 资产 0 无 owner/consumer；说明书检索回执可定位原文 |
| P0-18 | 计算/法定期限无机器链 | CalculationProvider + StatutoryDeadlineService | 金额到分；期限有法源/回执 |
| P0-19 | 发布/安装/密钥是假能力 | 可复现签名包、broker/service 安装、epoch/envelope anti-downgrade、离线依赖、SBOM/NOTICE/provenance、官方 marketplace installer | 两次 clean build 字节相等；clean VM install；旧合法包拒绝 |
| P0-20 | 旧执行面双权威 | v1/旧 Skill/hook/fixture/decoder 迁移后删除 | 旧符号/入口不可达 |
| P0-21 | 状态不可事务恢复 | SQLite WAL+CAS、content store、backup/restore | 并发/kill/disk/恢复通过 |
| P0-22 | 来源许可不闭合 | 88 条来源迁 closed ledger；绑定来源、权利/签发主体、许可文本或授权文件、范围、时间、evidence hash 和用户确认 | 每个 ACCEPT 可重建；机器只验链和 hash，不凭字段断言许可绝对真实 |
| P0-23 | 真实业务验收不足 | 五类主业务、条件附册、关键运行能力和生产 document_type 的脱敏真实场景 | 无 NOT_EXERCISED；运行/gold 隔离；律师盲审 |
| P0-24 | 外部输入不齐 | G-1 owner/source/license/privacy/path/hash/验收人 | 缺一阻断，不造 fixture |
| P0-25 | 当前自动 evolution 仍可提交/发布/撤回 | S-1 停 scheduler/writer、撤销写权并取得 writer-zero；删除 Task Decomposition、自动调参/晋级/发布/撤回/提交 | S-1 后自动行为变更和自动 Git writer=0 |
| P0-26 | 用户决定可被 JSON/测试绿灯冒充 | Host-sealed HumanDecision、施工/安装/启用授权和单次消费回执；四维护主体能力隔离 | 伪造/重放/过期/错范围全拒；无启用授权不得改变生产状态 |
| P0-27 | manual 路由/索引可能跨代 | 单一 ManualBundleGeneration 同时绑定 manuals/routing/index/builder/model/参数；run 固定代次；原子切换和旧代保留 | 并发、源漂移、崩溃、跨代读取和有引用 GC 全拒 |

## 8. HARD_BLOCK 适用矩阵

判定键：`task_type × output_type × claim_criticality × material_criticality × defect_type`。

| 缺陷 | fact_inventory | legal_research | material_analysis | formal_document |
|---|---|---|---|---|
| runtime/控制面真实性 | BLOCK | BLOCK | BLOCK | BLOCK |
| privacy/artifact integrity | BLOCK | BLOCK | BLOCK | BLOCK |
| 决定性事实 provenance | BLOCK | 影响命题则 BLOCK | BLOCK | BLOCK |
| legal authority snapshot | 无法律命题则 N/A | BLOCK | 含法律命题则 BLOCK | BLOCK |
| 关键材料未解析/损坏 | 影响完整性则 BLOCK | 影响命题则 BLOCK | BLOCK | 影响请求/抗辩则 BLOCK |
| 法定期限未核验 | 未触发 N/A | 涉及时限则 BLOCK | 涉及时限则 BLOCK | 终件含时限则 BLOCK |
| Word/模板失败 | N/A | N/A | N/A | BLOCK |

未闭合的决定性主张仍留在成果中，不能降级。删除主张、明确非适用或只有不改变结论的
非决定性 gap，才可 `DRAFT_READY_WITH_RESERVATIONS`。可提交文书不得带 hard defect。

## 9. P1：上线完整性和可靠性

| ID | 施工项 | 完成条件 |
|---|---|---|
| P1-01 | Mode×output×target schema | RECOVER 禁 target；组合机器拒绝 |
| P1-02 | 三交互模式 | GUIDED/RUN_TO_COMPLETE/BENCHMARK 暂停/恢复/隔离闭合 |
| P1-03 | 六 target kind | amount/evidence/issue/claim/document/paragraph 枚举和失效边 |
| P1-04 | 五 RoleContract 单源 | 生成 agent prompt、hook policy、tools、schema、hash |
| P1-05 | deadline 收口 | 可旁路 finalization 子图，不造幽灵 NOT_RUN |
| P1-06 | 法定期限独立 | 不与 lifecycle deadline 混写 |
| P1-07 | 启动/终止审计 | ModePlanError、拒绝、session start/end 机械留痕 |
| P1-08 | key 管理 | artifact/observation/release 分离、key_id/轮换/吊销/ACL |
| P1-09 | observability | 正确版本；不记案情、密钥、路径 |
| P1-10 | cancel/crash | timeout、取消、Desktop 重启、迟到结果可恢复 |
| P1-11 | UX | 上传进度、取消、gap、检查点、预览/下载、断窗恢复、幂等 |
| P1-12 | 运维 | health/readiness、队列/backpressure、成本/磁盘、轮转/告警 |
| P1-13 | 隐私全格式 | OOXML parts、PDF/XLSX/图片/ZIP/元数据 |
| P1-14 | 供应链 | locks/hashes/SBOM/NOTICE/provenance/CI digest/security |
| P1-15 | 运行资产→场景恒等 | 机器合同/工具/模板→consumer→scenario_run→receipt；法律说明书不强制一文件一场景 |
| P1-16 | 追溯矩阵 | finding→files→schema→implementation→tests→gate→receipt |

交互模式：

- `GUIDED`：只在 core checkpoint 暂停；主会话转交用户，leaf 不直接提问。
- `RUN_TO_COMPLETE`：对已确认任务不作普通确认；发现影响任务清单的新问题时完成当前安全边界并返回
  `NEEDS_TASK_DECISION`。这是 `PAUSED_TASK_DECISION` 的非终局控制响应；匹配决定回执到达后同一 run 继续，
  超时或用户取消才终结为 `STALLED_RECOVERABLE`，不能越 hard gate。
- `BENCHMARK`：测试专用；隔离 state/trust/template，不写生产经验分母。

## 10. P2：一致性与维护债

| ID | 施工项 | 完成条件 |
|---|---|---|
| P2-01 | 删除 ghost DELIVERY/batch 双权威 | graph/batch/ticket 只来自 GraphCompiler |
| P2-02 | 统一状态枚举 | schema/code/docs/tests 一套；删 BYPASSED/v1/旧 Gate |
| P2-03 | 清理活动文档 | WorkBuddy 当前事实唯一；Qoder/20 节点/九 Gate 退出 |
| P2-04 | 统一路径/命名 | 个人路径和硬编码配置为零 |
| P2-05 | 编码/链接 | 全文本 UTF-8；28 相对链接逐项处置 |
| P2-06 | 删除假覆盖 | token/fixture/v1 adaptation tests 替换 |
| P2-07 | 清理无消费资产 | experts/internal/playbooks/profile/summary 分流 |
| P2-08 | 生产包瘦身 | CodeGraph/tests/fixture/history/triage 不入包 |
| P2-09 | doctor 扩展 | WorkBuddy build/discovery/hooks/state/provider/template/disk/ACL/key/smoke |
| P2-10 | 小债清零 | gitignore、恒真 verifier、旧保护路径、错误版本/注释 |
| P2-11 | 清理自动自进化残余 | P0-25 完成后删除旧术语、重复 policy、旧 fixture/verifier 和不可达 CLI；活动文档只写轨迹、建议、人工决定和授权施工 |

## 11. 合同重建

至少建立并接线：

```text
public-request.schema.json
mode-plan.schema.json
output-contract.schema.json
document-contract.schema.json
matter-profile.schema.json
party.schema.json
representation-profile.schema.json
procedural-context.schema.json
procedural-event.schema.json
materials-manifest.schema.json
material-segment.schema.json
role-contract.schema.json
host-evidence.schema.json
node-ticket.schema.json
node-results/<node_type>.schema.json
claim.schema.json
issue.schema.json
defect.schema.json
artifact-manifest.schema.json
knowledge-snapshot.schema.json
calculation-receipt.schema.json
statutory-deadline-receipt.schema.json
matter-checkpoint.schema.json
run-state.schema.json
run-control-response.schema.json
task-plan.schema.json
task-plan-decision-receipt.schema.json
human-decision-receipt.schema.json
implementation-authorization.schema.json
installation-authorization.schema.json
activation-authorization.schema.json
authorization-consumption-receipt.schema.json
sealed-diff-manifest.schema.json
repository-commit-receipt.schema.json
activation-command.schema.json
activation-state-receipt.schema.json
incident-signal.schema.json
terminal-result.schema.json
benchmark-execution.schema.json
benchmark-gold.schema.json
```

JSON Schema 2020-12、`additionalProperties:false`、显式版本、引用完整性；Python/TS/Agent
产物由 schema/RoleContract 生成，CI 对生成物 diff。外部不能提交 PASS、HostEvidence、FIXED
或 active。

`MatterProfile`、`Party`、`RepresentationProfile`、`ProceduralContext`、`ProceduralEvent`
是主体地位、代理一方、法院/地域/阶段、关键行为日期、送达日期、客户目标、请求/抗辩范围的唯一
事实源；未知值保留 unknown/open gap，Agent 不得猜。benchmark 拆成物理隔离的两个 closed schema：
`BenchmarkExecution` 供 runner 读取，只含外部 CAS `MaterialsManifest`、work mode、document type
和公开约束；`BenchmarkGold` 只供 post-run scorer 读取，含 provider gold、预期 claim/issue/defect、
真实 DOCX 和 rubric。顶层只关联二者 hash，不存在同时含输入与答案的 `BenchmarkScenario` 对象。

### 11.1 模式 × 输出

| 模式 | fact_inventory | legal_research | material_analysis | formal_document |
|---|---|---|---|---|
| FULL_CASE | 允许 | 允许 | 允许 | 允许，必带 document_type |
| TARGETED_ISSUE | 允许 | 允许 | 允许 | 仅 document/paragraph/claim 且有 base artifact |
| FAST_DELIVERY | 允许 | 允许 | 允许 | 允许，验证底线不变 |
| RECOVER_RUN | 继承 parent | 继承 parent | 继承 parent | 继承 parent output/document |

`tool_artifact` 只属于纯工具白名单，不进入法律 DAG。

### 11.2 首批文书支持集

```text
起诉状 / 答辩状 / 上诉状 / 再审申请书 / 代理词
法律意见书 / 律师函 / 质证意见 / 证据目录 / 庭审提纲
```

每类必须有内容结构、expression、真实用户 Word 模板、slot schema、唯一 terminal owner、
QC 规则和真实 DOCX E2E；缺任一项不得保留在生产 enum。

每个生产映射唯一且可追溯：

```text
document_type
→ DocumentContract/content contract
→ 本次任务实际检索并打开的说明书章节（如有）
→ expression_profile_key
→ Word template_id + slot schema
```

律师说明书提供人工维护的办案与写作方法；`profile/expression` 只决定表层语言；
`DocumentContract` 只决定内容结构和格式。检索不到说明书不能由旧 experience/persona 静默兜底，
也不能让说明书覆盖机器合同或正式法源。

## 12. 状态内核

- 元数据采用 SQLite WAL：`synchronous=FULL`、foreign keys、schema version、migration checksum。
- Core 是唯一 writer；revision CAS、unique constraints 和 transaction 处理并发。
- artifact 用内容寻址 store：同文件系统 temp→fsync→hash/HMAC→atomic rename→DB 绑定。
- 初始任务清单先以人话展示任务、依赖、责任 Agent、停止条件和预计成本，用户确认后才生成活动图。
- `apply_node_result_to_matter` 在一个 transaction 内更新 claim/issue/material/defect/proposed_task/
  checkpoint/event；迟到/重复 result 幂等拒绝，但 NodeResult 不得直接扩展活动图。
- 新问题只能进入 proposed_task。用户接受、拒绝或改写后，Lifecycle 才按该次决定更新本案图并留回执；
  涉及 GraphCompiler 规则、node catalog、依赖规则、owner 或阈值时必须走工程施工和另行启用。
- attempt budget 跨 parent/recover；继承 artifact 重验 bytes/hash/HMAC/owner/source。
- 完整 dispatch round 后才计算机械进展：新 claim、关闭 issue、新 source、新 artifact、FIXED defect；
  Agent `progress_events` 不作权威。
- backup 使用 SQLite online backup + CAS manifest。RPO=0（已提交事务），RTO 在 G-1 固定并演练。
  备份只用于数据灾备，不恢复旧插件/旧 decoder。

## 13. 材料、法源、计算和期限

### 13.1 MaterialIngestion

入口接收 immutable `MaterialsManifest`。每件记录 material_id、原始 hash、bytes、MIME、
来源、保密级别、导入时间、criticality 和 parser profile；页数只适用于 PDF/图片，不作为
DOCX/XLSX 的伪统一分母。

```text
manifest → magic/MIME/size 检查 → digital parse 或 OCR
→ type-specific location map → material segments → fact/evidence candidates
→ coverage ledger
```

coverage 分开记录 `accounted_coverage` 与 `usable_coverage`：PDF/图片按 page/region，DOCX 按
part/section/block，XLSX 按 sheet/range/cell。`unsupported/corrupt/blocked` 可以完成 accounted，
但不能满足 usable。criticality 未知默认 BLOCK，直到用户确认不影响请求、抗辩或期限；决定性的
姓名、日期、金额、否定词必须回看 image region 人工确认。机器只用金标形成非决定性 OCR 阈值
测量报告和候选（初始候选 ≥0.95）；用户决定阈值，工程 Agent 写入合同，验证后随启用授权生效。
低于已批准阈值进入人工队列，不能用全局平均置信度放行。

生产选择在 G-1 锁 exact version/hash/license：

- 数字 PDF：本地 LiteParse profile；失败关闭或进入批准的 deterministic fallback。
- DOCX：`python-docx/lxml` 只读解析，检查全部 OOXML relationships/parts。
- XLSX：`openpyxl` read-only；不执行公式、宏、DDE、外部链接。
- 图片/扫描 PDF：离线 PaddleOCR；模型/字典/hash/语言包固定。
- 旧 DOC/XLS、加密/损坏/未知容器：受控转换或 `unsupported/blocked`，不得丢失。

测试 zip bomb、超深 OOXML、宏、外部关系、恶意 PDF、超限页、prompt injection、OCR 低置信、
混合页和重复材料。每个输入终结为 `parsed/unsupported/corrupt/blocked`；原件只读。

### 13.2 KnowledgeProvider

legal research 必须机械调用唯一 provider。snapshot 绑定 provider/version、knowledge commit、
conduct date、legal-relationship formation date、procedural-event date、decision/retrieval date、地域、
query/result/source status、取得时间、request hash 和签名/receipt；provider 必须提供可查询的
历史版本索引，不能只有 current-only 视图。

每个决定性命题必须形成：

```text
proposition
→ exact provision paragraph / case rule
→ applicability elements
→ MatterProfile/ProceduralContext facts
```

legal claim 只能引用真实 snapshot node；仅有 locator 不算支持。失效、未来生效、错误段落、真实但
不相关法源、要件不满足、地域不符或 provider unavailable 均 hard block 或删除主张。仓内 reference
只能生成查询问题。测试必须覆盖 repealed version、wrong paragraph 和 irrelevant real source。

### 13.3 CalculationProvider

金额、利息、违约金、工程价款、诉讼费和期间由确定性 provider 计算。receipt 记录公式 ID、
输入、单位、日期、法源 snapshot、舍入、中间值、结果、版本和 hash；金额精确到分。

### 13.4 StatutoryDeadlineService

法定期限与 lifecycle `deadline_at` 分开。识别判决书、裁定书、应诉/举证通知、执行文书后：

1. 提取但不猜签收日；缺失开 gap。
2. 查询对应时点/程序的现行或历史法源。
3. 生成起算、期间、顺延、截止日、时区和法源 receipt。
4. 在入口/驾驶舱展示，由用户确认事实日期；确认不能替代法源/计算。

## 14. 三 QC 与 Word

| 控制面 | 输入 | 输出 | 返工 owner |
|---|---|---|---|
| runtime_integrity | ticket、HostEvidence、artifact、state | 真实性/完整性 defect | core/WorkBuddy adapter |
| substance_qc | claim、evidence、knowledge、calculation、argument | 事实/法源/金额/矛盾 defect | 对应业务身份 |
| document_check | terminal content、template、OOXML | 结构/编号/占位符/隐私/格式 defect | drafting/finalization |

Defect 只有 `OPEN/IN_REPAIR/FIXED/ACCEPTED_GAP`。Agent 输出 defect 后，Core 入账、重开
精确 owner；只有新 claim/artifact/receipt 证明后才能 FIXED。

FinalizationService：

1. 只接受 terminal owner 的已验收 result 和三 QC 结果。
2. 按 document_type/template_id 选唯一外部真实模板。
3. 替换当前“单 `w:t` 文本槽位 + 全结构指纹不变”合同：只允许在指定 content control 内
   创建受控 paragraph/run/list/table-row；content control 外不得改结构。
4. 校验 template hash、style ID、numbering definition、section、header/footer 和 slot 边界。
5. 先写同目录临时 DOCX；placeholder、交叉引用、OOXML 隐藏 parts、元数据、隐私全绿后才
   atomic rename 到显式 `delivery_output_path`，默认拒绝覆盖。
6. 用真实 Word/WPS 打开，必须无 repair prompt；render/export 后做分页和关键版面视觉门。
7. 记录 source/template/output/render hash、HMAC 和 document receipt。

最后一个 artifact、错误后缀、Agent 自报路径和 Markdown 伪装 DOCX 均不能交付。

## 15. 律师实务说明书与机器运行分离

本节只固定上位边界。逐文件整治、目录、路由、检索、人工复核工作面、运行观测和每步完成条件，
以 `docs/upgrades/20260819-practice-manuals-machine-assisted-remediation-plan.md` 为唯一专项施工方案。

### 15.1 四层累计读取结构

```text
L1 业务总则
└─ L2 共通办案方法
   ├─ 事实与材料
   ├─ 争点与问题
   ├─ 证据
   ├─ 法律与案例检索
   ├─ 竞争解释与反方
   ├─ 策略
   ├─ 法律写作
   └─ 复核与交付
      └─ L3 五类主业务
         ├─ 民事与商事
         ├─ 刑事
         ├─ 行政与国家赔偿
         ├─ 商事仲裁与司法审查
         └─ 执行
            └─ L4 具体案由 / 罪名 / 行政行为 / 仲裁事项 / 执行事项
```

立案管辖、程序阶段、审判监督、保全期限计算、知识产权、环境资源、未成年人、数据平台网络、
涉外港澳台和非争议法律服务是条件附册，按事实叠加，不构成第五层。农村土地承包与集体经济组织
争议以行政主册为主、民事副册互链；执行异议之诉挂执行；国家赔偿在行政、刑事、非刑事司法三类
下展开；新就业形态用工保留；不建设体育仲裁。

### 15.2 法律层只能由用户维护

正式说明书只用自然语言写：何时使用、看什么、怎样做、怎样判断、常见错误、反例、何时停止或
请律师决定、需要检索的关键词和案例线索。不得写 frontmatter、ID、hash、status、owner、consumer、
Agent、provider 参数、open_gaps、node、gate、ticket、运行回执和法条正文。

旧 `experience/**`、persona、PERSONAL_SKILL、Skill、playbook、gate、CASE 和 923 个 practice 文件
全部按文件作终局处置。有用判断必须由用户改写后进入四层说明书；不保留独立经验库、团队/个人
双分类、原子 ledger 或兼容 reader。旧 94/72、十领域矩阵、experience/persona/PERSONAL_SKILL、
routing/registry 和自动 evolution 不得 machine/test-retain；拒绝测试须按新合同重写最小 fixture。
第三方 Skill 和书籍只
作为学习材料，不能直接成为正式资产。旧原文由 Git 历史保留，生产树不留兼容副本。

### 15.3 运行层怎样读取

一张外置路由表只解决“业务总则必读、进入哪个 L3/L4、叠加哪些条件附册”。案件阶段、材料、
交付历史、既有决定和缺陷只形成启动上下文，不成为目录层级。关键背景在 WorkBuddy trace 中缺失时
先向律师追问；律师暂不补充，必须说明只能按通用方法处理。

五个 Agent 使用同一组 `search_manuals/read_manual_section` 工具做 Agentic Search。说明书可以被多个
Agent 和任务读取，不登记唯一 consumer；每个运行节点仍只有一个责任 Agent。检索回执记录查询、
候选、实际打开章节、文件/章节 hash、token 和真实 child session，但这些机器数据不写回 Markdown。

新增案由或罪名时，机器只能提出新增、合并或补充建议并在 staging 生成自然语言草稿；用户确认
独立性、归位和正文后生成 candidate bundle，完成检索/安全/真实场景验证并取得用户另行启用授权，
才能原子切换正式树、路由和索引。只提到名称不得自动创建空目录。

## 16. 运行观测、人工决定、工程施工

原自动 evolution 理论退出。目标链固定为：

```text
运行观察器留轨迹和证据
→ 机器提出人能看懂的改进建议
→ 用户接受 / 拒绝 / 修改方向
→ 工程 Agent 按授权修改
→ 验证器提交测试证据
→ 用户另行决定是否启用
```

自动化只允许记录脱敏轨迹、复算 hash、聚合指标，以及从固定 Markdown 确定性重建索引、缓存和
manifest。参数、检索排序、预算、路由、任务拆解、Prompt、代码、schema、五 Agent、Lifecycle、QC、
安全门和法律说明书全部不得自动改变。测试绿灯不等于批准，也不能触发自动提交、发布、撤回或
forward-fix。

每份建议必须用人话写明：问题、真实证据、当前/预期行为、业务影响、可能原因、不确定点、可选
方案及代价、建议方向、预计修改范围、测试和需要用户决定的事项。用户只需自然语言决定；不填写
机器字段。机器侧 `HumanDecisionReceipt` 绑定宿主用户消息证据和决定原文；
`TaskPlanDecisionReceipt` 绑定 matter/run、initial-plan 或 proposed-task hash、graph revision、决定类型、宿主消息、
有效期和单次 nonce；错案、错 revision、过期或重放全部拒绝。
`ImplementationAuthorization` 绑定建议/evidence、base commit＋tree、规范化绝对路径闭集、允许操作、
目标行为、有效期、nonce 和单次消费；`ActivationAuthorization` 另行绑定 verified commit、
package/envelope、报告、目标 profile、ManualBundleGeneration 和窗口。普通 JSON 不能冒充授权，
施工授权不能用于启用。

发布后退化时，先标记 `DEGRADED`，停止受影响的新任务或转人工，保全运行和版本证据，再给用户
“修复、人工暂代、撤回本次改动、不改”等选项。工程 Agent 取得决定后用新提交施工并重跑封板门；
不得自动改代码、自动调参、自动提交或恢复旧架构。Observer 只提交 `IncidentSignal`；Core 内受限
`IncidentController` 才能按固定状态机停受影响任务。确定性索引构建失败时，前一个由当前新架构
生成且已验证的 manuals/routing/index 同代 bundle 保持有效；这只是派生产物的事务安全。每个 run
固定 generation，有引用旧代不得 GC。

现有 trajectory/HMAC、脱敏、对照测试和原子写可复用；自动候选合成、Task Decomposition、参数
自动激活、自动晋级、自动发布、自动撤回和自动提交全部删除。Observer、Engineer、Verifier、
Publisher 使用不同 restricted token/AppContainer、ACL、key、IPC 和读写根；Core 在生产 event 前
完成白名单脱敏，Observer 不能读 MatterStore、artifact、原始 transcript 或 evaluator gold。

机器合同、工具、模板和发布资产仍执行 owner/consumer/scenario/receipt 治理；法律说明书不采用
一文件一 consumer 或一文件一场景的激活制度。88 条外部来源分两条 closed ledger：说明书学习候选链
绑定来源、权利/签发主体、许可文本或授权文件、范围、时间、evidence hash、隐私、候选 hash、用户决定
和 manual hash，不要求 consumer；机器资产链另绑定目标资产和真实 consumer。机器只验链、签名和 hash，
授权范围仍须用户判断；不能证明合法复用的原文不进正式资产。

## 17. G-1：开工输入就绪

| 输入 | owner/验收人 | 必须证据 | 缺失处理 |
|---|---|---|---|
| WorkBuddy exact build | 技术 owner | 正式发布 build；安全 hook 异常/超时 fail-closed；broker service principal、leaf restricted token/AppContainer；manifest/Agent/hook/registry/transcript 协议样本、hash | 当前 5.3.14 不合格，不开 S3 |
| Windows broker install authority | 用户/安全 owner | 可审计管理员提权、固定 service SID/SCM privileges/pipe SDDL/AppContainer profiles、签名 installer、health/uninstall 样本 | 不开 S3/S7 |
| 隔离 WorkBuddy profile | 技术 owner | 同时固定两个 config roots、state/workspace/transcript；默认 `~/.workbuddy` hash 零变化 | 不做 live E2E |
| 十类真实 Word 模板 | 用户/文书 owner | path/hash/type/slot/授权 | 不开 S6 |
| 四类表达语料 | 用户/文书 owner | 诉讼文书、法律分析、质证/庭审、律师函的 before/after/final 与隐私/授权 | 对应 document_type 不进生产 enum |
| 四层说明书和路由 | 用户/法律产品 owner | 用户确认的 L1/L2/L3/L4/条件附册树、文件级旧资产处置、路由表、人工确认回执和 tree hash | 不开 S5/S9；不得用旧 taxonomy 或机器草稿冒充确认 |
| 唯一知识库版本 | 法律知识 owner | commit/hash/地域/时点/许可/smoke | 不开 S4 |
| runtime execution manifest | 用户/技术 owner | scenario IDs、CAS materials、work mode、document type、公开约束、`skip_allowed=false`；不含预期答案 | 不开 S9 |
| evaluator-only gold store | 验收律师 | expected roles/nodes/components、provider gold、claims/issues/defects、十文书 rubric；位于全部 WorkBuddy read roots 外 | 不开 S9；仅 post-run scorer 可读 |
| 实务说明书学习材料 | 用户/隐私 owner | 书籍、第三方 Skill、旧经验和案件复盘的来源/授权/隐私边界；外置 ledger 绑定 source/license/privacy receipt→staging hash→用户确认 manual hash | 未经用户改写确认或 receipt 断链不得进入正式 bundle |
| OCR/parser | 技术/许可 owner | version/hash/license/offline artifact | 不开材料生产 |
| 模型 endpoint/外发政策 | 数据 owner | 地域/保留/训练/DPA/授权/脱敏 | 敏感材料不发送 |
| state/key custody | 运维 owner | DACL/加密/容量/backup | readiness=false |
| transcript/privacy policy | 数据/隐私 owner | 分级、加密 key、访问审计、保留期、legal hold、到期加密擦除 | 不保存真实宿主证据 |
| 性能/成本/RPO/RTO | 用户/运维 | 数值、测量、阈值 | 不封板 |
| observation contract | 用户/运维 | 正数 `min_hours/min_completed_matters`、采集频率、数据源、报告根、退出签收人 | 不开放生产完成声明 |
| 维护面身份与授权通道 | 用户/安全 owner | 宿主用户消息签封；Observer/Engineer/Verifier/Publisher 四主体 restricted token/AppContainer、ACL、key、IPC 和根目录；全部决定/授权/消费 receipt schema | 不开 S5/S8/S10；普通 JSON 不算用户授权 |
| ManualBundle generation | 用户/技术 owner | manuals/routing/builder/chunker/tokenizer/embedding/seed/参数/schema 的统一 manifest、Windows 原子切换合同和旧代保留策略 | 不开说明书生产检索 |

缺失不得缩减已承诺支持集、造模板或用 fixture 冒充。可做不依赖输入的准备，但不能宣称
完整投产施工已开工。

## 18. 原子施工波次

全部波次是同一施工，不是分批上线。每波可本地提交，`releaseable=false` 直到 S9 封板。

### S-1 施工前静默旧自动修改面

- 枚举并停止 scheduler、夜间任务、evolution publish/monitor/rollback 进程和全部自动 Git writer；
  撤销其写凭证、签名 key、发布/撤回权限，取得 process-zero、writer-zero 和 ref-stable receipt。
- 运行环境先阻断旧自动 CLI；S1 将 AGENTS、`rules/evolution-policy.yaml` 和入口合同改为只观测、
  不自动改，S5/S8 再删除自动候选、Task Decomposition、调参、发布、撤回和提交实现。
- 门禁持续证明 S-1 至 S10 的自动 Git commit、参数修改、发布和撤回计数均为 0；不能证明当前无
  scheduler 不等于安全，旧规则和可调用面本身即阻断。

完成：旧自动面静默且无法取得写权；不改变旧业务数据，随后才开始 S0 清册。

### S0 事实冻结、Host 探测与清册

- 用 NUL-delimited/UTF-8 路径枚举生成 1,467 tracked 行 baseline disposition，并给 untracked、
  ignored、generated、reparse/symlink 单列清册；0 中文路径漏计。
- 盘点正式 WorkBuddy build、实际 plugin/Skill/cache/registry/hooks、state、runs/matters/artifacts。
- 用真实临时插件逐字段探测 `PreToolUse/SubagentStart/SubagentStop/PostToolUse/SessionStart/
  SessionEnd`、Command、五个自定义 Agent、session、transcript、exact tool-result；记录字段来源和原始 hash。
- 固定一个安全 hook 异常/超时 fail-closed、支持 broker/restricted-leaf 边界的正式 WorkBuddy build；
  当前 5.3.14 保持 BLOCK，不对其安装二进制打补丁或启用 generic wrapper 旁路。
- 固定 Desktop executable、可自动化 CLI executable、stream-json parser、超时、终态条件和 hashes；
  CLI 只驱动可重复 E2E，Desktop 新会话另做真实发现 smoke。
- 固定 G-1、性能/成本/RPO/RTO、安装机制和 package allowlist。
- 建 requirement→files→schema→implementation→tests→gate→receipt 矩阵。

完成：0 未分类；host report 无推测。不能提供独立 session/fail-closed hook 即 BLOCK，
不进入 prompt 降级。

### S1 合同与五 RoleContract

- 建第 11 节 schema/生成器。
- 五 RoleContract 生成 agents、hook policy、tools、result schema、hash。
- 建 HumanDecisionReceipt、TaskPlanDecisionReceipt、ImplementationAuthorization、InstallationAuthorization、
  ActivationAuthorization、AuthorizationConsumption、RepositoryCommitReceipt、ActivationCommand、
  ActivationStateReceipt 和 IncidentSignal closed schema；绑定宿主用户消息、hash、nonce、有效期、
  单次消费、路径闭集和授权撤销。
- 完成 4 mode×4 output×6 target×3 interaction 正负矩阵。
- 删除 owner map、REQUEST_FIELDS、状态枚举手写镜像。

### S2 状态、Issue、Graph、Stop、Recovery

- SQLite WAL MatterStore、CAS artifact、事务式 `apply_node_result_to_matter`。
- 唯一 GraphCompiler；删 ghost batch、v1 compile/prepare/alias。
- CAS、完整 round progress、attempt cap、deadline finalization、recovery fingerprint。
- 并发、kill、disk-full、损坏、backup/restore。

### S3 WorkBuddy 真实宿主适配

- 唯一 `WorkBuddyHostAdapter`、专用 principal 的 `LegalHarnessHostBroker`、每 leaf restricted
  token/AppContainer、受保护 host-event importer、Core-sealed HostEvidenceReceipt、主会话薄桥。
- 删除 token、explicit UUID、`CLAUDE_SESSION_ID` 字符串背书和缺轨迹保留通过。
- 真实插件发现；每次以五个插件 Agent 真名派发，绑定 `agent_id/agent_type/contract hash`；
  `general-purpose` 不得进入生产；五身份独立 session；result/transcript/ticket 三角绑定。
- 目标 WorkBuddy build 的 RoleContract 工具/路径/网络策略和安全 hook 异常/超时 fail-closed。
- cancel/timeout/Desktop restart/迟到 result/重复 event。

完成：五身份至少各一笔真实节点；每 accepted node 独立 child session；伪造/重放/篡改全拒。

### S4 材料、法源、计算、法定期限

- MaterialsManifest、解析/OCR、页码图、coverage。
- KnowledgeProvider snapshot、历史时点、claim 引用。
- CalculationProvider、StatutoryDeadlineService receipt。
- 恶意材料、低置信 OCR、失效法、地域、隐私、金额/期限正负例。

### S5 四层说明书、Agentic Search 与运行观测收敛

完整执行 `docs/upgrades/20260819-practice-manuals-machine-assisted-remediation-plan.md` 的 S0–S12：

- 对 923 个 practice 文件、708 method、31 routing、94/72 taxonomy、`experience/**`、persona、
  PERSONAL_SKILL、旧 Skill/playbook/gate/CASE 和其他业务资产作文件级终局处置；0 未处理。
- 机器只生成剥离旧协议、查重、冲突、归位和自然语言改写候选；用户逐份确认后形成 L1/L2/L3/L4
  与条件附册；不做原子 ledger，不保留独立经验 reader。
- 建唯一外置路由表、确定性索引、`search_manuals/read_manual_section`、token 预算和真实检索回执；
  五 Agent 共享检索，不给说明书绑定唯一 consumer。
- 新案由/罪名/事项只生成 staging 候选，用户确认独立性、归位和正文后才建正式插槽。
- 退役自动 evolution：保留脱敏轨迹和证据，机器只出人话建议；参数、路由、任务拆解、Prompt、
  代码、Agent 和 QC 均须用户决定、工程 Agent 施工、验证后再由用户决定启用。
- 删除旧 94/72、十领域重点、persona、reader、PERSONAL_SKILL、旧 routing/registry 的生产可达性；
  补齐法律分析、质证/庭审、律师函表达语料和 document mapping，但不写入说明书机器合同。

### S6 QC、输出与 Word

- DefectRegistry 唯一化；删除九 Gate。
- 四 output 控图；hard-block 适用矩阵。
- 十 document_type 真实模板、content-control slot、受控段落/列表/表格生成、FinalizationService。
- 临时文件全检后原子改名；真实 Word/WPS 无 repair 打开、render/export、分页视觉检查。
- 全格式 privacy、输出存在/模板漂移/source 篡改测试。

### S7 发布、安装、供应链、CI

- 唯一 deterministic production builder；删除破损 open-source builder。
- canonical ZIP、两个隔离 clean build 字节一致；外置 Ed25519 trust key/key ID/revocation。
- manifest、SHA256SUMS、SBOM、NOTICE、provenance、离线依赖闭包和依赖/插件/tree hashes。
- sealed `.codebuddy-plugin/marketplace.json` + plugin manifest；冻结 validate/add/install/list
  的 path/source/name/coordinate/scope/JSON receipt；真 uninstaller、
  hook 生成、state ACL/key、doctor，禁止直改 registry。
- 构建并签名 Windows broker/service installer；在 disposable Windows VM 实测 SCM create/start/stop、
  service SID、最小 privileges、pipe SDDL、AppContainer/restricted leaf、health、升级和卸载。卸载只用于
  测试/退役，不作为本次切换回滚。
- 由包外签名 `release-envelope.json` 固定 package、migrator、gate runner、top verifier、gate
  registry、runtime execution manifests、evaluator-only gold/rubric payload Merkle manifest、
  observation contract/collectors/report schemas 的逐文件 hash 和 release identity；敏感 gold payload
  留在 evaluator root，不入 WorkBuddy 包，但其每个文件都必须被 Merkle manifest 覆盖，不能只签 index。
- `release_epoch`、`previous_release_envelope_hash`、state schema min/max、key revocation 与 broker
  install-ledger anti-downgrade 正反例全测；新 state 写入 `minimum_runtime_epoch`。
- 建 `RepositoryCommitBroker`：只接受有效施工授权和 sealed diff，复核 base、路径闭集、操作和 staged
  bytes 后在仓库写锁内创建本地 commit；Engineer 不能直接写 `.git` index/object/ref。正向 commit、错
  base/path/bytes、并发 ref 漂移、重放和崩溃恢复全部测试。`RepositoryCommitReceipt` 绑定 broker
  身份/签名、授权及消费回执、repo/ref/base、sealed-diff、commit/tree、时间、nonce 和幂等键；裸 commit 不可信。
- 建 `rules/production-gates.yaml` 与 G0–G9 JSON report schemas；所有 gate `skip_allowed=false`。
- publisher/package/install/security tests；CI required jobs。
- build manifest 注入 source commit；生产包无 `.git` 时不得出现 `source_commit=unknown`。

### S8 隔离 WorkBuddy profile 全量演练

- 在 disposable Windows VM 先用 sealed elevated installer 建 broker/service SID/AppContainer/pipe ACL，
  health receipt 通过后才安装 user-scope plugin；演练结束验证 uninstaller 不删外置 state。
- 同时固定隔离 `CODEBUDDY_CONFIG_DIR`、`WORKBUDDY_CONFIG_DIR`、state/workspace/transcript roots，
  用已 hash 的 bundled CLI/stream parser 安装并驱动 sealed package；默认 `~/.workbuddy` tree hash 零变化。
- 完全重启 Desktop 后以新会话验证 Command 和五 Agent 发现；CLI smoke 不能替代 Desktop 发现证据。
- 用旧状态签名副本演练 forward migration；不改正式用户目录。
- 跑四模式、四输出、五身份、GUIDED/RUN_TO_COMPLETE、重启/恢复/并发。
- 验证 1 Command/5 Agents/0 Skills、旧受管副本清理、tree hash。
- PRE-G0 迁移恒等、PRE-G9 旧代码/安装面扫描全绿。

### S9 真实业务、非功能、独立验收与封板

- runner 只读 runtime execution manifest；按五类主业务、相关 L4/条件附册、运行能力、
  document_type 和风险形成覆盖矩阵，development/validation/frozen acceptance 分离；不设十领域重点，
  不要求每份说明书单独配场景，所有已纳入生产验收的条目 `skip_allowed=false`。
- 材料、provider、说明书检索、计算、期限、三 QC、Word、真实 WorkBuddy session 全链。
- 上传、进度、取消、gap、检查点、预览/下载、断窗恢复、幂等。
- 并发、模型超时、磁盘、知识库不可用、模板缺失、secret/路径攻击。
- run 结束后，位于所有 WorkBuddy workspace/read roots 外的 post-run scorer 才读取 evaluator-only
  gold/rubric；独立律师盲审，不用模型自评代替。execution/gold 两份 hash 只在顶层 receipt 关联。
- 先 `codegraph update`，由 RepositoryCommitBroker 消费施工授权和 sealed diff 创建 clean
  seal-candidate commit/receipt；package 只接受该 receipt 中的 commit/tree；再构建 candidate envelope 并运行
  PRE-WB0–10/PRE-G0–G9。任一 gate 缺失、skip 或报告无法重算即不封板。
- 将 PRE report digests 写入最终签名 release envelope 后才完成封板；此后只允许 CodeGraph
  read-only status/hash，不再改代码或跟踪数据库。

### S10 一次正式激活

仅按第 20 节改变正式状态。S0–S9 不删除正式用户目录，不改正式 registry/state。

## 19. 测试矩阵

### 19.1 合同、图、Matter

- 4 mode×4 output×6 target×3 interaction 的允许/拒绝。
- RECOVER 继承 output/document，禁 target，attempt cap 不重置。
- 精确 nodes/dependencies/owner/required outputs/terminal artifact。
- 初始任务清单未经用户确认不运行；new question 只形成 proposed_task；接受/拒绝/改写后精确更新；
  无影响/duplicate 不提议；跨 run resolution/attempt。
- material ledger 只在文件/页/区块覆盖后关闭。
- 同 key 冲突、异 key 合并、顺序第二 run、崩溃恢复。

### 19.2 真实 WorkBuddy

- clean profile install；两个 config roots 隔离；实际 Command；五 Agent 真名和真实 child sessions。
- success 走 `PreToolUse→child→SubagentStop→PostToolUse→Core acceptance`；pre-reject、setup
  failure、running failure/cancel 各按终态矩阵验收，不能要求或伪造不存在的 SubagentStop。
- token、伪 UUID、重复 session、错 role/hash/ticket、改 dispatch、迟到结果全拒。
- hook spawn/internal/timeout 异常、Agent 拒绝、cancel、Desktop restart、transcript 缺失均 fail closed。
- `general-purpose`、Agent 自报 session、伪造 host event、event sequence 回退和 nonce 重放全拒。
- gold 内容、路径、hash 以外的可识别标记不得进入 WorkBuddy read roots、prompt、transcript、
  tool response 或 artifact；注入金标种子即 G4/G7 BLOCK。
- 主会话补做法律结果、leaf 改 control root、复用 session 均阻断。

### 19.3 安全和隐私

- Read/Write/Bash/Web/Agent 越权；junction/symlink/reparse/hardlink/UNC/`..`/Unicode。
- secret echo、环境转储、日志注入、任意网络、MCP/tool injection。
- OOXML 全 parts、PDF/XLSX/图片/ZIP/元数据、绝对路径、客户标识。
- Observer 调 Git/publisher 或读原始案情，Engineer 读 release key/生产 state，Verifier 改源码，
  Publisher 无授权安装/启用，均由 OS/能力层拒绝。
- 伪造、重放、过期、撤销、错 proposal/base/profile、重复 nonce、symlink/reparse 越路径授权全拒。

### 19.4 法律业务和 Word

- 四层路由、跨层检索、条件附册、原文定位、无命中、冲突、索引失效、token 预算和提示注入。
- ManualBundle 两 builder 并发、stale writer、构建中改 source/route、model/seed 漂移、
  flush/rename/pointer 崩溃、run 跨代、带引用旧代 GC 全拒。
- 五个 Agent 共用说明书但节点 owner 唯一；说明书不登记唯一 consumer；旧 experience/persona/registry
  不可达；未经用户确认的 staging 草稿不能进入生产索引。
- 运行观察器只能读轨迹并出建议；参数、路由、任务拆解、Prompt、代码、Agent、QC 和发布状态的
  越权写入全部失败；施工授权与启用授权不能互相代替。
- provider absent/dirty/fake/stale/repealed/future/地域/历史时点、真实但不相关法源、错误条款段落。
- claim ref 空/悬空/错类型/错 snapshot/evidence。
- 争议事实不得升级 CONFIRMED；竞争解释进入 issue。
- 金额、利息、期间、法定期限起算/顺延。
- Defect OPEN→精确返工→FIXED；hard defect 耗尽仍 BLOCK。
- 十类模板的 content control、受控段落/run/list/table row、style ID、numbering、header/footer/
  section/placeholder/元数据；content control 外结构篡改必拒。
- Word/WPS 无 repair prompt、render/export、分页/页眉页脚/表格视觉金图。
- 已存在输出、模板 hash/source/HMAC 篡改均 fail closed。

### 19.5 发布和安装

- clean/dirty source、未跟踪敏感文件、依赖 hash 漂移。
- canonical package、双 clean build 字节一致、外置 key 验签/吊销、离线依赖闭包、
  allowlist、SBOM/NOTICE、隐私/secret/路径。
- 官方 marketplace validate/add/install/list、clean profile、重复安装、旧副本清理、tree hash。
- state 保留但旧 decoder 不可读；key ACL；uninstall 幂等但不作回滚。
- 缺/伪/重放 InstallationAuthorization 时 installer 拒绝；全部 LIVE gate 绿但缺
  ActivationAuthorization 时生产状态仍为 `ACTIVATION_READY`、新受理保持关闭。

## 20. 一次正式切换

切换前代码、package、依赖、验收回执和运维手册已封板；窗口内禁止改代码。

1. 在所有 WorkBuddy discovery roots 之外预置 sealed release envelope 及其 package、migration
   binary、gate runner、top verifier、gate registry、execution manifests、evaluator gold/rubric
   payload Merkle manifest、observation contract/collectors/report schemas；
   用包外公钥逐项验签/hash，任何未被 envelope 覆盖的 executable/input 禁止进入窗口。
2. 用户查看 sealed envelope、package、PRE reports、目标 profile 和窗口影响后签发一次性
   `InstallationAuthorization`；Publisher 原子消费该授权后才允许进入正式窗口，verifier 不能代签。
3. 关闭新受理；active run 到旧系统原生安全检查点。旧插件只写旧格式最终 checkpoint，禁止它
   生成新格式 `RECOVER_RUN`。随后停止 WorkBuddy 和全部 writer，取得独占冻结锁并完成 WAL barrier；
   验证此后提交计数不再增长。
4. 在独占冻结状态下生成旧 state/安装面的最终只读 snapshot，只用于迁移、审计和数据灾备；
   绑定 snapshot hash、最后 transaction/event sequence 和 writer-zero receipt。
5. 从 non-discoverable staging 执行 sealed forward-only migrator；receipt 绑定 migrator hash、输入
   snapshot hash、输出 state hash。新格式 `RECOVER_RUN` 只由 migrator 产生。
6. 运行 LIVE-G0：mandatory-migrate/reject 恒等、foreign key、artifact bytes/HMAC、owner/source、
   attempt budget 和 terminal state 全部核对。
7. 用户修改过的旧受管文件导出到 WorkBuddy 全部发现根之外并登记；随后旧 Skill/plugin/cache/
   hook 根必须物理不存在。registry 只通过冻结 CLI 变更，不直接编辑。
8. 由 sealed elevated installer 创建/升级 broker service、service SID、最小 privileges、pipe ACL 和
   AppContainer profiles；broker health、epoch chain、state schema compatibility 通过。随后才通过
   sealed marketplace 的官方 validate/add/install/list 链安装 user-scope 插件和 hooks并完全重启。
9. 按依赖顺序运行 LIVE-G1–G9 的全部机器 gate；LIVE-G4 必须验证 1 Command/5 Agents/0 Skills、
   五 Agent 真名、加载根和 hashes。
10. runner 按 runtime execution manifests 跑全部 deterministic smokes；被测系统永远不能读取
   evaluator-only gold/rubric。可在同一窗口使用多案，不得用“一笔案件”覆盖全部组件。
11. post-run scorer 在隔离进程中读取 gold/rubric；顶层 verifier 关联 execution/gold hashes并重算
    所有 LIVE-WB0–10/LIVE-G0–G9。全绿只写 `ACTIVATION_READY`，不得开放新受理。
12. 用户查看 installed tree、迁移回执、全部 LIVE reports 和已知问题后签发一次性
    `ActivationAuthorization`，绑定当前 `cutover_id/window/release/profile/ManualBundleGeneration`。
13. Publisher 原子消费启用授权并写 `AuthorizationConsumptionReceipt`，再向 Core 发送受限 activation
    command；Core 复核回执后原子写 `ACTIVATED_OBSERVING`、一次开放新受理并启动观察矩阵。Publisher
    不读写业务 state；授权过期、撤销、重放、generation 或其他输入漂移全部拒绝。

activation command 必须绑定 cutover/window/release/profile/generation、消费回执、expected state、installed
tree、Publisher 主体、签名和幂等键。Core 以 CAS 写状态并返回 receipt；消费后写状态前崩溃时，同一
command 可幂等重试，不同键、字段漂移或非 `ACTIVATION_READY` 状态拒绝。

任何失败：新入口保持关闭并保存状态。只有证明 release envelope、snapshot、installed tree、profile、
gate inputs 和代码均未漂移的瞬态失败，才可在同一窗口用新 nonce 重试该 gate；任何修复都必须关闭
窗口、生成新 sealed commit/package/envelope、重跑全部 PRE-G0–G9，并在新窗口从 LIVE-G0 开始。
禁止恢复旧插件、旧 Skill、旧 decoder 或启用 DSH 兜底。

窗口内不允许 hot-fix。任何代码、hook、migrator、package 或 gate 变更都立即关闭该窗口；生成
新的 sealed commit/package，在隔离环境重跑全部 PRE-G0–G9 后另开新窗口。不得直接修改 installed tree。

## 21. G0–G9 门禁

`rules/production-gates.yaml` 是唯一 gate registry。每个 WB/G gate 必须声明 executable、不可变输入、
JSON report schema、允许 exit codes、`skip_allowed=false`、`depends_on`、允许 phase、cwd、env allowlist、
timeout、retry policy、side-effect lock、source/release/package/WorkBuddy build hashes 和 report digest。
runner 只能按 registry 拓扑调度，依赖、顺序和写锁不得藏在脚本内部。所有 report 的公共字段是
预分配 `cutover_id`、window attempt ID、gate/phase、一次性 nonce、release candidate/envelope hash、
适用的 profile roots、started/ended_at 和 freshness deadline；证据字段按阶段做 closed-schema 条件：

- PRE：绑定 rehearsal snapshot + clean-VM/profile instance hash，不得声称正式 snapshot/instance。
- LIVE-G0：绑定 formal snapshot、writer-zero receipt、migrated-state hash；新 installed instance 尚不存在，
  schema 令 `installed_instance_applicable=false` 并禁止伪填 hash。
- LIVE-G1–G9、LIVE-WB0–10：安装完成后强制 production installed instance/tree hash；需要 state 的 gate
  同时绑定 migrated-state hash。

nonce 由顶层 verifier 原子消费；它再以相同 cutover/release/window 将分阶段报告关联，旧窗口报告
不能重放。顶层 verifier 从
release envelope、原始报告和输入重算 PASS；人工填值、报告自称 PASS 或丢失原始证据均失败。

| Gate | PRECHECK（S0–S9） | LIVE POSTCHECK（S10） |
|---|---|---|
| G0 迁移 | sealed migrator 对副本演练；逐类 count/hash/FK/bytes/HMAC/owner/source/attempt/terminal 恒等 | 正式 snapshot→新 state 同合同；0 未分类、0 静默丢失 |
| G1 合同 | schema/生成物/矩阵/RoleContract/案件与程序事实、ManualBundle 和全部决定/授权/消费合同 | installed hashes 等于 manifest；active ticket/result/authorization 逐件 schema PASS |
| G2 内核 | issue/graph/CAS/stop/recovery/IncidentController/chaos；初始任务确认、新任务建议、用户决定后更新图 | readiness、同版本 crash/recovery、退化/人工接管 smoke；0 未授权活动图变化 |
| G3 隔离 | broker/leaf 加 Observer/Engineer/Verifier/Publisher 四主体能力隔离；control/path/secret/network/tool/hook/Git 攻击全拒 | broker SID/pipe ACL/leaf token、CommitBroker 正反例、维护面 restricted token/ACL/key、fail-closed hook、两个 config roots 实测 |
| G4 WorkBuddy | 隔离 profile 五 Agent 真名/独立 session/HostEvidenceReceipt | Desktop 新会话发现 + acceptance manifest 全部 host runs |
| G5 业务组件 | type-specific materials、provider support relation、calculation/deadline | 正式 roots/hash/readiness 与正反例 |
| G6 QC/Word | defect lifecycle、十模板、Word/WPS/render/visual | 正式成品和 receipt；无 repair prompt |
| G7 资产/业务 | 旧文件处置恒等、四层说明书、ManualBundle 同代构建/切换、人工确认、机器资产→scenario、运行观测权限、frozen acceptance | installed manuals/routing/index generation hashes；旧 reader 不可达；独立律师盲审阈值通过 |
| G8 发布/安装 | 双可复现 build、签名、离线依赖、broker/SCM/AppContainer、维护主体隔离、授权反伪造、anti-downgrade、SBOM/NOTICE/provenance、clean VM install | InstallationAuthorization 消费、activation command CAS/崩溃幂等、外置 key 验签、epoch/envelope chain、broker health、tree hash/version/hooks/registry |
| G9 全库切断 | Full/CI/CodeGraph read-only hash/可达性扫描；隔离安装旧面为零 | 旧根物理不存在且不可达；新入口 smoke；默认 home 未污染 |

全部命令必须 exit 0。空命令、WARN 代 PASS、跳过 real host、人工填写 PASS 均失败。
G0–G9 全绿只生成 `ACTIVATION_READY`；Publisher 另行机械消费一次性 `ActivationAuthorization` 并发送
`ActivationCommand`，只有 Core 复核后才能开放新受理；任何 gate、verifier 或 Publisher 都没有该状态写权。

G0 mandatory-migrate 集合固定为：active/recoverable matters 和 runs、全部 audit/event/recovery
receipts、全部被引用 artifacts、跨 run attempt budgets、terminal states；这些实体逐类
`rejected_count=0`，缺失或腐损即阻断切换，必须在封板前修复或重建可证明的 linked gap，不能移入
拒绝分桶。只有 inactive、unreferenced、非审计/非恢复必要对象，且确属 corrupt/missing/unverifiable，
才能进入封板前由数据 owner + 独立审计人共同签名的例外清单；每类允许拒绝上限等于该清单精确
数量，禁止通配或运行时新增。对每种实体必须满足：

```text
source count/hash = migrated count/hash + frozen rejected count/hash
```

拒绝项保留 source ID、原因、证据 hash 和下游 linked gap，不能静默删除或仅靠“0 未分类”通过。

活动 core/package 扫描采用 production allowlist + AST/import/entrypoint 可达性，而非全仓裸字符串。
active surface 的旧符号规则至少包括：

```text
harness_dispatch_token
explicit_host_session
test-only signed-host fixture
BYPASSED_MANUAL
harness-v1
general-purpose
host_subagent_type
Qoder
20-node
9-gate
```

`general-purpose` 只在历史/拒绝测试中允许；production AST/schema/config/entrypoint 不得可达。
旧 `compile_graph` 通过 Python symbol/import reachability 检查，避免普通文字误报。archives/docs/fixtures
另跑历史泄漏与“不可被生产 import/packaged”检查；Qoder 历史正文不冒充 active failure。
`WorkBuddy` 不是禁词；它是正式宿主。扫描目标是旧副本、假证据和双权威。

### 21.1 切换后观察矩阵

| 指标 | 数据源 / collector | 频率 | owner / hard threshold / 动作 |
|---|---|---|---|
| Command/Agent discovery drift | `plugin list --json` + installed tree verifier | 开放前基线、每 5 分钟、新 session | WorkBuddy owner；不是 1/5/0 或 hash 漂移即停新受理、保全证据并提交处理建议，等待用户决定 |
| accepted node 缺 HostEvidence | ActivityStore + broker nonce/event ledger | 每个 node acceptance，并每分钟汇总 | runtime owner；任何 1 件即停新受理、隔离 run |
| OPEN hard defect | DefectStore terminal query | 每次 terminal/交付前 | QC owner；任何 terminal hard defect 即禁止交付、重开 owner |
| provider/template readiness | provider health + template manifest/hash verifier | 每次 dispatch/finalize 前，并每 5 分钟 | knowledge/document owner；关键项不 ready 即阻断对应新任务 |
| state/disk/backup | SQLite integrity/sequence、volume、backup receipt collector | 每 5 分钟及每次 backup 后 | operations owner；低于 G-1 容量或 RPO/RTO 即停新受理、保全 state |
| privacy/signature failure | privacy reports + release/artifact signature verifier | 每件 artifact/report，另每 5 分钟汇总 | security owner；任何 1 件即停新受理、隔离证据 |
| token/latency/cost | attempt usage/event metrics | 每 attempt，并每 5 分钟汇总 | operations owner；超 G-1 阈值即 backpressure，不降 hard gate |

collector 固定 executable/hash/schema，报告写外置只追加
`observability/<cutover_id>/<metric>/<timestamp>.json`。开放新受理前生成 baseline receipt；持续时间和
完成案件数同时达到 G-1 的 `observation_min_hours`、`observation_min_completed_matters`，期间无 hard
breach，顶层 verifier 才签 `observation-exit-receipt.json`。任何 hard breach 终止本次观察并停止
受影响新任务；用户决定处理方向、工程 Agent 施工并形成新的 sealed release 后重新计时，不能自动
forward-fix，也不能手工补 PASS。

## 22. 实务说明书与真实业务验收指标

验收不再围绕十领域重点，也不要求每份说明书绑定唯一 consumer 或独立场景。frozen acceptance
必须覆盖五类主业务，选择能真实触发材料、法源、计算/期限、三 QC、Word、恢复和至少一种条件附册
的去标识案件；生产支持的每个 `document_type` 都必须有真实成品。场景数量由运行能力和风险覆盖决定，
不能为了凑固定数量重复低风险案例。

| 主业务 | 至少验证的结构性能力 |
|---|---|
| 民事与商事 | L1/L2/L3/L4 累计读取、案由定位、请求/抗辩、材料/金额/期限、正式文书 |
| 刑事 | 罪名插槽、证据矛盾、程序和书证核验、质证或辩护文书 |
| 行政与国家赔偿 | 被诉行政行为、复议/诉讼或赔偿分支、期限、行政主册与民事副册互链 |
| 商事仲裁与司法审查 | 争议类型、仲裁程序、司法审查边界和相应交付物 |
| 执行 | 执行事项、异议/复议及执行异议之诉互链、期限和文书 |

条件附册只测试本次场景实际触发者；未触发不得伪造 PASS。新增案由、罪名或事项另测 staging 候选、
用户确认、正式入树和索引重建，不把机器草稿当法律资产。

```text
material accounting = 100%
decisive usable material coverage = 100%
critical unsupported fact = 0
decisive fact evidence binding = 100%
decisive legal support fidelity = 100%
critical issue omission = 0
claim/defense coverage >= 95%
critical calculation/deadline receipt = 100%
critical calculation/deadline error = 0
accepted node real WorkBuddy HostEvidence = 100%
submit-ready Word/WPS no-repair/render/visual pass = 100%
formal DOCX structure/placeholder/privacy = 100%
hard defect at release = 0
unclassified sealed files = 0
active asset without scenario receipt = 0
formal manual without human confirmation = 0
manual machine-protocol field = 0
manual search receipt without original locator = 0
automatic behavioral change = 0
privacy seed leakage = 0
NOT_EXERCISED in production receipt = 0
```

其中 `active asset without scenario receipt` 只计算机器合同、工具、模板和发布资产，不计算法律说明书。
每项在 frozen acceptance 上判定。development 不计最终分母；validation 只用于发现问题和形成改进
建议，不自动调参；acceptance 在封板前冻结并盲测。独立律师依据固定 rubric 审查，分歧由预先指定
adjudicator 裁决并留 receipt，不能以模型自评或“至少跑过一次”代替。

## 23. 未来 JC / DSH 接缝（本次只冻结）

未来 DSH formal 对接不得早于 JC 方案 S8：JC V4 单主链和真实 `cn-official` 先投产，
DSH formal profile/plugin 后接。当前 JC 仍是 No-Go，本仓不能把 JC/DSH 写成当前生产依赖。

- Core 只认 `HostRuntimePort`；本轮唯一实现 `WorkBuddyHostAdapter`。
- 未来 DSH adapter 必须 out-of-tree，不复制 Issue/Graph/QC/Finalization。
- 正式逻辑若对接 JC，只用 `jc_capabilities/jc_evaluate/jc_verify_run/jc_read_artifact`。
- DSH/任何宿主不能构造 Harness PASS、Defect FIXED、JC receipt/certificate 或读 state root。
- JC/DSH readiness 不成立时未来 formal capability 拒绝，不降级仓内 reference。

本轮不固定 DSH commit/SDK/Node/WSL/Cordis/ACP，不写 DSH launcher，不做双宿主开关。
未来是否替换 WorkBuddy 需另行授权；若替换，也是另一场一次性切换。

## 24. 提交与验证

每批独立本地 commit；提交是审计检查点，不是回滚点。正文记录 files、root cause、
new knowledge、impact、exact commands/exit codes。中间 commit 不 push、不发布。

建议序列：

```text
docs(audit): freeze WorkBuddy cutover inventory and input gate
refactor(contracts): establish schema and five role contracts
refactor(core): make matter issue graph recovery transactional
feat(workbuddy): implement real host adapter evidence and sandbox
feat(intake): connect materials OCR coverage and deadlines
feat(knowledge): bind claims and calculations to providers
refactor(manuals): build four-layer manuals and remove machine protocol from legal text
refactor(observation): replace auto-evolution with trace-backed human decisions
refactor(qc): close defects and output-specific graph
feat(delivery): execute real Word finalization
build(release): create deterministic WorkBuddy package and install gates
refactor(cutover): migrate state and delete legacy executable surfaces
test(acceptance): seal five-business real-host and manual-search evidence
docs(release): record one-shot activation readiness
```

最终封板顺序固定如下。`<seal-candidate-commit>` 是 CodeGraph 更新和全部源码完成后创建的本地
clean commit；若后续任何检查需要改 tracked bytes，废弃该 candidate，从第一步重来：

```powershell
codegraph update
python -B tools/verify/verify-codegraph-candidate.py --require-pending-zero
git diff --check
# RepositoryCommitBroker 消费施工授权和 sealed diff，创建 seal-candidate commit/receipt；Engineer 不直接写 .git
python -B tools/release/commit-via-broker.py --authorization <implementation-authorization> --sealed-diff <sealed-diff> --output-receipt <commit-receipt>
python -B tools/verify/verify-commit-broker-receipt.py <commit-receipt> --require-clean
python -B tools/release/build-production-package.py --commit-receipt <commit-receipt> --output <release>
python -B tools/release/create-release-candidate-envelope.py --release <release> --previous <previous-envelope>
python -B tools/verify/verify-release-envelope.py <release-candidate-envelope>
powershell -NoProfile -ExecutionPolicy Bypass -File verify.ps1 -CheckEnv
powershell -NoProfile -ExecutionPolicy Bypass -File verify.ps1 -Targeted
powershell -NoProfile -ExecutionPolicy Bypass -File verify.ps1 -Full
python -B tools/verify/verify-skill-asset-traceability.py
python -B tools/verify/verify-release-package.py <release>
powershell -File tools/verify/install-clean-workbuddy-profile.ps1 -Package <release>
powershell -File tools/verify/run-real-workbuddy-e2e.ps1 -AllModes -AllOutputs -AllRoles
powershell -File tools/verify/verify-installed-plugin.ps1 -Manifest <manifest>
powershell -File verify.ps1 -ProductionWorkBuddy -Phase PRE -AllWBGates -AllGates -ReleaseCandidateEnvelope <release-candidate-envelope>
python -B tools/release/finalize-release-envelope.py --candidate <release-candidate-envelope> --pre-reports <pre-report-root>
python -B tools/verify/verify-release-envelope.py <release-envelope>
python -B tools/verify/verify-codegraph-seal.py --release-envelope <release-envelope>
python -B tools/verify/verify-sealed-tree.py --release-envelope <release-envelope> --require-clean
if (git status --porcelain=v1) { throw 'dirty worktree' }
```

LIVE 窗口另以 `verify.ps1 -ProductionWorkBuddy -Phase LIVE -CutoverId <id> -AllWBGates -AllGates
-ReleaseEnvelope <release-envelope>` 执行。`codegraph update` 必须发生在 seal-candidate commit/package
之前；candidate 后只能执行不写索引的 status/hash
校验，并机器断言 pending=0、DB hash 等于 release envelope。最终还须断言 HEAD/tree 等于 envelope
且 `git status --porcelain` 为空；普通 `git status`/`codegraph status` 的 exit 0 不算通过。若任何
post-seal 命令改动 tracked file 或 `.codegraph/codegraph.db`，seal 作废并回到 S9 全量重跑。

离线 `-Full` 与目标机真实宿主门必须分名：新增 `-ProductionWorkBuddy` 或等价唯一命令，
执行 install→restart→discover→Command→5-role/4-mode E2E→tree 核验。离线 Full 不能再
宣称 production。`release-evidence.json` 只引用原始 report digest，由 verifier 重算顶层 PASS。

## 25. 生产完成定义

以下全部同时成立才可写“已投入生产”：

- 唯一 PublicEntry、ApplicationService、GraphCompiler、WorkBuddyHostAdapter、KnowledgeProvider、
  DefectRegistry、FinalizationService。
- WorkBuddy 实际发现 1 Command/5 Agents/0 public Skills；旧受管副本和重复发现为零。
- 目标 WorkBuddy build 已替换不合格的 5.3.14；broker service principal、pipe ACL、leaf
  restricted token/AppContainer 和成功/失败 HostEvidence 全部真实通过。
- 每 accepted node 有独立 child session/tool event/transcript/result HostEvidence。
- 四模式和允许 output 真实宿主 E2E；0 token/fixture/`NOT_EXERCISED`。
- 材料、法源、四层说明书检索、计算、法定期限、三 QC、Word 在五类主业务真实案件贯通。
- manuals/routing/index 以同一 generation 原子切换，每个 run 固定代次；初始任务清单和新增任务均有用户决定回执；自动参数、路由、任务拆解、
  Prompt、代码、Agent、QC、提交、发布和撤回通道均为 0。
- 十种 DOCX 写 `delivery_output_path`，可开，模板/结构/隐私/hash/HMAC 通过。
- 旧业务文件 0 未处置；正式说明书 100% 用户确认、0 机器协议字段、0 旧 reader 可达；机器 active
  资产 100% 有 owner/source/consumer/scenario receipt。
- 旧 asset trace failure 按新分层重算并清零；说明书不再因无唯一 consumer 记失败；新门接回 Full/Targeted/CI。
- v1、旧 Skill/hook/令牌/decoder/Qoder/固定节点/九 Gate 活动面为零。
- package 不含 CodeGraph/tests/fixture/个人路径/密钥/历史隐私；SBOM/NOTICE/provenance 完整。
- release epoch/previous-envelope/state minimum-runtime 链闭合；旧合法包和旧 runtime 实测拒绝。
- G-1、PRE-G0–G9、LIVE-G0–G9 全绿；全部命令 exit 0；CHANGELOG/CodeGraph/tree hash 同步。
- PRE-WB0–10、LIVE-WB0–10 全绿；`observation-exit-receipt.json` 达到 G-1 时长/案件数、
  0 hard breach，并经顶层 verifier 重算后，状态才可写 `PRODUCTION_COMPLETE`。
- InstallationAuthorization、ActivationAuthorization 和各自单次消费回执真实存在；全部 gate 绿但
  未取得用户启用授权时状态只能是 `ACTIVATION_READY`。
- 本地 commits 完整，未 push。

## 26. 明确不做

- 不做灰度、双写、feature flag、旧插件恢复包或部署回滚。
- 不删除 `RECOVER_RUN` 或数据备份；它们是案件/数据恢复，不是版本回滚。
- 不合并五个业务身份。
- 不让 WorkBuddy 主会话补做法律工作。
- 不以 prompt、令牌、UUID、fixture 或文件存在证明真实执行。
- 不把书籍、第三方 Skill 或外部仓库原文直接当正式说明书。
- 不保留团队/个人经验双分类或独立经验运行库；书籍、第三方 Skill 和旧材料只能由用户改写确认后进入说明书。
- 不把仓内 reference 当正式法源。
- 不让观察器自动修改参数、路由、任务拆解、Prompt、代码、schema、Agent、QC 或发布状态。
- 不把测试通过当作用户批准；不自动提交、自动发布、自动撤回或自动 forward-fix。
- 不把 DSH 或尚未 ready 的 JC 写成当前生产依赖。
- 不自动 push。

### [我违规之处]
- **规则编号**：1.6 / 用户明确施工顺序和人工裁量边界
- **违规位置**：早期草案将本轮宿主直接改为 DSH-only；上一版业务资产和 evolution 章节又保留了四经验 MD、十领域重点和参数自动激活
- **违规原因**：前者把“未来对接 DeepSeek Harness”误读为“现在替换 WorkBuddy”；后者把旧资产结构继续当目标，并错误地把运行参数变化当作可由机器自行决定的维护。本版已改为 WorkBuddy 本轮唯一宿主、四层纯自然语言说明书，以及机器留轨迹和提建议、用户决定、工程 Agent 施工
