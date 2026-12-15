---
name: quota-status
description: Inspect the cached 5-hour Antigravity quota snapshot and QuotaGate session state, or reset a stuck guard state.
---

Run `python ~/.gemini/config/plugins/agy-quota-schedule/scripts/quota_gate.py status` (use `python3` on macOS/Linux) or inspect `~/.cache/agy-quota-gate/`.
Report:
1. Active mode (`cli_statusline` vs `desktop_429_watcher` vs `passive_stop_only`).
2. CLI 5-hour quota bucket (`gemini-5h` or `3p-5h`), remaining percentage, snapshot age, and `reset_time` (if fresh).
3. Desktop 2.0 `language_server.log` path, recent `429 / RESOURCE_EXHAUSTED` signals, and recorded `desktop_429.json` cooldown info.
4. Active conversation guard phases (`idle`, `awaiting_schedule`, or `scheduled`) under `~/.cache/agy-quota-gate/sessions/`.
If the user asks to reset the guard state, run `quota_gate.py reset --conversation-id <id>` (or `quota_gate.py reset` to clear all cached session and 429 cooldown state).
