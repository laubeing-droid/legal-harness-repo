# 20260819 律师实务说明书、Agentic Search 与运行观测全量改造施工方案

> 状态：`NOT_STARTED / NOT_PRODUCTION_READY`
>
> 上位方案：`docs/upgrades/20260819-production-one-shot-cutover-plan.md`
>
> 适用范围：律师实务说明书全量整治、五个 WorkBuddy Agent 的按需检索、旧业务资产退出、运行轨迹记录、改进建议和人工批准施工。
>
> 边界：WorkBuddy 是本轮唯一宿主。正式法源、客户知识库和跨会话记忆均不在 Harness 内建设。

## 0. 本次已经确定的结论

### 0.1 总原则

```text
律师维护法律判断。
机器执行已批准的运行机制，并记录自己的运行轨迹。

机器可以读取、索引、检索和提出修改建议，
但不能自动修改律师的法律判断或自己的运行行为。
用户决定怎么改，工程 Agent 才能施工。
```

### 0.2 不再讨论的决定

| ID | 决定 |
|---|---|
| D-01 | 法律层与运行层物理分离。法律层全部是律师可直接读写的自然语言 Markdown。 |
| D-02 | Markdown 不保存 ID、hash、状态、owner、consumer、Agent、provider、node、gate、ticket、回执或运行参数。 |
| D-03 | 说明书采用四个累计读取层：L1 业务总则、L2 共通办案方法、L3 五类主业务、L4 具体事项。 |
| D-04 | 条件附册按案件事实叠加，不构成第五层。 |
| D-05 | 旧 94 节点、72 叶节点、十领域重点矩阵不迁成新权威，只作为旧文件排查线索，施工后退出运行面。 |
| D-06 | 不再保留独立的个人经验四 MD、PERSONAL_SKILL、persona、团队经验或“法律原子”体系。可用内容由律师改写后进入四层说明书。 |
| D-07 | 不做段落原子恒等迁移。每个旧文件必须有处置结论；旧文本由 Git 历史保留，不在生产树保留兼容副本。 |
| D-08 | 第三方 Skill、书籍和外部实务材料只能作为学习材料，不能直接成为本仓法律资产。 |
| D-09 | 说明书不写法条正文。可以保留需要检索的问题、关键词和案例检索线索。正式法律依据每次由外部法源服务查询。 |
| D-10 | 路由使用一张外置路由表解决：业务总则必读；识别主业务和具体事项；按事实叠加条件附册。 |
| D-11 | 路由只缩小说明书检索范围，不决定案件任务图。客户、matter、阶段、材料、交付历史和既有缺陷只用于启动上下文和检索，不成为目录分类键。 |
| D-12 | 五个真实 Agent 均可按当前任务检索任何相关说明书。说明书不绑定唯一 consumer；每个运行节点仍必须只有一个责任 Agent。 |
| D-13 | 初始任务清单必须先用人话展示并由用户确认。运行中新发现的问题只能形成“建议新增任务”；未经用户决定，机器不得把它写入活动图，也不得自动修改节点、依赖、五个 Agent 身份和职责、QC、安全门或公共入口。 |
| D-14 | 自动化只做没有业务裁量的工作：确定性重建索引、记录运行轨迹、核验 hash、汇总指标。参数、检索排序、预算、路由、任务拆解、Prompt、代码和合同均不得自动改变。 |
| D-15 | 机器只能把问题、证据、影响、原因判断和修改选项写成人能看懂的建议。用户决定接受、拒绝或改方向；工程 Agent 取得明确授权后才能修改，验证完成后仍由用户决定是否启用。 |
| D-16 | 发布后退化时只允许记录、告警、停止受影响的新任务或转人工，并提出修复或撤回选项。不得自动改代码、自动调参、自动提交、自动撤回或自动 forward-fix；一次性切换也不得恢复旧 reader、旧 registry、旧 routing 或旧 Skill。 |

## 1. 目标系统

### 1.1 总体结构

```text
书籍、案件复盘、第三方 Skill
        │
        ▼
机器提取、查重、冲突和归位建议
        │
        ▼
律师判断、改写、确认
        │
        ▼
四层纯自然语言说明书 ──只读──> 可重建检索索引
                                      │
WorkBuddy Command ──> Harness Core ──> 五个真实 Agent
                                      │
                                      ├─ 路由缩小范围
                                      ├─ Agentic Search
                                      ├─ 打开原始 Markdown 章节
                                      └─ 留下检索和使用回执

运行日志 ──> 运行观察器 ──> 人话改进建议 ──> 用户决定
                                              │
                                              ▼
                                     工程 Agent 按决定施工
                                              │
                                              ▼
                                      测试证据 ──> 用户启用

确定性构建器 ──自动──> 索引、缓存和 manifest

运行观察器 ──X──> 参数、法律说明书、路由、任务拆解、Prompt、代码、Agent、QC、安全门
```

### 1.2 人工法律层

人工法律层保存：

- 用户的办案总则；
- 共通办案方法；
- 各类业务总原则；
- 具体案由、罪名和事项的办理说明；
- 写作、表达和复核经验；
- 去标识后的实务例子；
- 需要检索的问题、关键词和案例线索。

人工法律层不保存：

- 运行时身份和状态；
- 法源正文和效力结论；
- 路由、任务图、Agent 权限和工具合同；
- 测试、激活、回执和评分；
- 任何要求律师维护的机器字段。

### 1.3 机器运行层

机器运行层保存：

- 请求、模式、节点、结果和 QC 合同；
- 说明书路由表和可重建检索索引；
- 检索词、候选章节、实际打开章节和 token 使用记录；
- 经用户确认的案件任务图、派发、状态、停止、恢复和交付；
- HostEvidence、运行日志、测试和发布回执；
- 运行轨迹、问题证据包、改进建议、人工决定、施工 diff 和验证回执。

### 1.4 系统宪法

下列内容由人确定，机器维护系统无权自动修改：

- 四层结构和条件附册的边界；
- 全部法律说明书正文；
- 任务拆解规则和 GraphCompiler 语义；
- 公共入口和四种工作模式；
- 五个 Agent 的身份、职责和工具权限；
- 三 QC、HARD_BLOCK、隐私和安全底线；
- 对外 schema、生产 verifier、测试、维护 policy；
- 凭证、Git 历史和正式法源边界。

## 2. 四层说明书

### 2.1 目标目录

```text
manuals/
├─ 00-业务总则/
│  ├─ 业务总则.md
│  └─ 共通办案方法/
│     ├─ 事实与材料梳理.md
│     ├─ 争点提炼.md
│     ├─ 证据审查.md
│     ├─ 法律与案例检索.md
│     ├─ 对方观点与替代解释.md
│     ├─ 处理策略.md
│     ├─ 法律写作.md
│     └─ 复核与交付.md
├─ 10-民事与商事/
│  ├─ 总则.md
│  └─ 具体事项/
├─ 20-刑事/
│  ├─ 总则.md
│  └─ 具体事项/
├─ 30-行政与国家赔偿/
│  ├─ 总则.md
│  └─ 具体事项/
├─ 40-商事仲裁与司法审查/
│  ├─ 总则.md
│  └─ 具体事项/
├─ 50-执行/
│  ├─ 总则.md
│  └─ 具体事项/
└─ 90-条件附册/
```

四层是运行时的累计读取顺序，不要求在物理路径上把五类业务塞进某一份共通方法下面。

### 2.2 四层含义

