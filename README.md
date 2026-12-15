# kagy-toolbox

面向 **Google Antigravity（Desktop 2.0 与 CLI `agy`）** 的轻量级运维与效率工具箱。

本项目保留了**开箱即用的单脚本一键安装**能力，同时提供基于 `python` 的 **交互式工具箱**，覆盖插件管理、全作用域技能发现与多账户一键切换三大场景。

---

## 快速开始

根据使用习惯任选其一：

### 方式一：直接一键安装 `agy-quota-schedule` 插件（无需克隆仓库）

适合只需要 **5 小时配额自动总结与定时续跑** 插件的用户，直接在线执行安装脚本即可：

- **Windows (PowerShell)**:
  ```powershell
  irm https://raw.githubusercontent.com/Ky1eYang/agy-quota-schedule/main/install.ps1 | iex
  ```
- **Linux / macOS**:
  ```bash
  curl -fsSL https://raw.githubusercontent.com/Ky1eYang/agy-quota-schedule/main/install.sh | bash
  ```

> 卸载方式：
> - Windows：下载 `install.ps1` 后执行 `.\install.ps1 -Uninstall`
> - Linux / macOS：`curl -fsSL https://raw.githubusercontent.com/Ky1eYang/agy-quota-schedule/main/install.sh | bash -s -- --uninstall`
> - 如需指定 Fork 仓库或分支，可设置环境变量 `AGY_QUOTA_REPO` / `AGY_QUOTA_BRANCH`。

---

### 方式二：使用 `uv run main.py` 启动交互式工具箱（推荐）

适合需要**智能插件管理、技能发现、多账户备份与一键切换**的完整功能用户：

```bash
# 1. 克隆仓库并进入目录
git clone https://github.com/Ky1eYang/agy-quota-schedule.git
cd agy-quota-schedule

# 2. 同步 uv 虚拟环境与依赖（首次运行自动创建 .venv）
uv sync

# 3. 启动交互式主菜单
uv run main.py
# 或使用已注册的脚本入口
uv run kagy-toolbox
```

如需在任意目录全局调用，也可通过 `uv tool` 安装：

```bash
uv tool install .
kagy-toolbox
```

---

## 核心功能

### 1. 智能插件管理 (`agy-quota-schedule`)
- **自动环境探测**：识别本机是否安装 **Antigravity Desktop 2.0** 与 **Antigravity CLI (`agy`)**，按实际环境推荐双端 / 仅 Desktop / 仅 CLI 安装方案。
- **双模式配额守卫**：
  - **CLI 主动模式**：通过 `statusLine` 探针实时缓存 5 小时配额，余额低于阈值时引导总结进度并调用 `schedule` 定时续跑。
  - **Desktop 2.0 冷却模式**：通过 `PreInvocation` 尾部扫描 `language_server.log` 与 `Stop` 钩子捕获 `HTTP 429 / RESOURCE_EXHAUSTED`，在彻底断流前引导总结与指数退避定时唤醒。
- **安全护栏**：自动保留用户已有的自定义 `statusLine` 配置；支持细粒度卸载、查看 `QuotaGate` 状态及重置卡住的冷却态。
- 详细说明见 [插件机制与调优指南](./docs/plugin-quota-schedule.md)。

### 2. 全作用域技能发现 (`Skill Discovery`)
- **按官方优先级扫描**：Workspace (`.agents/skills` 等) → Global (`~/.gemini/config/skills`) → Legacy Global (`~/.gemini/antigravity/skills`) → 已安装插件内置 Skills → Desktop / CLI Built-in Skills。
- **检索、预览与诊断**：支持关键字检索、`SKILL.md` 内容预览、多行 YAML frontmatter 解析、`doctor` 同名覆盖/配置缺陷检查，以及从本地目录一键导入 Skill。
- 详细说明见 [技能发现与诊断指南](./docs/skill-discovery.md)。

### 3. 账户备份与一键切换 (`Account Switcher`)
- **完整凭据快照**：兼容 Antigravity 统一凭据体系（OS Keyring `gemini:antigravity-unified` + Desktop `credential-user-scope` + `antigravity-unified-session`）。
- **本地加密隔离存储**：所有备份均保存在 `~/.gemini/cache/kagy-toolbox/accounts/`（Windows 下通过原生 DPAPI `CryptProtectData` 绑定当前用户加密保护，macOS / Linux 强制 `0600` 文件权限），绝不写入项目仓库。
- **一键无缝切号**：切换时自动检测当前账户是否未备份或令牌已刷新、清理旧账户低配额/`429` 缓存，并在 Desktop 2.0 运行时提供安全重启引导。
- 详细说明见 [账户备份与一键切换指南](./docs/account-switcher.md)。

---

## 非交互命令行模式

除交互式 TUI 外，也支持直接通过子命令调用（适合脚本或快速查询）：

```bash
# 环境、插件与当前账户摘要
uv run main.py status

# 插件安装 / 状态 / 卸载 / 列表
uv run main.py plugin install --target auto
uv run main.py plugin status
uv run main.py plugin uninstall
uv run main.py plugin list

# 技能扫描 / 搜索 / 健康检查
uv run main.py skills list
uv run main.py skills search quota
uv run main.py skills doctor

# 账户状态 / 备份 / 列表 / 一键切换
uv run main.py account current
uv run main.py account backup --alias work
uv run main.py account list
uv run main.py account switch work
```

---

## 项目结构

```text
.
├── main.py                              # uv run main.py 交互式入口
├── pyproject.toml                       # uv / hatchling 工程配置
├── uv.lock                              # 锁定依赖版本
├── install.ps1                          # Windows 一键安装脚本
├── install.sh                           # Linux / macOS 一键安装脚本
├── docs/                                # 详细文档
│   ├── plugin-quota-schedule.md
│   ├── skill-discovery.md
│   └── account-switcher.md
├── src/kagy_toolbox/
│   ├── cli.py                           # questionary 交互菜单 + argparse CLI
│   ├── env_detect.py                    # Desktop 2.0 / CLI / Python 3 环境探测
│   ├── plugin_manager.py                # 插件安装、卸载与状态诊断
│   ├── skill_discovery.py               # 全作用域 Skill 扫描与校验
│   ├── keyring_store.py                 # 跨平台 Keyring 与 DPAPI 保护
│   ├── account_manager.py               # 账户快照备份与一键切换
│   └── plugins/agy-quota-schedule/      # 内置插件资源（随 wheel 一并打包）
└── tests/                               # pytest 单元测试（全隔离，不触碰真实凭据）
```

---

## 开源协议

本项目及内置 Skill 基于 [MIT License](./LICENSE) 开源。
