# 技能发现与诊断指南 (`Skill Discovery`)

`kagy-toolbox` 的技能发现模块严格遵循 Google Antigravity 官方的 Skill 发现路径与加载优先级。

## 扫描作用域与优先级（由高到低）

| 优先级 | 作用域 | 扫描路径 |
| :---: | :--- | :--- |
| 1 | **Workspace** | 从当前工作目录向上遍历至 `.git` 根目录（最多 8 层）下的 `.agents/skills/`、`.agent/skills/`、`_agents/skills/`、`_agent/skills/` |
| 2 | **Global** | `~/.gemini/config/skills/` |
| 3 | **Legacy Global** | `~/.gemini/antigravity/skills/` |
| 4 | **Plugin** | `~/.gemini/config/plugins/*/skills/` |
| 5 | **Built-in Desktop** | `~/.gemini/antigravity/builtin/skills/` |
| 6 | **Built-in CLI** | `~/.gemini/antigravity-cli/builtin/skills/` |

当多个作用域中存在同名 `name` 的 Skill 时，低优先级条目会被标记为 **被覆盖 (`shadowed_by`)**，方便快速排查“为什么修改的 Skill 没有生效”。

## 常用操作

### 交互式菜单
运行 `uv run main.py` → `🧭 技能发现`：
- **扫描全部技能 / 仅用户与插件技能**：表格总览所有 Skill 的名称、作用域、来源与健康状态，并可直接选中查看完整 `SKILL.md` 与附属目录（`scripts/`、`references/`、`examples/`、`resources/`）。
- **关键字搜索**：按名称、描述或来源快速过滤。
- **扫描指定项目目录**：查看任意本地项目的 `.agents/skills/` 配置。
- **冲突与健康检查 (`Doctor`)**：检查是否缺少 YAML frontmatter 起始/结束标记、`name` / `description` 必填字段，以及同名覆盖冲突。
- **从本地目录导入 Skill**：校验 `SKILL.md` 后一键安装到全局目录或当前项目。

### 命令行模式
```bash
uv run main.py skills list --no-builtin
uv run main.py skills search quota
uv run main.py skills doctor --workspace /path/to/project
```