| 层 | 内容 | 读取规则 |
|---|---|---|
| L1 | 业务总则 | 每个法律任务必读；内容必须保持足够精炼，禁止运行时静默截断 |
| L2 | 共通办案方法 | 根据当前问题选择相关章节，不要求八份全文全部注入 |
| L3 | 五类主业务总则 | 每次选择一个主业务；真正跨类时可选择副业务，但必须说明原因 |
| L4 | 具体案由、罪名、行政行为、仲裁事项或执行事项 | 有对应说明书时按需检索；没有时走主业务通用方法并提示缺册 |
| 条件附册 | 程序、主体、地域、技术领域等条件 | 根据当前案件事实叠加，不改变主业务归属 |

### 2.3 五类主业务

1. 民事与商事；
2. 刑事；
3. 行政与国家赔偿；
4. 商事仲裁与司法审查；
5. 执行。

### 2.4 已确定归位

- 农村土地承包与集体经济组织争议：行政为主册；涉及民事请求时挂民事副册。
- 执行异议之诉：说明书挂在执行；运行时需要时再查询对应民事法源。
- 国家赔偿分为：行政赔偿、刑事赔偿、非刑事司法赔偿。
- 涉外、香港、澳门、台湾：属于条件附册，不另建主业务。
- 新就业形态用工纠纷保留。
- 体育仲裁不纳入本体系。
- 破产、重整与强制清算放在民事与商事内部的独立目录。
- 行政复议、政府信息公开等统一归入行政与国家赔偿。

### 2.5 条件附册

至少包括：

- 立案、管辖与受理；
- 一审与二审；
- 审判监督与再审；
- 保全、期限与计算；
- 环境资源跨领域事项；
- 知识产权跨领域事项；
- 数据、平台与网络跨领域事项；
- 未成年人事项；
- 涉外及港澳台事项；
- 非争议法律服务方法。

“非争议法律服务方法”是一份说明书，内部可以分为合同与交易、尽职调查与法律调查、合规监管与内部调查、独立咨询与专项法律意见四章，不再扩成四个主业务。

## 3. 人工说明书写作合同

### 3.1 可以写什么

以下是完整的内容维度地图，不是固定标题，也不是要求每份全部填写：

| 维度 | 人工可以写的内容 |
|---|---|
| 适用场景 | 什么情况下需要参考这份说明 |
| 排除场景 | 什么情况下不要套用 |
| 客户目标 | 需要先弄清客户真正想解决什么 |
| 主体与关系 | 应区分哪些主体、身份和法律关系 |
| 程序位置 | 当前处于什么程序阶段，阶段变化会改变什么 |
| 事实整理 | 先核对哪些事实，怎样处理版本冲突 |
| 材料与证据 | 应找什么、怎样比对、哪些缺口会改变判断 |
| 核心问题 | 应当提出哪些争点和子问题 |
| 判断顺序 | 先判断什么、后判断什么 |
| 分支处理 | 不同事实组合下分别怎样继续 |
| 风险权重 | 哪些问题决定性强，哪些只能作为补充 |
| 对方观点 | 对方可能怎样解释，有哪些替代解释 |
| 检索线索 | 应检索的关键词、案例类型和组合词 |
| 策略选择 | 诉讼、谈判、补证、暂缓或其他处理方向 |
| 具体步骤 | 可以照着执行的办理顺序 |
| 文书与表达 | 论点顺序、主备结构、删减和表达要求 |
| 复核方法 | 完成后怎样检查事实、逻辑、引用和交付 |
| 常见错误 | 实务中常见的误判、遗漏和反模式 |
| 停止条件 | 什么情况下不能继续自行判断 |
| 升级条件 | 什么时候必须交律师重新决定 |
| 失效条件 | 哪些变化会使这份经验不再适用 |
| 实务例子 | 只能使用去标识例子，且不能把个案结果写成普遍规则 |

律师可以只写其中与该说明书真正有关的内容。机器不得因为缺少某个标题或字段而拒绝读取。

### 3.2 不得写什么

- YAML frontmatter；
- method、asset、entry、scenario 等机器 ID；
- hash、版本号、active、reviewed 等状态；
- owner、consumer、Agent 或 capability；
- provider、tool、session、ticket、node、gate；
- JSON/YAML 参数和状态路径；
- `open_gaps` 等机器失败字段；
- 固定任务图、重试次数和运行公式；
- WorkBuddy 配置、插件路径和本机绝对路径；
- 法条全文、案例规则全文及未经当前查询核验的效力结论。

自然语言中的“核验”“停止”“交律师决定”可以保留。禁止的是机器协议，不是法律业务上的审慎表达。

### 3.3 法源边界

- 说明书写“应当检索什么”，不写“当前法必然是什么”。
- 可以保留检索关键词、案例类型、裁判分歧线索和需要核验的要件。
- 任何正式法律结论都必须在当前运行中查询外部法源服务，并绑定具体来源、版本、地域和时点。
- 外部法源服务不可用时，由运行层阻断或明确保留；说明书不承担失败处理协议。

### 3.4 第三方 Skill 和书籍

处理顺序固定为：

```text
原材料
→ 机器提取可学习内容
→ 查重、来源和隐私提示
→ 生成自然语言改写草稿
→ 律师判断、修改或拒绝
→ 律师确认后的文字进入说明书
```

禁止直接复制第三方 Skill 的入口、路由、工具调用、Agent 角色和平台协议。
机器侧 provenance ledger 必须把 `source/license/privacy receipt → staging 草稿 hash → 用户确认后的
manual hash` 连起来；没有来源、授权和隐私回执的候选不得进入正式 bundle。这些记录不写进 Markdown。
许可回执至少绑定原始来源、权利人或签发主体、许可文本/授权文件、允许范围、取得时间和 evidence hash，
并由用户确认是否足以使用。机器只能核验链条、签名和 hash，不能凭一个 license 字段断言权利绝对真实；
主体或授权范围无法确认时必须列为待判断，不能进入正式 bundle。

### 3.5 拆册和长度

内容出现下列任一情况时，机器提出拆册建议：

- 适用条件明显不同；
- 判断顺序或办理步骤明显不同；
- 证据重点和停止条件明显不同；
- 混在一起会让律师或 Agent 采取错误动作；
- 某一章节可以被独立检索和独立使用。

仅仅字数多不能自动拆册。具体长度和 token 上限按 S5 使用目标 WorkBuddy 模型实测确定：

1. 用真实 tokenizer 统计每份说明书、每个标题章节的 token 分布；
2. 测量 L1 全文、L2/L3/L4 选段和附册叠加后的上下文占用；
3. 机器在冻结场景上逐档测量预算，只形成质量、漏召回、成本和时延报告；
4. 机器把可选数值及代价写成人话建议，不自行选择“最小预算”；
5. 用户决定数值或方向，工程 Agent 才能写入机器参数合同；
6. 验证通过后由用户另行决定启用，决定和启用回执均不写入说明书；
7. 超限时优先按自然章节读取，其次提示人工拆册，禁止静默截断。

## 4. 路由与 Agentic Search

### 4.1 一张路由表

目标源为 `rules/manual-routing.yaml`。它只保存：

- L1 必读文件；
- L2 共通方法目录；
- 五个 L3 主业务目录及同义称呼；
- L4 分类与实际目录的对应；
- 条件附册的触发条件和目录；
- 特殊归位规则。

它不保存客户、matter、运行节点、Agent、consumer、交付状态和法律结论。

