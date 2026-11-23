import pytest

from twicc import approval_timeout as module
from twicc.approval_timeout import ApprovalTimeout, read_approval_timeout
from twicc.synced_settings import SYNCED_SETTINGS_DEFAULTS


def _with(monkeypatch, stored):
    monkeypatch.setattr("twicc.synced_settings.read_synced_settings", lambda: stored)


def test_defaults_are_deny_and_two_minutes():
    assert SYNCED_SETTINGS_DEFAULTS["approvalTimeoutAction"] == "deny"
    assert SYNCED_SETTINGS_DEFAULTS["approvalTimeoutSeconds"] == 120


@pytest.mark.parametrize("action", ["deny", "approve", "wait"])
@pytest.mark.parametrize("seconds", [30, 120, 3600])
def test_valid_values_are_read(monkeypatch, action, seconds):
    _with(monkeypatch, {"approvalTimeoutAction": action, "approvalTimeoutSeconds": seconds})
    assert read_approval_timeout() == ApprovalTimeout(action, seconds)


@pytest.mark.parametrize("action,seconds", [
    ("approuve", 45), (None, None), (1, "120"), ("APPROVE", True), ("", 0),
])
def test_invalid_values_read_as_defaults(monkeypatch, action, seconds):
    _with(monkeypatch, {"approvalTimeoutAction": action, "approvalTimeoutSeconds": seconds})
    assert read_approval_timeout() == ApprovalTimeout("deny", 120)


@pytest.mark.parametrize("action,seconds,expected", [
    ("approve", 45, ApprovalTimeout("approve", 120)),
    ("approuve", 30, ApprovalTimeout("deny", 30)),
])
def test_each_key_falls_back_on_its_own(monkeypatch, action, seconds, expected):
    _with(monkeypatch, {"approvalTimeoutAction": action, "approvalTimeoutSeconds": seconds})
    assert read_approval_timeout() == expected


def test_missing_keys_read_as_defaults(monkeypatch):
    _with(monkeypatch, {})
    assert read_approval_timeout() == ApprovalTimeout(module.DEFAULT_APPROVAL_TIMEOUT_ACTION, 120)
