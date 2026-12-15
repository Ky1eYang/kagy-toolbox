"""Backup, inspect, clear, and one-click switch Antigravity unified accounts."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from kagy_toolbox.env_detect import (
    AntigravityEnv,
    atomic_write_bytes,
    atomic_write_json,
    load_json,
)
from kagy_toolbox.keyring_store import (
    CredentialBackend,
    get_default_backend,
    protect_vault_bytes,
    unprotect_vault_bytes,
)

PRIMARY_SERVICE = "gemini"
PRIMARY_USER = "antigravity-unified"
EXTRA_TARGETS: tuple[tuple[str, str], ...] = (("gemini", "antigravity-cli"),)


def mask_email(email: str) -> str:
    """Mask an email address for safe terminal display (e.g. ky***@gmail.com)."""
    if not email or "@" not in email:
        return email or "(未知邮箱)"
    local, domain = email.split("@", 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fingerprint_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()[:16]


def _parse_unified_metadata(raw: bytes) -> dict[str, Any]:
    """Extract only non-secret metadata from the unified credential payload."""
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {
            "email": "",
            "auth_method": "unknown",
            "writer_id": "",
            "token_expiry": "",
            "has_refresh_token": False,
        }
    if not isinstance(obj, dict):
        obj = {}
    token = obj.get("token") if isinstance(obj.get("token"), dict) else {}
    return {
        "email": str(obj.get("id_token_email") or ""),
        "auth_method": str(obj.get("auth_method") or "unknown"),
        "writer_id": str(obj.get("writer_id") or ""),
        "token_expiry": str(token.get("expiry") or ""),
        "has_refresh_token": bool(token.get("refresh_token")),
    }


@dataclass(frozen=True)
class AccountProfile:
    """Non-sensitive metadata entry stored in the local account index."""

    id: str
    alias: str
    email: str
    auth_method: str
    writer_id: str
    token_expiry: str
    fingerprint: str
    storage_format: str
    has_scope: bool
    saved_at: str
    last_used_at: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AccountProfile:
        return cls(
            id=str(data["id"]),
            alias=str(data.get("alias") or ""),
            email=str(data.get("email") or ""),
            auth_method=str(data.get("auth_method") or "unknown"),
            writer_id=str(data.get("writer_id") or ""),
            token_expiry=str(data.get("token_expiry") or ""),
            fingerprint=str(data.get("fingerprint") or ""),
            storage_format=str(data.get("storage_format") or "dpapi"),
            has_scope=bool(data.get("has_scope", False)),
            saved_at=str(data.get("saved_at") or ""),
            last_used_at=data.get("last_used_at"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "alias": self.alias,
            "email": self.email,
            "auth_method": self.auth_method,
            "writer_id": self.writer_id,
            "token_expiry": self.token_expiry,
            "fingerprint": self.fingerprint,
            "storage_format": self.storage_format,
            "has_scope": self.has_scope,
            "saved_at": self.saved_at,
            "last_used_at": self.last_used_at,
        }


@dataclass(frozen=True)
class ActiveAccountInfo:
    """Metadata of the currently signed-in Antigravity account."""

    email: str
    auth_method: str
    writer_id: str
    token_expiry: str
    has_refresh_token: bool
    fingerprint: str
    has_scope: bool
    matched_profile: AccountProfile | None
    token_changed_since_backup: bool


@dataclass(frozen=True)
class SwitchResult:
    """Outcome of switching the active Antigravity account."""

    profile: AccountProfile
    restored_scope: bool
    cleared_quota_cache: bool
    extra_targets_restored: int


class AccountManager:
    """Manage local encrypted backups and one-click switching of Antigravity accounts."""

    def __init__(
        self,
        env: AntigravityEnv,
        *,
        backend: CredentialBackend | None = None,
        vault_root: Path | None = None,
    ) -> None:
        self.env = env
        self.backend = backend or get_default_backend()
        if vault_root is not None:
            self.vault_root = vault_root
        elif os.environ.get("KAGY_TOOLBOX_HOME"):
            self.vault_root = Path(os.environ["KAGY_TOOLBOX_HOME"]).expanduser() / "accounts"
        else:
            self.vault_root = env.gemini_dir / "cache" / "kagy-toolbox" / "accounts"
        self.index_path = self.vault_root / "index.json"
        self.vault_dir = self.vault_root / "vault"

    def _ensure_dirs(self) -> None:
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        if self.env.os_name != "windows":
            os.chmod(self.vault_root, 0o700)
            os.chmod(self.vault_dir, 0o700)

    def _load_index(self) -> list[AccountProfile]:
        raw = load_json(self.index_path)
        items = raw.get("profiles") or []
        profiles: list[AccountProfile] = []
        for entry in items:
            if isinstance(entry, dict) and entry.get("id"):
                profiles.append(AccountProfile.from_dict(entry))
        return profiles

    def _save_index(self, profiles: list[AccountProfile]) -> None:
        self._ensure_dirs()
        atomic_write_json(
            self.index_path,
            {"version": 1, "profiles": [p.to_dict() for p in profiles]},
            mode=0o600,
        )

    def list_profiles(self) -> list[AccountProfile]:
        """List all locally backed-up account profiles."""
        return self._load_index()

    def find_profile(self, identifier: str) -> AccountProfile | None:
        """Look up a profile by ID, alias, email, or unique ID prefix."""
        needle = identifier.strip()
        if not needle:
            return None
        profiles = self._load_index()
        low = needle.lower()

        for p in profiles:
            if p.id == needle:
                return p
        for p in profiles:
            if p.alias.lower() == low or (p.email and p.email.lower() == low):
                return p
        prefix_matches = [p for p in profiles if p.id.startswith(needle)]
        if len(prefix_matches) == 1:
            return prefix_matches[0]
        return None

    def get_active_account(self) -> ActiveAccountInfo | None:
        """Read current Antigravity unified credential metadata without exposing secrets."""
        raw = self.backend.read(PRIMARY_SERVICE, PRIMARY_USER)
        if not raw:
            return None

        meta = _parse_unified_metadata(raw)
        fp = _fingerprint_bytes(raw)
        profiles = self._load_index()

        matched: AccountProfile | None = None
        for p in profiles:
            if p.fingerprint == fp:
                matched = p
                break
        if matched is None and meta["email"]:
            for p in profiles:
                if p.email.lower() == meta["email"].lower():
                    matched = p
                    break

        changed = bool(matched is not None and matched.fingerprint != fp)
        return ActiveAccountInfo(
            email=meta["email"],
            auth_method=meta["auth_method"],
            writer_id=meta["writer_id"],
            token_expiry=meta["token_expiry"],
            has_refresh_token=meta["has_refresh_token"],
            fingerprint=fp,
            has_scope=self.env.credential_scope_path.is_file(),
            matched_profile=matched,
            token_changed_since_backup=changed,
        )

    def backup_current_account(
        self,
        *,
        alias: str | None = None,
        overwrite_id: str | None = None,
    ) -> AccountProfile:
        """Back up the currently signed-in account credential and scope file."""
        primary_raw = self.backend.read(PRIMARY_SERVICE, PRIMARY_USER)
        if not primary_raw:
            raise RuntimeError("当前系统凭据库中未找到已登录的 Antigravity 账户 (gemini:antigravity-unified)。")

        meta = _parse_unified_metadata(primary_raw)
        fp = _fingerprint_bytes(primary_raw)

        extra_items: list[dict[str, str]] = []
        for svc, usr in EXTRA_TARGETS:
            extra_raw = self.backend.read(svc, usr)
            if extra_raw:
                extra_items.append(
                    {
                        "service": svc,
                        "username": usr,
                        "raw_b64": base64.b64encode(extra_raw).decode("ascii"),
                    }
                )

        scope_b64: str | None = None
        if self.env.credential_scope_path.is_file():
            scope_b64 = base64.b64encode(self.env.credential_scope_path.read_bytes()).decode("ascii")

        snapshot = {
            "version": 1,
            "primary_raw_b64": base64.b64encode(primary_raw).decode("ascii"),
            "extra_targets": extra_items,
            "credential_user_scope_b64": scope_b64,
        }
        protected_blob, storage_fmt = protect_vault_bytes(
            json.dumps(snapshot, ensure_ascii=False).encode("utf-8")
        )

        profiles = self._load_index()
        existing = next((p for p in profiles if p.id == overwrite_id), None) if overwrite_id else None
        profile_id = existing.id if existing else uuid.uuid4().hex[:12]
        resolved_alias = (alias or "").strip() or (existing.alias if existing else "") or (
            meta["email"] or f"account-{profile_id[:6]}"
        )

        self._ensure_dirs()
        vault_file = self.vault_dir / f"{profile_id}.bin"
        atomic_write_bytes(vault_file, protected_blob, mode=0o600)

        profile = AccountProfile(
            id=profile_id,
            alias=resolved_alias,
            email=meta["email"],
            auth_method=meta["auth_method"],
            writer_id=meta["writer_id"],
            token_expiry=meta["token_expiry"],
            fingerprint=fp,
            storage_format=storage_fmt,
            has_scope=scope_b64 is not None,
            saved_at=_utc_now_iso(),
            last_used_at=existing.last_used_at if existing else _utc_now_iso(),
        )

        updated = [profile if p.id == profile_id else p for p in profiles]
        if existing is None:
            updated.append(profile)
        self._save_index(updated)
        return profile

    def switch_account(self, identifier: str, *, clear_quota_cache: bool = True) -> SwitchResult:
        """Restore a backed-up account into OS credential store and Desktop scope."""
        profile = self.find_profile(identifier)
        if profile is None:
            raise KeyError(f"未找到账户备份: {identifier}")

        vault_file = self.vault_dir / f"{profile.id}.bin"
        if not vault_file.is_file():
            raise FileNotFoundError(f"账户快照文件缺失: {vault_file}")

        raw_snapshot = unprotect_vault_bytes(vault_file.read_bytes(), profile.storage_format)
        snapshot = json.loads(raw_snapshot.decode("utf-8"))

        primary_raw = base64.b64decode(snapshot["primary_raw_b64"])
        self.backend.write(PRIMARY_SERVICE, PRIMARY_USER, primary_raw)

        extra_count = 0
        for item in snapshot.get("extra_targets") or []:
            svc = item.get("service")
            usr = item.get("username")
            raw_b64 = item.get("raw_b64")
            if svc and usr and raw_b64:
                self.backend.write(svc, usr, base64.b64decode(raw_b64))
                extra_count += 1

        restored_scope = False
        scope_b64 = snapshot.get("credential_user_scope_b64")
        if scope_b64:
            atomic_write_bytes(self.env.credential_scope_path, base64.b64decode(scope_b64))
            restored_scope = True

        self.env.unified_session_path.parent.mkdir(parents=True, exist_ok=True)
        self.env.unified_session_path.touch()

        cleared_cache = False
        if clear_quota_cache and self.env.quota_cache_dir.is_dir():
            for fname in ("quota_snapshot.json", "desktop_429.json"):
                target = self.env.quota_cache_dir / fname
                if target.exists():
                    target.unlink()
                    cleared_cache = True

        now_iso = _utc_now_iso()
        profiles = self._load_index()
        updated_profile = AccountProfile(
            id=profile.id,
            alias=profile.alias,
            email=profile.email,
            auth_method=profile.auth_method,
            writer_id=profile.writer_id,
            token_expiry=profile.token_expiry,
            fingerprint=profile.fingerprint,
            storage_format=profile.storage_format,
            has_scope=profile.has_scope,
            saved_at=profile.saved_at,
            last_used_at=now_iso,
        )
        self._save_index([updated_profile if p.id == profile.id else p for p in profiles])

        return SwitchResult(
            profile=updated_profile,
            restored_scope=restored_scope,
            cleared_quota_cache=cleared_cache,
            extra_targets_restored=extra_count,
        )

    def clear_active_login(self, *, clear_scope: bool = False) -> bool:
        """Remove current Antigravity credentials so user can sign into another account."""
        removed = self.backend.delete(PRIMARY_SERVICE, PRIMARY_USER)
        for svc, usr in EXTRA_TARGETS:
            if self.backend.delete(svc, usr):
                removed = True
        if clear_scope and self.env.credential_scope_path.exists():
            self.env.credential_scope_path.unlink()
            removed = True
        return removed

    def rename_profile(self, identifier: str, new_alias: str) -> AccountProfile:
        """Update the display alias of a backed-up account."""
        clean_alias = new_alias.strip()
        if not clean_alias:
            raise ValueError("别名不能为空")
        profile = self.find_profile(identifier)
        if profile is None:
            raise KeyError(f"未找到账户备份: {identifier}")

        updated = AccountProfile(
            id=profile.id,
            alias=clean_alias,
            email=profile.email,
            auth_method=profile.auth_method,
            writer_id=profile.writer_id,
            token_expiry=profile.token_expiry,
            fingerprint=profile.fingerprint,
            storage_format=profile.storage_format,
            has_scope=profile.has_scope,
            saved_at=profile.saved_at,
            last_used_at=profile.last_used_at,
        )
        profiles = self._load_index()
        self._save_index([updated if p.id == profile.id else p for p in profiles])
        return updated

    def delete_profile(self, identifier: str) -> AccountProfile:
        """Delete a backed-up account profile and its vault snapshot."""
        profile = self.find_profile(identifier)
        if profile is None:
            raise KeyError(f"未找到账户备份: {identifier}")

        vault_file = self.vault_dir / f"{profile.id}.bin"
        if vault_file.exists():
            vault_file.unlink()
        profiles = [p for p in self._load_index() if p.id != profile.id]
        self._save_index(profiles)
        return profile


def restart_desktop_app(env: AntigravityEnv) -> tuple[bool, str]:
    """Terminate running Antigravity Desktop 2.0 processes and relaunch the app."""
    if not env.desktop_exe or not env.desktop_exe.exists():
        return False, "未找到 Antigravity Desktop 可执行文件，请手动重启。"

    try:
        if env.os_name == "windows":
            for img in ("Antigravity.exe", "language_server.exe"):
                subprocess.run(["taskkill", "/F", "/IM", img], capture_output=True, timeout=8)
            time.sleep(1.0)
            creationflags = (
                getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            )
            subprocess.Popen(
                [str(env.desktop_exe)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            return True, f"已重启 Antigravity Desktop: {env.desktop_exe}"

        if env.os_name == "macos":
            subprocess.run(["osascript", "-e", 'quit app "Antigravity"'], capture_output=True, timeout=5)
            time.sleep(1.0)
            subprocess.Popen(["open", "-a", str(env.desktop_exe)])
            return True, f"已重启 Antigravity Desktop: {env.desktop_exe}"

        subprocess.run(["pkill", "-f", "Antigravity"], capture_output=True, timeout=5)
        time.sleep(1.0)
        subprocess.Popen(
            [str(env.desktop_exe)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True, f"已重启 Antigravity Desktop: {env.desktop_exe}"
    except Exception as exc:
        return False, f"重启 Desktop 失败，请手动重启: {exc}"
