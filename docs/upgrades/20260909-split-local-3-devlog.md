# SPLIT-LOCAL-3 施工日志

施工文件：`LegalHarness_独立施工包_本机直连_20260909/01_LegalHarness施工方案.md`（版本 SPLIT-LOCAL-3，2026-09-09）。
基线提交：`1ef1a5584eff0f303a93cb000867518a492aeb14`（master）。施工分支：`split-local-3`。
JC 接口约定：附录 `jc-harness-local/1`（`compiler_core.client.create_local_client` + `client.evaluate_harness_bundle`）。

## 阶段（按方案第 17 节顺序）

### A. 本机启动链与旧 manual（方案 §3.1）
- [ ] 删除 `manuals/**` 旧正文（普通开发删除，不解锁、不抢救）
- [ ] 保留原案由/业务分类映射（`rules/manual-routing.yaml` 分类层）
- [ ] 清理引用：清单、索引、旧数量断言、旧正文哈希断言
- [ ] manual 为空仍能启动并按当次指令处理有依据任务

### B. 拆除激活/签章/密钥总闸（方案 §3.2、§4）
- [ ] 移出本机运行链：激活账本、publisher/broker/core/QC/visual/HumanDecision 自建密钥、五分钟宿主签封、插件整树签封、一揽子 PRE/LIVE 报告、全模板全手册齐备条件
- [ ] 删除或改写 `MAX_ATTEMPTS=2`、一次无进展停工、固定20条候选、正文最多五问题等任意硬限制；保留超时、取消、恢复
- [ ] readiness 不再决定简单任务能否开始；局部缺项只影响依赖部分

### C. 新蒸馏包导入与整包确认（方案 §5）
- [ ] 最小包结构：目录或 ZIP，`manifest.json` + `records.jsonl` + 被引用正文
- [ ] manifest 最少 `pack_id/version/kind/records_path`；record 最少 `id/kind/title/source_refs` + `body|body_path`
- [ ] 集中转换函数：`method/persona/source_note/tool_capability/rule_candidate`，旧字段 `experience_method/persona_rule/expression_example` 映射
- [ ] 普通导入：去重、更新只影响相关内容、解包不出目标目录、导入期不运行外部脚本
- [ ] 个人包整包确认：一句"就用这一版"记录到工作状态；未确认不偷换、不阻断
- [ ] 工具候选/规则候选/通用参考身份分开；未选用不进默认上下文

### D. 经验先行、persona 稳定、两种模式（方案 §2、§6、§7、§8）
- [ ] 首个理解任务节点取得个人总纲+当前代理角色；具体经验按案由/争点/任务调用
- [ ] 起草用同包 persona+范例；保主备位/断言边界/引用/内外用途硬约束
- [ ] 检索：标题/适用/角色/阶段/争点/用途/关键词；短说明先选择、选定读全文；不固定候选条数
- [ ] 用途区分：内部核验/内部计算/预审备稿/对外起草；同会话不重复注入
- [ ] `GUIDED` / `RUN_TO_COMPLETE` 两模式；未说明才问；模式/立场/范围/文件意图记入案件状态

### E. 材料、法源、金额、期限（方案 §11）
- [ ] 正式入口注入真实解析器（PDF/Word/文本/图片/表格），撤销 50MB 限制，坏页不阻断好页
- [ ] 法源消费 query 回读原文/位置/时间/地区；知识查询与假期日历拆开
- [ ] 金额 Decimal 精确；单位/区间/抵扣/舍入/假设明确；诉请重复评价留给法律判断
- [ ] 期限：行为发生/知悉/起诉提交/通知送达/开庭分开；日历年月，不固定 30/365 天

### F. 状态与复用（方案 §9）
- [ ] 依赖记录：事实值/材料、法源内容与版本、角色、目标、方法、策略、persona、文稿、JC 请求与结果
- [ ] Provider 幂等含案件身份；相同 task_id 不跨案复用
- [ ] 只改表达不重算 JC；实质事实变化重做下游；无关法源更新不全案重跑
- [ ] 去任意上限、终态锁；一次必要数据库变更；保留数据不擅自 reset

