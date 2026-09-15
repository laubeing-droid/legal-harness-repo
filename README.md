# Legal Harness

WorkBuddy 法律办案插件。唯一用户入口：`/legal-harness:legal-harness`；唯一机械入口：`tools/workflow-tools/harness/public_entry.py`。

> SPLIT-LOCAL-3 本机直连形态：无激活、无自建密钥、无签章总闸。回执与决策以内容哈希
> （sha256）绑定；缺项只影响依赖它的部分并如实记录，不伪造、不假装已发布。

## 两种模式

- 用户未说明时先问：先看主攻路线，还是直接完整预审稿。
- `GUIDED`：初始任务计划经用户确认后执行。
- `RUN_TO_COMPLETE`："直接给完整预审稿"即任务依据，初始计划自动确认
  （`task_plan_auto_confirmed: true`），连续完成核验、备算、备位与成稿。

## 当前架构

```text
Command / 主会话
  -> ApplicationService + MatterStore/CAS（唯一状态权威）
  -> 动态问题图
  -> RuntimeDispatchService（票据 + 出域硬门）
  -> 合格宿主: 5 个独立 WorkBuddy Agent 子会话 / 无宿主: 主会话按派发单执行
  -> runtime_integrity / substance_qc / document_check
```

五个固定身份：`case-conductor`、`intake-evidence-agent`、`legal-research-agent`、`drafting-agent`、`adversarial-review-agent`。合格宿主在场时节点以独立子会话执行并带回结构校验的事件链；宿主不在场时运行如实记录为 `main_session` 执行模式，事件完整性按 dispatch/票据/时间窗绑定校验，不以内联角色或伪造回执冒充子会话。

## 个人经验、persona 与蒸馏包

- 蒸馏包（目录或 ZIP，最小 `manifest.json` + `records.jsonl` + 被引用正文）普通导入：
  安全解压、正文内容寻址去重（一个方法一个正文源）、坏记录跳过并报告、重复导入不复制、
  更新只影响相关内容。
- 个人执业包经用户一句"就用这一版"整包确认；确认版提供总纲（首个理解任务节点）、
  persona 与本人认可范例（起草节点）与按案由/争点/用途选择的具体方法；未确认包如实按
  EMPTY 工作，不宣称"按本人经验完成"。
- 工具候选/规则候选保持候选身份：未接线不进默认上下文，导入不等于成为 JC 法律规则。

## 人工说明书

- 唯一路由：`rules/manual-routing.yaml`（案由/业务分类映射）。
- 仓内 `manuals/**` 可为空（空树照常启动）；方法内容随蒸馏包按需检索读取。
- 共用工具：`search_manuals`、`read_manual_section`、`search_packs`、`read_pack_record`。

## Provider

材料解析是真实解析：PDF 数字文本（pypdf，逐页，坏页不阻断好页）、Word 正文与表格
（python-docx）、纯文本；OCR 仅在真实接入引擎时进行，置信度只作复核提示不作可用性门槛；
无任意材料大小上限。法源走 query 消费与原文回读；金额用 Decimal 精确到分；法定期限的
起算事件（行为发生/知悉/起诉提交/送达/开庭）分字段独立，年月按日历（月末收尾），不折算
30/365 天。

## JC 适配（消费端）

`src/legal_harness/integrations/jc_adapter.py` 按两仓共用合同 `jc-harness-local/1` 消费
JC：`create_local_client(state_root, rule_roots)` → `client.evaluate_harness_bundle(case_bundle,
case_id, issue_queries)` 一次调用，结果绑定案件与争点。JC 产物交付前本仓仅带明确标记的
测试替身（`TEST_DOUBLE_ONLY_SHAPE_CHECK`，仅 `LH_JC_TEST_DOUBLE=1` 显式启用，真实合同
可导入时自动拒构造）；未接 JC 的问题如实返回未完成，不补造结果。

业务扩展按能力协商接入：只向显式声明 `jc-business-root/1` 的 JC 提交业务任务，未声明时
类型化拒绝、不剥字段重试。业务输入（I0）在派发前由 Core 存为不可变快照与 revision 化
选择指针，结果渲染为 `conditional_principal.txt` + `calculation.json` 落盘后读回实际
字节交 JC verify-only 核验，输入版本或字节变化即判 STALE 重验，全链原子终局。详见
[Route-1 落地记录](docs/upgrades/20260911-route1-business-consumer.md)。

## 数学仓契约绑定（消费端）

`src/legal_harness/integrations/lmm/` 把 legal-math-modeling 数学仓（full-release
run `34797682659`）的声明契约按固定 ref 接进四条链路：托管、CAS 任务修订、DOCX 定稿与
并发定稿。工件携带数学仓 subject 四要素指纹（commit/tree/lean-toolchain/lake-manifest，
钉定于 `lmm_source.py`，从检出本身验证），指纹一变即失效缓存、拒绝陈旧转发；证据增量按
观察 id 首见接受（同 id 不二更、冲突不覆盖、排除后派生聚合无残留）；任务修订过三道就绪门，
任一 false 即 pending 且无终局效果，律师条件意见与法院判决是不同构造器、永不互转；一切
条件输出携带 assumptionId，引擎不生成法院行为；语法内内容经引号段 render/parse 往返核验，
超出受支持字节语法的内容如实标记 `UNFORMALIZED_DELIVERY`，不宣称已验证。

