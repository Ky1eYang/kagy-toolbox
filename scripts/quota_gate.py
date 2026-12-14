#!/usr/bin/env python3
"""Antigravity Quota Gatekeeper (CLI + Desktop 2.0 / IDE, Cross-platform).

Subcommands:
  statusline      Cache live quota JSON from CLI statusLine stdin and print a compact badge.
  pre-invocation  Inject a one-time summarize-and-schedule systemMessage when 5h quota is low
                  (CLI statusLine) or a recent Desktop 429 / RESOURCE_EXHAUSTED signal is detected.
  pre-tool-use    Auto-approve `schedule` (enforcing minimum wait) and block heavy tools while waiting.
  post-tool-use   Mark conversation as `scheduled` after `schedule` succeeds.
  stop            Prevent premature exit before `schedule` is called; record Desktop 429 errors.
  status          Print current QuotaGate diagnostic status (CLI snapshot, Desktop 429, sessions).
  reset           Clear stuck session / 429 state (optionally for a single conversation ID).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure UTF-8 I/O on Windows (cmd /c defaults to GBK/CP936 otherwise)
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

CACHE_DIR = Path(os.environ.get("AGY_QUOTA_CACHE_DIR", str(Path.home() / ".cache" / "agy-quota-gate"))).expanduser()
SNAPSHOT_FILE = CACHE_DIR / "quota_snapshot.json"
DESKTOP_429_FILE = CACHE_DIR / "desktop_429.json"
SESSIONS_DIR = CACHE_DIR / "sessions"

LOW_QUOTA_THRESHOLD = float(os.environ.get("AGY_QUOTA_THRESHOLD", "0.10"))
RESUME_QUOTA_THRESHOLD = float(os.environ.get("AGY_QUOTA_RESUME_THRESHOLD", "0.25"))
BUFFER_SECONDS = int(os.environ.get("AGY_QUOTA_BUFFER_SEC", "45"))
MIN_WAIT_SECONDS = int(os.environ.get("AGY_QUOTA_MIN_WAIT_SEC", "60"))
MAX_SNAPSHOT_AGE_SEC = int(os.environ.get("AGY_QUOTA_MAX_AGE_SEC", "1800"))
STRICT_BLOCK = os.environ.get("AGY_QUOTA_STRICT_BLOCK", "1") == "1"

# Desktop 2.0 reactive / early-warning 429 settings
DESKTOP_429_ENABLED = os.environ.get("AGY_QUOTA_DESKTOP_429", "1") == "1"
DESKTOP_429_COOLDOWN_SEC = int(os.environ.get("AGY_QUOTA_429_COOLDOWN_SEC", "300"))
DESKTOP_429_MAX_COOLDOWN_SEC = int(os.environ.get("AGY_QUOTA_429_MAX_COOLDOWN_SEC", "1800"))
DESKTOP_429_WINDOW_SEC = int(os.environ.get("AGY_QUOTA_429_WINDOW_SEC", "300"))
LS_LOG_TAIL_BYTES = int(os.environ.get("AGY_QUOTA_LS_LOG_TAIL_BYTES", "32768"))

ALLOWED_DURING_SUMMARY = {
    "schedule",
    "read_file",
    "update_focus",
    "update_steps",
    "ask_question",
    "manage_task",
    "manage_subagents",
}
STOP_BYPASS_REASONS = {
    "USER_CANCELED",
    "ERROR",
    "MAX_INVOCATIONS",
    "MAX_FORCED_INVOCATIONS",
    "MAX_TOKEN_BUDGET_EXCEEDED",
}

QUOTA_ERROR_RE = re.compile(
    r"(?:HTTP\s*429|code\s*429|\"code\"\s*:\s*429|RESOURCE_EXHAUSTED|ResourceExhausted|check quota|rate[_\s-]?limit|too many requests)",
    re.IGNORECASE,
)
GLOG_TS_RE = re.compile(r"\b[IWEF](\d{2})(\d{2})\s+(\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?")
RETRY_SEC_RE = re.compile(r"(?:retry[_\s-]?after|reset[_\s-]?in|wait)\D{0,12}(\d{1,5})\s*(?:s|sec|seconds?)\b", re.IGNORECASE)


def read_stdin_json() -> dict[str, Any]:
    raw = sys.stdin.read().strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def emit_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def now_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


def parse_iso_utc(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def default_ls_log_path() -> Path | None:
    override = os.environ.get("AGY_QUOTA_LS_LOG_PATH", "").strip()
    if override:
        p = Path(override).expanduser()
        return p if p.exists() else None

    candidates: list[Path] = []
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            candidates.append(Path(appdata) / "Antigravity" / "logs" / "language_server.log")
    elif sys.platform == "darwin":
        candidates.append(Path.home() / "Library" / "Application Support" / "Antigravity" / "logs" / "language_server.log")
    else:
        xdg_cfg = os.environ.get("XDG_CONFIG_HOME")
        if xdg_cfg:
            candidates.append(Path(xdg_cfg) / "Antigravity" / "logs" / "language_server.log")
        candidates.append(Path.home() / ".config" / "Antigravity" / "logs" / "language_server.log")

    for p in candidates:
        if p.exists():
            return p
    return None


def resolve_summaries_db_path(payload: dict[str, Any] | None = None) -> Path | None:
    override = os.environ.get("AGY_QUOTA_SUMMARIES_DB", "").strip()
    if override:
        p = Path(override).expanduser()
        return p if p.exists() else None

    if payload:
        for key in ("transcriptPath", "artifactDirectoryPath"):
            val = payload.get(key)
            if not val:
                continue
            p = Path(str(val))
            for parent in p.parents:
                cand = parent / "conversation_summaries.db"
                if cand.exists():
                    return cand

    default_db = Path.home() / ".gemini" / "antigravity" / "conversation_summaries.db"
    return default_db if default_db.exists() else None


def get_conversation_hierarchy(conversation_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return {'is_subagent': bool, 'parent_id': str, 'agent_name': str}."""
    info = {"is_subagent": False, "parent_id": "", "agent_name": ""}
    if not conversation_id or conversation_id == "default":
        return info

    db_path = resolve_summaries_db_path(payload)
    if not db_path:
        return info

    try:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=0.2)
        try:
            row = conn.execute(
                "SELECT parent_conversation_id, nesting_depth, agent_name "
                "FROM conversation_summaries WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
        finally:
            conn.close()
        if row:
            parent_id = str(row[0] or "")
            depth = int(row[1] or 0)
            agent_name = str(row[2] or "")
            if parent_id or depth > 0 or agent_name:
                info["is_subagent"] = True
                info["parent_id"] = parent_id
                info["agent_name"] = agent_name
    except Exception:
        pass
    return info


def pick_5h_bucket(quota: dict[str, Any], model_name: str = "") -> tuple[str | None, dict[str, Any] | None]:
    if not isinstance(quota, dict) or not quota:
        return None, None

    lower_model = (model_name or "").lower()
    is_3p = any(tok in lower_model for tok in ("claude", "opus", "sonnet", "haiku", "gpt", "o3", "o4"))

    preferred = ["3p-5h", "gemini-5h"] if is_3p else ["gemini-5h", "3p-5h"]
    for key in preferred:
        bucket = quota.get(key)
        if isinstance(bucket, dict) and bucket.get("remaining_fraction") is not None:
            return key, bucket

    for key, bucket in quota.items():
        if isinstance(bucket, dict) and bucket.get("remaining_fraction") is not None:
            k_low = key.lower()
            if "5h" in k_low or "five" in k_low:
                return key, bucket

    return None, None


def get_active_5h_status(model_name: str = "") -> dict[str, Any] | None:
    snap = load_json(SNAPSHOT_FILE)
    if not snap:
        return None

    updated_at = float(snap.get("updated_at") or 0)
    age = now_ts() - updated_at
    if updated_at <= 0 or age > MAX_SNAPSHOT_AGE_SEC:
        return None

    quota = snap.get("quota") or {}
    effective_model = model_name or (snap.get("model") or {}).get("id") or ""
    bucket_id, bucket = pick_5h_bucket(quota, effective_model)
    if not bucket_id or not bucket:
        return None

    try:
        remaining = float(bucket["remaining_fraction"])
    except (KeyError, TypeError, ValueError):
        return None

    reset_time_str = bucket.get("reset_time")
    reset_epoch = parse_iso_utc(reset_time_str)

    if reset_epoch is not None:
        wait_seconds = max(MIN_WAIT_SECONDS, int(reset_epoch - now_ts()) + BUFFER_SECONDS)
    elif bucket.get("reset_in_seconds") is not None:
        raw_reset = int(bucket["reset_in_seconds"])
        adjusted = raw_reset - int(max(0, age))
        wait_seconds = max(MIN_WAIT_SECONDS, adjusted + BUFFER_SECONDS)
        reset_epoch = now_ts() + max(0, adjusted)
    else:
        wait_seconds = 300
        reset_epoch = now_ts() + wait_seconds

    return {
        "source": "statusline",
        "bucket_id": bucket_id,
        "remaining_fraction": remaining,
        "remaining_pct": round(remaining * 100, 1),
        "reset_time": reset_time_str or datetime.fromtimestamp(reset_epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "reset_epoch": reset_epoch,
        "wait_seconds": wait_seconds,
        "snapshot_age_sec": int(max(0, age)),
    }


def parse_glog_local_ts(line: str, ref_local: datetime | None = None) -> float | None:
    m = GLOG_TS_RE.search(line)
    if not m:
        return None
    ref = ref_local or datetime.now().astimezone()
    month, day, hour, minute, second = (int(m.group(i)) for i in range(1, 6))
    year = ref.year
    try:
        dt = datetime(year, month, day, hour, minute, second, tzinfo=ref.tzinfo)
    except ValueError:
        return None
    # Handle Dec -> Jan year boundary
    if dt.timestamp() - ref.timestamp() > 86400 * 30:
        try:
            dt = dt.replace(year=year - 1)
        except ValueError:
            return None
    return dt.timestamp()


def scan_ls_log_for_recent_429() -> dict[str, Any] | None:
    """Fast O(1) tail scan of Antigravity Desktop language_server.log for recent 429 errors."""
    if not DESKTOP_429_ENABLED:
        return None
    log_path = default_ls_log_path()
    if not log_path:
        return None

    try:
        stat = log_path.stat()
    except OSError:
        return None

    now = now_ts()
    if now - stat.st_mtime > DESKTOP_429_WINDOW_SEC:
        return None

    try:
        with log_path.open("rb") as fh:
            size = stat.st_size
            if size > LS_LOG_TAIL_BYTES:
                fh.seek(size - LS_LOG_TAIL_BYTES)
            raw = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None

    lines = raw.splitlines()
    ref_local = datetime.now().astimezone()
    latest_ts: float | None = None
    latest_snippet = ""
    last_seen_ts: float | None = None

    for line in lines:
        ts = parse_glog_local_ts(line, ref_local)
        if ts is not None:
            last_seen_ts = ts
        if QUOTA_ERROR_RE.search(line):
            event_ts = ts if ts is not None else last_seen_ts
            if event_ts is not None and (now - event_ts) <= DESKTOP_429_WINDOW_SEC and event_ts <= now + 60:
                if latest_ts is None or event_ts >= latest_ts:
                    latest_ts = event_ts
                    latest_snippet = line.strip()[:240]

    if latest_ts is None:
        return None

    return {
        "event_ts": latest_ts,
        "source": "language_server.log",
        "log_path": str(log_path),
        "snippet": latest_snippet,
    }


def extract_retry_hint_seconds(text: str) -> int | None:
    if not text:
        return None
    m = RETRY_SEC_RE.search(text)
    if not m:
        return None
    try:
        val = int(m.group(1))
        return max(MIN_WAIT_SECONDS, min(val + BUFFER_SECONDS, DESKTOP_429_MAX_COOLDOWN_SEC))
    except ValueError:
        return None


def record_desktop_429(
    conversation_id: str,
    error_text: str,
    root_conversation_id: str = "",
    from_subagent: bool = False,
) -> dict[str, Any]:
    now = now_ts()
    prev = load_json(DESKTOP_429_FILE)
    prev_ts = float(prev.get("event_ts") or 0)
    prev_count = int(prev.get("consecutive_count") or 0)

    # Reset backoff streak if > 1 hour since last 429
    count = (prev_count + 1) if (now - prev_ts) <= 3600 else 1
    hint = extract_retry_hint_seconds(error_text)
    if hint is not None:
        cooldown = hint
    else:
        cooldown = min(DESKTOP_429_COOLDOWN_SEC * (2 ** min(count - 1, 3)), DESKTOP_429_MAX_COOLDOWN_SEC)
        cooldown = max(MIN_WAIT_SECONDS, cooldown)

    record = {
        "event_ts": now,
        "source": "stop_hook",
        "conversation_id": conversation_id,
        "root_conversation_id": root_conversation_id or conversation_id,
        "from_subagent": from_subagent,
        "consecutive_count": count,
        "cooldown_seconds": cooldown,
        "snippet": (error_text or "")[:300],
    }
    try:
        atomic_write_json(DESKTOP_429_FILE, record)
    except OSError:
        pass
    return record


def get_desktop_429_trigger(session: dict[str, Any]) -> dict[str, Any] | None:
    """Return a trigger dict if a fresh, unhandled Desktop 429 signal exists."""
    if not DESKTOP_429_ENABLED:
        return None

    now = now_ts()
    last_handled_ts = float(session.get("last_handled_429_ts") or 0)
    best: dict[str, Any] | None = None

    # 1. Check recorded desktop_429.json (from Stop hooks, including subagents)
    rec = load_json(DESKTOP_429_FILE)
    rec_ts = float(rec.get("event_ts") or 0)
    if rec_ts > 0 and (now - rec_ts) <= DESKTOP_429_WINDOW_SEC and rec_ts > last_handled_ts + 1.0:
        best = {
            "event_ts": rec_ts,
            "source": rec.get("source") or "stop_hook",
            "wait_seconds": max(MIN_WAIT_SECONDS, int(rec.get("cooldown_seconds") or DESKTOP_429_COOLDOWN_SEC)),
            "snippet": rec.get("snippet") or "HTTP 429 RESOURCE_EXHAUSTED",
            "from_subagent": bool(rec.get("from_subagent", False)),
        }

    # 2. Check language_server.log tail (catches early 429s like writeTrajectoryAcls before main stream dies)
    log_hit = scan_ls_log_for_recent_429()
    if log_hit:
        log_ts = float(log_hit["event_ts"])
        if log_ts > last_handled_ts + 1.0 and (best is None or log_ts > best["event_ts"]):
            hint = extract_retry_hint_seconds(log_hit.get("snippet", ""))
            wait_sec = hint if hint is not None else max(MIN_WAIT_SECONDS, DESKTOP_429_COOLDOWN_SEC)
            best = {
                "event_ts": log_ts,
                "source": "language_server.log",
                "wait_seconds": wait_sec,
                "snippet": log_hit.get("snippet") or "HTTP 429 RESOURCE_EXHAUSTED",
                "from_subagent": False,
            }

    if not best:
        return None

    reset_epoch = now + best["wait_seconds"]
    return {
        "source": "desktop_429",
        "detail_source": best["source"],
        "event_ts": best["event_ts"],
        "trigger_id": f"429:{int(best['event_ts'])}",
        "reset_epoch": reset_epoch,
        "reset_time": datetime.fromtimestamp(reset_epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "wait_seconds": best["wait_seconds"],
        "snippet": best["snippet"],
        "from_subagent": best["from_subagent"],
    }


def session_path(conversation_id: str) -> Path:
    safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in (conversation_id or "default"))
    return SESSIONS_DIR / f"{safe_id}.json"


def load_session(conversation_id: str) -> dict[str, Any]:
    state = load_json(session_path(conversation_id))
    if not state:
        return {"phase": "idle"}
    reset_epoch = state.get("reset_epoch")
    if reset_epoch and now_ts() >= float(reset_epoch) + BUFFER_SECONDS:
        # Preserve last_handled_429_ts so old log lines do not re-trigger after wake-up
        return {
            "phase": "idle",
            "last_handled_429_ts": state.get("last_handled_429_ts", 0),
        }
    return state


def save_session(conversation_id: str, state: dict[str, Any]) -> None:
    state["updated_at"] = now_ts()
    atomic_write_json(session_path(conversation_id), state)


def fmt_duration(seconds: int | None) -> str:
    if seconds is None or seconds < 0:
        return "--"
    h, rem = divmod(int(seconds), 3600)
    m = rem // 60
    return f"{h}h{m:02d}m" if h > 0 else f"{m}m"


def handle_statusline() -> None:
    payload = read_stdin_json()
    if not payload:
        return

    quota = payload.get("quota")
    model = payload.get("model") or {}
    model_id = model.get("id") or model.get("display_name") or ""

    if isinstance(quota, dict) and quota:
        try:
            atomic_write_json(
                SNAPSHOT_FILE,
                {
                    "updated_at": now_ts(),
                    "conversation_id": payload.get("conversation_id") or payload.get("session_id") or "",
                    "agent_state": payload.get("agent_state") or "",
                    "model": model,
                    "quota": quota,
                },
            )
        except OSError:
            pass

    bucket_id, bucket = pick_5h_bucket(quota or {}, model_id)
    if not bucket:
        return

    frac = float(bucket.get("remaining_fraction", 1.0))
    pct = int(round(frac * 100))
    reset_str = fmt_duration(bucket.get("reset_in_seconds"))
    tag = "LOW-WAIT" if frac <= LOW_QUOTA_THRESHOLD else "OK"
    color = "\033[31m" if frac <= LOW_QUOTA_THRESHOLD else "\033[36m"
    print(f"{color}[QuotaGate {tag}]\033[0m {bucket_id}: {pct}% (reset {reset_str})")


def handle_pre_invocation() -> None:
    payload = read_stdin_json()
    conv_id = payload.get("conversationId") or "default"
    model_name = payload.get("modelName") or ""

    # Subagents (e.g., research / browser) do not own the root schedule tool; exempt them.
    hierarchy = get_conversation_hierarchy(conv_id, payload)
    if hierarchy["is_subagent"]:
        emit_json({})
        return

    session = load_session(conv_id)
    phase = session.get("phase", "idle")
    last_handled_429_ts = float(session.get("last_handled_429_ts") or 0)

    # Path A: Proactive CLI statusLine snapshot (preferred when fresh)
    status = get_active_5h_status(model_name)
    if status:
        remaining = status["remaining_fraction"]
        if remaining >= RESUME_QUOTA_THRESHOLD and phase != "idle":
            save_session(conv_id, {"phase": "idle", "last_handled_429_ts": last_handled_429_ts})
            emit_json({})
            return

        if remaining > LOW_QUOTA_THRESHOLD:
            emit_json({})
            return

        if phase in ("awaiting_schedule", "scheduled") and session.get("reset_time") == status["reset_time"]:
            emit_json({})
            return

        wait_sec = status["wait_seconds"]
        reset_time = status["reset_time"]
        pct = status["remaining_pct"]
        bucket_id = status["bucket_id"]

        save_session(
            conv_id,
            {
                "phase": "awaiting_schedule",
                "source": "statusline",
                "bucket_id": bucket_id,
                "reset_time": reset_time,
                "reset_epoch": status["reset_epoch"],
                "wait_seconds": wait_sec,
                "last_handled_429_ts": last_handled_429_ts,
            },
        )

        instruction = (
            f"[QuotaGate 自动暂停协议] 当前 5 小时配额桶 `{bucket_id}` 仅剩 {pct}% "
            f"（预计于 {reset_time} 刷新，约 {wait_sec} 秒后恢复）。\n"
            "请严格按以下两步执行，刷新前不要再执行耗时命令或大规模改码：\n"
            "1. 先输出一份精炼的任务进度总结（包含：已完成事项、当前改动文件/卡点、恢复后的下一步清单）。\n"
            f"2. 总结完成后，立即调用内置 `schedule` 工具设置一次性定时器："
            f"`DurationSeconds` 设为 `{wait_sec}`，`TimerCondition` 设为 `\"never\"`，"
            "`Prompt` 填写：\"5小时额度已刷新，请根据上一条进度总结继续执行剩余任务，无需重复已完成步骤。\"\n"
            "设置完定时器后即可结束本回合，等待系统自动唤醒。"
        )

        emit_json(
            {
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": instruction,
                            "metadata": {"source": "agy-quota-schedule"},
                        }
                    }
                ]
            }
        )
        return

    # Path B: Desktop 2.0 / IDE reactive & early-warning 429 detection
    if phase in ("awaiting_schedule", "scheduled"):
        emit_json({})
        return

    d429 = get_desktop_429_trigger(session)
    if not d429:
        emit_json({})
        return

    wait_sec = d429["wait_seconds"]
    reset_time = d429["reset_time"]
    detail_src = d429["detail_source"]
    event_ts = d429["event_ts"]
    origin_hint = "（由子代理触发）" if d429.get("from_subagent") else ""

    save_session(
        conv_id,
        {
            "phase": "awaiting_schedule",
            "source": "desktop_429",
            "detail_source": detail_src,
            "trigger_id": d429["trigger_id"],
            "reset_time": reset_time,
            "reset_epoch": d429["reset_epoch"],
            "wait_seconds": wait_sec,
            "last_handled_429_ts": max(last_handled_429_ts, event_ts),
        },
    )

    instruction = (
        f"[QuotaGate Desktop 自动冷却协议] 检测到近期配额限流信号 `HTTP 429 / RESOURCE_EXHAUSTED`{origin_hint}"
        f"（来源：`{detail_src}`，建议冷却约 {wait_sec} 秒，预计于 {reset_time} 后重试）。\n"
        "为避免主会话在配额耗尽后直接中断且无人值守，请严格按以下两步执行，冷却前不要再派发子代理或执行耗时命令：\n"
        "1. 先输出一份精炼的任务进度总结（包含：已完成事项、当前改动文件/卡点、恢复后的下一步清单）。\n"
        f"2. 总结完成后，立即调用内置 `schedule` 工具设置一次性定时器："
        f"`DurationSeconds` 设为 `{wait_sec}`，`TimerCondition` 设为 `\"never\"`，"
        "`Prompt` 填写：\"配额冷却时间已到，请根据上一条进度总结继续执行剩余任务，无需重复已完成步骤。\"\n"
        "设置完定时器后即可结束本回合，等待系统自动唤醒。"
    )

    emit_json(
        {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": instruction,
                        "metadata": {"source": "agy-quota-schedule"},
                    }
                }
            ]
        }
    )