路由表属于系统宪法的一部分。运行观察器只能提出修改建议；取得用户明确决定后，由工程 Agent 修改并通过验证，不能由任何自动调参器或观察进程改写。

### 4.2 启动上下文

主会话先从 WorkBuddy 工作区 trace 和记忆中查找：

- 客户和案件背景；
- 当前程序阶段；
- 当前具体问题；
- 已提供材料类型；
- 既往交付物和已确定事项；
- 已发现但尚未修复的缺陷。

缺少会影响检索和处理的内容时必须追问律师。律师暂不补充时，系统明确提示“只能按通用方法处理”，并把缺失背景写入本次运行状态；不得猜测客户偏好或历史决定。

这些背景只影响本次检索词、节点输入和附册选择，不改变四层目录。

### 4.3 可重建索引

唯一法律内容权威是原始 Markdown。索引是可删除、可重建的派生产物，只允许保存：

- 相对路径和文件 hash；
- 标题层级和章节定位；
- 用于检索的正文分片；
- 词法索引、同义词和语义向量；
- 构建器版本、语料树 hash 和索引版本。

索引不得保存法律结论摘要并让摘要代替原文。每条命中必须能打开原始 Markdown 的具体章节。

### 4.4 检索工具

五个 Agent 共用两个受控工具：

```text
search_manuals
输入：当前节点问题、主业务范围、L4事项、条件附册、预算
输出：候选路径、标题、命中理由、片段定位、版本

read_manual_section
输入：候选路径、章节定位、预算
输出：原始 Markdown 章节、文件 hash、章节 hash
```

运行过程：

1. Core 根据请求和启动上下文确定路由范围；
2. 当前责任 Agent 把节点问题改写成检索问题；
3. 搜索 L1、相关 L2、L3、L4 和附册；
4. 查看候选，不把搜索摘要直接当业务依据；
5. 打开最相关的原始章节；
6. 信息不足时允许重新检索；
7. 记录 query、候选、实际打开章节、hash、token 和节点结果；
8. 没有命中时走通用方法并产生缺册建议，不自动创建法律内容。

### 4.5 五个真实 Agent

| Agent | 运行责任 |
|---|---|
| `case-conductor` | 争点框架、目标和策略判断 |
| `intake-evidence-agent` | 材料、事实、证据和矛盾 |
| `legal-research-agent` | 法律问题和正式法源检索 |
| `drafting-agent` | 起草、修改和交付表达 |
| `adversarial-review-agent` | 反方解释、实质缺陷和交付前审查 |

规则：

- 每个节点只有一个责任 Agent；
- 一份说明书可以被多个 Agent、多个节点读取；
- 检索结果不能改变节点 owner、依赖和任务拆解；
- 每个 attempt 使用独立真实 child session；
- `general-purpose` 加提示词不能冒充五个业务身份；
- 检索回执和 HostEvidence 分别证明“读了什么”和“谁真实执行”。

### 4.6 真实场景回执

回执只证明检索和运行系统确实工作，不“激活”法律判断。法律内容是否采用由律师决定。

每条使用回执至少绑定：

- run、node、attempt 和真实 Agent session；
- query 和路由范围；
- 候选章节；
- 实际打开的原始章节及 hash；
- 读取 token；
- 节点产物 hash；
- 是否发现无命中、冲突或内容过长；
- 独立评价结果。

不要求每份说明书绑定唯一 consumer，也不要求每份说明书单独跑三个案件才能进入人工说明书库。

## 5. 新说明书候选插槽

### 5.1 不预建空树

不得一次生成全部民事案由、罪名或行政行为的空目录。只有同时满足下列条件才生成候选插槽：

1. 新材料中出现明确、可归类的具体事项；
2. 已有足够自然语言实务内容可以形成说明书草稿；
3. 当前说明书库中没有能够承接的现有文件；
4. 机器能够给出建议归位和与相邻说明书的区别；
5. 律师尚未拒绝该归位。

### 5.2 候选流程

```text
识别新事项
→ 搜索现有说明书
→ 提出新增、合并或只补充建议
→ 在 staging 生成候选目录和自然语言草稿
→ 显示来源、相似内容和建议归位
→ 律师改写并确认正文和归位
→ 生成 candidate manual bundle 并重建候选索引
→ 运行检索、安全和真实场景验证
→ 用户另行决定启用
→ 原子切换正式 manual bundle
```

机器不得直接在正式 manuals 中写入法律判断。只提到一个罪名或案由，不足以创建插槽。

### 5.3 独立性判断

候选可以独立成册的判断问题：

- 它是否有独立适用条件；
- 它是否有独立判断顺序；
- 它是否有不同的材料或证据重点；
- 它是否有独立的常见错误、停止或升级条件；
- 和现有说明合并是否会导致错误动作；
- 律师是否希望以后能单独检索和维护。

机器给出理由，律师作最终决定。

## 6. 运行观测与改进建议：不再称“自进化”

### 6.1 原有理论为什么不成立

让机器定义自己的规则、评价自己的修改并自行发布，缺少外部裁量者。即使状态机、签名和回归测试都完整，也只能证明它按既定指标运行，不能证明它改得符合律师的真实工作方法。参数变化同样会改变检索、成本、遗漏率和交付结果，仍是业务决定，不能因为它写在配置里就自动化裁量。

本方案改为：

```text
机器自观察 → 机器提出人话建议 → 用户作决定 → 工程 Agent 施工 → 独立验证 → 用户决定启用
```

### 6.2 谁来看、谁来改、怎么改

| 角色 | 负责 | 不负责 |
|---|---|---|
| 运行观察器 | 留下轨迹、聚合失败、重放事实、形成证据包和自然语言建议 | 不修改任何行为参数、配置、代码或法律说明书 |
| 用户 | 判断问题是否真实、决定是否改、选择方向、修改建议中的业务目标、决定是否启用 | 不手写机器字段、代码、schema、hash 或回执 |
| 工程 Agent | 只按用户明确决定修改参数、路由、任务拆解、Prompt、代码或合同；提交完整 diff 和影响说明 | 不替用户决定业务目标，不扩大授权范围 |
| 验证器 | 复算输入 hash，运行定向、全量、真实场景和安全门，输出 closed report | 不批准改动，不用绿灯代替用户决定 |

这里的“工程 Agent”是仓库维护工具中的独立施工者，不是五个 WorkBuddy 法律业务 Agent 之一，也不
注册为第六个插件 Agent。四个维护主体必须使用不同 restricted token/AppContainer、ACL、密钥和入口：

| 主体 | 允许读取 | 允许写入 | 机械禁止 |
|---|---|---|---|
| Observer | Core 预先脱敏的 observation events | proposal store | repo、Git、参数、MatterStore、artifact、原始 transcript、gold、施工和发布入口 |
| Engineer | 有效施工授权、隔离 worktree、必要的脱敏测试输入 | 授权列出的 worktree 路径；Git 元数据仅经 RepositoryCommitBroker | 直接写 `.git`、生产 state、release key、原始案情、installed tree |
| Verifier | sealed source、测试输入和施工 commit | report root | source、授权状态、批准动作和安装状态 |
| Publisher | verified envelope、安装/启用授权 | install ledger 和受控安装面 | 改源码、生成建议、读业务 state |

普通提示词或同一 Windows 用户下的目录约定不算隔离。必须由目标系统的受限 token、AppContainer、
服务 principal、DACL 和离线签名 key 组合证明越权不可执行。

