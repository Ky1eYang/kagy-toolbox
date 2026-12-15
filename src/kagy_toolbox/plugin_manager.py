"""Install, uninstall, and inspect Antigravity plugins (focusing on agy-quota-schedule)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from kagy_toolbox import __version__
from kagy_toolbox.env_detect import (
    AntigravityEnv,
    atomic_write_json,
    load_json,
    to_space_free_path,
)

PLUGIN_NAME = "agy-quota-schedule"
BUNDLED_PLUGIN_DIR = Path(__file__).resolve().parent / "plugins" / PLUGIN_NAME
INSTALL_META_FILE = ".kagy-install.json"

HOOK_MATCHER_PRE_TOOL = (
    "schedule|run_command|edit_file|write_file|invoke_subagent|run_workflow|"
    "mcp_.*apply_edits|mcp_.*run_checks"
)


@dataclass(frozen=True)
class PluginInstallStatus:
    """Installation status of agy-quota-schedule across Desktop 2.0 and CLI."""

    plugin_dir: Path
    installed: bool
    version: str | None
    has_hooks: bool
    has_script: bool
    target_mode: str | None
    cli_statusline_state: Literal["configured_by_quota_gate", "custom_conflict", "not_configured"]
    cli_statusline_command: str | None
    cache_exists: bool


@dataclass(frozen=True)
class InstallResult:
    """Result summary after installing agy-quota-schedule."""

    plugin_dir: Path
    target_mode: str
    python_cmd: str
    hooks_path: Path
    cli_statusline_updated: bool
    cli_statusline_conflict_cmd: str | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class UninstallResult:
    """Result summary after uninstalling agy-quota-schedule."""

    removed_plugin_dir: bool
    removed_cli_statusline: bool
    cleared_cache: bool
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class InstalledPluginInfo:
    """Metadata summary of any plugin discovered under ~/.gemini/config/plugins."""

    dir_name: str
    name: str
    version: str
    description: str
    path: Path
    skills: list[str]
    rules: list[str]
    has_hooks: bool
    mcp_servers: list[str]


def _format_cmd_arg(value: str) -> str:
    return f'"{value}"' if any(ch.isspace() for ch in value) else value


def _build_hooks_payload(python_cmd: str) -> dict[str, Any]:
    return {
        PLUGIN_NAME: {
            "enabled": True,
            "PreInvocation": [
                {
                    "type": "command",
                    "command": f"{python_cmd} scripts/quota_gate.py pre-invocation",
                    "timeout": 5,
                }
            ],
            "PreToolUse": [
                {
                    "matcher": HOOK_MATCHER_PRE_TOOL,
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"{python_cmd} scripts/quota_gate.py pre-tool-use",
                            "timeout": 5,
                        }
                    ],
                }
            ],
            "PostToolUse": [
                {
                    "matcher": "schedule",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"{python_cmd} scripts/quota_gate.py post-tool-use",
                            "timeout": 5,
                        }
                    ],
                }
            ],
            "Stop": [
                {
                    "type": "command",
                    "command": f"{python_cmd} scripts/quota_gate.py stop",
                    "timeout": 5,
                }
            ],
        }
    }


def _classify_statusline(settings_path: Path) -> tuple[Literal["configured_by_quota_gate", "custom_conflict", "not_configured"], str | None]:
    cfg = load_json(settings_path)
    sl = cfg.get("statusLine")
    if not isinstance(sl, dict) or not sl.get("command"):
        return "not_configured", None
    cmd = str(sl.get("command"))
    if "quota_gate.py" in cmd:
        return "configured_by_quota_gate", cmd
    return "custom_conflict", cmd


def get_plugin_status(env: AntigravityEnv) -> PluginInstallStatus:
    """Inspect current agy-quota-schedule installation state."""
    plugin_dir = env.plugins_dir / PLUGIN_NAME
    manifest = load_json(plugin_dir / "plugin.json")
    meta = load_json(plugin_dir / INSTALL_META_FILE)
    sl_state, sl_cmd = _classify_statusline(env.cli_settings_path)

    installed = (plugin_dir / "plugin.json").exists()
    target_mode = meta.get("target_mode")
    if installed and not target_mode:
        target_mode = "both" if sl_state == "configured_by_quota_gate" else "desktop"

    return PluginInstallStatus(
        plugin_dir=plugin_dir,
        installed=installed,
        version=manifest.get("version"),
        has_hooks=(plugin_dir / "hooks.json").exists(),
        has_script=(plugin_dir / "scripts" / "quota_gate.py").exists(),
        target_mode=target_mode,
        cli_statusline_state=sl_state,
        cli_statusline_command=sl_cmd,
        cache_exists=env.quota_cache_dir.exists(),
    )


def install_quota_schedule(
    env: AntigravityEnv,
    target_mode: Literal["both", "desktop", "cli"] = "both",
    *,
    overwrite_custom_statusline: bool = False,
) -> InstallResult:
    """Install agy-quota-schedule plugin and configure hooks / CLI statusLine."""
    if not BUNDLED_PLUGIN_DIR.is_dir():
        raise FileNotFoundError(f"Bundled plugin directory not found: {BUNDLED_PLUGIN_DIR}")

    plugin_dir = env.plugins_dir / PLUGIN_NAME
    plugin_dir.mkdir(parents=True, exist_ok=True)

    for item_name in ("plugin.json", "README.md", "scripts", "skills"):
        src = BUNDLED_PLUGIN_DIR / item_name
        dst = plugin_dir / item_name
        if not src.exists():
            continue
        if src.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

    script_path = plugin_dir / "scripts" / "quota_gate.py"
    if env.os_name != "windows" and script_path.exists():
        os.chmod(script_path, 0o755)

    hooks_path = plugin_dir / "hooks.json"
    atomic_write_json(hooks_path, _build_hooks_payload(env.python_cmd))

    warnings: list[str] = []
    cli_updated = False
    conflict_cmd: str | None = None

    if target_mode in ("both", "cli"):
        if env.os_name == "windows":
            safe_script = to_space_free_path(script_path)
            if any(ch.isspace() for ch in safe_script):
                warnings.append(
                    f"路径包含空格且无法转换为 8.3 短路径 ({safe_script})，CLI statusLine 可能无法启动。"
                )
            status_cmd = f"{env.python_cmd} {safe_script} statusline"
        else:
            status_cmd = f"{env.python_cmd} {_format_cmd_arg(str(script_path))} statusline"

        sl_state, existing_cmd = _classify_statusline(env.cli_settings_path)
        if sl_state == "custom_conflict" and not overwrite_custom_statusline:
            conflict_cmd = existing_cmd
            warnings.append(
                f"检测到已有自定义 statusLine ({existing_cmd})，已保留原配置未覆盖。"
            )
        else:
            cfg = load_json(env.cli_settings_path)
            cfg["statusLine"] = {
                "type": "command",
                "command": status_cmd,
                "enabled": True,
                "stack_with_default": True,
            }
            atomic_write_json(env.cli_settings_path, cfg)
            cli_updated = True

    atomic_write_json(
        plugin_dir / INSTALL_META_FILE,
        {
            "installed_by": "kagy-toolbox",
            "toolbox_version": __version__,
            "target_mode": target_mode,
            "python_cmd": env.python_cmd,
            "installed_at": datetime.now(timezone.utc).isoformat(),
        },
    )

    return InstallResult(
        plugin_dir=plugin_dir,
        target_mode=target_mode,
        python_cmd=env.python_cmd,
        hooks_path=hooks_path,
        cli_statusline_updated=cli_updated,
        cli_statusline_conflict_cmd=conflict_cmd,
        warnings=warnings,
    )


def uninstall_quota_schedule(
    env: AntigravityEnv,
    *,
    remove_plugin_dir: bool = True,
    remove_cli_statusline: bool = True,
    clear_cache: bool = False,
) -> UninstallResult:
    """Uninstall agy-quota-schedule plugin and/or its CLI statusLine probe."""
    plugin_dir = env.plugins_dir / PLUGIN_NAME
    removed_dir = False
    removed_sl = False
    cleared_cache = False
    warnings: list[str] = []

    if remove_plugin_dir and plugin_dir.exists():
        shutil.rmtree(plugin_dir)
        removed_dir = True

    if remove_cli_statusline and env.cli_settings_path.exists():
        sl_state, existing_cmd = _classify_statusline(env.cli_settings_path)
        if sl_state == "configured_by_quota_gate":
            cfg = load_json(env.cli_settings_path)
            cfg.pop("statusLine", None)
            atomic_write_json(env.cli_settings_path, cfg)
            removed_sl = True
        elif sl_state == "custom_conflict":
            warnings.append(f"CLI settings.json 中的 statusLine 为自定义配置 ({existing_cmd})，已跳过移除。")

    if clear_cache and env.quota_cache_dir.exists():
        shutil.rmtree(env.quota_cache_dir)
        cleared_cache = True

    return UninstallResult(
        removed_plugin_dir=removed_dir,
        removed_cli_statusline=removed_sl,
        cleared_cache=cleared_cache,
        warnings=warnings,
    )


def run_quota_gate_action(
    env: AntigravityEnv,
    action: Literal["status", "reset"],
    *,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Run quota_gate.py status or reset against the current environment."""
    installed_script = env.plugins_dir / PLUGIN_NAME / "scripts" / "quota_gate.py"
    script_path = installed_script if installed_script.exists() else (BUNDLED_PLUGIN_DIR / "scripts" / "quota_gate.py")

    cmd = [sys.executable, str(script_path), action]
    if action == "reset" and conversation_id:
        cmd.extend(["--conversation-id", conversation_id])

    proc_env = os.environ.copy()
    proc_env["AGY_QUOTA_CACHE_DIR"] = str(env.quota_cache_dir)
    if env.desktop_ls_log_path.exists():
        proc_env.setdefault("AGY_QUOTA_LS_LOG_PATH", str(env.desktop_ls_log_path))

    proc = subprocess.run(cmd, capture_output=True, text=True, env=proc_env, timeout=10)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"quota_gate.py exited with {proc.returncode}")
    return json.loads(proc.stdout)