def handle_pre_tool_use() -> None:
    payload = read_stdin_json()
    conv_id = payload.get("conversationId") or "default"

    # Fast-path: if no session state file exists for this conversation, allow immediately
    if not session_path(conv_id).exists():
        emit_json({"decision": "allow"})
        return

    session = load_session(conv_id)
    if session.get("phase") != "awaiting_schedule":
        emit_json({"decision": "allow"})
        return

    tool_call = payload.get("toolCall") or {}
    tool_name = tool_call.get("name") or ""

    if tool_name == "schedule":
        wait_sec = session.get("wait_seconds")
        out: dict[str, Any] = {
            "decision": "allow",
            "reason": "QuotaGate 自动批准配额刷新定时器",
        }
        args = tool_call.get("args") or {}
        try:
            current_dur = int(args.get("DurationSeconds", 0))
        except (TypeError, ValueError):
            current_dur = 0
        if wait_sec and current_dur < int(wait_sec):
            out["overwrite"] = {"DurationSeconds": int(wait_sec)}
        emit_json(out)
        return

    if STRICT_BLOCK and tool_name not in ALLOWED_DURING_SUMMARY:
        wait_sec = session.get("wait_seconds", 300)
        emit_json(
            {
                "decision": "deny",
                "reason": (
                    f"配额过低/冷却中，已拦截 `{tool_name}`。请先输出进度总结，然后调用 `schedule` 工具"
                    f"（DurationSeconds={wait_sec}）等待配额恢复后再继续。"
                ),
            }
        )
        return

    emit_json({"decision": "allow"})