`RepositoryCommitBroker` 只接受有效 `ImplementationAuthorization` 和 sealed diff，复核 base、规范化路径闭集、
允许操作及 staged bytes 后，在仓库写锁内创建一个本地 commit；Engineer 不能运行可任意改 index/object/ref 的 Git 命令。
其 `RepositoryCommitReceipt` closed schema 必须绑定 broker 主体/签名、施工授权及消费回执、repo/ref/base、
sealed-diff hash、commit/tree、时间、nonce 和幂等键；package、envelope 和 verifier 只信该回执，不信命令行传入的裸 commit。

`ActivationCommand` 必须绑定 cutover/window/release/profile/ManualBundleGeneration、消费回执 hash、
`expected_state=ACTIVATION_READY`、installed-tree hash、Publisher 主体、签名和幂等键。Core 用 CAS 写状态并产生
`ActivationStateReceipt`；若授权已消费而 Core 写入前崩溃，同一 command 重试必须完成或返回原回执，
不同幂等键、字段漂移或非预期状态一律拒绝。

### 6.3 哪些工作可以自动完成

只有输入固定、输出唯一、不包含业务选择的机械工作可以自动执行：

- Core 先按字段白名单脱敏，再写 observation event；Observer 只能读取脱敏事件；
- 核验文件、事件、产物和报告 hash；
- 聚合同类失败、时延、成本、漏召回和误召回事实；
- 从同一组已固定 Markdown 确定性生成目录、分片、索引、缓存和 manifest；
- 验证生成物可重建、来源未变、定位可回到原文。

确定性构建分两条状态机：

```text
已启用输入完全不变，只重建派生物：
ACTIVE_INPUT_PINNED
→ INPUT_PINNED
→ BUILDING
→ DOUBLE_BUILD_MATCHED
→ VALIDATED
→ ATOMIC_DERIVED_REPLACE
→ ACTIVE

manuals / routing / 参数 / builder 等任一输入改变：
SOURCE_CHANGED
→ CANDIDATE_BUILDING
→ CANDIDATE_VALIDATED
→ ACTIVATION_READY
→ USER_ACTIVATION_AUTHORIZED
→ ATOMIC_BUNDLE_SWAP
→ ACTIVE
```

只有 active generation 的全部输入 hash 完全相同，才允许自动替换派生索引；任一输入改变都走 candidate
路径，必须等用户启用授权。构建失败时，前一个由同一新架构生成且已验证的索引继续有效；源 Markdown、
路由、代码和行为参数均不变。这是派生产物的事务安全，不是业务回滚，也不允许恢复旧 reader、旧 registry、旧 routing 或旧 Skill。

每个 `ManualBundleGeneration` 必须一次绑定：manuals tree、routing、builder binary、chunker、tokenizer、
embedding model/version、ANN seed、检索参数、schema 和全部输入 hash。构建前后复核 source tree 未变；
单 writer lease 使用 fencing token；Windows 临时目录必须与目标同卷并完成文件 flush、目录 flush 和
`ReplaceFile/MoveFileEx` 等价原子替换。manuals、routing 和 index 作为一个 bundle 同时切换，不能只换
索引指针。每个 run/attempt 固定一个 generation，恢复时仍读同代；旧代等所有 active/recoverable run
释放引用后才可 GC。票据记录 `manual_bundle_generation/index_generation`，并覆盖并发 builder、旧 writer、
构建中源变化、模型/seed 漂移以及崩溃于 flush/rename/pointer 各阶段。

### 6.4 哪些内容一律只能提出建议

下列持久系统行为变化都必须由用户决定、工程 Agent 施工：

- `top_k`、检索权重、rerank 阈值、token 预算、轮数、超时、并发和缓存策略；
- 四层树、路由表、同义词语义和条件附册归属；
- 持久 Task Decomposition 规则、node catalog、依赖规则、owner 映射和停止规则；
- Prompt、五个 Agent、Lifecycle、QC、HARD_BLOCK 和安全策略；
- 代码、schema、工具权限、法源边界和发布门；
- 全部律师实务说明书正文。

观察器不得直接写上述文件，不得生成可被运行时自动读取的候选参数，不得启动补丁 Agent，不得创建提交，也不得调用发布入口。

初始图也不是机器的自由裁量：Core 先把任务、依赖、责任 Agent、停止条件和预计成本写成人话清单，
用户确认后才激活。已验收 NodeResult 发现新问题时，只能追加 `proposed_task` 和证据，不得改活动图。
用户可接受、拒绝或改写；Lifecycle 只能按该次用户决定更新本案图并留回执。若建议涉及 node catalog、
依赖规则、owner、阈值或 GraphCompiler 代码，则属于系统改造，必须由工程 Agent 另行施工、验证和启用。

### 6.5 人能看懂的建议长什么样

每份建议单独回答：

1. 发现了什么问题；
2. 哪些真实运行和产物证明它存在；
3. 当前系统做了什么，预期应当做什么；
4. 对法律工作、质量、成本或时延有什么影响；
5. 机器判断的可能原因是什么，哪些仍不确定；
6. 可以选择不改、方案 A、方案 B，分别有什么代价；
7. 机器建议选哪个，理由是什么；
8. 如果用户接受，预计修改哪些文件和行为；
9. 应增加哪些测试，怎样判断修好；
10. 需要用户作出什么明确决定。

建议只引用脱敏运行编号、定位和摘要，不复制客户正文、完整 transcript 或法律说明书全文。用户可以直接用自然语言回复“接受 A”“不改”“方向改成……”。系统在机器侧记录决定、建议 hash 和有效 base commit；不要求用户填写审批表。

### 6.6 一项建议怎样进入生产

```text
OBSERVED
→ EVIDENCE_PACKAGED
→ PROPOSAL_READY
→ HUMAN_ACCEPTED / HUMAN_REJECTED / HUMAN_REVISED
→ IMPLEMENTATION_AUTHORIZED
→ PATCHED
→ VERIFIED
→ ACTIVATION_AUTHORIZED
→ ACTIVE
→ MONITORED
```

- `HUMAN_REJECTED` 到此结束，不得换个编号重新自动提出同一修改；
- `HUMAN_REVISED` 必须按用户新方向重写施工范围，再次确认后才能施工；
- 授权绑定建议 hash、base commit、允许修改的文件和目标行为；任何漂移使授权失效；
- “允许施工”和“允许启用”是两个决定；测试通过不自动启用；
- 施工产生本地 Git 提交，但不自动 push。

机器侧使用六个 closed receipt，不要求用户手写：

- `HumanDecisionReceipt`：绑定 proposal/evidence hash、宿主用户消息 ID、决定原文 hash、用户主体、
  nonce、时间和接受/拒绝/改方向；
- `TaskPlanDecisionReceipt`：绑定 matter/run、初始清单或 proposed_task hash、当前 graph revision、决定类型
  `CONFIRM_INITIAL/ACCEPT/REJECT/REVISE`、宿主用户消息证据、用户主体、有效期和单次消费 nonce；
- `ImplementationAuthorization`：绑定决定、base commit＋tree hash、规范化后的绝对路径闭集、允许操作、
  目标行为、有效期、撤销状态和单次消费 nonce；
- `InstallationAuthorization`：绑定 sealed release envelope、package、目标 profile、全部 PRE 报告、
  有效窗口、撤销状态和单次消费 nonce；
- `ActivationAuthorization`：绑定 verified commit、package/envelope、全部验证报告 hash、目标 profile、
  目标 `ManualBundleGeneration`、有效窗口和单次消费 nonce；
- `AuthorizationConsumptionReceipt`：证明哪一主体在何时消费了哪份授权，重复消费和授权复用均拒绝。

