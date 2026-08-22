# system internal modules

本目录是系统层内部能力，不是公开技能列表。

## 公共暴露面

当前只允许一个系统层公共项：

- `loopguard`

## 处理原则

- `loopguard` 负责总控展示、白名单判定、workflow 路由与质量闸门
- 其余系统资产如仍保留，只能作为内部模块、参考资料或历史材料存在
- 不得再恢复 `setup`、`list-skills`、`write-a-legal-skill` 之类旧公共入口语义