def handle_post_tool_use() -> None:
    payload = read_stdin_json()
    conv_id = payload.get("conversationId") or "default"
    if payload.get("error"):
        emit_json({})
        return

    if not session_path(conv_id).exists():
        emit_json({})
        return

    session = load_session(conv_id)
    if session.get("phase") == "awaiting_schedule":
        session["phase"] = "scheduled"
        save_session(conv_id, session)

    emit_json({})


def handle_stop() -> None:
    payload = read_stdin_json()
    conv_id = payload.get("conversationId") or "default"
    reason = payload.get("terminationReason") or ""
    error_text = str(payload.get("error") or "")
    continuation_active = bool(payload.get("continuationActive", False))

    hierarchy = get_conversation_hierarchy(conv_id, payload)

    # Record Desktop 429 / RESOURCE_EXHAUSTED errors even when stopping on ERROR
    if DESKTOP_429_ENABLED and error_text and QUOTA_ERROR_RE.search(error_text):
        record_desktop_429(
            conversation_id=conv_id,
            error_text=error_text,
            root_conversation_id=hierarchy["parent_id"] or conv_id,
            from_subagent=hierarchy["is_subagent"],
        )
        # Never force-continue immediately after a hard 429 ERROR (the next API call would 429 too).
        emit_json({"decision": "allow"})
        return

    # Subagents do not have `schedule`; always allow them to stop cleanly
    if hierarchy["is_subagent"]:
        emit_json({"decision": "allow"})
        return

    if continuation_active or reason in STOP_BYPASS_REASONS:
        emit_json({"decision": "allow"})
        return

    if not session_path(conv_id).exists():
        emit_json({"decision": "allow"})
        return

    session = load_session(conv_id)
    if session.get("phase") == "awaiting_schedule":
        wait_sec = session.get("wait_seconds", 300)
        emit_json(
            {
                "decision": "continue",
                "reason": (
                    f"你尚未调用内置 `schedule` 工具设置配额刷新唤醒定时器。"
                    f"请立即调用 `schedule`（DurationSeconds={wait_sec}, TimerCondition=\"never\"），"
                    "设置唤醒 Prompt 后再结束当前回合。"
                ),
            }
        )
        return

    emit_json({"decision": "allow"})


