"""Unit tests for kagy_toolbox.account_manager and keyring_store (isolated from real OS credentials)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from kagy_toolbox.account_manager import (
    PRIMARY_SERVICE,
    PRIMARY_USER,
    AccountManager,
    mask_email,
)
from kagy_toolbox.env_detect import detect_environment
from kagy_toolbox.keyring_store import (
    CredentialBackend,
    protect_vault_bytes,
    unprotect_vault_bytes,
)


class FakeCredentialBackend(CredentialBackend):
    """In-memory credential store for isolated unit tests."""

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], bytes] = {}

    def read(self, service: str, username: str) -> bytes | None:
        return self.store.get((service, username))

    def write(self, service: str, username: str, data: bytes) -> None:
        self.store[(service, username)] = data

    def delete(self, service: str, username: str) -> bool:
        return self.store.pop((service, username), None) is not None


def _make_cred_bytes(email: str, access: str, refresh: str) -> bytes:
    payload = {
        "token": {
            "access_token": access,
            "token_type": "Bearer",
            "refresh_token": refresh,
            "expiry": "2026-12-20T00:00:00+08:00",
        },
        "auth_method": "consumer",
        "unified": True,
        "id_token_email": email,
        "writer_id": "writer-123",
    }
    return json.dumps(payload).encode("utf-8")


def test_mask_email() -> None:
    assert mask_email("kyle.yang@gmail.com") == "ky***@gmail.com"
    assert mask_email("a@b.com") == "a***@b.com"
    assert mask_email("") == "(未知邮箱)"


def test_backup_switch_clear_rename_delete(tmp_path: Path) -> None:
    home = tmp_path / "home"
    appdata = tmp_path / "roaming"
    localappdata = tmp_path / "local"
    env = detect_environment(
        os_name="windows",
        home_dir=home,
        appdata_dir=appdata,
        localappdata_dir=localappdata,
        cwd=tmp_path,
        check_running=False,
        python_cmd="python",
    )

    backend = FakeCredentialBackend()
    mgr = AccountManager(env, backend=backend, vault_root=tmp_path / "vault_root")

    # 1. Sign in as account A + write scope file
    cred_a = _make_cred_bytes("alpha@gmail.com", "acc-A", "ref-A")
    backend.write(PRIMARY_SERVICE, PRIMARY_USER, cred_a)
    env.credential_scope_path.parent.mkdir(parents=True, exist_ok=True)
    env.credential_scope_path.write_bytes(b"scope-A")

    active_a = mgr.get_active_account()
    assert active_a is not None
    assert active_a.email == "alpha@gmail.com"
    assert active_a.matched_profile is None

    prof_a = mgr.backup_current_account(alias="work")
    assert prof_a.alias == "work"
    assert prof_a.has_scope is True

    # 2. Clear active login, sign in as account B, and backup
    assert mgr.clear_active_login(clear_scope=True) is True
    assert mgr.get_active_account() is None
    assert not env.credential_scope_path.exists()

    cred_b = _make_cred_bytes("beta@gmail.com", "acc-B", "ref-B")
    backend.write(PRIMARY_SERVICE, PRIMARY_USER, cred_b)
    env.credential_scope_path.write_bytes(b"scope-B")
    prof_b = mgr.backup_current_account(alias="personal")
    assert len(mgr.list_profiles()) == 2

    # Populate quota cache to verify switch cleans it
    env.quota_cache_dir.mkdir(parents=True, exist_ok=True)
    (env.quota_cache_dir / "quota_snapshot.json").write_text("{}", encoding="utf-8")
    (env.quota_cache_dir / "desktop_429.json").write_text("{}", encoding="utf-8")

    # 3. One-click switch back to account A
    res = mgr.switch_account("work", clear_quota_cache=True)
    assert res.profile.id == prof_a.id
    assert res.restored_scope is True
    assert res.cleared_quota_cache is True
    assert backend.read(PRIMARY_SERVICE, PRIMARY_USER) == cred_a
    assert env.credential_scope_path.read_bytes() == b"scope-A"
    assert env.unified_session_path.exists()
    assert not (env.quota_cache_dir / "quota_snapshot.json").exists()
    assert not (env.quota_cache_dir / "desktop_429.json").exists()

    # 4. Rename and delete account B
    renamed = mgr.rename_profile(prof_b.id, "personal-2")
    assert renamed.alias == "personal-2"
    mgr.delete_profile("personal-2")
    assert [p.id for p in mgr.list_profiles()] == [prof_a.id]


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI test only runs on Windows")
def test_dpapi_roundtrip() -> None:
    secret = b'{"token":{"refresh_token":"super-secret-value"}}'
    protected, fmt = protect_vault_bytes(secret)
    assert fmt == "dpapi"
    assert protected != secret
    restored = unprotect_vault_bytes(protected, fmt)
    assert restored == secret


def test_default_vault_root_under_gemini_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KAGY_TOOLBOX_HOME", raising=False)
    env = detect_environment(
        os_name="windows",
        home_dir=tmp_path / "home",
        appdata_dir=tmp_path / "roaming",
        localappdata_dir=tmp_path / "local",
        cwd=tmp_path,
        check_running=False,
        python_cmd="python",
    )
    mgr = AccountManager(env, backend=FakeCredentialBackend())
    assert mgr.vault_root == env.home_dir / ".gemini" / "cache" / "kagy-toolbox" / "accounts"
