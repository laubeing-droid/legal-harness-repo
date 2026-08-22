# S8 隔离 WorkBuddy 演练面

- 固定并校验互不重叠的 CODEBUDDY_CONFIG_DIR、WORKBUDDY_CONFIG_DIR、state、workspace、transcript、report roots。
- 对默认 WorkBuddy profile 做前后逐文件树哈希；隔离 probe 不安装、不清理、不改默认目录。
- 真实探测遇到宿主独占 `app/lockfile` 时登记 `unreadable` 并将完整性置 false，不跳过、不把部分树哈希写成“完全未变”。
- 覆盖账本登记 4 modes、4 outputs、5 roles、GUIDED/RUN_TO_COMPLETE；禁止 general-purpose。
- 对 G-1、WB-0～WB-10、G0～G9 各生成 `skip_allowed=false` 的 PRE report。
- 当前 host probe 为 `CLOSED_BLOCK`，因此全部 report 真实记为 `CLOSED_BLOCK/no_qualified_workbuddy_host`；未伪造 Desktop restart、发现、child session、transcript 或正式 marketplace receipt。