def list_installed_plugins(env: AntigravityEnv) -> list[InstalledPluginInfo]:
    """List all plugins discovered under ~/.gemini/config/plugins."""
    if not env.plugins_dir.is_dir():
        return []

    results: list[InstalledPluginInfo] = []
    for entry in sorted(env.plugins_dir.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir():
            continue
        manifest_path = entry / "plugin.json"
        if not manifest_path.exists():
            continue
        manifest = load_json(manifest_path)

        skills = sorted(
            p.parent.name for p in (entry / "skills").glob("*/SKILL.md")
        ) if (entry / "skills").is_dir() else []
        rules = sorted(
            p.name for p in (entry / "rules").iterdir() if p.is_file()
        ) if (entry / "rules").is_dir() else []
        mcp_cfg = load_json(entry / "mcp_config.json")
        mcp_servers = sorted((mcp_cfg.get("mcpServers") or {}).keys()) if isinstance(mcp_cfg.get("mcpServers"), dict) else []

        results.append(
            InstalledPluginInfo(
                dir_name=entry.name,
                name=str(manifest.get("name") or entry.name),
                version=str(manifest.get("version") or "-"),
                description=str(manifest.get("description") or ""),
                path=entry,
                skills=skills,
                rules=rules,
                has_hooks=(entry / "hooks.json").exists(),
                mcp_servers=mcp_servers,
            )
        )
    return results
