# S10 激活控制器

- 固定 22 gate × PRE/LIVE = 44 份报告；每份要求独立 evaluator HMAC、PASS、`skip_allowed=false`、非空 evidence hashes、同一 release envelope hash。
- 缺失、篡改、CLOSED_BLOCK、空 evidence、跨 release 或签名错误均为 `BLOCKED`。
- 44 份报告全绿但无授权时只到 `ACTIVATION_READY`；激活还要求 host-sealed、限时、单次、绑定 envelope hash 的 ActivationAuthorization。
- Controller 只有正式 host callback 返回 installed tree hash 后，才原子消费 nonce 并进入 `ACTIVATED_OBSERVING`；没有旧架构 rollback。
- 当前没有 44 份真实报告、正式 host callback 或最终授权，`rules/current-readiness.json` 保持 `BLOCKED`，未执行激活。
- S0 追溯矩阵同步收口：38 项本地完成，16 项外部闭锁，0 planned/pending P0/P1/P2；WB/G 与 G-1 外部输入仍全部闭锁。