宿主消息证据由用户当前会话签封；任何能写普通 JSON 的进程都不能冒充授权。路径先解析 symlink、
junction、reparse 和大小写后再和闭集比较。建议、base、diff、报告或目标 profile 任一变化，原授权失效。

`NEEDS_TASK_DECISION` 不是 TerminalResult，而是 `PAUSED_TASK_DECISION` run 的控制响应；它必须带
decision_request_id、proposed_task hash 和 graph revision。收到匹配的 `TaskPlanDecisionReceipt` 后，同一 run
事务式继续；超时或用户取消才终结为 `STALLED_RECOVERABLE`，以后由 RECOVER_RUN 接续。

### 6.7 发布后退化怎样落到工程上

1. 观察器记录首次出现、影响范围、最近正常运行、相关版本、输入、输出和失败证据，并只提交 `IncidentSignal`；
2. Core 内独立的 `IncidentController` 验证信号后，把该能力标记为 `DEGRADED`，停止受影响的新任务或转人工处理，未受影响能力不扩大停机；Observer 无权改变状态；
3. 观察器出具人话事故说明，并列出“保持停用并修复”“人工暂代”“撤回本次改动”等选项；
4. 用户选择处理方向；没有决定时，不得自动尝试修改；
5. 工程 Agent 依照授权修复，或用新的正常提交语义撤回某次切换后增量改动，提交 diff、数据影响和验证结果；不得安装旧 envelope，也不得撤回一次性切换本体；
6. 全部门禁和真实场景重新通过后，由用户决定重新启用；
7. 重新计算观察窗口并关闭事故回执。

“发布后继续修复并向前提交”只能描述：用户已批准修复，工程 Agent 采用新的正常提交修复当前版本。它不是自动动作，也不是安全兜底。旧 Skill、旧 reader、旧 registry、旧 routing 和旧 taxonomy 永远不能作为退化处理选项。

`IncidentController` 状态固定为 `NORMAL → DEGRADED → BLOCKED/HUMAN_TAKEOVER →
RECOVERY_PENDING → RECOVERED`。合同必须定义触发条件、影响范围、owner、幂等键、在途任务处理和恢复
授权。人工接管产物只有重新进入材料/Artifact 合同并通过同样 QC、隐私和来源门后才能成为正式交付，
不能伪造 HostEvidence 或 NodeResult。

### 6.8 现有 evolution 系统的施工处理

可复用：

- 脱敏轨迹、HMAC、事件 hash 和来源定位；
- 固定条件对照、成本统计、影子任务和回归测试工具；
- 文件锁、原子写和报告 hash 重算；
- 只追加的观察和决定回执。

必须删除或改写：

- 删除自动候选合成、自动评分晋级、自动发布、自动撤回和自动提交；
- 删除 `Task Decomposition` 及任何其他自动修改模块；
- 删除 `automatic_when_all_gates_pass` 和参数自动激活语义；
- 把 `evolution` 重命名并重构为运行观测、证据打包、建议和决定记录；
- 修正旧六 Agent、旧角色名、旧状态路径和不存在的保护路径；
- 主链只写当前策略和参数 hash，用于问题定位，不给观察器写回权限；
- 观察数据不得保存客户正文、完整 transcript 或法律说明书正文；
- 观察器、工程施工入口和发布入口使用不同权限，观察器无法调用后二者。

## 7. 旧资产全量整治

### 7.1 当前施工分母

| 范围 | 当前快照 |
|---|---:|
| `skills/practice` 总文件 | 923 |
| Markdown | 892 |
| `routing.yaml` | 31 |
| 有 frontmatter 的 Markdown | 839 |
| 旧 method registry 行 | 708 |
| 旧 taxonomy 节点 | 94 |
| 旧 taxonomy 叶节点 | 72 |

这些数字只描述旧输入。封板时必须按 Git 和文件系统重新计算，不能把它们当新体系目标。

### 7.2 文件级处置

每个旧文件只能有一个终局处置：

```text
rewrite_into_manuals
merge_then_delete
delete_obsolete
retain_as_machine_asset
retain_as_test_fixture
```

不建段落 ID，不要求原子守恒，不保留生产兼容 reader。需要追查旧文时使用 Git 历史。

硬例外：旧 94/72 taxonomy、十领域矩阵、`experience/**` 独立目录/reader、persona、PERSONAL_SKILL、
旧 routing/registry 和自动 evolution 文件不得选择 `retain_as_machine_asset` 或
`retain_as_test_fixture`。它们只能在用户改写有用内容后删除，或直接删除。需要拒绝测试时，按新合同
新建最小合成 fixture，不能保留旧结构文件或旧 reader。

### 7.3 旧目录处理

| 旧表面 | 目标动作 |
|---|---|
| `00-core-workflows` | 共通方法由律师重写进 L1/L2；固定工作流壳删除 |
| `00-persona` | 可用判断重写进说明书；persona 和集成壳删除 |
| `10-agents` | 可用业务方法重写进说明书；角色定义删除，运行身份只认五个 Agent 合同 |
| `20-drafting` | 写作和文书方法重写进 L2、L4 或附册 |
| `30-evidence-research` | 证据方法和检索方法重写；法条正文退出 |
| `40-review-delivery` | 实质复核方法重写；Gate/PASS/FAIL 运行语言退出 |
| `50-trial-judgment` | 庭审、质证和裁判分析方法重写 |
| `60-case-causes` | 旧目录只作内容来源；按新 L3/L4 重新归位 |
| `experience/**` | 可用内容由律师重写进说明书，随后删除独立 reader 和独立落点 |
| `routing.yaml` | 删除；新运行只认一张路由表 |
| `method-registry.jsonl` 及 summary | 删除生产读取；新系统不建立业务 registry |
| `case-taxonomy.yaml` | 旧 94/72 分类退出生产；新路由不继承旧节点 ID |
| 旧 playbook、gate、CASE、`_SKILL` | 可用自然语言重写；运行壳和重复权威删除 |

### 7.4 人工复核

机器逐文件提供：

- 原文；
- 去除机器壳后的候选正文；
- 与其他文件的相似内容；
- 可能过时的法律内容；
- 隐私和来源风险；
- 建议的新四层落点；
- 建议保留、重写、合并或删除的理由。

律师只决定：

- 内容是否符合实际办案方法；
- 哪些句子错误、过时、太绝对或无价值；
- 应放在哪一层、哪一具体事项或附册；
- 是否拆册、合并或删除；
- 最终自然语言怎样写。

## 8. 详细施工顺序

所有阶段可以形成独立本地提交，但不构成分批生产上线。S0—S12 全部完成后一次激活。

### S-1 静默当前自动修改面

施工动作：

1. 枚举并停止 scheduler、夜间任务、evolution publish/monitor 进程和其他自动 Git writer；
2. 撤销自动发布、自动提交和自动撤回使用的写凭证、签名 key 与调用权限；
3. 取得 process-zero、writer-zero 和 Git ref 不再变化回执；
4. 从运行环境阻断旧 `publish/monitor/rollback` 入口，尚未改代码前也不能被 scheduler 调用；
5. S1 立即重写 AGENTS、evolution policy 和入口合同为“只观测、不自动改”，S8 再删除旧实现。

产物：旧自动面静默清单、凭证撤销回执和 writer-zero receipt。

测试：旧 CLI、旧 scheduler、重复凭证和旧签名 key 均不能创建 commit、发布或撤回。

