"""Environment detection and shared filesystem helpers for Antigravity Desktop 2.0 & CLI."""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def detect_os_name(platform_str: str | None = None) -> str:
    """Normalize platform string into 'windows', 'macos', or 'linux'."""
    plat = platform_str or sys.platform
    if plat.startswith("win"):
        return "windows"
    if plat == "darwin":
        return "macos"
    return "linux"


def load_json(path: Path) -> dict[str, Any]:
    """Read a JSON object from disk, returning {} if missing or invalid."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def atomic_write_bytes(path: Path, data: bytes, mode: int | None = None) -> None:
    """Atomically write raw bytes to target path using a sibling temp file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=".bin")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if mode is not None and sys.platform != "win32":
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: dict[str, Any], mode: int | None = None) -> None:
    """Atomically write UTF-8 (no BOM) formatted JSON to disk."""
    encoded = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    atomic_write_bytes(path, encoded, mode=mode)


def to_space_free_path(path: Path) -> str:
    """Return a path without spaces on Windows (via 8.3 short path) when possible."""
    raw = str(path)
    if sys.platform != "win32" or not any(ch.isspace() for ch in raw):
        return raw
    try:
        buf_len = 1024
        buf = ctypes.create_unicode_buffer(buf_len)
        res = ctypes.windll.kernel32.GetShortPathNameW(raw, buf, buf_len)
        if 0 < res < buf_len and buf.value:
            return buf.value
    except Exception:
        pass
    return raw


def _is_venv_executable(exe_path: str) -> bool:
    venv = os.environ.get("VIRTUAL_ENV")
    if not venv:
        return ".venv" in Path(exe_path).parts
    try:
        return Path(exe_path).resolve().is_relative_to(Path(venv).resolve())
    except Exception:
        return False


