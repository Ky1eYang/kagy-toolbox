# agy-quota-schedule

基于 Google Antigravity 标准 Plugin、Lifecycle Hooks、Status Line 探针、Desktop 2.0 `429` 冷却监测与内置 `schedule` 工具的低额度自动总结与定时续跑插件（仅依赖 Python 3 标准库，支持 Windows / macOS / Linux，兼容 **Antigravity Desktop 2.0** 与 **Antigravity CLI (`agy`)**）。

## 双模式工作机制

- **Antigravity CLI (`agy`) 主动模式**：通过 `statusLine` 探针实时缓存 5 小时配额，在余额低于 `AGY_QUOTA_THRESHOLD`（默认 10%）时主动暂停、总结并按精确 `reset_time` 定时续跑。
- **Antigravity Desktop 2.0 冷却模式**：Desktop 不提供 `statusLine`；插件在 `PreInvocation` 中以 O(1) 尾部扫描 `language_server.log` 的近期 `HTTP 429 / RESOURCE_EXHAUSTED` 预警（如 `writeTrajectoryAcls` 或子代理先撞 429），并在 `Stop` 钩子中捕获 429 错误并记录指数退避冷却时间，引导主会话在配额彻底耗尽前完成总结并调用 `schedule` 定时唤醒。
- **子代理豁免与低开销拦截**：自动识别 `research` 等子代理并豁免（子代理撞 429 时会上报给主会话，自身不卡死）；`PreToolUse` 仅匹配 `schedule` 与写/重型工具，只读与 UI 工具零进程开销。

## 一键安装

**Windows (PowerShell):**

```powershell
irm https://raw.githubusercontent.com/Ky1eYang/agy-quota-schedule/main/install.ps1 | iex
```

**Linux / macOS:**

```bash
curl -fsSL https://raw.githubusercontent.com/Ky1eYang/agy-quota-schedule/main/install.sh | bash
```

> 如需从 Fork 仓库或自定义分支安装，可通过环境变量 `AGY_QUOTA_REPO` / `AGY_QUOTA_BRANCH` 覆盖默认仓库与分支。

## 卸载

- Windows: 下载 `install.ps1` 后运行 `.\install.ps1 -Uninstall`
- Linux / macOS: `curl -fsSL https://raw.githubusercontent.com/Ky1eYang/agy-quota-schedule/main/install.sh | bash -s -- --uninstall`

## 环境变量调优

- `AGY_QUOTA_THRESHOLD`（默认 `0.10`）：触发自动总结与定时的 5h 剩余比例阈值
- `AGY_QUOTA_RESUME_THRESHOLD`（默认 `0.25`）：判定额度已刷新并复位状态机的阈值
- `AGY_QUOTA_BUFFER_SEC`（默认 `45`）：在 `reset_time` 后额外增加的安全缓冲秒数
- `AGY_QUOTA_STRICT_BLOCK`（默认 `1`）：待定时阶段拦截重型/写工具（如 `run_command`/`edit_file`/`write_file`/`invoke_subagent` 等），仅放行 `schedule` 与只读/状态工具
- `AGY_QUOTA_CACHE_DIR`（默认 `~/.cache/agy-quota-gate`）：快照与会话状态缓存目录
- `AGY_QUOTA_DESKTOP_429`（默认 `1`）：启用 Desktop 2.0 的 `429 / RESOURCE_EXHAUSTED` 监测
- `AGY_QUOTA_429_COOLDOWN_SEC`（默认 `300`）：Desktop 429 首次冷却基础秒数（连续触发按指数退避至 `AGY_QUOTA_429_MAX_COOLDOWN_SEC`，默认 `1800`）
- `AGY_QUOTA_429_WINDOW_SEC`（默认 `300`）：判定 `language_server.log` / `Stop` 429 信号有效的时间窗口（秒）
- `AGY_QUOTA_LS_LOG_PATH`：手动指定 `language_server.log` 路径（默认自动按 OS 探测）

## 开源协议

本项目及内置 Skill 基于 [MIT License](./LICENSE) 开源。
