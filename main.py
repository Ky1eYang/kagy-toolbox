"""Root entry point for `uv run main.py`."""

from __future__ import annotations

import sys
from pathlib import Path


def _bootstrap_src() -> None:
    src_dir = Path(__file__).resolve().parent / "src"
    if src_dir.is_dir() and str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))


_bootstrap_src()

from kagy_toolbox.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