def _probe_python3(cmd: list[str]) -> bool:
    try:
        proc = subprocess.run(
            [*cmd, "-c", "import sys; print(sys.version_info.major)"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        return proc.returncode == 0 and proc.stdout.strip() == "3"
    except Exception:
        return False


def resolve_system_python() -> str:
    """Find a system Python 3 command suitable for Antigravity hooks/statusLine."""
    candidates: list[tuple[str, list[str]]] = []
    for name in ("python", "python3"):
        found = shutil.which(name)
        if found and not _is_venv_executable(found):
            candidates.append((name, [found]))
    if sys.platform == "win32" and shutil.which("py"):
        candidates.append(("py -3", ["py", "-3"]))

    for label, cmd in candidates:
        if _probe_python3(cmd):
            return label

    # Fallback: accept venv/current interpreter if no system Python is on PATH
    for name in ("python3", "python"):
        found = shutil.which(name)
        if found and _probe_python3([found]):
            return name
    return to_space_free_path(Path(sys.executable))


def _first_existing(paths: list[Path]) -> Path | None:
    for p in paths:
        if p.exists():
            return p
    return None


def _is_desktop_running(os_name: str) -> bool:
    try:
        if os_name == "windows":
            proc = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq Antigravity.exe", "/NH"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            return "Antigravity.exe" in (proc.stdout or "")
        if os_name == "macos":
            proc = subprocess.run(["pgrep", "-x", "Antigravity"], capture_output=True, timeout=3)
            return proc.returncode == 0
        proc = subprocess.run(["pgrep", "-f", "Antigravity"], capture_output=True, timeout=3)
        return proc.returncode == 0
    except Exception:
        return False


@dataclass(frozen=True)
class AntigravityEnv:
    """Snapshot of detected Antigravity Desktop 2.0 and CLI installation paths."""

    os_name: str
    home_dir: Path
    cwd: Path
    appdata_dir: Path
    localappdata_dir: Path
    desktop_exe: Path | None
    desktop_appdata_dir: Path
    desktop_runtime_dir: Path
    desktop_ls_log_path: Path
    desktop_installed: bool
    desktop_running: bool
    cli_exe: Path | None
    cli_runtime_dir: Path
    cli_settings_path: Path
    cli_installed: bool
    gemini_dir: Path
    config_dir: Path
    plugins_dir: Path
    global_skills_dir: Path
    legacy_skills_dir: Path
    builtin_desktop_skills_dir: Path
    builtin_cli_skills_dir: Path
    quota_cache_dir: Path
    credential_scope_path: Path
    unified_session_path: Path
    python_cmd: str

    @property
    def recommended_install_target(self) -> str:
        if self.desktop_installed and self.cli_installed:
            return "both"
        if self.desktop_installed:
            return "desktop"
        if self.cli_installed:
            return "cli"
        return "none"


def detect_environment(
    *,
    os_name: str | None = None,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
    localappdata_dir: Path | None = None,
    cwd: Path | None = None,
    check_running: bool = True,
    python_cmd: str | None = None,
) -> AntigravityEnv:
    """Detect Antigravity Desktop 2.0 and CLI (`agy`) installations and paths."""
    resolved_os = os_name or detect_os_name()
    home = (home_dir or Path.home()).expanduser()
    resolved_cwd = (cwd or Path.cwd()).expanduser()

    if resolved_os == "windows":
        resolved_appdata = Path(appdata_dir or os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        resolved_localappdata = Path(
            localappdata_dir or os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local")
        )
        prog_files = Path(os.environ.get("PROGRAMFILES") or r"C:\Program Files")
        desktop_candidates = [
            resolved_localappdata / "Programs" / "antigravity" / "Antigravity.exe",
            resolved_localappdata / "antigravity" / "Antigravity.exe",
            prog_files / "Antigravity" / "Antigravity.exe",
        ]
        desktop_appdata = resolved_appdata / "Antigravity"
        cli_candidates = [resolved_localappdata / "agy" / "bin" / "agy.exe"]
    elif resolved_os == "macos":
        resolved_appdata = Path(appdata_dir or (home / "Library" / "Application Support"))
        resolved_localappdata = Path(localappdata_dir or (home / "Library" / "Caches"))
        desktop_candidates = [
            Path("/Applications/Antigravity.app"),
            home / "Applications" / "Antigravity.app",
        ]
        desktop_appdata = resolved_appdata / "Antigravity"
        cli_candidates = [home / ".local" / "bin" / "agy", Path("/usr/local/bin/agy"), Path("/opt/homebrew/bin/agy")]
    else:
        resolved_appdata = Path(appdata_dir or os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
        resolved_localappdata = Path(localappdata_dir or os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share"))
        desktop_candidates = [
            Path("/opt/Antigravity/antigravity"),
            Path("/usr/bin/antigravity"),
            home / ".local" / "share" / "Antigravity" / "antigravity",
        ]
        desktop_appdata = resolved_appdata / "Antigravity"
        cli_candidates = [home / ".local" / "bin" / "agy", Path("/usr/local/bin/agy")]

    # Only fall back to PATH lookup when testing the real host environment
    using_real_host = home_dir is None and os_name is None
    desktop_exe = _first_existing(desktop_candidates)
    if not desktop_exe and using_real_host:
        which_desktop = shutil.which("antigravity")
        if which_desktop:
            desktop_exe = Path(which_desktop)

    cli_exe = _first_existing(cli_candidates)
    if not cli_exe and using_real_host:
        which_agy = shutil.which("agy")
        if which_agy:
            cli_exe = Path(which_agy)

    gemini_dir = home / ".gemini"
    config_dir = gemini_dir / "config"
    desktop_runtime_dir = gemini_dir / "antigravity"
    cli_runtime_dir = gemini_dir / "antigravity-cli"
    cli_settings_path = cli_runtime_dir / "settings.json"
    desktop_ls_log_path = desktop_appdata / "logs" / "language_server.log"

    desktop_installed = bool(
        desktop_exe is not None or desktop_appdata.exists() or desktop_runtime_dir.exists()
    )
    cli_installed = bool(cli_exe is not None or cli_runtime_dir.exists())
    desktop_running = _is_desktop_running(resolved_os) if (check_running and desktop_installed) else False

    quota_cache = Path(
        os.environ.get("AGY_QUOTA_CACHE_DIR") or (home / ".cache" / "agy-quota-gate")
    ).expanduser()

    return AntigravityEnv(
        os_name=resolved_os,
        home_dir=home,
        cwd=resolved_cwd,
        appdata_dir=resolved_appdata,
        localappdata_dir=resolved_localappdata,
        desktop_exe=desktop_exe,
        desktop_appdata_dir=desktop_appdata,
        desktop_runtime_dir=desktop_runtime_dir,
        desktop_ls_log_path=desktop_ls_log_path,
        desktop_installed=desktop_installed,
        desktop_running=desktop_running,
        cli_exe=cli_exe,
        cli_runtime_dir=cli_runtime_dir,
        cli_settings_path=cli_settings_path,
        cli_installed=cli_installed,
        gemini_dir=gemini_dir,
        config_dir=config_dir,
        plugins_dir=config_dir / "plugins",
        global_skills_dir=config_dir / "skills",
        legacy_skills_dir=desktop_runtime_dir / "skills",
        builtin_desktop_skills_dir=desktop_runtime_dir / "builtin" / "skills",
        builtin_cli_skills_dir=cli_runtime_dir / "builtin" / "skills",
        quota_cache_dir=quota_cache,
        credential_scope_path=desktop_appdata / "credential-user-scope",
        unified_session_path=gemini_dir / "antigravity-unified-session",
        python_cmd=python_cmd or resolve_system_python(),
    )
