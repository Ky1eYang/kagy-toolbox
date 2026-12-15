# agy-quota-schedule 插件机制与调优指南

`agy-quota-schedule` 旨在解决长任务执行期间因 5 小时配额耗尽或触发 `HTTP 429 / RESOURCE_EXHAUSTED` 导致的对话中断与无人值守卡死问题。

## 双模式工作机制

| 运行宿主 | 监测机制 | 触发行为 |
| :--- | :--- | :--- |
| **Antigravity CLI (`agy`)** | 通过 `~/.gemini/antigravity-cli/settings.json` 中的 `statusLine` 探针实时缓存 5 小时配额快照 | 当剩余比例 `<= AGY_QUOTA_THRESHOLD`（默认 `10%`）时，注入系统指令要求先总结进度，再调用 `schedule` 按精确 `reset_time` 定时唤醒 |
| **Antigravity Desktop 2.0** | `PreInvocation` 以 $O(1)$ 尾部扫描 `language_server.log` 的近期 `429` 信号；`Stop` 钩子捕获硬 `429` 错误并记录指数退避冷却时间 | 引导主会话在彻底断流前输出进度总结并调用 `schedule` 设置冷却定时器 |

### 子代理豁免与低开销拦截
- 通过只读查询 `conversation_summaries.db` 自动识别 `research`、`browser` 等子代理并豁免拦截，避免子代理卡死。
- `PreToolUse` 仅匹配 `schedule` 及写/重型工具，只读与状态工具零额外进程开销。

## 安装与卸载

1. **交互式工具箱**：运行 `uv run main.py` → `插件管理`，工具会自动探测 Desktop 2.0 与 `agy` CLI 并推荐最佳目标模式。
2. **命令行非交互**：
   ```bash
   uv run main.py plugin install --target auto   # 按探测结果自动选择 both / desktop / cli
   uv run main.py plugin status                  # 查看安装与 statusLine 状态
   uv run main.py plugin uninstall               # 卸载插件并移除由其创建的 statusLine
   ```
3. **独立一键脚本**（无需安装 `uv`）：使用根目录 `install.ps1` 或 `install.sh`。

> 工具箱在配置 `statusLine` 时，若检测到用户已有自定义 `statusLine`（命令不含 `quota_gate.py`），会保留原配置并给出提示，不会强行覆盖。

## 内置 Skill：`/quota-status`

插件内置 `quota-status` Skill，可在对话中直接检查：
- 当前激活模式（`cli_statusline` / `desktop_429_watcher` / `passive_stop_only`）
- 5 小时配额桶（`gemini-5h` 或 `3p-5h`）剩余比例与重置时间
- `language_server.log` 近期 `429` 信号与会话守卫状态

若状态机卡在等待定时阶段，可通过工具箱「插件管理 → 重置 QuotaGate」或命令行重置：
```bash
python ~/.gemini/config/plugins/agy-quota-schedule/scripts/quota_gate.py reset
```

## 环境变量调优

| 变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `AGY_QUOTA_THRESHOLD` | `0.10` | 触发自动总结与定时的 5h 剩余比例阈值 |
| `AGY_QUOTA_RESUME_THRESHOLD` | `0.25` | 判定额度已刷新并复位状态机的阈值 |
| `AGY_QUOTA_BUFFER_SEC` | `45` | 在 `reset_time` 后额外增加的安全缓冲秒数 |
| `AGY_QUOTA_MIN_WAIT_SEC` | `60` | 定时器的最小等待秒数 |
| `AGY_QUOTA_STRICT_BLOCK` | `1` | 待定时阶段是否拦截重型/写工具 |
| `AGY_QUOTA_CACHE_DIR` | `~/.cache/agy-quota-gate` | 快照与会话状态缓存目录 |
| `AGY_QUOTA_DESKTOP_429` | `1` | 是否启用 Desktop 2.0 的 `429` 监测 |
| `AGY_QUOTA_429_COOLDOWN_SEC` | `300` | Desktop `429` 首次冷却基础秒数 |
| `AGY_QUOTA_429_MAX_COOLDOWN_SEC` | `1800` | 连续触发指数退避的冷却上限秒数 |
| `AGY_QUOTA_429_WINDOW_SEC` | `300` | 判定日志 / `Stop` 429 信号有效的时间窗口 |
| `AGY_QUOTA_LS_LOG_PATH` | 自动探测 | 手动覆盖 `language_server.log` 路径 |
