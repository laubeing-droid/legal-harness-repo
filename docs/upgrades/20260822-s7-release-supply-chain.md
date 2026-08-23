# S7 发布、安装与供应链收口

## 已实现

- 删除旧 `build-open-source.py`；唯一 builder 从 Git commit/tree blob 构建 canonical ZIP。
- exact allowlist，固定 ZIP 元数据，双 clean build 字节一致测试。
- 包内 BUILD-MANIFEST、SHA256SUMS、CycloneDX SBOM、NOTICE、provenance；`source_commit` 不允许 unknown。
- 包外 Ed25519 release envelope；绑定 package、commit/tree、epoch、previous envelope、state schema、gate registry 和 key ID。
- trust key 撤销、package/member tamper、私钥误放仓内拒绝测试。
- host-sealed 单次 InstallationAuthorization、nonce 消费、原子安装、installed tree hash、外置 ledger、anti-downgrade、保留 state 卸载。
- RepositoryCommitBroker：复核 base、路径闭集、staged bytes、sealed diff、nonce，生成 HMAC broker receipt。
- 22 个不可 skip 的 G-1 / WB-0～WB-10 / G0～G9 gate 注册项；两项 CI jobs。
- 删除会与当前机制冲突的活动层旧 ZCode/Qoder/九 Gate/20 Agent/自动 style 文档；历史仍可由 Git 取回。

## 真实外部闭锁

- `.codebuddy-plugin` 已按 WorkBuddy 5.3.14 自带 CLI 的实际协议补齐目录 source、版本和描述；plugin 与 marketplace 清单均通过真实 `plugin validate`。
- 已冻结 target WorkBuddy 的 validate/list/marketplace add/install 参数；尚无 host-sealed 正式安装授权、安装回执或 Desktop 重启发现证据。
- 未创建 Windows SCM service；`rules/windows-broker-service.json` 只冻结目标安全合同，需 disposable VM 实测 SID、privilege、pipe SDDL、restricted leaf、health、升级和卸载。
- 仓库未保存 release 私钥、broker host key 或正式授权。
- 当前不能生成可激活 production envelope；构建代码通过不等于 WB/G 生产门通过。
