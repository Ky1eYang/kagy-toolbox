# 账户备份与一键切换指南 (`Account Switcher`)

为避免在多个 Google / Antigravity 账户间频繁退出并重新走浏览器 OAuth 登录流程，`kagy-toolbox` 提供了安全的本地账户快照备份与一键切换功能。

## 工作原理

Antigravity Desktop 2.0 与 `agy` CLI 共享同一套统一凭据（Unified Auth）：
1. **OS Keyring 主凭据**：存储于系统凭据库中的 `gemini:antigravity-unified`（`go-keyring` UTF-8 JSON 格式，包含 `id_token_email`、`auth_method`、`writer_id`、`access_token`、`refresh_token` 等）。
2. **Desktop Scope 标识**：Desktop 2.0 在 `%APPDATA%\Antigravity\credential-user-scope`（Windows）或对应系统配置目录下保存的用户作用域文件。
3. **统一会话标记**：`~/.gemini/antigravity-unified-session`。

`kagy-toolbox` 在备份时会完整保存上述凭据与 Scope 快照；切换时将其原子还原，并自动清理 `~/.cache/agy-quota-gate/` 下的旧账户配额/429 缓存，防止新账户误沿用旧账户的冷却状态。

## 多账户配置流程

1. 确保当前已经在 Desktop 2.0 或 `agy` CLI 中登录了**账户 A**。
2. 运行 `uv run main.py` → `👤 账户管理` → `💾 备份 / 同步当前登录账户`，输入别名（如 `work`）。
3. 选择 `➕ 清除当前登录 (准备登录新账户)`，清除当前 OS 凭据。
4. 打开 Antigravity Desktop 2.0 或运行 `agy` 完成**账户 B** 登录。
5. 返回 `uv run main.py` → `👤 账户管理` → `💾 备份 / 同步当前登录账户`，输入别名（如 `personal`）。
6. 之后只需进入 `⚡ 一键切换账户`（或执行 `uv run main.py account switch work`）即可瞬间切换。

> **关于 Desktop 2.0 重启**：如果切换时 Desktop 2.0 正在运行，工具会默认推荐「仅切换凭据，稍后手动重启」，也支持由用户确认后自动结束并重启 Desktop 2.0 进程使其立即生效。

## 安全与存储说明

- **存储位置**：所有快照默认保存在 `~/.gemini/cache/kagy-toolbox/accounts/`（可通过环境变量 `KAGY_TOOLBOX_HOME` 自定义），**绝不存放在代码仓库目录中**。
- **加密与权限**：
  - **Windows**：通过原生 `advapi32` 以原始 UTF-8 字节兼容读写 Credential Manager，并使用 Windows **DPAPI (`CryptProtectData`)** 绑定当前 Windows 登录用户加密保存本地快照（`storage_format = dpapi`）。
  - **macOS / Linux**：通过系统 Keychain (`security`) / Secret Service (`secret-tool`) 读写凭据，本地快照目录权限设为 `0700`、文件权限设为 `0600`。
- **脱敏显示**：所有界面与命令行输出仅展示脱敏邮箱（如 `ky***@gmail.com`）与 Token 过期时间，**绝不打印任何 `access_token` 或 `refresh_token`**。