完成条件：S0—S12 期间自动 Git commit、自动参数修改、自动发布和自动撤回均为 0。

### S0 冻结开工事实

施工动作：

1. 记录开工前 Git 状态，保护既有未提交变更；
2. 用 NUL-delimited 清单冻结 tracked、untracked、ignored、generated 和 reparse；
3. 冻结全部说明书、registry、routing、taxonomy、experience 和运行消费者；
4. 保存路径、编码、字节数和 SHA-256；
5. 标记旧 72 叶、十领域、机器字段、旧 Agent、法源正文、隐私和控制指令。

产物：只读开工清单和文件级处置表。

测试：清单行数与文件系统、Git 清单相等；中文路径不转义；0 未分类。

完成条件：旧分母完整、工作树既有变更已单独登记。

### S1 冻结新边界和合同

施工动作：

1. 建 `manuals/` 四层目录规范；
2. 建唯一 `manual-routing.yaml`；
3. 建纯自然语言检查规则；
4. 建 `search_manuals/read_manual_section` closed schema；
5. 建索引 manifest 和检索回执合同；
6. 建运行轨迹、证据包、人话建议、`HumanDecisionReceipt`、`ImplementationAuthorization`、
   `TaskPlanDecisionReceipt`、`InstallationAuthorization`、`ActivationAuthorization` 和
   `AuthorizationConsumptionReceipt`、`RepositoryCommitReceipt`、`ActivationCommand`、
   `ActivationStateReceipt` closed schema；
7. 建单一受保护面和自动写入白名单；白名单仅含生成索引、缓存、manifest 和只追加运行日志；
8. 建初始任务清单确认和运行中新任务建议/接受/拒绝/改写合同；
9. 把参数、路由、任务拆解、Prompt、代码、五 Agent、QC 和法律 MD 全部列入不可自动修改面。

产物：目录规范、路由合同、检索合同、运行观测合同、人工决定合同和保护面。

测试：非法字段、非法路由、观察器越权写入、未经授权的参数/任务图/代码/法律 MD diff 全部被拒。

完成条件：所有后续代码只认这一组合同，无第二保护面和第二路由权威。

### S2 建人工复核工作面

施工动作：

1. 建唯一施工工具；
2. 支持 snapshot、生成候选、显示 diff、接收自然语言决定和应用决定；
3. 候选写入 staging，不直接覆盖正式目录；
4. 工具只显示文件名、正文、相似内容、风险和建议归位；
5. 人工决定不要求填写 ID、字段或表格；
6. 应用前重新核对源 hash；
7. 建外部学习材料 provenance ledger，逐件登记来源、许可或授权、隐私检查、原始 hash 和接收结论；
8. 导入现有 88 条 external-material ledger，逐条补齐或明确拒绝，禁止无许可事实的旧记录默认通过。

产物：可断点继续的复核工作面和 staging 树。

测试：进程中断、并发改动、源 hash 漂移、UTF-8/UTF-16/BOM、中文路径。

完成条件：任何候选都不能未经人工确认进入正式 manuals。

### S3 生成全量净化候选

施工动作：

1. 对旧 923 文件逐件分析；
2. 剥离 frontmatter、provider、open-gap、playbook、ticket、gate 和 runtime 壳；
3. 识别重复段落、旧法条、案例正文、旧 Agent、个人路径和外来控制；
4. 生成新四层落点建议；
5. 生成 rewrite、merge、delete、machine/test retain 建议；
6. 每份源于外部材料的候选必须引用有效 source/license/privacy receipt；
7. 不自动应用，不自动删除混合文件。

产物：每个旧文件一份候选 diff 和处置建议。

测试：旧文件数等于候选数；0 无候选；0 静默删除。

完成条件：全部旧输入都已进入人工复核队列。

### S4 律师逐份复核和重写

施工动作：

1. 先确认业务总则和八份共通方法；
2. 再确认五类主业务总则；
3. 按民事案由、刑事罪名、行政行为、仲裁事项、执行事项重写 L4；
4. 按案件事实重写条件附册；
5. 把旧 experience、persona 和 PERSONAL_SKILL 中仍有价值的内容改写进相应说明书；
6. 删除法条正文，只保留检索问题和关键词；
7. 对具体案件、金额、姓名和路径做去标识；
8. 合并重复内容并删除旧文件；
9. 用户确认时把候选 hash、决定回执和最终 manual hash 追加到来源链；拒绝或重写不得断开原来源。

产物：律师确认的四层自然语言说明书树。

测试：逐文件人工决定完整；四层归位检查；特殊归位检查；机器字段纯净检查。

完成条件：旧文件 0 未处理；正式 manuals 只含律师确认的自然语言。

### S5 建路由、索引和检索

施工动作：

1. 实现路由解析器；
2. 实现确定性索引构建器；
3. 实现标题、全文、同义词和语义检索；
4. 实现原始章节读取；
5. 实现 query、候选、选择、hash 和 token 回执；
6. 用目标 WorkBuddy 模型 tokenizer 测量现有语料；
7. 机器形成 L1 必读预算、单节预算、候选数和最大检索轮数的测量报告与人话建议；
8. 用户决定参数，工程 Agent 取得施工授权后写入合同；验证后用户另行给启用授权；
9. 建完整 `ManualBundleGeneration`、双构建一致、单 writer fencing、同代读取和原子 bundle 切换。

产物：可重建索引、受控检索工具、用户决定的预算参数集和完整 generation manifest。

测试：正例、近似负例、无命中、冲突说明、跨层、附册、编辑后索引失效、路径穿越、提示注入。

完成条件：每个正式 Markdown 都可被索引和精确打开；摘要不能替代原文。

### S6 接入启动上下文和五真 Agent

施工动作：

1. 主会话读取 WorkBuddy trace 和工作区记忆；
2. 缺关键背景时追问律师；
3. 未补充时写通用处理限制；
4. Core 根据问题选择路由范围，不让说明书改变任务图；
5. 五个 Agent 接同一检索工具；
6. 每个 attempt 绑定真实 HostEvidence；
7. 每个节点记录检索和原文读取回执。

产物：WorkBuddy 实际派发、检索和结果链。

测试：五 Agent 独立 session；错 Agent、重复 session、伪 UUID、缺 transcript、迟到结果、搜索越权全部拒绝。

完成条件：五个 Agent 各有真实检索 E2E；`general-purpose` 冒充为 0。

### S7 建新事项候选插槽

施工动作：

1. 实现现有说明书查重；
2. 实现新增、合并、补充三种建议；
3. 在 staging 生成候选目录和自然语言草稿；
4. 显示归位理由和相邻说明差异；
5. 律师确认后生成 candidate bundle，不直接改 active bundle；
6. 构建候选索引并运行检索、安全和真实场景验证；
7. 用户另行给启用授权后才原子切换正式 bundle。

产物：无空壳污染的候选插槽流程。

测试：仅提及事项不建槽；重复事项不建槽；归位不清进入人工复核；机器不能写正式法律正文；
wrong generation、旧授权重放、候选/active generation 漂移全部拒绝。

完成条件：正式树空目录为 0，未经律师确认的新说明书为 0。

### S8 退役自动自进化，建立运行观测和人工决策链

施工动作：

1. 删除自动候选合成、自动参数修改、自动晋级、自动发布、自动撤回和自动提交；
2. 删除 `Task Decomposition` 及其他自动修改模块；
3. 将 trajectory 重构为脱敏运行轨迹和问题证据包；
4. 建立人话建议模板、人工接受/拒绝/改方向决定和有效期；
5. 建立“施工授权”与“启用授权”两个独立动作；
6. Observer、Engineer、Verifier、Publisher 使用不同 restricted token/AppContainer、ACL、key、
   IPC、read/write root 和 tool allowlist；
