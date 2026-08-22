# S9 本地非功能检查与独立验收闭锁

- 生产包逐成员路径/高风险身份号码扫描，禁止 `.git/.codegraph/tests/docs/.workbuddy/.planning`。
- MatterStore/CAS 真实执行 backup→restore→artifact bytes 校验并记录耗时。
- 五类主业务按 `manual-routing.yaml` 固定覆盖：民商、刑事、行政与国家赔偿、商事仲裁与司法审查、执行。
- runtime execution 与 evaluator-only gold/rubric 物理分离；当前两者均未提供，不生成 fixture 顶替。
- 合格宿主性能和真实模型成本无样本，固定 `CLOSED_BLOCK`；本地代码安全检查不折算为生产安全通过。
- `rules/acceptance-inputs.json` 固定八项外部 owner 缺口，独立律师盲审和最终授权均未取得。
