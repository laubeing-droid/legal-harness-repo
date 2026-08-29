# Tools

本目录只保留当前 Harness 运行面、受治理的维护面和验证面。

## 运行面

- `workflow-tools/harness/`：MatterStore/CAS、动态图、宿主适配、provider、QC 与终局。
- `workflow-tools/automation_retirement_guard.py`：只读确认旧自动 writer 已退役。
- `observer/`：从脱敏观测生成供用户决定的人话建议，不修改运行行为。

## 维护与验证

- `acceptance/`：本地验收框架；真实业务与独立盲审输入保持外部阻断。
- `activation/`：签名命令、授权消费与单向激活状态控制器；不自动启用。
- `benchmark/`：合成场景与 evaluator 隔离工具。
- `contracts/`：合同及生成物构建工具。
- `inventory/`：S0 事实冻结生成器。
- `manuals/`、`migrations/`、`research/`、`scripts/`：离线维护工具，不进入生产 package。
- `release/`：确定性构建、验签安装与受权提交内核。
- `verify/`：Full/Targeted 门禁与环境自检。

## 边界

- 法律正文、案例规则和法源状态由外部固定版本知识 provider 提供；仓库不保存旧法律数据库作为兜底。
- OCR、文档解析、节假日、模型和宿主能力均经 provider 或 broker port；不可用时返回闭合缺口。
- 发布、安装、激活分别需要独立授权。离线测试通过不改变 `releaseable=false`。

## 常用命令

- 定向门禁：`powershell -File verify.ps1 -Targeted`
- 全量门禁：`powershell -File verify.ps1 -Full`
- 环境自检：`powershell -File verify.ps1 -CheckEnv`
