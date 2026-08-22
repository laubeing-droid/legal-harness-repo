# S4 材料、知识、金额与法定期限 Provider 边界

## 当前结论

本地材料覆盖、精确金额计算和基于已核验 Claim 的日历日期限计算可执行。外部 KnowledgeProvider、二进制/OCR provider、节假日 provider 未提供，分别返回 `CLOSED_BLOCK` 或形成不可用页和 `open_gaps`；不使用仓库旧法条或固定期限表兜底。

## 单一写面

- `ProviderHub` 是四类工具操作的唯一应用入口；公共 tool request 必须带 closed `tool_operation` 和 CAS `tool_input_ref`。
- 输入、输出和 BLOCK receipt 写 CAS；`provider_receipts` 与 Activity 写入同一 MatterStore SQLite。相同 task/input 幂等，task 复用不同输入拒绝。
- MatterStore schema 从 1 单向迁移到 2，只增加 provider receipt 表；不存在第二个状态库或并行 runlog writer。

## 材料覆盖

- 每个源文件限制在显式 `allowed_root` 内，拒绝逃逸、文件类型伪装、符号链接源、超限文件、读取中变化和非法提取页。
- 源 bytes、每页文本进入 CAS。Manifest 记录 source hash、预期/已核算/可用/不可用页数、提取方式、provider、OCR 置信度和缺口。
- UTF-8 文本用标准库确定性提取；PDF/图片没有真实 parser/OCR 时逐页登记不可用，不丢页。OCR 低于 0.85 不作为可用文本。

## 知识快照

- `KnowledgeProviderPort` 要求 provider identity、可验证 receipt、closed claim 字段、时点、地域、隐私和来源 hash。
- Snapshot 分列 current/historical Claim；未来、失效、地域越界和隐私未过条目进入 `open_gaps`。
- 当前默认 provider 固定 `CLOSED_BLOCK/external_knowledge_provider_unavailable`。旧本地 fixture provider 未接入生产 ApplicationService。

## 金额与期限

- 金额只接受字符串 Decimal 输入、CNY、证据/Claim 来源引用和白名单公式；以 `ROUND_HALF_UP` 精确到分，拒绝 float、NaN、负金额和超过分精度。
- 法定期限不内置任何法定天数。调用方必须给出当前 KnowledgeSnapshot 中的 `rule_claim_ref`、触发事件、时区、天数、起算偏移和计日模式。
- 日历日可确定性计算；工作日必须由节假日 provider 判定，缺失时 `CLOSED_BLOCK/holiday_calendar_provider_unavailable`。

## 验证

`tests/test_s4_providers.py` 的 10 项测试覆盖页级恒等式、低置信 OCR、恶意路径/类型/页、外部知识缺失、现行/历史/地域/隐私、Decimal 正负例、期限正负例、伪造 snapshot、材料消费绑定、CAS receipt、幂等/冲突和 schema 单向迁移。`verify-s4-providers.py` 独立核验合同、单 Core 表与当前外部 BLOCK。

状态：`IMPLEMENTATION_IN_PROGRESS / releaseable=false`。