def handle_status() -> None:
    snap = load_json(SNAPSHOT_FILE)
    snap_updated = float(snap.get("updated_at") or 0)
    snap_age = int(now_ts() - snap_updated) if snap_updated > 0 else None
    active_5h = get_active_5h_status()

    ls_log = default_ls_log_path()
    ls_recent_429 = scan_ls_log_for_recent_429()
    desktop_429_rec = load_json(DESKTOP_429_FILE)
    rec_ts = float(desktop_429_rec.get("event_ts") or 0)
    rec_age = int(now_ts() - rec_ts) if rec_ts > 0 else None

    sessions: dict[str, Any] = {}
    if SESSIONS_DIR.exists():
        for p in sorted(SESSIONS_DIR.glob("*.json")):
            sessions[p.stem] = load_session(p.stem)

    report = {
        "mode_active": (
            "cli_statusline"
            if active_5h
            else ("desktop_429_watcher" if (DESKTOP_429_ENABLED and ls_log) else "passive_stop_only")
        ),
        "cli_statusline": {
            "snapshot_file": str(SNAPSHOT_FILE),
            "exists": SNAPSHOT_FILE.exists(),
            "age_seconds": snap_age,
            "fresh": active_5h is not None,
            "active_5h": active_5h,
        },
        "desktop_429": {
            "enabled": DESKTOP_429_ENABLED,
            "language_server_log": str(ls_log) if ls_log else None,
            "recent_log_429": ls_recent_429,
            "recorded_429": desktop_429_rec if desktop_429_rec else None,
            "recorded_429_age_seconds": rec_age,
        },
        "sessions": sessions,
    }
    emit_json(report)


