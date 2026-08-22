# S3 WorkBuddy 宿主边界收口

## 当前结论

`CLOSED_BLOCK/no_qualified_workbuddy_host`。当前 probe 指向 WorkBuddy 5.3.14；正式 registry 未安装 legal-harness，必要 Hook 缺失，未取得异常/超时 fail-closed、restricted leaf 或独立 child session 原始样本。此文件不把 contract test 升级为宿主证据。

## 已施工

- `WorkBuddyHostAdapter`：只读取当前 hash-backed probe；条件不全时不改变节点状态。
- `HostDispatchBroker`：生成 exact-role node ticket、CAS leaf policy、capability lease hash 和 30 分钟失效时间；dispatch 与 PENDING→DISPATCHED、attempt 计数同事务。
- `HostEventImporter`：验 broker signature、sequence、role/agent、ticket、lease、result、transcript、session 和 deadline；Core seal HostEvidence 后由 MatterStore消费。
- MatterStore：host dispatch/event/session/evidence 与 NodeResult 使用同一 SQLite WAL Core；session/event/evidence 均唯一，HostEvidence 单次消费。
- 中断恢复：证据已封存、结果尚未应用时，同一签名 bundle 从 `EVIDENCE_READY` 复核并续跑；不另发 receipt。证据按时封存后，恢复可越过原 dispatch deadline。
- 旧身份背书文件和公开指引已删除/重写；不存在环境 session、显式身份值或内置通用 Agent 的生产旁路。

## 外部解除条件

1. 合格 WorkBuddy build 的 executable hash 与正式发布证明。
2. 安全 Hook 的完整原始事件、异常/超时 fail-closed 样本。
3. 正式 plugin registry、Command/五 Agent 发现与五个独立 child session。
4. S7 签名 broker/service installer、service principal、pipe ACL、AppContainer/restricted leaf health/negative receipts。

上述条件未同时满足前，`production_ready=false`。