### G. JC 消费端（方案 §10、附录）
- [ ] `src/legal_harness/integrations/jc_adapter.py`：构造 `case_bundle`、调用一次、接回结果、保留案件/争点归属
- [ ] 测试替身：明确标记 `TEST-DOUBLE`，只验证调用形状；不进最终运行配置
- [ ] JC 真实产物交付后：替换替身、真实跑通；JC 内部缺口记录留给 JC 侧

### H. 同稿四项审稿与文件链（方案 §12、§13）
- [ ] 一次综合审稿覆盖法律判断/引用/事实证据/文字结构（含 persona）；普通审稿记录
- [ ] 返回对象分正文/文件与律师提醒；open_gaps/JC状态/内部金额只进内部与对话
- [ ] 最终实际文件检查：正文/表格/页眉页脚/文本框/批注/修订/隐藏残留；不检查A稿交付B稿
- [ ] 合同原件不覆盖：副本上出审查意见/红线稿/清洁稿；无修订标记不谎称已出修订稿

### I. verify / CI / 测试 / README（方案 §15 末行、§3.3）
- [ ] 更新过时断言；因撤销旧机制失去意义的断言删除；真实业务失败不能删测试刷绿
- [ ] README：真正能用的启动方式；删除 BLOCKED 叙事

### J. 安装与整机联调（方案 §16 H1–H8、§17）
- [ ] 正常安装；真实材料 + 已确认个人包 + 真实 JC 完成一项完整任务；交样稿
- [ ] 交付：代码提交、安装启动方式、JC 版本、新包导入方法、实际样稿、真实未解决项

## 记录