镜像与形式命题的绑定关系是测试而非内核证明；E01 真实数据、法源真实审核、外部事实真值
保持单列未关闭。CI 的 LMM Integration workflow 检出数学仓@固定 commit 做真实跨仓验证，
证据 JSON 进 run log。详见 [ROOT07 落地记录](docs/upgrades/20260914-root07-lmm-integration.md)。

## Observer

Core 只记录脱敏枚举 ObservationEvent。外置 Observer 只能把已导出的事件转成人话建议，状态固定为 `PENDING_USER_DECISION`；用户接受建议也不自动修改或启用任何行为。

## QC 与 Word

- Defect 只有 `OPEN / IN_REPAIR / FIXED / ACCEPTED_GAP`；Agent 只能开单，Core 才能返工或凭新 CAS 证据修复，hard defect 禁止接受缺口。
- 同一稿一次四项综合审查（法律判断、引用、事实证据、文字结构含 persona）由 substance_qc 承担；审稿记录即评审节点结果与缺陷账本，不是签章许可证。
- 正式 DOCX 优先使用用户提供的 hash-bound 模板；无模板时如实回退默认样式（`style_source` 标注），终局前对实际交付文件做正文/表格/页眉页脚/文本框/批注/修订/隐藏残留/占位符/禁值检查（rename 前后各一次）。
- 十类文书类型与四类表达分组内置；用户模板按 `LH_WORD_TEMPLATE_ROOT` 可选接入，缺项只影响版式不影响终局。

## 统一 v3 架构（runtime 无关化 + 脱敏出域硬门）

```text
Core src/legal_harness（ApplicationService + MatterStore/CAS 唯一状态权威；
  orchestration: GraphCompiler/CapabilityResolver/ReuseBasis/ManualBundle；
  runtime: LHRP-1 RuntimeDispatchService/RuntimeEvidenceImporter；
  sanitization: 信任根/注册链/binding；delivery: DeliveryProjection；
  knowledge_packs + experience: 蒸馏包与个人层；integrations: JC 消费端 + lmm 数学仓契约绑定；
  business: 类型化业务输入/结果投影/双文件交付核验）
  → Runtime Adapter Port（LHRP-1）
  → legal_harness_adapters/{mock_v1, workbuddy_v1}（统一 Conformance）
  → targets/workbuddy（组合 + 1 Command / 5 Agents / 0 Skills）
```

- 脱敏材料必须经签名 SanitizedBundle 注册链进入 CAS（SANITIZED_SOURCE），
  raw ingest 为 UNSANITIZED_LOCAL_ONLY，出域前由 RuntimeDispatchService 硬门按
  requirement profile 校验 provenance，legacy shim 不可绕过。
- decision_brief 由 case-conductor 终局负责，最小 DAG 按六个能力缺口按需编译；
  正式文书链保持 legacy parity 不变。
- 通用入口：`python -m legal_harness`；WorkBuddy 机械入口为 thin wrapper。

## 文档导航

- [用户手册](docs/USER-MANUAL.md)：入口、五个 Agent、输入边界与阻断条件。
- [安装指南](docs/installation-guide.md)：安装、升级、回滚和外部授权边界。
- [SPLIT-LOCAL-3 施工日志](docs/upgrades/20260909-split-local-3-devlog.md)：本轮改造记录。
- [文档索引](docs/INDEX.md)：架构、协议、维护和历史证据的完整阅读入口。

## 本地验证（最快开始）

前提为 Windows PowerShell、Python 3.12+，并按 `requirements.txt` 的 hash 锁安装依赖。

```powershell
python -m pip install --require-hashes -r requirements.txt
.\verify.ps1 -CheckEnv
.\verify.ps1 -Targeted
.\verify.ps1 -Full
python -B tools/verify/verify-skill-asset-traceability.py
```

本轮 SPLIT-LOCAL-3 施工面（旧 manual 清理、无密钥入口、蒸馏包/个人层、两模式、真实
解析、期限锚点、跨案幂等、四项审稿与真实文件检查、普通发行）已闭合，并已完成与真实
JC 产物（juris-calculus `8dac071`，jc-harness-local/1）的整机联调（H6/H8）。验收记录见
[20260909-split-local-3-acceptance.md](docs/upgrades/20260909-split-local-3-acceptance.md)。

## 安装边界

发行工具从固定 Git commit 的干净树按 `rules/package-allowlist.json` 构建确定性 ZIP
（manifest + SHA256SUMS，可复现、无签名 envelope）；安装为普通本机安装（pip 安装核心 +
复制插件文件），卸载不删除外置案件状态与个人包。详见 `docs/installation-guide.md`。

许可证：MIT。
