"""Smoke tests for the bundled quota_gate.py script."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from kagy_toolbox.plugin_manager import BUNDLED_PLUGIN_DIR


def test_quota_gate_status_and_reset(tmp_path: Path) -> None:
    script = BUNDLED_PLUGIN_DIR / "scripts" / "quota_gate.py"
    assert script.is_file()

    cache_dir = tmp_path / "cache"
    sessions_dir = cache_dir / "sessions"
    sessions_dir.mkdir(parents=True)
    (sessions_dir / "conv1.json").write_text('{"phase":"awaiting_schedule"}', encoding="utf-8")

    env = os.environ.copy()
    env["AGY_QUOTA_CACHE_DIR"] = str(cache_dir)

    st_proc = subprocess.run(
        [sys.executable, str(script), "status"],
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert st_proc.returncode == 0
    st_data = json.loads(st_proc.stdout)
    assert "conv1" in st_data["sessions"]

    rs_proc = subprocess.run(
        [sys.executable, str(script), "reset", "--conversation-id", "conv1"],
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert rs_proc.returncode == 0
    rs_data = json.loads(rs_proc.stdout)
    assert rs_data["reset"] is True
    assert not (sessions_dir / "conv1.json").exists()
