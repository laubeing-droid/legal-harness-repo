# 2026-08-22 S5 四层说明书工作面、旧业务资产退役与 Observer

## 结论

状态为 `IMPLEMENTATION_IN_PROGRESS / releaseable=false`。运行代码、路由、合同和测试已闭合；正式说明书正文仍为 `CLOSED_BLOCK/pending_user_authorship`，未用机器文本、旧经验或旧法条冒充用户确认。

## 退役与可恢复证据

- 用户连续施工授权原文 SHA-256：`BBA037BA829BA87CC5C331DB2F11C7EBB84D428325FF0AFA3695E4498A713C40`。
- 删除前外置快照：`<LH_LEGAL_STATE_ROOT>/manual-remediation/legacy-723137d74b7f-4453170347db`。
- 基线提交：`723137d74b7fbd4d3dbc5555c71784e651e31eae`；总源文件 938，逐字节复核 938，`skills/practice` 923。
- inventory SHA-256：`4453170347dbe4cc98eef24a255d183af48f3852a93f5cf14af592d9e6e3a6d2`；disposition SHA-256：`d2daa7fef9cb110e2b806b92d32cf1a6c79133f634f3bb818ee2b199b0e1b787`。
- 896 项进入待用户改写候选，42 项判定为废弃协议；原始字节仍可由外置快照和 Git 基线恢复。
- 生产树删除 `skills/practice/**`、`experience/**`、persona、旧 Skill/playbook/gate/CASE、旧 routing/registry、旧 evolution/runlog/state 和无消费者旧执行器；历史外部材料台账迁入 changelog archive。

## 新运行面

- `rules/manual-routing.yaml` 是唯一四层路由：L1 业务总则、L2 共通办案方法、L3 五类主业务、L4 具体事项；条件附册独立叠加，不加入案件阶段、Agent 或运行状态维度。
- `ManualService` 仅索引具有用户确认 ledger、path/hash/message hash 的外置正式 Markdown；仓库内无正式正文时稳定阻断。
- 五个 RoleContract 共享 `search_manuals/read_manual_section`；检索预算上限 20，读取按文件 hash、标题、字节范围和章节 hash 精确复核。
- `MatterStore` schema v3 新增脱敏观察事件和人话建议。Observer 只能读导出的脱敏事件并向外置建议根写建议；用户决定不会自动改变代码、参数、路由、Agent、QC 或发布状态。
- 旧自动任务只读退役检查并入公共入口；不再保留独立 rejection writer。

## 验证

- `python -B tools/verify/verify-s5-manuals-observer.py`：通过。
- `powershell -NoProfile -ExecutionPolicy Bypass -File verify.ps1 -Full`：68 项测试通过，`blocking failures: 0`。
- 正式说明书、真实 WorkBuddy、外部 KnowledgeProvider 和十类真实 DOCX 模板仍为外部 BLOCK，不升级为生产证据。
