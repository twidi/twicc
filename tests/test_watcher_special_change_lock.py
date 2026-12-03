"""The provider special-change hook takes the DB write lock only when a provider overrides it.

The base hook is a no-op that returns ``False`` and writes nothing: leasing the DB writer for it on every
filesystem change only costs a lease. An override (a provider class, or a hook set on one watcher) keeps
running under the lock, so a hook that writes stays serialised with every other DB writer.
"""

import asyncio

import pytest
from watchfiles import Change

from twicc.providers import sessions_watcher as module
from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher
from twicc.providers.sessions_watcher import BaseSessionsWatcher


class _Plain(BaseSessionsWatcher):
    pass


class _Overriding(BaseSessionsWatcher):
    def __init__(self):
        super().__init__()
        self.special_calls = []

    async def maybe_handle_special_change(self, path, change_type, channel_layer):
        self.special_calls.append((path.name, change_type))
        return True


@pytest.fixture
def leases(monkeypatch):
    calls = []

    async def run_under_lock(factory, **kwargs):
        calls.append(kwargs)
        return await factory()

    monkeypatch.setattr(module, "run_under_db_write_lock", run_under_lock)
    return calls


def _process(watcher, name="notes.txt"):
    return asyncio.run(watcher._process_change(Change.modified, f"/nowhere/{name}", None))


def test_a_provider_without_a_special_hook_takes_no_lease(leases):
    assert _process(_Plain()).disposition == "failed"  # a non-jsonl path, skipped as before
    assert leases == []


def test_a_provider_hook_runs_under_the_lease(leases):
    watcher = _Overriding()
    assert _process(watcher).disposition == "failed"  # consumed by the hook
    assert watcher.special_calls == [("notes.txt", Change.modified)]
    assert leases == [{}]


def test_a_hook_set_on_one_watcher_runs_under_the_lease(leases):
    watcher = _Plain()
    calls = []

    async def special(path, change_type, channel_layer):
        calls.append(path.name)
        return True

    watcher.maybe_handle_special_change = special
    assert _process(watcher).disposition == "failed"
    assert calls == ["notes.txt"]
    assert leases == [{}]


def test_the_lease_skip_follows_the_provider_overrides():
    # Claude Code handles project directories and workflow files there; Codex has no special path.
    assert ClaudeCodeSessionsWatcher.maybe_handle_special_change is not BaseSessionsWatcher.maybe_handle_special_change
    assert CodexSessionsWatcher.maybe_handle_special_change is BaseSessionsWatcher.maybe_handle_special_change


def test_the_base_hook_is_a_no_op():
    watcher = _Plain()
    assert asyncio.run(BaseSessionsWatcher.maybe_handle_special_change(watcher, None, Change.added, None)) is False
