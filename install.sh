#!/usr/bin/env bash
# One-line installer for agy-quota-schedule Antigravity Plugin on Linux / macOS.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/<user>/<repo>/main/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/<user>/<repo>/main/install.sh | bash -s -- --uninstall

set -euo pipefail

REPO="${AGY_QUOTA_REPO:-Ky1eYang/agy-quota-schedule}"
BRANCH="${AGY_QUOTA_BRANCH:-main}"
PLUGIN_NAME="agy-quota-schedule"
PLUGIN_DIR="$HOME/.gemini/config/plugins/$PLUGIN_NAME"
SETTINGS_PATH="$HOME/.gemini/antigravity-cli/settings.json"
UNINSTALL=0

for arg in "$@"; do
  case "$arg" in
    --uninstall) UNINSTALL=1 ;;
  esac
done

if [ "$UNINSTALL" -eq 1 ]; then
  rm -rf "$PLUGIN_DIR"
  echo "[OK] 已删除插件目录: $PLUGIN_DIR"
  if [ -f "$SETTINGS_PATH" ] && command -v python3 >/dev/null 2>&1; then
    python3 - "$SETTINGS_PATH" <<'PYEOF'
import json, sys
from pathlib import Path
p = Path(sys.argv[1])
data = json.loads(p.read_text(encoding="utf-8"))
sl = data.get("statusLine")
if isinstance(sl, dict) and "quota_gate.py" in str(sl.get("command", "")):
    del data["statusLine"]
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[OK] 已从 {p} 移除 statusLine 探针")
PYEOF
  fi
  echo "卸载完成，请重启 agy。"
  exit 0
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "[错误] 未检测到 python3，请先安装 Python 3 后重试。" >&2
  exit 1
fi
PY_BIN="$(command -v python3)"
echo "[1/4] 检测到 Python 3: $PY_BIN"

mkdir -p "$PLUGIN_DIR" "$HOME/.gemini/antigravity-cli"

SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ]; then
  BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  if [ -f "$BASE_DIR/src/kagy_toolbox/plugins/agy-quota-schedule/plugin.json" ]; then
    SCRIPT_DIR="$BASE_DIR/src/kagy_toolbox/plugins/agy-quota-schedule"
  elif [ -f "$BASE_DIR/plugin.json" ]; then
    SCRIPT_DIR="$BASE_DIR"
  fi
fi

if [ -n "$SCRIPT_DIR" ]; then
  echo "[2/4] 从本地仓库复制插件文件 -> $PLUGIN_DIR"
  for item in plugin.json hooks.json README.md scripts skills; do
    [ -e "$SCRIPT_DIR/$item" ] && cp -R "$SCRIPT_DIR/$item" "$PLUGIN_DIR/"
  done
else
  echo "[2/4] 从 GitHub 下载 $REPO ($BRANCH)..."
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TMP_DIR"' EXIT
  TAR_URL="https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz"
  curl -fsSL "$TAR_URL" | tar -xz -C "$TMP_DIR"
  EXTRACTED="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  SOURCE_ROOT="$EXTRACTED"
  if [ -f "$EXTRACTED/src/kagy_toolbox/plugins/agy-quota-schedule/plugin.json" ]; then
    SOURCE_ROOT="$EXTRACTED/src/kagy_toolbox/plugins/agy-quota-schedule"
  fi
  for item in plugin.json hooks.json README.md scripts skills; do
    [ -e "$SOURCE_ROOT/$item" ] && cp -R "$SOURCE_ROOT/$item" "$PLUGIN_DIR/"
  done
fi

SCRIPT_PATH="$PLUGIN_DIR/scripts/quota_gate.py"
chmod +x "$SCRIPT_PATH"

python3 - "$PLUGIN_DIR/hooks.json" "$PY_BIN" "$SCRIPT_PATH" <<'PYEOF'
import json, sys
from pathlib import Path
hooks_path, py_bin, script_path = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
def fmt_arg(s: str) -> str:
    return f'"{s}"' if any(c.isspace() for c in s) else s

py_arg = fmt_arg(py_bin)
hooks = {
    "agy-quota-schedule": {
        "enabled": True,
        "PreInvocation": [{"type": "command", "command": f"{py_arg} scripts/quota_gate.py pre-invocation", "timeout": 5}],
        "PreToolUse": [{"matcher": "schedule|run_command|edit_file|write_file|invoke_subagent|run_workflow|mcp_.*apply_edits|mcp_.*run_checks", "hooks": [{"type": "command", "command": f"{py_arg} scripts/quota_gate.py pre-tool-use", "timeout": 5}]}],
        "PostToolUse": [{"matcher": "schedule", "hooks": [{"type": "command", "command": f"{py_arg} scripts/quota_gate.py post-tool-use", "timeout": 5}]}],
        "Stop": [{"type": "command", "command": f"{py_arg} scripts/quota_gate.py stop", "timeout": 5}],
    }
}
hooks_path.write_text(json.dumps(hooks, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"[3/4] 已生成 hooks.json: {hooks_path}")
PYEOF

python3 - "$SETTINGS_PATH" "$PY_BIN" "$SCRIPT_PATH" <<'PYEOF'
import json, sys
from pathlib import Path
settings_path, py_bin, script_path = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
def fmt_arg(s: str) -> str:
    return f'"{s}"' if any(c.isspace() for c in s) else s
cmd = f"{fmt_arg(py_bin)} {fmt_arg(script_path)} statusline"
data = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
existing = data.get("statusLine")
if isinstance(existing, dict) and existing.get("command") and "quota_gate.py" not in existing.get("command", ""):
    print(f"[4/4] 检测到已有自定义 statusLine ({existing.get('command')})，未覆盖 settings.json。")
    print(f"      请在现有状态栏脚本中顺带转发 stdin 给: {cmd} >/dev/null")
else:
    data["statusLine"] = {
        "type": "command",
        "command": cmd,
        "enabled": True,
        "stack_with_default": True,
    }
    settings_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[4/4] 已配置 statusLine 探针到: {settings_path}")
PYEOF

echo ""
echo "安装完成！重启 Antigravity Desktop / agy CLI 后即可生效（Desktop 自动启用 429 冷却守卫，CLI 额外启用 statusLine 主动监测）。"
