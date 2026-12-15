"""Regression tests for interactive CLI cancellation and markup handling."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from questionary import Choice

from kagy_toolbox.account_manager import PRIMARY_SERVICE, PRIMARY_USER, AccountManager
from kagy_toolbox.cli import _CANCEL, _is_cancelled, _menu_accounts
from kagy_toolbox.env_detect import detect_environment
from kagy_toolbox.keyring_store import CredentialBackend


class _FakeBackend(CredentialBackend):
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], bytes] = {}

    def read(self, service: str, username: str) -> bytes | None:
        return self.store.get((service, username))

    def write(self, service: str, username: str, data: bytes) -> None:
        self.store[(service, username)] = data

    def delete(self, service: str, username: str) -> bool:
        return self.store.pop((service, username), None) is not None


def test_cancel_sentinel_behavior_in_questionary_choice() -> None:
    # Regression guard: Choice(..., value=None) falls back to title string in questionary
    assert Choice("↩ 取消", value=None).value == "↩ 取消"
    assert Choice("↩ 取消", value=_CANCEL).value is _CANCEL
    assert _is_cancelled(_CANCEL) is True
    assert _is_cancelled(None) is True
    assert _is_cancelled("switch") is False


def test_menu_accounts_switch_cancel_does_not_crash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = detect_environment(
        os_name="windows",
        home_dir=tmp_path / "home",
        appdata_dir=tmp_path / "roaming",
        localappdata_dir=tmp_path / "local",
        cwd=tmp_path,
        check_running=False,
        python_cmd="python",
    )
    backend = _FakeBackend()
    cred = json.dumps(
        {
            "token": {"access_token": "a", "refresh_token": "r", "expiry": "2026-12-20T00:00:00Z"},
            "auth_method": "consumer",
            "id_token_email": "demo@gmail.com",
        }
    ).encode("utf-8")
    backend.write(PRIMARY_SERVICE, PRIMARY_USER, cred)

    mgr = AccountManager(env, backend=backend, vault_root=tmp_path / "vault_root")
    mgr.backup_current_account(alias="demo")

    switch_called = False

    def fail_if_switched(*args: Any, **kwargs: Any) -> Any:
        nonlocal switch_called
        switch_called = True
        raise AssertionError("switch_account must not be called when cancelling")

    monkeypatch.setattr(mgr, "switch_account", fail_if_switched)

    # Sequence of select prompts: 1) pick "switch", 2) pick "↩ 取消", 3) pick "back"
    seen_choices: list[list[Choice]] = []
    answers = iter(["switch", _CANCEL, "back"])

    class FakePrompt:
        def __init__(self, val: Any) -> None:
            self._val = val

        def ask(self) -> Any:
            return self._val

    def fake_select(message: str, choices: list[Choice], **kwargs: Any) -> FakePrompt:
        seen_choices.append(choices)
        ans = next(answers)
        # Ensure the cancel option in the target picker uses _CANCEL rather than None
        if ans is _CANCEL:
            assert any(c.value is _CANCEL for c in choices)
        return FakePrompt(ans)

    monkeypatch.setattr("kagy_toolbox.cli.questionary.select", fake_select)
    monkeypatch.setattr(
        "kagy_toolbox.cli.questionary.confirm",
        lambda *a, **kw: FakePrompt(False),
    )

    _menu_accounts(env, mgr)
    assert switch_called is False
    assert len(seen_choices) == 3
