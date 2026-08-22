# S1 closed schema 与五 RoleContract 生成链

## 状态

`IMPLEMENTED_LOCAL / NOT_ACTIVATED / releaseable=false`

本波只建立切换目标合同和确定性生成链，不安装插件、不迁移正式状态、不创建生产 HostEvidence、不启用文书类型。

## 权威源与生成物

- `rules/contracts/contract-catalog.json`：39 个顶层 JSON Schema 的唯一字段与枚举源；全部生成到 `rules/contracts/*.schema.json`。
- `rules/role-contracts/*.json`：五个独立业务身份的唯一 RoleContract；生成 `agents/*.md`、hook policy、tool policy、11 个 node type result schema、Python/TypeScript 常量及逐文件 hash manifest。
- `tools/contracts/generate_contracts.py`：唯一确定性生成器；`tools/verify/verify-s1-contracts.py` 直接重算内存输出并逐字节比较，生成物手改即失败。
- `.gitattributes`：catalog、RoleContract 和全部生成物固定 LF，避免 Windows checkout 改写 hash 身份。
- `rules/generated/mode-output-target-interaction-matrix.json`：4 mode × 4 legal output × 6 target × 3 interaction = 288 行；每个允许组合再注入一次外部权威字段负例。

## 合同边界

- `MatterProfile`、`Party`、`RepresentationProfile`、`ProceduralContext`、`ProceduralEvent` 保存主体、代理、地域/法院/阶段、请求抗辩范围和关键日期；未知值只能保留 `unknown/open_gaps`。
- `BenchmarkExecution` 只含 runner 材料引用、模式、文书类型和公开约束；`BenchmarkGold` 才含预期 claim/issue/defect、真实 DOCX 与 rubric 引用。两者没有共同对象或 runner 答案字段。
- 外部 PublicRequest 无 `PASS`、`HostEvidence`、`FIXED`、`active` 字段；Agent result schema也不允许 Agent提交终态。Core/HostBroker 的可信计算留到 S2/S3。
- `tool_artifact` 只接受 `task_type=tool`，不进入法律输出集合。TARGETED formal 只允许 document/paragraph/claim 且必须有 base artifact；RECOVER 必须绑定 parent run/output；BENCHMARK 必须绑定 execution contract。
- `document_type` 暂为非枚举字符串，`DocumentContract.production_ready` 固定 `false`。十类文书在真实模板、slot schema、内容合同、QC、terminal owner、DOCX E2E 全齐前均不进入生产 enum。

## 镜像删除与暂态边界

- `contracts.py` 不再维护五身份；直接读取 `rules/role-contracts/*.json` 并核对生成 hash。
- request 字段、output 集、交付 owner、Issue/Defect status 均从 catalog/schema 生成；消费者不再手写第二份集合。
- 既有 v2 executor 尚消费旧请求形态；其字段集合临时也由同一 catalog 生成，避免手写漂移。S2 改为 MatterStore/CAS 引用后删除该旧运行时入口，不建立新旧翻译器，也不把它声明为生产合同。

## 验证

- `python -B tools/contracts/generate_contracts.py`
- `python -B tools/verify/verify-s1-contracts.py`
- `python -B tools/verify/verify-agent-frontmatter.py`
- `python -B -m unittest tests.test_s1_contracts -v`
- `powershell -File verify.ps1 -Targeted`
- `powershell -File verify.ps1 -Full`

全部实跑退出 0：Targeted 因验证系统自身变化 fail-safe 回落 Full；显式 Full 再跑通过；两次均为 222 项核心测试、blocking failures 0。四模式旧 fixture 回执仍标明 `host_agent_dispatch=NOT_EXERCISED`，不作生产证明。