- 2026-09-09：开工。基线 283 tests OK（`python -m unittest discover -s tests -q`）。JC 侧（juris-calculus 仓）`jc-harness-local/1` 未交付，按附录 E 先行开发本仓部分，JC 适配器用标记替身。
- 2026-09-09：**阶段 A 完成**（提交 88bd798a）。删除 manuals/** 66 个正文与 20260823 coverage 台账；ManualService 空树可就绪（document_count=0）；路由保留分类层、去 L1 单文件；删除 S0 fact-freeze 清单机器；pre-commit 改跑 Targeted 受影响检查（full verify 留在 CI/pre-push）；顺手加固两处既有高危（OOXML 解析前拒 DTD、去掉冗余 busy_timeout PRAGMA）。
- 2026-09-09：**阶段 B 核心落地**（提交待验证收尾）：
  - service.py 重写：删除激活/部署/事故/执行四道总闸与 record_incident；新增 execution_context()（host_subsession | main_session，无合格宿主不阻断、如实记录）；start/advance/qc/finalize/accept_host_result 全部无 readiness 闸。
  - governance：删除 activation_controller.py、read_protected_key；keys.py 仅剩 has_link_component。
  - 回执全面内容哈希化：QC/文档回执 receipt_sha256、任务计划决策 decision_sha256、人决回执去 host_signature 与 15min TTL；matter_store 去 MAX_ATTEMPTS/MAX_NO_PROGRESS/AttemptCapReached/TERMINAL_MAX_AGE（无进展只记 activity、CANCELLED/TIMED_OUT 总可重试）。
  - runtime：evidence 回执无 core_signature（绑定校验保留）；workbuddy 适配器 probe 信息化（无 HMAC/TTL/整树哈希）、事件无 broker_signature；HostDispatchBroker 不再 require_ready。
  - finalization.py 重写：readiness 恒 PASS（模板可用性信息性、缺项回落默认样式且如实标注）；prepare_formal 返回 NEEDS_FINAL_CHECK；commit_formal 做实际文件检查（final_document_check：正文/表格/页眉页脚/文本框/批注/修订/隐藏残留/占位符/禁值，rename 前后各查一次）；word_template 新增 apply_default_style 与 final_document_check。
  - public_entry：删 --incident-signal/--production-readiness/--preflight；composition 无 broker key。
  - 测试助手 runtime_fixture 去密钥化。
- 2026-09-09：**阶段 B 收口完成**（并行代理）：
  - contracts：删 17 个激活/签章/验收合同 + workbuddy-probe-receipt 适配器合同；host-event/host-evidence/human-decision/回执/决策/external-privacy/runtime-probe 六处去签名字段（receipt_hmac→receipt_sha256、decision_signature→decision_sha256 等）；breaking baseline 按机制重新冻结（首个破坏性提交后紧跟 ref 冻结提交）。
  - 运行环境合同删 6 个密钥变量、留 11 个路径变量；模板根缺省改 default_style_fallback。
  - verify：s2 改无闸应用面断言；s3 改探测信息化（缺失 CLOSED_BLOCK 不阻断 + 绑定式事件校验）；s6 改 sha256 回执 + readiness 恒 PASS + final_document_check；s9 整体删除（无本地断言可留）；doctor 去 current-readiness；affected_checks/verify.ps1 路由同步（s9/s10 出、knowledge_packs/jc_adapter 入）。
  - 发行：production_release 改普通确定性打包（ZIP+SHA256SUMS+manifest，可复现测试保留）；删 installer_service/repository_commit_broker；install/uninstall 普通化（卸载保留外部状态）。
  - 测试：11 个测试文件按新语义重写；补 main_session 起跑用例、无上限重试用例、no_progress 仅记 activity 用例、默认样式终局链 + {{占位符}}/禁值残留负用例、确定性打包/allowlist 一致性用例；projection 去 5 问硬上限；发现并修复主线三处衔接缺口（evidence.py 缺 import hmac、seal_host_evidence 仍读 receipt["core_signature"]（改存回执内容哈希，列名遗留待 SCHEMA_VERSION 迁移）、mock 适配器仍传 expires_at）与 document-receipt 合同不允许默认样式空模板（template_id/template_sha256 改 nullable、绑定仅在用模板时强制）。
  - 验证：全套 263 tests 仅 breaking baseline 一项预期红，冻结后全绿；18 个 verify 脚本 + doctor + check_generated_clean 通过。
- 2026-09-09：**阶段 C 模块完成**：`src/legal_harness/knowledge_packs.py`——manifest/records 目录或 ZIP 导入（安全解压、无外部脚本）、集中字段转换（experience_method→method、persona_rule→persona 等，保留 original_kind）、正文内容寻址去重（一个方法一个正文源）、坏记录跳过并报告不阻断整包、整包确认（"就用这一版"普通记录、未确认新版不偷换）、候选身份区分（tool_capability/rule_candidate 不自动接线）。测试 tests/test_knowledge_packs.py 10 项含逃逸/去重/确认/候选隔离。
- 2026-09-09：**阶段 B 收尾完成**（16d73893→1011fedf 五个提交）：contracts 删 17 个签章类合同并重冻结 breaking baseline；runtime-environment 删 6 个密钥变量；verify 脚本全部按无闸语义改写（含"旧机器不得回归"负向断言）；发行链改普通确定性打包（ZIP+SHA256SUMS，无 envelope）；install/uninstall 普通化（卸载不删外部状态）；263 tests OK(skipped=11)，check_generated_clean/check_breaking/verify.ps1 Targeted 全过。代理另修正主线三处衔接缺口（evidence import hmac、seal_host_evidence 内容哈希、mock probe expires_at）并使 document-receipt 模板字段 nullable 支持默认样式终局。遗留：host_evidence.core_signature 列名待 SCHEMA v9 正名（并入阶段F）。
- 2026-09-09：**阶段 D 完成**（1dab9b18 + 99244221）：PersonalLayer（确认包总纲/persona/范例/按角色-案由-用途选法）；dispatch 输入注入 PERSONAL_PACK 描述符（出域 profile 放行）；RUN_TO_COMPLETE 自动确认初始计划、GUIDED 仍问询；五角色合同加入硬约束（不得把"不足以支持"改为"不存在"等四条）、默认保护我方立场、一次四项审稿措辞与 pack 工具面；合同破坏面按两步法重冻结 baseline。
- 2026-09-09：**阶段 E 完成**（3305d428）：LocalDocumentExtractor 成为正式默认解析器（PDF 逐页数字文本/坏页不阻断好页、docx 正文+表格、图片须真实 OCR 引擎、缺库诚实降级）；删 50MB 与每页 5M 字符任意上限；OCR 置信度降为复核提示；期限锚点事件分立（occurred/aware/filed/served/hearing 五字段入 procedural-event 合同）+ 日历年/月算术（月末收尾、不折算 30/365）；H5 五年时效回归（行为日 2021-08-04、2026-07 起诉不因 8 月送达/9 月开庭误判）；pypdf 6.16.1 入 hash 锁。
- 2026-09-09：**阶段 F 完成**（7a22c0b7）：SCHEMA v9——provider_receipts UNIQUE(matter_id,task_id)（同 task 两案独立回执，H4 跨案幂等回归）、host_evidence.core_signature 正名 receipt_sha256、旧版本根拒绝策略同步；验证器 schema 钉全部跟随。
- 2026-09-09：**阶段 H 语义确认**：四项审稿由 substance_qc 一次综合承担（角色合同已带四项措辞与"审核后不加自由润色"），审稿记录=评审节点结果+缺陷账本（普通记录非许可证）；正式链 final_document_check 实检已落地（阶段B）；交付分离（对话预审 vs 明确要求才成文件）写入入口合同。不建第二套审稿机器。
- 2026-09-09：**阶段 I 完成**：commands/legal-harness.md 重写（两模式询问语义、主会话执行者角色、材料/个人包/出稿边界）；ENTRY_CONTRACT.md 重写（信息性探测、main_session、内容哈希回执、四项审稿、真实文件检查）；README 终稿（模式/个人包/真实解析/JC 消费端/当前状态——唯一待办为 JC 交付后 H6/H8 整机联调）。
- 2026-09-09：**JC 交付确认**：juris-calculus 提交 8dac071（keyless local direct-connect surface, jc-harness-local/1），editable 安装即生效；其自带例子真实跑通（run_status=success、evaluation_count=1、逐争点结论与见证）。
- 2026-09-09：**收口：节点输入争点切片**（§15）。`_collect_node_input_facts` 按 node 自身 issue_ids 切片：scoped 节点只见其 issues；claims 合同无 issue 绑定字段，保持全量（不做猜测性扣留，不丢实质）；全案 defects 保留（个人层/缺陷不静默消失）。用例 test_scoped_node_inputs_slice_by_the_nodes_issues 断言切片与保真两侧。
- 2026-09-09：**阶段 J 完成**：H6 真实集成测试（tests/test_jc_real_integration.py：真身一次调用逐争点消费、跨案拒绝、替身拒构造）；H8 整机链测试（tests/test_e2e_local_chain.py：真实 PDF→解析→脱敏→个人包→RUN_TO_COMPLETE→预审稿投影→QC→终局→真实 JC）；H1–H8 验收记录 docs/upgrades/20260909-split-local-3-acceptance.md（含交 JC 侧的 engine_error 观察：单规则/单结构节工程测试包无因报错）。
- 2026-09-09：**阶段 G 模块完成（替身）**：`src/legal_harness/integrations/jc_adapter.py`——JC_CONTRACT_VERSION="jc-harness-local/1"；JCAdapter 一次调用（create_local_client→evaluate_harness_bundle）、合同版本与 case 绑定强制；JCTestDouble 明确标记（run_status=TEST_DOUBLE_ONLY_SHAPE_CHECK、全部 issue incomplete、真实合同接口可导入时拒绝构造，防止替身滞留最终配置）；LH_JC_TEST_DOUBLE=1 显式选用。测试 tests/test_jc_adapter.py。**发现**：juris-calculus 以 editable 方式安装在本机（pip 注册 4.0.0、指向 JC 仓），JC 交付 create_local_client 后本仓无需安装步骤即可换真身联调。