7. 建立确定性索引构建器的双构建、验证和原子切换；
8. 修正旧 Agent、旧路径和多套保护面；
9. 证明主链只写策略和参数 hash，观察器不能写回；
10. 建立 `IncidentSignal → IncidentController`、退化停新任务、转人工、事故建议、人工决定和重新启用链；
11. Core 在生产 observation event 前完成字段白名单和脱敏，Observer 不得读原始存储。

产物：可工程验证的运行观测、人工决定、授权施工和确定性构建控制面。

测试：观察器越权、建议重放、过期授权、超范围 diff、施工与启用授权混用、重复构建、索引激活中断、退化停用和任务图保护。

完成条件：除确定性生成索引、缓存、manifest 和只追加日志外，机器没有任何自动行为修改通道。

### S9 切断旧运行面

施工动作：

1. 切换 runtime reader 到新路由和检索工具；
2. 删除 frontmatter、旧 routing 和旧 method registry 读取；
3. 删除旧 taxonomy 生产读取；
4. 删除独立 experience reader 和 persona 注入；
5. 删除旧 `_SKILL`、playbook、gate、CASE 运行壳；
6. 删除只保护旧结构的 verifier 和 fixture；
7. 禁止旧 72 叶、十领域和唯一 consumer 成为运行条件。

产物：新运行面唯一可达。

测试：旧符号和旧文件即使存在于历史提交也不能被当前入口读取。

完成条件：旧 reader、registry、routing、taxonomy、experience 和 persona 生产可达性为 0。

### S10 全量测试和真实场景

施工动作：

1. 跑四层结构和纯净度测试；
2. 跑路由、检索、预算和插槽测试；
3. 跑五 Agent、HostEvidence 和安全测试；
4. 跑运行观测、人工决定、授权施工、退化处理和确定性构建测试；
5. 跑外部学习材料来源链测试：现有 88 条逐项迁移、断链/假许可/错 hash/隐私未清负例全部拒绝；
6. 用去标识真实场景覆盖五类主业务和各类条件附册；
7. 运行材料、法源、计算、期限、三 QC 和 Word 链；
8. 金标与运行工作区物理隔离。

产物：离线报告、真实 WorkBuddy 报告和独立评价报告。

完成条件：0 fixture/token/人工 UUID 冒充真实生产；0 自动法律修改；0 自动任务拆解修改。

### S11 文档、发布和供应链

施工动作：

1. 更新 AGENTS、README、用户手册、安装、运维和故障手册；
2. 更新生产包 allowlist，包含 manuals、路由和索引构建器，排除 staging、金标和原材料；
3. 固定源码、说明书树、路由、构建器、索引、策略和参数 hash；
4. 把运行观测、建议审阅、施工授权、启用授权和退化处理写入运维手册；
5. 删除旧“十领域”“72叶”“四经验MD”和“自动任务拆解演化”叙述。

产物：单一当前文档和可重复生产包。

测试：包内无旧 reader、fixture、原材料、隐私、个人路径和未确认草稿。

完成条件：当前文档之间无第二权威。

### S12 一次性激活

施工动作：

1. 停止新受理并冻结正式写入；
2. 封板 source、manuals、routing、builder、index、strategy、parameter 和 package；
3. 跑 PRE 全部门并生成只读验证报告；
4. 用户签发一次性 `InstallationAuthorization`，绑定 sealed envelope/package/profile/PRE reports；
5. Publisher 消费安装授权后安装唯一 WorkBuddy 插件版本；
6. 重启并核验 1 Command、5 Agents、0 public Skills；
7. 跑 LIVE 全部门和真实场景，状态只到 `ACTIVATION_READY`；
8. 用户签发一次性 `ActivationAuthorization`，绑定 installed tree、ManualBundleGeneration 和全部 LIVE reports；
9. Publisher 消费启用授权后，只能向 Core 发送受限 activation command；Core 复核消费回执并原子写
   `ACTIVATED_OBSERVING`、开放新受理，Publisher 不读写业务 state；
10. 完成观察窗口；
11. 生成生产完成回执。

失败处理：

- 激活前失败：修复当前新版本并重跑，不启用旧生产链；
- 激活后确定性索引构建失败：旧的同代、已验证 manual bundle 保持不变；观察器出建议，用户决定，
  工程 Agent 修复构建器，验证后用户另行启用；随后才允许确定性重建；
- 激活后参数、语义或代码故障：停止受影响新任务或转人工、保全状态、生成处理建议，等待用户决定修复或撤回；
- 不恢复旧 Skill、旧 reader、旧 registry、旧 routing 或旧 taxonomy。

完成条件：第 10 节全部成立。

## 9. 必测矩阵

| 类别 | 必测内容 |
|---|---|
| 四层结构 | L1/L2/L3/L4 完整；五个 L3 精确；附册不计第五层；特殊归位正确 |
| 纯自然语言 | frontmatter、ID、owner、consumer、Agent、provider、gate、ticket、绝对路径为 0 |
| 旧面退出 | 94/72 taxonomy、十领域、routing、method registry、独立 experience、persona、旧角色运行读取为 0 |
| 路由 | 主业务、L4、附册、别名、跨类副业务、未知事项 |
| Agentic Search | 正例、负例、无命中、冲突、编辑后失效、原文定位、重复检索、预算 |
| 提示注入 | 说明书内外来控制、越权工具、改控制面指令不得执行 |
| 五真 Agent | 五身份、独立 child session、HostEvidence、搜索回执、迟到结果 |
| 法源边界 | 说明书正文不能满足正式法源；正式结论必须查询外部服务 |
| 外部学习材料 | source/license/privacy receipt→候选 hash→用户决定→manual hash 全链；许可 evidence/签发主体/授权范围/hash/用户确认闭合；88 条旧台账 0 未分类，断链/篡改/错 hash/隐私未清全拒 |
| 插槽 | 新增、合并、补充、重复、空内容、归位不清、未经确认写入 |
| 旧自动面静默 | scheduler/process/writer 归零；旧 CLI/凭证/key 不能提交、发布或撤回 |
| 确定性构建 | generation 全输入闭合；双构建、源前后不变、stale writer、并发、flush/rename/pointer 崩溃、run 同代、旧代 GC |
| 运行观测 | Core 生产端脱敏、证据聚合、建议可读性；Observer 读 MatterStore/artifact/transcript/gold 或写 repo 全拒 |
| 人工决定 | 接受、拒绝、改方向、过期、撤销、建议/base/profile 漂移；伪造/重放/重复 nonce 全拒 |
| 工程施工 | 无授权不得改；绝对路径闭集、symlink/junction/reparse 越界拒绝；施工授权不等于启用授权 |
| 权限隔离 | Observer 调 Git/publisher、Engineer 取 release key/案情、Verifier 改源码、Publisher 无启用授权安装全部由 OS/能力层拒绝 |
| 受限提交 | Engineer 直接写 `.git` 全拒；broker 正向 commit、错 base/path/staged bytes、并发 ref 漂移、重放和崩溃恢复 |
| 任务清单 | 初始清单未经确认不得运行；新问题只进 proposed_task；receipt 绑定 matter/run/hash/revision/nonce；错案、重放、过期、旧 revision 全拒 |
| 生产退化 | IncidentSignal/Controller 幂等、在途任务、人工接管、恢复授权、新 epoch 语义撤回；不得自动修复或安装旧 envelope |

