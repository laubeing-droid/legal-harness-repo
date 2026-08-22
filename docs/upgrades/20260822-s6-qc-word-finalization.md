# 2026-08-22 S6 三 QC、Defect 与 Word Finalization

## 结论

S6 可独立施工部分完成，状态仍为 `IMPLEMENTATION_IN_PROGRESS / releaseable=false`。三 QC、Defect 状态机、四类输出终局、content-control DOCX 和拒绝链已接入唯一 Core。十类真实 Word 模板、四类用户表达语料及真实 Word/WPS 视觉金图未提供，formal production readiness 如实保持 `CLOSED_BLOCK`。

## 实现

- MatterStore schema v4 增加不可变 defect history、QC receipt 和 terminal result；终局与 run 状态在同一事务提交。
- Agent 只能登记 OPEN。Core 只允许 `OPEN→IN_REPAIR→FIXED`；FIXED 必须绑定新 CAS artifact 和新证据。仅 NOTE 可凭 `decision://` 进入 `ACCEPTED_GAP`，REPAIR/BLOCKER 禁止洗白。
- `rules/qc-policy.json` 固定四类法律输出及三控制面。未决 OPEN/IN_REPAIR 均阻断；formal document 必须三面最新 receipt 全 PASS 且 DocumentReceipt 精确绑定。
- `word_template.py` 删除 bookmark 与任意文本占位符生产路径，只接受唯一具名 content control；允许受控 text/paragraph/list/table，校验模板 hash、根内路径、style、numbering、section、header/footer、control 外结构、全部 XML/rels 隐私和外链。
- Finalization 在同目录 staging 文件上完成内部检查和外部 Word/WPS HMAC 视觉回执，写 CAS 和 HMAC DocumentReceipt 后才原子改名；终局事务失败会删除已提升的 delivery 文件。
- 首批十 document type 与四 expression group 已显式登记，但 `production_ready=false`，无 fallback。

## 旧面处置

旧 Markdown 模板、七类自动表达画像、内置伪 DOCX、旧 known-issues 角色面和表达自动管线共 280 个跟踪文件已删除。连同改写前模板协议共 281 个文件，已在删除前外置逐字节归档：

- 目录：`<LH_LEGAL_STATE_ROOT>/s6-legacy-content/9b4e3c036fd9-b4e0da9a2c0e`
- inventory SHA-256：`b4e0da9a2c0efd67a3b9bdcdb02ccfe69a7cf30ae5e6a76d3f2185fdf6b0d0cc`
- manifest SHA-256：`ccf24020d067eeade7697966b475df9f8f570bd29dddeea54230b590a452ca8a`
- 复核：281/281。

## 验证

- S6 定向测试 10 项通过。
- `verify-s6-qc-finalization.py` 通过。
- 正式 Word/WPS、真实模板和用户语料没有用测试 fixture 冒充。
