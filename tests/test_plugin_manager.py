"""Unit tests for kagy_toolbox.plugin_manager."""

from __future__ import annotations

import json
from pathlib import Path

from kagy_toolbox.env_detect import AntigravityEnv, detect_environment
from kagy_toolbox.plugin_manager import (
    PLUGIN_NAME,
    get_plugin_status,
    install_quota_schedule,
    list_installed_plugins,
    uninstall_quota_schedule,
)


def _make_env(tmp_path: Path, *, desktop: bool = True, cli: bool = True) -> AntigravityEnv:
    home = tmp_path / "home"
    appdata = tmp_path / "roaming"
    localappdata = tmp_path / "local"
    if desktop:
        exe = localappdata / "Programs" / "antigravity" / "Antigravity.exe"
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"")
    if cli:
        agy = localappdata / "agy" / "bin" / "agy.exe"
        agy.parent.mkdir(parents=True, exist_ok=True)
        agy.write_bytes(b"")
    return detect_environment(
        os_name="windows",
        home_dir=home,
        appdata_dir=appdata,
        localappdata_dir=localappdata,
        cwd=tmp_path,
        check_running=False,
        python_cmd="python",
    )


def test_install_desktop_only_does_not_create_cli_settings(tmp_path: Path) -> None:
    env = _make_env(tmp_path, desktop=True, cli=False)
    res = install_quota_schedule(env, target_mode="desktop")

    assert res.plugin_dir.is_dir()
    assert (res.plugin_dir / "plugin.json").is_file()
    assert (res.plugin_dir / "hooks.json").is_file()
    assert (res.plugin_dir / "scripts" / "quota_gate.py").is_file()
    assert (res.plugin_dir / "skills" / "quota-status" / "SKILL.md").is_file()
    assert res.cli_statusline_updated is False
    assert not env.cli_settings_path.exists()

    st = get_plugin_status(env)
    assert st.installed is True
    assert st.target_mode == "desktop"
    assert st.cli_statusline_state == "not_configured"


def test_install_cli_and_preserve_custom_statusline(tmp_path: Path) -> None:
    env = _make_env(tmp_path, desktop=False, cli=True)
    env.cli_settings_path.parent.mkdir(parents=True, exist_ok=True)
    env.cli_settings_path.write_text(
        json.dumps({"statusLine": {"type": "command", "command": "my-custom-bar"}}),
        encoding="utf-8",
    )

    res = install_quota_schedule(env, target_mode="cli", overwrite_custom_statusline=False)
    assert res.cli_statusline_updated is False
    assert res.cli_statusline_conflict_cmd == "my-custom-bar"
    assert res.warnings

    cfg = json.loads(env.cli_settings_path.read_text(encoding="utf-8"))
    assert cfg["statusLine"]["command"] == "my-custom-bar"

    # Uninstalling must NOT delete user's custom statusLine
    unres = uninstall_quota_schedule(env, remove_plugin_dir=True, remove_cli_statusline=True)
    assert unres.removed_plugin_dir is True
    assert unres.removed_cli_statusline is False
    cfg_after = json.loads(env.cli_settings_path.read_text(encoding="utf-8"))
    assert cfg_after["statusLine"]["command"] == "my-custom-bar"


def test_install_both_and_full_uninstall(tmp_path: Path) -> None:
    env = _make_env(tmp_path, desktop=True, cli=True)
    env.quota_cache_dir.mkdir(parents=True, exist_ok=True)
    (env.quota_cache_dir / "quota_snapshot.json").write_text("{}", encoding="utf-8")

    res = install_quota_schedule(env, target_mode="both")
    assert res.cli_statusline_updated is True
    cfg = json.loads(env.cli_settings_path.read_text(encoding="utf-8"))
    assert "quota_gate.py" in cfg["statusLine"]["command"]

    plugins = list_installed_plugins(env)
    assert [p.dir_name for p in plugins] == [PLUGIN_NAME]
    assert plugins[0].skills == ["quota-status"]
    assert plugins[0].has_hooks is True

    unres = uninstall_quota_schedule(env, remove_plugin_dir=True, remove_cli_statusline=True, clear_cache=True)
    assert unres.removed_plugin_dir is True
    assert unres.removed_cli_statusline is True
    assert unres.cleared_cache is True
    assert not (env.plugins_dir / PLUGIN_NAME).exists()
    assert not env.quota_cache_dir.exists()
    cfg_after = json.loads(env.cli_settings_path.read_text(encoding="utf-8"))
    assert "statusLine" not in cfg_after
