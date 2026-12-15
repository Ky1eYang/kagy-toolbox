"""Interactive questionary + rich CLI and non-interactive subcommands for kagy-toolbox."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Literal

import questionary
from questionary import Choice
from rich import box
from rich.console import Console
from rich.markup import escape as rich_escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from kagy_toolbox import __version__
from kagy_toolbox.account_manager import (
    AccountManager,
    AccountProfile,
    mask_email,
    restart_desktop_app,
)
from kagy_toolbox.env_detect import AntigravityEnv, detect_environment
from kagy_toolbox.plugin_manager import (
    PLUGIN_NAME,
    get_plugin_status,
    install_quota_schedule,
    list_installed_plugins,
    run_quota_gate_action,
    uninstall_quota_schedule,
)
from kagy_toolbox.skill_discovery import (
    SkillInfo,
    discover_skills,
    install_local_skill,
    search_skills,
)

console = Console()
_CANCEL = object()


def _is_cancelled(value: Any) -> bool:
    return value is None or value is _CANCEL


def _configure_stdio_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _ask(question: Any) -> Any:
    """Run a questionary prompt and normalize None / Ctrl+C cancellation."""
    try:
        return question.ask()
    except KeyboardInterrupt:
        return None


def _pause() -> None:
    _ask(questionary.press_any_key_to_continue("按任意键返回菜单..."))


def _render_dashboard(env: AntigravityEnv, mgr: AccountManager) -> None:
    p_status = get_plugin_status(env)
    active_acc = mgr.get_active_account()
    profiles = mgr.list_profiles()

    desktop_state = (
        "[green]已安装 (运行中)[/green]"
        if (env.desktop_installed and env.desktop_running)
        else ("[green]已安装[/green]" if env.desktop_installed else "[yellow]未检测到[/yellow]")
    )
    cli_state = "[green]已安装[/green]" if env.cli_installed else "[yellow]未检测到[/yellow]"

    if p_status.installed:
        sl_note = {
            "configured_by_quota_gate": "CLI statusLine 已就绪",
            "custom_conflict": "CLI statusLine 为自定义",
            "not_configured": "仅 Hooks",
        }[p_status.cli_statusline_state]
        plugin_state = f"[green]已安装 v{p_status.version or '?'}[/green] ({p_status.target_mode}, {sl_note})"
    else:
        plugin_state = "[yellow]未安装[/yellow]"

    if active_acc:
        badge = (
            f"[cyan]{active_acc.matched_profile.alias}[/cyan]"
            if active_acc.matched_profile
            else "[yellow]未备份[/yellow]"
        )
        acc_state = f"{mask_email(active_acc.email)} ({badge}) | 已备份 {len(profiles)} 个"
    else:
        acc_state = f"[dim]未登录[/dim] | 已备份 {len(profiles)} 个"

    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="bold cyan", justify="right")
    grid.add_column()
    grid.add_row("系统环境", f"{env.os_name}  |  Python: [dim]{env.python_cmd}[/dim]")
    grid.add_row("Desktop 2.0", f"{desktop_state}  [dim]{env.desktop_exe or env.desktop_appdata_dir}[/dim]")
    grid.add_row("Antigravity CLI", f"{cli_state}  [dim]{env.cli_exe or env.cli_runtime_dir}[/dim]")
    grid.add_row("Quota 插件", plugin_state)
    grid.add_row("当前账户", acc_state)

    console.print(
        Panel(
            grid,
            title=f"[bold white]kagy-toolbox v{__version__}[/bold white]",
            subtitle="[dim]Antigravity Desktop 2.0 & CLI 一站式工具箱[/dim]",
            border_style="bright_blue",
            box=box.ROUNDED,
        )
    )


def _print_skills_table(skills: list[SkillInfo], title: str) -> None:
    if not skills:
        console.print("[yellow]未发现匹配的 Skill。[/yellow]")
        return
    table = Table(title=title, box=box.SIMPLE_HEAVY, show_lines=False)
    table.add_column("名称", style="bold cyan", no_wrap=True)
    table.add_column("作用域", style="magenta", no_wrap=True)
    table.add_column("来源", style="green")
    table.add_column("状态", no_wrap=True)
    table.add_column("简介", overflow="fold")

    for sk in skills:
        if sk.issues:
            status = "[red]异常[/red]"
        elif sk.shadowed_by:
            status = "[yellow]被覆盖[/yellow]"
        else:
            status = "[green]有效[/green]"
        desc = (sk.description[:88] + "...") if len(sk.description) > 90 else sk.description
        table.add_row(sk.name, sk.scope, sk.source_label, status, desc or "[dim](无描述)[/dim]")
    console.print(table)


def _print_skill_detail(skill: SkillInfo) -> None:
    lines = [
        f"[bold]名称:[/bold] {skill.name}",
        f"[bold]作用域:[/bold] {skill.scope} ({skill.source_label})",
        f"[bold]目录:[/bold] {skill.skill_dir}",
        f"[bold]附属目录:[/bold] {', '.join(skill.extras) if skill.extras else '无'}",
    ]
    if skill.shadowed_by:
        lines.append(f"[yellow][bold]覆盖提醒:[/bold] 被更高优先级 {skill.shadowed_by} 覆盖[/yellow]")
    if skill.issues:
        lines.append(f"[red][bold]诊断问题:[/bold] {'; '.join(skill.issues)}[/red]")
    console.print(Panel("\n".join(lines), title=f"Skill 详情: {skill.name}", border_style="cyan"))

    try:
        content = skill.skill_md_path.read_text(encoding="utf-8", errors="replace")
        preview_lines = content.splitlines()
        if len(preview_lines) > 80:
            preview = "\n".join(preview_lines[:80]) + f"\n\n... (共 {len(preview_lines)} 行，仅显示前 80 行)"
        else:
            preview = content
        console.print(Panel(Text(preview), title="SKILL.md 内容", border_style="dim"))
    except OSError as exc:
        console.print(f"[red]读取 SKILL.md 失败: {exc}[/red]")


def _inspect_skill_picker(skills: list[SkillInfo]) -> None:
    if not skills:
        return
    choices = [
        Choice(f"{s.name} [{s.source_label}]", value=s)
        for s in skills[:60]
    ]
    choices.append(Choice("↩ 返回", value=_CANCEL))
    picked = _ask(questionary.select("选择要查看详情的 Skill:", choices=choices))
    if not _is_cancelled(picked):
        _print_skill_detail(picked)
        _pause()


def _resolve_auto_target(env: AntigravityEnv) -> Literal["both", "desktop", "cli"]:
    rec = env.recommended_install_target
    if rec in ("both", "desktop", "cli"):
        return rec  # type: ignore[return-value]
    return "both"


def _menu_plugins(env: AntigravityEnv) -> None:
    while True:
        status = get_plugin_status(env)
        rec = env.recommended_install_target

        console.print()
        console.rule("[bold cyan]插件管理 (agy-quota-schedule)[/bold cyan]")
        console.print(
            f"探测结果: Desktop 2.0={'[green]有[/green]' if env.desktop_installed else '[dim]无[/dim]'} | "
            f"CLI (agy)={'[green]有[/green]' if env.cli_installed else '[dim]无[/dim]'} | "
            f"插件目录={'[green]已存在[/green]' if status.installed else '[yellow]未安装[/yellow]'}"
        )

        choices: list[Choice] = []
        if rec == "both":
            choices.append(Choice("⚡ 安装 / 更新 agy-quota-schedule (推荐: Desktop 2.0 + CLI 双端)", value="install_both"))
            choices.append(Choice("🖥️  仅安装 Desktop 2.0 模式 (Hooks + 429 冷却守卫)", value="install_desktop"))
            choices.append(Choice("⌨️  仅安装 CLI (agy) 模式 (Hooks + statusLine 主动监测)", value="install_cli"))
        elif rec == "desktop":
            choices.append(Choice("🖥️  安装 / 更新 agy-quota-schedule (推荐: Desktop 2.0 模式)", value="install_desktop"))
            choices.append(Choice("⚡ 安装双端模式 (Desktop 2.0 + CLI statusLine)", value="install_both"))
        elif rec == "cli":
            choices.append(Choice("⌨️  安装 / 更新 agy-quota-schedule (推荐: CLI agy 模式)", value="install_cli"))
            choices.append(Choice("⚡ 安装双端模式 (Desktop 2.0 + CLI statusLine)", value="install_both"))
        else:
            choices.append(Choice("📦 安装 agy-quota-schedule (未检测到宿主，按双端默认路径写入)", value="install_both"))
            choices.append(Choice("🖥️  仅按 Desktop 2.0 模式安装", value="install_desktop"))
            choices.append(Choice("⌨️  仅按 CLI (agy) 模式安装", value="install_cli"))

        if status.installed or status.cli_statusline_state == "configured_by_quota_gate":
            choices.append(Choice("🗑️  卸载 agy-quota-schedule", value="uninstall"))

        choices.extend(
            [
                Choice("📡 查看 QuotaGate 实时状态与冷却信息", value="qg_status"),
                Choice("🧹 重置 QuotaGate 卡住的会话/冷却状态", value="qg_reset"),
                Choice("📋 列出所有已安装的 Antigravity 插件", value="list_all"),
                Choice("↩ 返回主菜单", value="back"),
            ]
        )

        action = _ask(questionary.select("请选择插件操作:", choices=choices))
        if action in (None, "back"):
            return

        if action.startswith("install_"):
            target: Literal["both", "desktop", "cli"] = action.split("_", 1)[1]  # type: ignore[assignment]
            res = install_quota_schedule(env, target_mode=target)
            console.print(f"[green]✅ 安装/更新成功 -> {res.plugin_dir}[/green]")
            console.print(f"   模式: {res.target_mode} | Hooks: {res.hooks_path}")
            if res.cli_statusline_updated:
                console.print(f"   [green]已配置 CLI statusLine -> {env.cli_settings_path}[/green]")
            for w in res.warnings:
                console.print(f"   [yellow]⚠ {w}[/yellow]")
            console.print("[dim]提示: 请重启 Antigravity Desktop / agy CLI 使插件与 Hooks 生效。[/dim]")
            _pause()

        elif action == "uninstall":
            mode = _ask(
                questionary.select(
                    "选择卸载方式:",
                    choices=[
                        Choice("完整卸载（删除插件目录 + 移除 CLI statusLine）", value="full"),
                        Choice("完整卸载并清理配额缓存 (~/.cache/agy-quota-gate)", value="full_cache"),
                        Choice("仅移除 CLI statusLine 探针（保留 Desktop Hooks）", value="sl_only"),
                        Choice("↩ 取消", value="cancel"),
                    ],
                )
            )
            if mode in (None, "cancel"):
                continue
            if not _ask(questionary.confirm("确认执行卸载操作？", default=False)):
                continue
            res = uninstall_quota_schedule(
                env,
                remove_plugin_dir=(mode != "sl_only"),
                remove_cli_statusline=True,
                clear_cache=(mode == "full_cache"),
            )
            console.print(
                f"[green]✅ 卸载完成[/green] (插件目录={'已删' if res.removed_plugin_dir else '保留'}, "
                f"statusLine={'已移除' if res.removed_cli_statusline else '无变更'}, "
                f"缓存={'已清' if res.cleared_cache else '保留'})"
            )
            for w in res.warnings:
                console.print(f"   [yellow]⚠ {w}[/yellow]")
            _pause()

        elif action == "qg_status":
            try:
                report = run_quota_gate_action(env, "status")
                console.print_json(json.dumps(report, ensure_ascii=False))
            except Exception as exc:
                console.print(f"[red]获取 QuotaGate 状态失败: {exc}[/red]")
            _pause()

        elif action == "qg_reset":
            if _ask(questionary.confirm("确认清空 QuotaGate 缓存的会话与 429 冷却状态？", default=False)):
                try:
                    report = run_quota_gate_action(env, "reset")
                    console.print_json(json.dumps(report, ensure_ascii=False))
                except Exception as exc:
                    console.print(f"[red]重置失败: {exc}[/red]")
            _pause()

        elif action == "list_all":
            plugins = list_installed_plugins(env)
            if not plugins:
                console.print("[yellow]~/.gemini/config/plugins 下未发现已安装插件。[/yellow]")
            else:
                table = Table(title="已安装 Antigravity 插件", box=box.SIMPLE_HEAVY)
                table.add_column("目录", style="bold cyan")
                table.add_column("名称", style="green")
                table.add_column("版本")
                table.add_column("Skills")
                table.add_column("Hooks")
                table.add_column("MCP")
                for pl in plugins:
                    table.add_row(
                        pl.dir_name,
                        pl.name,
                        pl.version,
                        ", ".join(pl.skills) or "-",
                        "✓" if pl.has_hooks else "-",
                        ", ".join(pl.mcp_servers) or "-",
                    )
                console.print(table)
            _pause()


def _menu_skills(env: AntigravityEnv) -> None:
    while True:
        console.print()
        console.rule("[bold cyan]技能发现 (Skill Discovery)[/bold cyan]")
        action = _ask(
            questionary.select(
                "请选择技能操作:",
                choices=[
                    Choice("📚 扫描全部技能 (含系统内置 Built-in)", value="all"),
                    Choice("🧩 仅扫描用户与插件技能 (排除 Built-in)", value="user_only"),
                    Choice("🔎 关键字搜索技能", value="search"),
                    Choice("📁 扫描指定项目目录 (.agents/skills)", value="workspace"),
                    Choice("🩺 技能冲突与健康检查 (Doctor)", value="doctor"),
                    Choice("📥 从本地目录安装 Skill", value="install_local"),
                    Choice("↩ 返回主菜单", value="back"),
                ],
            )
        )
        if action in (None, "back"):
            return

        if action in ("all", "user_only"):
            skills = discover_skills(env, include_builtin=(action == "all"))
            _print_skills_table(skills, f"已发现 {len(skills)} 个 Skills")
            if skills and _ask(questionary.confirm("是否查看某个 Skill 的详情与 SKILL.md 内容？", default=False)):
                _inspect_skill_picker(skills)
            else:
                _pause()

        elif action == "search":
            query = _ask(questionary.text("输入搜索关键字 (名称 / 描述 / 来源):"))
            if not query:
                continue
            skills = search_skills(discover_skills(env, include_builtin=True), query)
            _print_skills_table(skills, f"搜索 '{query}' 命中 {len(skills)} 项")
            if skills and _ask(questionary.confirm("查看其中某个 Skill 的详情？", default=True)):
                _inspect_skill_picker(skills)
            else:
                _pause()

        elif action == "workspace":
            ws_raw = _ask(questionary.text("输入项目目录路径:", default=str(env.cwd)))
            if not ws_raw:
                continue
            ws_path = Path(ws_raw).expanduser()
            if not ws_path.is_dir():
                console.print(f"[red]目录不存在: {ws_path}[/red]")
                _pause()
                continue
            skills = [s for s in discover_skills(env, workspace_dir=ws_path, include_builtin=False) if s.scope == "workspace"]
            _print_skills_table(skills, f"项目级 Skills ({ws_path})")
            _inspect_skill_picker(skills) if skills else _pause()

        elif action == "doctor":
            skills = discover_skills(env, include_builtin=True)
            shadowed = [s for s in skills if s.shadowed_by]
            broken = [s for s in skills if s.issues]
            if not shadowed and not broken:
                console.print(f"[green]✅ 共检查 {len(skills)} 个 Skills，未发现 frontmatter 缺陷或同名覆盖冲突。[/green]")
            else:
                if broken:
                    console.print(f"[red]发现 {len(broken)} 个配置异常 Skill:[/red]")
                    for s in broken:
                        console.print(f"  • {s.name} ({s.skill_md_path}): {'; '.join(s.issues)}")
                if shadowed:
                    console.print(f"[yellow]发现 {len(shadowed)} 个被高优先级覆盖的同名 Skill:[/yellow]")
                    for s in shadowed:
                        console.print(
                            f"  • {rich_escape(s.name)} \\[{rich_escape(s.source_label)}] -> 被 {rich_escape(s.shadowed_by or '')} 覆盖"
                        )
            _pause()

        elif action == "install_local":
            src_raw = _ask(questionary.text("输入包含 SKILL.md 的本地目录路径:"))
            if not src_raw:
                continue
            dest_choice = _ask(
                questionary.select(
                    "安装到哪个作用域？",
                    choices=[
                        Choice(f"全局目录 ({env.global_skills_dir})", value=env.global_skills_dir),
                        Choice(f"当前项目 ({env.cwd / '.agents' / 'skills'})", value=env.cwd / ".agents" / "skills"),
                        Choice("↩ 取消", value=_CANCEL),
                    ],
                )
            )
            if _is_cancelled(dest_choice):
                continue
            try:
                dst = install_local_skill(Path(src_raw), dest_choice, overwrite=False)
                console.print(f"[green]✅ Skill 已安装至: {dst}[/green]")
            except FileExistsError:
                if _ask(questionary.confirm("目标目录已存在同名 Skill，是否覆盖？", default=False)):
                    dst = install_local_skill(Path(src_raw), dest_choice, overwrite=True)
                    console.print(f"[green]✅ Skill 已覆盖安装至: {dst}[/green]")
            except Exception as exc:
                console.print(f"[red]安装失败: {exc}[/red]")
            _pause()


def _print_profiles_table(profiles: list[AccountProfile], active_fp: str | None = None) -> None:
    if not profiles:
        console.print("[yellow]尚无已备份账户。请先在已登录状态下执行“备份当前账户”。[/yellow]")
        return
    table = Table(title="已备份 Antigravity 账户", box=box.SIMPLE_HEAVY)
    table.add_column("ID", style="dim", no_wrap=True)
    table.add_column("别名", style="bold cyan")
    table.add_column("邮箱 (脱敏)", style="green")
    table.add_column("认证方式")
    table.add_column("保护方式")
    table.add_column("状态")
    for p in profiles:
        is_cur = active_fp is not None and p.fingerprint == active_fp
        table.add_row(
            p.id,
            p.alias,
            mask_email(p.email),
            p.auth_method,
            p.storage_format,
            "[bold green]● 当前[/bold green]" if is_cur else "",
        )
    console.print(table)


def _interactive_backup(mgr: AccountManager) -> None:
    active = mgr.get_active_account()
    if not active:
        console.print("[yellow]当前系统凭据库中未检测到已登录账户，请先在 Desktop 2.0 或 agy CLI 完成登录。[/yellow]")
        _pause()
        return

    console.print(
        f"当前登录账户: [cyan]{mask_email(active.email)}[/cyan] "
        f"(auth={active.auth_method}, expiry={active.token_expiry or '未知'})"
    )

    overwrite_id: str | None = None
    default_alias = active.email or "primary"
    if active.matched_profile:
        mode = _ask(
            questionary.select(
                f"检测到与已备份账户 [{active.matched_profile.alias}] 匹配，如何处理？",
                choices=[
                    Choice(f"🔄 更新已有备份 ({active.matched_profile.alias})", value="update"),
                    Choice("➕ 另存为新的备份条目", value="new"),
                    Choice("↩ 取消", value="cancel"),
                ],
            )
        )
        if mode in (None, "cancel"):
            return
        if mode == "update":
            overwrite_id = active.matched_profile.id
            default_alias = active.matched_profile.alias

    alias = _ask(questionary.text("输入账户备注别名:", default=default_alias))
    if alias is None:
        return
    profile = mgr.backup_current_account(alias=alias, overwrite_id=overwrite_id)
    console.print(
        f"[green]✅ 备份完成: \\[{rich_escape(profile.alias)}] ({mask_email(profile.email)}) "
        f"-> {rich_escape(str(mgr.vault_dir / f'{profile.id}.bin'))} \\[{rich_escape(profile.storage_format)}][/green]"
    )
    _pause()


def _menu_accounts(env: AntigravityEnv, mgr: AccountManager) -> None:
    while True:
        console.print()
        console.rule("[bold cyan]账户备份与一键切换[/bold cyan]")
        active = mgr.get_active_account()
        profiles = mgr.list_profiles()
        _print_profiles_table(profiles, active.fingerprint if active else None)

        action = _ask(
            questionary.select(
                "请选择账户操作:",
                choices=[
                    Choice("⚡ 一键切换账户", value="switch"),
                    Choice("💾 备份 / 同步当前登录账户", value="backup"),
                    Choice("🔍 查看当前登录账户详情", value="current"),
                    Choice("➕ 清除当前登录 (准备登录新账户)", value="clear_login"),
                    Choice("✏️  重命名已备份账户", value="rename"),
                    Choice("🗑️  删除已备份账户", value="delete"),
                    Choice("↩ 返回主菜单", value="back"),
                ],
            )
        )
        if action in (None, "back"):
            return

        if action == "backup":
            _interactive_backup(mgr)

        elif action == "current":
            if not active:
                console.print("[yellow]当前未检测到已登录的 Antigravity 账户。[/yellow]")
            else:
                lines = [
                    f"[bold]邮箱:[/bold] {mask_email(active.email)}",
                    f"[bold]认证类型:[/bold] {active.auth_method}",
                    f"[bold]Writer ID:[/bold] {active.writer_id or '-'}",
                    f"[bold]Token 过期时间:[/bold] {active.token_expiry or '-'}",
                    f"[bold]包含 Refresh Token:[/bold] {'是' if active.has_refresh_token else '否'}",
                    f"[bold]Desktop Scope 文件:[/bold] {'存在' if active.has_scope else '无'}",
                    f"[bold]指纹:[/bold] {active.fingerprint}",
                    f"[bold]本地备份状态:[/bold] {active.matched_profile.alias if active.matched_profile else '未备份'}"
                    + (" (令牌已更新，建议同步备份)" if active.token_changed_since_backup else ""),
                ]
                console.print(Panel("\n".join(lines), title="当前 Antigravity 账户", border_style="green"))
            _pause()

        elif action == "switch":
            if not profiles:
                console.print("[yellow]暂无可切换的备份，请先备份当前账户。[/yellow]")
                _pause()
                continue

            if active and (active.matched_profile is None or active.token_changed_since_backup):
                msg = (
                    "当前登录账户尚未备份，切换前是否先自动备份？"
                    if active.matched_profile is None
                    else f"当前账户 ({active.matched_profile.alias}) 令牌较本地备份有更新，切换前是否先同步备份？"
                )
                if _ask(questionary.confirm(msg, default=True)):
                    if active.matched_profile is not None:
                        mgr.backup_current_account(overwrite_id=active.matched_profile.id)
                    else:
                        mgr.backup_current_account(alias=active.email or None)
                    profiles = mgr.list_profiles()
                    console.print("[green]✅ 已先自动备份当前账户。[/green]")

            choices = [
                Choice(
                    f"{p.alias} ({mask_email(p.email)})"
                    + (" [当前]" if active and p.fingerprint == active.fingerprint else ""),
                    value=p,
                )
                for p in profiles
            ]
            choices.append(Choice("↩ 取消", value=_CANCEL))
            target = _ask(questionary.select("选择要切换到的目标账户:", choices=choices))
            if _is_cancelled(target):
                continue

            clear_cache = _ask(questionary.confirm("切换后清理旧账户的配额/429 缓存？", default=True))
            if clear_cache is None:
                continue

            res = mgr.switch_account(target.id, clear_quota_cache=bool(clear_cache))
            console.print(
                f"[green]✅ 已切换凭据至: \\[{rich_escape(res.profile.alias)}] ({mask_email(res.profile.email)})[/green]\n"
                f"   Desktop Scope={'已还原' if res.restored_scope else '跳过'} | "
                f"配额缓存={'已清理' if res.cleared_quota_cache else '未变动'}"
            )

            # Re-check live running status of Desktop 2.0
            live_env = detect_environment(cwd=env.cwd, python_cmd=env.python_cmd)
            if live_env.desktop_running:
                restart_choice = _ask(
                    questionary.select(
                        "检测到 Antigravity Desktop 2.0 正在运行，如何应用新账户？",
                        choices=[
                            Choice("🛡️ 仅切换凭据，稍后我手动重启 Desktop 2.0 (推荐)", value="manual"),
                            Choice("🔄 立即重启 Antigravity Desktop 2.0 使其生效", value="restart"),
                        ],
                    )
                )
                if restart_choice == "restart":
                    ok, msg = restart_desktop_app(live_env)
                    console.print(f"[{'green' if ok else 'yellow'}]{msg}[/]")
            else:
                console.print("[dim]提示: 重新打开 Antigravity Desktop / agy CLI 即可使用新账户。[/dim]")
            _pause()

        elif action == "clear_login":
            if active and (active.matched_profile is None or active.token_changed_since_backup):
                if not _ask(
                    questionary.confirm(
                        "⚠ 当前账户尚未备份（或令牌已更新），清除登录将丢失当前令牌！确认继续？",
                        default=False,
                    )
                ):
                    continue
            elif not _ask(questionary.confirm("确认清除当前系统中的 Antigravity 登录凭据？", default=False)):
                continue

            clear_scope_ans = _ask(questionary.confirm("是否同时清除 Desktop credential-user-scope？", default=False))
            if clear_scope_ans is None:
                continue
            removed = mgr.clear_active_login(clear_scope=bool(clear_scope_ans))
            console.print(
                f"[green]✅ {'已清除当前登录凭据' if removed else '当前本就无登录凭据'}[/green]\n"
                "下一步: 打开 Antigravity Desktop 2.0 或运行 `agy` 登录新账户，随后返回本工具备份即可实现双号/多号一键切换。"
            )
            _pause()

        elif action == "rename":
            if not profiles:
                _pause()
                continue
            picked = _ask(
                questionary.select(
                    "选择要重命名的账户:",
                    choices=[Choice(f"{p.alias} ({mask_email(p.email)})", value=p) for p in profiles]
                    + [Choice("↩ 取消", value=_CANCEL)],
                )
            )
            if _is_cancelled(picked):
                continue
            new_alias = _ask(questionary.text("输入新的别名:", default=picked.alias))
            if new_alias:
                updated = mgr.rename_profile(picked.id, new_alias)
                console.print(f"[green]✅ 已重命名为: {updated.alias}[/green]")
            _pause()

        elif action == "delete":
            if not profiles:
                _pause()
                continue
            picked = _ask(
                questionary.select(
                    "选择要删除的备份:",
                    choices=[Choice(f"{p.alias} ({mask_email(p.email)})", value=p) for p in profiles]
                    + [Choice("↩ 取消", value=_CANCEL)],
                )
            )
            if _is_cancelled(picked):
                continue
            if _ask(questionary.confirm(f"确认永久删除本地备份 [{picked.alias}]？", default=False)):
                mgr.delete_profile(picked.id)
                console.print(f"[green]✅ 已删除备份 \\[{rich_escape(picked.alias)}][/green]")
            _pause()


def _menu_diagnostics(env: AntigravityEnv, mgr: AccountManager) -> None:
    console.print()
    console.rule("[bold cyan]环境诊断与配额状态[/bold cyan]")
    _render_dashboard(env, mgr)
    try:
        report = run_quota_gate_action(env, "status")
        console.print(Panel(json.dumps(report, ensure_ascii=False, indent=2), title="QuotaGate 状态", border_style="cyan"))
    except Exception as exc:
        console.print(f"[yellow]QuotaGate 状态检查异常: {exc}[/yellow]")
    _pause()


def run_interactive() -> int:
    """Launch the interactive questionary menu loop."""
    while True:
        env = detect_environment()
        mgr = AccountManager(env)
        console.print()
        _render_dashboard(env, mgr)

        choice = _ask(
            questionary.select(
                "请选择功能模块:",
                choices=[
                    Choice("🔌 插件管理 (quota-schedule 安装 / 卸载 / 状态)", value="plugin"),
                    Choice("🧭 技能发现 (扫描 / 搜索 / 预览 / 健康检查 / 导入)", value="skills"),
                    Choice("👤 账户管理 (备份 / 一键切换 / 新增登录 / 管理)", value="account"),
                    Choice("📊 环境诊断与配额状态", value="diag"),
                    Choice("🚪 退出", value="exit"),
                ],
            )
        )
        if choice in (None, "exit"):
            console.print("[dim]再见！[/dim]")
            return 0
        if choice == "plugin":
            _menu_plugins(env)
        elif choice == "skills":
            _menu_skills(env)
        elif choice == "account":
            _menu_accounts(env, mgr)
        elif choice == "diag":
            _menu_diagnostics(env, mgr)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kagy-toolbox",
        description="Interactive Antigravity toolbox (Desktop 2.0 & CLI): plugin manager, skill discovery, and account switcher.",
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("status", help="Show environment, plugin, and active account summary")

    p_plugin = sub.add_parser("plugin", help="Manage agy-quota-schedule and installed plugins")
    p_plugin_sub = p_plugin.add_subparsers(dest="plugin_cmd", required=True)
    p_plugin_sub.add_parser("status", help="Inspect agy-quota-schedule install status")
    p_install = p_plugin_sub.add_parser("install", help="Install or update agy-quota-schedule")
    p_install.add_argument("--target", choices=["auto", "both", "desktop", "cli"], default="auto")
    p_install.add_argument("--overwrite-statusline", action="store_true")
    p_uninstall = p_plugin_sub.add_parser("uninstall", help="Uninstall agy-quota-schedule")
    p_uninstall.add_argument("--keep-plugin", action="store_true")
    p_uninstall.add_argument("--keep-statusline", action="store_true")
    p_uninstall.add_argument("--clear-cache", action="store_true")
    p_plugin_sub.add_parser("list", help="List all installed Antigravity plugins")

    p_skills = sub.add_parser("skills", help="Discover and validate Antigravity skills")
    p_skills_sub = p_skills.add_subparsers(dest="skills_cmd", required=True)
    for name in ("list", "doctor"):
        sp = p_skills_sub.add_parser(name, help=f"{name} discovered skills")
        sp.add_argument("--no-builtin", action="store_true")
        sp.add_argument("--workspace", type=Path, default=None)
    p_search = p_skills_sub.add_parser("search", help="Search discovered skills by keyword")
    p_search.add_argument("query")
    p_search.add_argument("--no-builtin", action="store_true")
    p_search.add_argument("--workspace", type=Path, default=None)

    p_acc = sub.add_parser("account", help="Backup and switch Antigravity accounts")
    p_acc_sub = p_acc.add_subparsers(dest="account_cmd", required=True)
    p_acc_sub.add_parser("current", help="Show active account metadata (tokens redacted)")
    p_acc_sub.add_parser("list", help="List backed-up account profiles")
    p_backup = p_acc_sub.add_parser("backup", help="Backup currently signed-in account")
    p_backup.add_argument("--alias", default=None)
    p_backup.add_argument("--update", action="store_true", help="Update existing backup if same email")
    p_switch = p_acc_sub.add_parser("switch", help="Switch active account by ID, alias, or email")
    p_switch.add_argument("identifier")
    p_switch.add_argument("--keep-quota-cache", action="store_true")

    return parser


def _handle_cli_subcommand(args: argparse.Namespace) -> int:
    env = detect_environment()
    mgr = AccountManager(env)

    if args.command == "status":
        _render_dashboard(env, mgr)
        return 0

    if args.command == "plugin":
        if args.plugin_cmd == "status":
            st = get_plugin_status(env)
            console.print_json(
                json.dumps(
                    {
                        "plugin_dir": str(st.plugin_dir),
                        "installed": st.installed,
                        "version": st.version,
                        "target_mode": st.target_mode,
                        "cli_statusline_state": st.cli_statusline_state,
                        "desktop_installed": env.desktop_installed,
                        "cli_installed": env.cli_installed,
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        if args.plugin_cmd == "install":
            target = _resolve_auto_target(env) if args.target == "auto" else args.target
            res = install_quota_schedule(
                env, target_mode=target, overwrite_custom_statusline=args.overwrite_statusline
            )
            console.print(f"[green]✅ 已安装 {PLUGIN_NAME} ({res.target_mode}) -> {res.plugin_dir}[/green]")
            for w in res.warnings:
                console.print(f"[yellow]⚠ {w}[/yellow]")
            return 0
        if args.plugin_cmd == "uninstall":
            res = uninstall_quota_schedule(
                env,
                remove_plugin_dir=not args.keep_plugin,
                remove_cli_statusline=not args.keep_statusline,
                clear_cache=args.clear_cache,
            )
            console.print(
                f"[green]✅ 卸载完成[/green] (plugin_dir={res.removed_plugin_dir}, "
                f"statusline={res.removed_cli_statusline}, cache={res.cleared_cache})"
            )
            return 0
        if args.plugin_cmd == "list":
            for pl in list_installed_plugins(env):
                console.print(f"{pl.dir_name}\tv{pl.version}\tskills={','.join(pl.skills) or '-'}\thooks={pl.has_hooks}")
            return 0

    if args.command == "skills":
        include_builtin = not getattr(args, "no_builtin", False)
        skills = discover_skills(env, workspace_dir=args.workspace, include_builtin=include_builtin)
        if args.skills_cmd == "list":
            _print_skills_table(skills, f"已发现 {len(skills)} 个 Skills")
            return 0
        if args.skills_cmd == "search":
            hits = search_skills(skills, args.query)
            _print_skills_table(hits, f"搜索 '{args.query}' 命中 {len(hits)} 项")
            return 0
        if args.skills_cmd == "doctor":
            broken = [s for s in skills if s.issues]
            shadowed = [s for s in skills if s.shadowed_by]
            console.print(f"扫描 {len(skills)} 个 Skills: 异常={len(broken)}, 被覆盖={len(shadowed)}")
            for s in broken:
                console.print(f"[red]ISSUE[/red] {s.name} ({s.skill_md_path}): {'; '.join(s.issues)}")
            for s in shadowed:
                console.print(
                    f"[yellow]SHADOW[/yellow] {rich_escape(s.name)} \\[{rich_escape(s.source_label)}] <- {rich_escape(s.shadowed_by or '')}"
                )
            return 1 if broken else 0

    if args.command == "account":
        if args.account_cmd == "current":
            active = mgr.get_active_account()
            if not active:
                console.print("[yellow]当前未检测到已登录的 Antigravity 账户。[/yellow]")
                return 1
            console.print_json(
                json.dumps(
                    {
                        "email": mask_email(active.email),
                        "auth_method": active.auth_method,
                        "writer_id": active.writer_id,
                        "token_expiry": active.token_expiry,
                        "has_refresh_token": active.has_refresh_token,
                        "has_scope": active.has_scope,
                        "matched_alias": active.matched_profile.alias if active.matched_profile else None,
                        "token_changed_since_backup": active.token_changed_since_backup,
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        if args.account_cmd == "list":
            active = mgr.get_active_account()
            _print_profiles_table(mgr.list_profiles(), active.fingerprint if active else None)
            return 0
        if args.account_cmd == "backup":
            active = mgr.get_active_account()
            if not active:
                console.print("[red]未检测到已登录账户，无法备份。[/red]")
                return 1
            overwrite_id = active.matched_profile.id if (args.update and active.matched_profile) else None
            p = mgr.backup_current_account(alias=args.alias, overwrite_id=overwrite_id)
            console.print(f"[green]✅ 已备份账户 \\[{rich_escape(p.alias)}] ({mask_email(p.email)}) id={p.id}[/green]")
            return 0
        if args.account_cmd == "switch":
            res = mgr.switch_account(args.identifier, clear_quota_cache=not args.keep_quota_cache)
            console.print(
                f"[green]✅ 已切换至 \\[{rich_escape(res.profile.alias)}] ({mask_email(res.profile.email)})[/green]"
            )
            return 0

    return 1


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for `kagy-toolbox` and `main.py`."""
    _configure_stdio_utf8()
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        return run_interactive()
    return _handle_cli_subcommand(args)


if __name__ == "__main__":
    raise SystemExit(main())
