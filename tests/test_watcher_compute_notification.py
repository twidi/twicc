"""A new row left to the background compute still reaches it when its first live slice fails.

A successful slice notifies the compute itself (after it set the row's mtime, so the compute's
source-age gate applies). A failed one sends nothing; on a file that never changes again, the row
would only be found by the compute's idle backstop, minutes later.
"""

import asyncio
from types import SimpleNamespace

import pytest
from watchfiles import Change

from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.providers import compute_work
from twicc.providers import sessions_watcher as module
from twicc.providers.sessions_watcher import BaseSessionsWatcher, ParsedSessionFile

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("compute_executor_started")]


class _Compute:
    provider = Provider.CODEX
    compute_version = 7


class _Watcher(BaseSessionsWatcher):
    def get_compute(self):
        return _Compute()


@pytest.fixture
def env(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(compute_work, "notify_committed_source_changed",
                        lambda provider, session_id: calls.append((provider, session_id)))
    manager = SimpleNamespace(timeline_verified_message_refs=lambda sid: (), timeline_input_origins=lambda sid: ())
    monkeypatch.setattr("twicc.agent.registry.get_agent_manager_registry",
                        lambda: SimpleNamespace(get=lambda provider: manager))

    def failing_slice(*args, **kwargs):
        raise OSError("read failed")

    monkeypatch.setattr(module, "_sync_live_session_items", failing_slice)
    Project.objects.create(id="-notify", directory=str(tmp_path))
    path = tmp_path / "rollout.jsonl"
    path.write_text('{"type": "session_meta"}\n')
    return SimpleNamespace(calls=calls, path=path)


def slice_new_row(env, *, ready, session_id="legacy"):
    parsed = ParsedSessionFile("-notify", session_id, SessionType.SESSION, env.path.name,
                               compute_ready_on_create=ready)
    with pytest.raises(OSError, match="read failed"):
        asyncio.run(_Watcher().sync_and_broadcast(env.path, parsed, Change.added, None))
    return Session.objects.get(pk=session_id)


def test_a_new_row_whose_first_slice_fails_still_reaches_the_compute(env):
    assert slice_new_row(env, ready=False).compute_version is None
    assert env.calls == [(Provider.CODEX, "legacy")]


def test_a_new_row_computed_on_creation_needs_no_notification(env):
    assert slice_new_row(env, ready=True).compute_version == 7
    assert env.calls == []


def test_an_existing_row_whose_slice_fails_notifies_nothing_new(env):
    Session.objects.create(id="known", project_id="-notify", provider=Provider.CODEX, file_path=env.path.name)
    slice_new_row(env, ready=False, session_id="known")
    assert env.calls == []  # its creation already reached the compute