## 10. 完成定义

### 10.1 人工说明书

```text
old_files_without_terminal_disposition = 0
formal_manuals_without_human_confirmation = 0
manual_frontmatter = 0
manual_machine_id_or_status = 0
manual_owner_consumer_or_agent_field = 0
manual_provider_node_gate_ticket = 0
manual_formal_law_fulltext = 0
manual_personal_absolute_path = 0
unresolved_privacy_finding = 0
external_source_ledger_unclassified = 0
external_manual_without_source_license_privacy_chain = 0
external_source_hash_mismatch = 0
external_source_decision_without_human_receipt = 0
```

### 10.2 四层结构

```text
L1_required_count = 1
L2_common_method_count = 8
L3_business_count = 5
invalid_fifth_layer = 0
empty_production_slot = 0
special_placement_error = 0
old_94_72_runtime_authority = 0
ten_domain_runtime_authority = 0
```

### 10.3 路由与检索

```text
manual_source_files = indexed_manual_files
stale_index_hit = 0
search_hit_without_original_locator = 0
selected_section_without_file_and_section_hash = 0
route_without_defined_scope = 0
search_receipt_without_real_agent_session = 0
manual_bound_to_unique_consumer = 0
run_without_pinned_manual_bundle_generation = 0
manual_route_index_cross_generation_read = 0
```

### 10.4 机器维护

```text
automatic_legal_markdown_changes = 0
automatic_parameter_changes = 0
automatic_routing_changes = 0
automatic_task_decomposition_changes = 0
active_graph_without_initial_human_confirmation = 0
new_issue_auto_added_to_active_graph = 0
active_graph_structural_change_without_human_decision = 0
automatic_prompt_or_code_changes = 0
automatic_agent_contract_changes = 0
automatic_qc_or_security_changes = 0
implementation_without_human_authorization = 0
activation_without_separate_human_authorization = 0
automatic_forward_fix_code_commit = 0
observation_proposal_without_trace_evidence = 0
decision_or_patch_without_hashes_and_receipts = 0
legacy_evolution_writer_after_s_minus_1 = 0
observer_sensitive_or_write_access = 0
authorization_replay_or_scope_escape = 0
production_state_change_without_consumed_activation_authorization = 0
candidate_generation_activated_without_human_authorization = 0
engineer_direct_git_metadata_write = 0
commit_broker_scope_or_base_escape = 0
activation_command_non_idempotent_result = 0
```

必须实测：

- 重建重复构建一致；
- 观察器无法修改参数、配置、代码和发布状态；
- Observer、Engineer、Verifier、Publisher 的越权操作由 OS/能力层拒绝；
- 接受、拒绝、改方向、施工授权和启用授权不可混用；
- 伪造、重放、过期、撤销、错 base、错 proposal、错 profile、路径越界授权全拒；
- 退化时受影响任务停止或转人工，未决定前不发生修改；
- 每个 run 固定 manual bundle generation，跨代读取和有引用旧代 GC 均拒绝；
- 初始任务清单确认、新任务建议和用户决定链闭合；
- 法律说明书保护；
- 问题版本仍可审计。

### 10.5 生产

- PRE-G0—G9、LIVE-G0—G9 全绿；
- PRE-WB0—WB10、LIVE-WB0—WB10 全绿；
- `verify.ps1 -Full` exit 0；
- `verify.ps1 -ProductionWorkBuddy` exit 0；
- 五个 Agent 均有真实 WorkBuddy E2E；
- 旧运行面不可达；
- 现有外部材料台账逐条完成迁移或明确拒绝；正式说明书中的外部学习内容来源链 100% 闭合；
- package、manuals、routing、index、strategy、parameter 和 source hash 闭合；
- 观察窗口完成且无未处理硬故障；
- 本地提交完整，未 push。

## 11. 目标施工入口

以下是实施目标，当前不存在，不得提前写成已通过：

```powershell
python -B tools/manuals/control.py snapshot
python -B tools/manuals/control.py prepare-review
python -B tools/manuals/control.py apply-reviewed
python -B tools/manuals/control.py build-index
python -B tools/manuals/control.py verify
python -B tools/manuals/control.py plan-slots

python -B tools/runtime-observation/control.py collect
python -B tools/runtime-observation/control.py diagnose
python -B tools/runtime-observation/control.py propose
python -B tools/runtime-observation/control.py seal-decision --proposal <proposal-id> --host-message-receipt <receipt>
python -B tools/maintenance-authorization/control.py authorize-implementation --decision-receipt <receipt>
python -B tools/maintenance-authorization/control.py verify-implementation --commit <commit>
python -B tools/maintenance-authorization/control.py authorize-activation --host-message-receipt <receipt>
python -B tools/release/publisher.py consume-activation --authorization <receipt>

powershell -NoProfile -ExecutionPolicy Bypass -File verify.ps1 -Targeted
powershell -NoProfile -ExecutionPolicy Bypass -File verify.ps1 -Full
powershell -NoProfile -ExecutionPolicy Bypass -File verify.ps1 -ProductionWorkBuddy
```

## 12. 用户需要做什么

用户负责：

1. 判断自然语言是否符合自己的办案方法；
2. 决定四层归位、条件附册、拆册、合并和删除；
3. 修改或确认机器生成的自然语言草稿；
4. 决定具体实务经验是否保留；
5. 授权去标识真实场景；
6. 确认法律说明书和最终业务成果；
7. 阅读机器提出的人话改进建议，决定接受、拒绝或修改方向；
8. 在工程 Agent 交付 diff 和验证结果后，决定是否启用。

用户不负责：

- 编写 ID、hash、状态和版本；
- 维护路由、索引、token、consumer 和回执；
- 书写 provider、node、gate、ticket；
- 调试检索、Agent、维护状态机和发布工具；
- 审批索引、缓存和 manifest 的每次确定性重建；
- 替机器修复运行代码。

参数、路由、任务拆解、Prompt、Agent、QC、代码和 schema 的任何修改都需要用户决定，但用户只需用自然语言选择方向；工程 Agent 负责把决定转成完整 diff、影响说明和验证结果，不要求用户手写机器配置。

## 13. 当前事实

- 当前旧说明书、routing、registry、taxonomy、experience reader 和 persona 仍在仓库。
- 当前 `evolution.py` 是只改 Meta-Skill 的实验发布器，不是本方案的运行观测和人工决策系统。
- 当前 AGENTS/evolution policy 仍允许无需人工批准的自动发布/撤回语义；是否存在活跃 scheduler 尚无
  证据，但可调用面和授权本身已构成 S-1 生产阻断。
- 当前 trajectory schema 仍有旧角色名。
- 当前主链没有证据证明会消费刚发布的 Meta-Skill。
- 当前真实 WorkBuddy 五 Agent、HostEvidence、法源服务和生产门仍未闭合。
- 本方案完成前，状态只能是 `NOT_STARTED / NOT_PRODUCTION_READY`。

### [我违规之处]
- **规则编号**：1.6 / 用户已明确的人工裁量边界
- **违规位置**：本方案上一版第 6 节“受限自动调参”和发布后自动撤销设计
- **违规原因**：错误地把参数和运行行为变化当成无裁量的机器维护，形成“机器定义自己、评价自己、启用自己”的循环；本版已改为机器留轨迹和提建议、用户决定、工程 Agent 施工、用户另行决定启用