def handle_reset(conv_id: str | None) -> None:
    removed: list[str] = []
    if conv_id:
        p = session_path(conv_id)
        if p.exists():
            p.unlink()
            removed.append(str(p))
    else:
        if SESSIONS_DIR.exists():
            for p in SESSIONS_DIR.glob("*.json"):
                p.unlink()
                removed.append(str(p))
        if DESKTOP_429_FILE.exists():
            DESKTOP_429_FILE.unlink()
            removed.append(str(DESKTOP_429_FILE))
    emit_json({"reset": True, "removed": removed})


def main() -> None:
    parser = argparse.ArgumentParser(description="Antigravity Quota Gatekeeper")
    parser.add_argument(
        "mode",
        choices=["statusline", "pre-invocation", "pre-tool-use", "post-tool-use", "stop", "status", "reset"],
    )
    parser.add_argument("--conversation-id", default="", help="Optional conversation ID for reset")
    args = parser.parse_args()

    if args.mode == "reset":
        handle_reset(args.conversation_id or None)
        return

    handlers = {
        "statusline": handle_statusline,
        "pre-invocation": handle_pre_invocation,
        "pre-tool-use": handle_pre_tool_use,
        "post-tool-use": handle_post_tool_use,
        "stop": handle_stop,
        "status": handle_status,
    }
    handlers[args.mode]()


if __name__ == "__main__":
    main()
