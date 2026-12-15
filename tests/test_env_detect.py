"""Unit tests for kagy_toolbox.env_detect."""

from __future__ import annotations

from pathlib import Path

from kagy_toolbox.env_detect import detect_environment, to_space_free_path


def test_detect_desktop_only_windows(tmp_path: Path) -> None:
    home = tmp_path / "home"
    appdata = tmp_path / "roaming"
    localappdata = tmp_path / "local"
    desktop_exe = localappdata / "Programs" / "antigravity" / "Antigravity.exe"
    desktop_exe.parent.mkdir(parents=True)
    desktop_exe.write_bytes(b"")

    env = detect_environment(
        os_name="windows",
        home_dir=home,
        appdata_dir=appdata,
        localappdata_dir=localappdata,
        cwd=tmp_path,
        check_running=False,
        python_cmd="python",
    )

    assert env.desktop_installed is True
    assert env.desktop_exe == desktop_exe
    assert env.cli_installed is False
    assert env.recommended_install_target == "desktop"


def test_detect_cli_only_windows(tmp_path: Path) -> None:
    home = tmp_path / "home"
    appdata = tmp_path / "roaming"
    localappdata = tmp_path / "local"
    cli_exe = localappdata / "agy" / "bin" / "agy.exe"
    cli_exe.parent.mkdir(parents=True)
    cli_exe.write_bytes(b"")

    env = detect_environment(
        os_name="windows",
        home_dir=home,
        appdata_dir=appdata,
        localappdata_dir=localappdata,
        cwd=tmp_path,
        check_running=False,
        python_cmd="python",
    )

    assert env.desktop_installed is False
    assert env.cli_installed is True
    assert env.cli_exe == cli_exe
    assert env.recommended_install_target == "cli"


def test_detect_both_and_none_macos(tmp_path: Path) -> None:
    home = tmp_path / "home"
    appdata = tmp_path / "app_support"
    localappdata = tmp_path / "caches"

    none_env = detect_environment(
        os_name="macos",
        home_dir=home,
        appdata_dir=appdata,
        localappdata_dir=localappdata,
        cwd=tmp_path,
        check_running=False,
        python_cmd="python3",
    )
    assert none_env.desktop_installed is False
    assert none_env.cli_installed is False
    assert none_env.recommended_install_target == "none"

    (home / "Applications" / "Antigravity.app").mkdir(parents=True)
    agy_bin = home / ".local" / "bin" / "agy"
    agy_bin.parent.mkdir(parents=True)
    agy_bin.write_text("#!/bin/sh\n", encoding="utf-8")

    both_env = detect_environment(
        os_name="macos",
        home_dir=home,
        appdata_dir=appdata,
        localappdata_dir=localappdata,
        cwd=tmp_path,
        check_running=False,
        python_cmd="python3",
    )
    assert both_env.desktop_installed is True
    assert both_env.cli_installed is True
    assert both_env.recommended_install_target == "both"


def test_to_space_free_path_without_spaces(tmp_path: Path) -> None:
    p = tmp_path / "no_spaces.py"
    assert to_space_free_path(p) == str(p)
