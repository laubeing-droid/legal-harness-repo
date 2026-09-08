# SPLIT-LOCAL-3 验收记录（H1–H8）

日期：2026-09-09。仓库：`legal-harness-repo`，分支 `split-local-3`，提交自
`88bd798a`（阶段A）至本文件所在提交。JC 版本：juris-calculus 提交
`8dac071`（feat(local): keyless local direct-connect surface, jc-harness-local/1），
本机 editable 安装直接指向该仓。全套件：`python -m unittest discover -s tests -q`
→ **280+ tests OK (skipped=11)**；`verify.ps1`（full）→ `blocking failures: 0`。

## H1 启动与新包

- 无任何自建签章/激活材料即可启动：`tests/test_s2_public_entry.py::test_start_without_host_receipt_runs_in_main_session_and_dispatches`
  （无宿主回执 → ACCEPTED + `execution_mode=main_session` + 派发正常）。
- 旧 manual 删光仍可运行：`tests/test_s5_manuals_observer.py::test_empty_manual_tree_still_ready`。
- 新方法包导入后真被读到：`tests/test_knowledge_packs.py`（导入→search→read 回读原文、
  重复导入 unchanged、zip 逃逸拒绝）。
- 个人包一句整包确认后使用、更新无静默漂移：`tests/test_knowledge_packs.py::test_whole_pack_confirmation_replaces_only_on_new_statement`、
  `tests/test_experience_layer.py::test_unconfirmed_pack_is_not_active_and_never_claimed`。

## H2 模式、角色与内部用途

- 未说明模式才问、说清直接做：`commands/legal-harness.md`（入口语义）+
  `tests/test_experience_layer.py::RunToCompleteTests`（RUN_TO_COMPLETE 自动确认、
  GUIDED 仍 NEEDS_TASK_DECISION）。
- 合同默认保护我方、退让留内部：`rules/role-contracts/case-conductor.json` 指令
  （生成进 `agents/case-conductor.md`，`tools/contracts/generate_contracts.py` 两轮确定性）。
- 内部备算与对外分开：角色合同 purpose 语义 + `PersonalLayer.methods_for_role`
  按用途过滤（`tests/test_experience_layer.py::test_route_and_purpose_filtering`）。

## H3 条件方法与冲突

- 按正文条件检索、不漏例外、角色分支不混：`PersonalLayer`（layer/applies_to_role/
  purpose/route_keys 过滤）+ `search_packs`/`read_pack_record` 按需读全文。
- 同会话不重复注入：node_input_refs 引用去重（`list(dict.fromkeys(...))`，
  `tests/test_experience_layer.py::test_dispatch_inputs_carry_personal_layer_descriptor`）。

## H4 状态与正确复用

- 新事实可重开、任务/缓存不串案：`tests/test_s4_providers.py::CrossCaseIdempotencyTests`
  （同 task 两案独立回执、同案同输入幂等、异输入冲突拒绝；SCHEMA v9）。
- 只改表达不重算、认可原稿不洗稿：reuse basis（`tests/test_u8_reuse.py`）+ 角色合同
  “同一已认可稿无新信息则复用”。

## H5 事实、计算与样本回归

- `tests/test_s4_providers.py::DeadlineAnchorTests::test_five_year_limitations_anchor_on_conduct_not_service`：
  行为日 2021-08-04、2026-07 起诉，不因 8 月送达/9 月开庭误判逾五年（锚点=occurred_at）。
- `test_calendar_year_is_not_365_days_and_months_clamp`：日历年/月算术，月末收尾。
- 补偿表/养老名单、外案串写、诉请并行判断由角色合同与投影缺陷分类约束
  （`tests/test_u9_projection.py`）。

## H6 真实 JC 与故障

- `tests/test_jc_real_integration.py`：安装真实产物（compiler_core@8dac071），经本仓
  `JCAdapter` 一次调用，逐争点消费（例外被见证接受、基础规则受击未决、映射完整）；
  跨案复用被 JC 响亮拒绝；**测试替身拒构造**（防滞留最终配置）。
- `python -B examples/harness/sample_local.py`（JC 仓）真实输出
  `run_status=success / decision_status=accepted_formal_result / evaluation_count=1`。
- 真实执行输出另见本仓 E2E（H8）第 5 步。
- 交 JC 侧的观察（非阻断）：单规则/单结构节的工程测试包
  （content 仅含“第一条”、structure_sections=["第一条"]、仅 sample-base 规则）返回
  `run_status=error / decision_status=engine_error` 且结果体内无原因字段；
  两规则含例外包正常。已按“错误不吞”如实记录，供 JC 侧定点核查。

## H7 成品与 persona

- 一稿四项通审：`rules/role-contracts/adversarial-review-agent.json`（四项措辞、
  审后不加自由润色）+ substance_qc 平面。
- 条件备位、断言强度、精确引文：`rules/role-contracts/drafting-agent.json` 四条硬约束。
- 最终实际文件无占位/内部残留：`tests/test_s6_qc_finalization.py`（默认样式与用户模板
  两条链、`{{未填占位符}}` 拒收、禁值残留拒收、rename 前后实检、崩溃恢复）。
- 原件不覆盖、副本出意见：`finalization.py`（deliveries/ 独立目录、输出重名拒绝）。

## H8 安装后整机链

- `tests/test_e2e_local_chain.py::test_material_pack_run_draft_and_real_jc`：
  真实 PDF 材料（fitz 生成）→ MATERIAL_INGEST 真实解析（usable=2）→ 脱敏注册链 →
  个人包导入+确认 → RUN_TO_COMPLETE 预审稿运行（自动确认、main_session、个人层入输入）→
  图完成 → 决策简报投影（“决策简报”正文）→ 两平面 QC → 终局 → 真实 JC 一次调用
  （case_id=matter-e2e、逐争点、evaluation_count=1）。
- 安装形态：JC 为 editable 安装（指向 juris-calculus 工作区仓，pip 注册
  juris-calculus）；本仓 `pip install -e` + 插件文件即构成整机（README“安装边界”）。
- 正式文书链样稿（默认样式、真实文件检查、可被 python-docx 打开）由
  `tests/test_s6_qc_finalization.py` 生成并校验；样稿在用户环境的真实材料上由
  `/legal-harness:legal-harness` 入口复现（入口合同即操作说明）。

## 真实未解决项

1. JC 侧：上节 engine_error 观察（单规则包无因错误）；已交 JC 侧，本仓不代修。
2. 本机无 WorkBuddy 合格宿主：全链以 main_session 模式运行并如实记录；宿主可用时
   自动切 host_subsession（探针信息性，无需配置）。
3. 真实用户个人包/模板/法源快照由用户环境提供（`LH_WORD_TEMPLATE_ROOT`、
   `LH_KNOWLEDGE_PROVIDER_ROOT`、蒸馏包导入命令）。
