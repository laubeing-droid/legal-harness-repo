# Legal Harness 安装合同

## 当前状态

仓库提供已由 WorkBuddy 5.3.14 自带 CLI 验证的市场清单和已验签的安装服务内核。
正式 `validate/list/marketplace add/install` 参数已经通过本机 CLI 实测；SCM service 安装、
SID/pipe ACL、host-sealed 安装授权和 Desktop 重启发现仍缺真实生产证据，因此状态是
`CLOSED_BLOCK`，不得手工修改
`installed_plugins*.json` 冒充安装。

## 可执行输入

构建器从指定 Git commit 对象读取 exact allowlist，不读取脏工作树：

```powershell
python -B tools/release/production_release.py build `
  --revision <40-char-commit> --output <outside-repo-release-dir> `
  --private-key <outside-repo-ed25519-private.pem> --key-id <key-id> `
  --release-epoch <positive-int> --previous <64-char-envelope-sha256>
```

验签：

```powershell
python -B tools/release/production_release.py verify `
  --envelope <release-envelope.json> --public-key <trusted-ed25519-public.pem>
```

`install.ps1` 只调用 broker 侧安装内核，要求外部 trust key、host-sealed 单次
`InstallationAuthorization`、外置 install ledger 和明确目标目录。它不注册 marketplace，
不编辑宿主 registry。正式安装必须在目标 WorkBuddy 协议冻结后，由 broker service 完成：

1. 校验 release-envelope 签名、key ID/revocation、package hash 和逐文件 hash；
2. 校验授权签名、有效期、subject、operation、nonce；
3. 拒绝低于 `minimum_runtime_epoch` 的旧合法包；
4. 暂存解压、完整树校验、原子替换、写 ledger；
5. 调用目标 build 的正式 marketplace CLI 并保存 JSON receipt；
6. 完整重启 Desktop，验证 1 Command / 5 Agents / 0 Skills 和 installed tree hash。

直接执行 `uninstall.ps1` 固定拒绝。卸载必须提交 host-sealed 授权；只删安装树，保留
`LH_LEGAL_STATE_ROOT`。

## 不得入包

`.git`、`.codegraph`、测试、fixture、验证器、迁移器、历史文档、案件材料、用户 profile、
evaluator gold、私钥和本机路径。权威清单为 `rules/package-allowlist.json`。

## 相关文档

- [文档索引](INDEX.md)：返回全部用户、开发与维护入口。
- [文档索引](INDEX.md)：返回全部用户、开发与维护入口。

## 旧版本状态根处理

MatterStore 当前打开 schema_version=10 的状态根。版本 9 的外置状态根在首次打开时自动执行增量迁移：仅新建业务保管四表（business_input_snapshots / business_task_selection / business_run_links / business_delivery_checks）并更新版本号，既有案件、CAS 工件与个人采用记录原样保留；迁移幂等，中断后重开即续。发现版本 8 及更早（1–8）的外置状态根时，安装与运行会以 `matter_store_schema_unsupported` 关闭拒绝：这些版本从未随任何已签名 release 分发，按文档一次性重置该状态根（备份材料与凭证后删除并重新初始化）即可，不做自动迁移。需要降级回旧版代码时，先备份 `state/` 目录——旧代码遇到 v10 根会按同一政策拒绝打开。
