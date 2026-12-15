# agy-quota-schedule 插件

基于 Google Antigravity 标准 Plugin、Lifecycle Hooks、Status Line 探针、Desktop 2.0 `429` 冷却监测与内置 `schedule` 工具的低额度自动总结与定时续跑插件（内置于 `kagy-toolbox`，脚本仅依赖 Python 3 标准库）。

## 安装方式

- **通过 `kagy-toolbox` 交互安装（推荐）**：在仓库根目录执行 `uv run main.py` → 选择「插件管理」，工具会自动识别本机安装的 Desktop 2.0 / CLI (`agy`) 并完成配置。
- **通过在线脚本一键安装**：使用仓库根目录的 `install.ps1`（Windows）或 `install.sh`（Linux / macOS）。

详细机制与环境变量说明请参阅 [插件机制与调优指南](../../../../docs/plugin-quota-schedule.md)。
