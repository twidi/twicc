"""Title requests follow indexed live updates and deliberate closing events."""

import asyncio
import importlib
import queue
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
from django.test import RequestFactory
from django.utils import timezone
from watchfiles import Change

from twicc import search, title_auto_task
from twicc.agent.base_agent import BaseAgent
from twicc.agent.base_manager import BaseAgentManager
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.core.models import ProcessRun, Project, Session, SessionItem, SessionType
from twicc.core.prepared_models import prepared_refresh
from twicc.core.services.session_update import apply_session_archived_change
from twicc.providers import db_writer
from twicc.providers.helpers import AgentSettings
from twicc.providers.sessions_watcher import IndexingRequest, ParsedSessionFile, SessionChangeResult
from tests.db_write_helpers import run_with_direct_writes, run_with_writer
from tests.row_copies import own_copies
from tests.row_snapshots import built_once
from tests.statistics_threads import keep_writer_threads

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def kept_writer_threads(monkeypatch):
    # Each test starts a DB writer or a compute executor: its workers keep their connection and their compiled queries.
    keep_writer_threads(monkeypatch)


def write_lock_held():
    """Whether the real DB write lock is held (no lock exists under direct writes)."""
    return db_writer._db_write_lock is not None and db_writer._db_write_lock.locked()


@pytest.fixture
def requests(monkeypatch):
    recorded = []

    def record(session_id, *, closing=False, run=None):
        assert not write_lock_held()
        recorded.append((session_id, closing))

    monkeypatch.setattr(title_auto_task, "request_title_check", record)
    monkeypatch.setattr(search, "is_initialized", lambda: False)
    return recorded


def session_file(provider_home, provider, session_id="title-trigger", *, user=True):
    if provider == Provider.CLAUDE_CODE:
        path = provider_home.claude / "projects" / "-tmp-title-project" / f"{session_id}.jsonl"
        records = [{"type": "user", "uuid": "message-one", "cwd": "/tmp/title-project",
                    "timestamp": "2026-10-04T12:00:00Z",
                    "message": {"role": "user", "content": "Implement automatic session titles"}}]
        if not user:
            records = [{"type": "assistant", "uuid": "answer-one", "cwd": "/tmp/title-project",
                        "timestamp": "2026-10-04T12:00:00Z", "message": {
                            "id": "msg-one", "role": "assistant", "model": "claude-sonnet-4-5",
                            "content": [{"type": "text", "text": "Working on it"}]}}]
    else:
        path = provider_home.codex / "sessions" / "2026" / "10" / "04" / f"rollout-{session_id}.jsonl"
        records = [
            {"type": "session_meta", "payload": {"id": session_id, "cwd": "/tmp/title-project", "source": "cli",
                                                  "history_mode": "paginated"}},
            {"type": "event_msg", "timestamp": "2026-10-04T12:00:00Z", "payload": {
                "type": "item_completed", "turn_id": "turn-one", "item": {
                    "type": "UserMessage", "id": "message-one",
                    "content": [{"type": "text", "text": "Implement automatic session titles", "text_elements": []}],
                } if user else {"type": "AgentMessage", "id": "answer-one", "content": [
                    {"type": "Text", "text": "Working on it"}]},
            }},
        ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records))
    return path


def watcher_for(provider):
    module = importlib.import_module(f"twicc.providers.{provider.value}.sessions_watcher")
    name = "ClaudeCodeSessionsWatcher" if provider == Provider.CLAUDE_CODE else "CodexSessionsWatcher"
    return getattr(module, name)()


# ``session_file`` dates its lines 2026-10-04: freeze the clock one day later so the content storage sees a hot session.
@pytest.mark.parametrize("provider", list(Provider))
@pytest.mark.parametrize(("search_failure", "user"), [(False, True), (True, True), (False, False)])
@pytest.mark.usefixtures("frozen_now")
@pytest.mark.frozen_now_at(datetime(2026, 10, 5, 12, tzinfo=UTC))
def test_live_indexed_lines_request_outside_lock_without_search_dependency(
    provider_home, monkeypatch, requests, provider, search_failure, user,
):
    """Only a new user message can make a title check due: other lines request nothing."""
    path = session_file(provider_home, provider, user=user)
    watcher = watcher_for(provider)
    project = Project.objects.create(id="title-project", directory="/tmp/title-project")
    # Without a new user message, an earlier one keeps the session's live updates published.
    session = Session.objects.create(id="title-trigger", project=project, provider=provider,
                                     compute_version=watcher.get_compute().compute_version,
                                     title="Existing title", title_origin="user", user_message_count=0 if user else 1)
    if provider == Provider.CODEX:
        metadata = path.read_bytes().splitlines(keepends=True)[0]
        SessionItem.objects.create(session=session, line_num=1, content=metadata.decode().strip())
        session.last_offset = len(metadata)
        session.last_line = 1
        session.save(update_fields=["last_offset", "last_line"])
    parsed = ParsedSessionFile(project.id, session.id, SessionType.SESSION, str(path))
    if search_failure:
        async def failed_index(*args):
            raise OSError("search unavailable")
        monkeypatch.setattr(watcher, "_index_messages_for_search", failed_index)

    async def scenario():
        channel = SimpleNamespace(group_send=AsyncMock())
        result = await watcher._process_parsed_session_change(path, parsed, Change.modified, channel)
        assert result.indexing is not None, result
        assert result.indexing.new_line_nums
        # The slice hands its new message to search itself.
        assert [message.text for message in result.indexing.search_messages] == [
            "Implement automatic session titles" if user else "Working on it"]
        assert await SessionItem.objects.filter(session_id=session.id).acount() > 0

    # Real writer: the request must be made once the write lock is released.
    run_with_writer(scenario)
    assert requests == ([(session.id, False)] if user else [])


@pytest.mark.parametrize("case", [
    "deleted", "no-user-message", "subagent", "missing-indexed", "not-ready", "no-indexing",
])
def test_live_request_requires_indexed_top_level_ready_session(tmp_path, monkeypatch, requests, case):
    watcher = watcher_for(Provider.CLAUDE_CODE)
    session = Session.objects.create(
        id="gated", project=Project.objects.create(id="gates"), provider=Provider.CLAUDE_CODE,
        type=SessionType.SUBAGENT if case == "subagent" else SessionType.SESSION,
        compute_version=0 if case == "not-ready" else watcher.get_compute().compute_version,
    )
    path = tmp_path / "gated.jsonl"
    path.write_text("{}\n")
    parsed = ParsedSessionFile(session.project_id, session.id, session.type, str(path), title="Known")
    # Every other gate is open: each case closes exactly one.
    indexing = None if case in ("deleted", "no-indexing") else IndexingRequest(
        "absent" if case == "missing-indexed" else session.id,
        [1], False, new_user_messages=case != "no-user-message",
    )
    monkeypatch.setattr(watcher, "sync_and_broadcast", AsyncMock(
        return_value=SessionChangeResult("drained", indexing=indexing),
    ))
    monkeypatch.setattr(watcher, "_index_messages_for_search", AsyncMock())

    async def scenario():
        await watcher._process_parsed_session_change(
            path, parsed, Change.deleted if case == "deleted" else Change.modified, None,
        )

    run_with_direct_writes(scenario)
    assert requests == []


def manager_agent(provider, session, *, ephemeral=False):
    module = importlib.import_module(f"twicc.providers.{provider.value}.agent.manager")
    name = "ClaudeCodeAgentManager" if provider == Provider.CLAUDE_CODE else "CodexAgentManager"
    manager = getattr(module, name)()
    agent_class = type("TriggerAgent", (BaseAgent,), {"provider": provider})
    agent = agent_class(session.id, session.project_id, "/tmp/title-project", AgentSettings(), ephemeral=ephemeral)
    agent._old_runs_purged = True
    agent._first_user_turn_reached = True
    manager._agents[session.id] = agent
    return manager, agent


@pytest.mark.parametrize("provider", list(Provider))
def test_real_resume_registration_permanently_revokes_previous_final_check(monkeypatch, provider):
    from twicc.title_ownership import authorize_final_title_check, title_run_is_current

    session = Session.objects.create(id="resume-final", project=Project.objects.create(id="resume-project"),
                                     provider=provider)
    manager, old = manager_agent(provider, session)
    old._set_state(AgentState.DEAD)
    final = authorize_final_title_check(manager, old)
    manager._agents.pop(session.id)
    assert title_run_is_current(final)
    agent = type(old)(session.id, session.project_id, "/tmp/title-project", AgentSettings())
    monkeypatch.setattr(agent, "start", AsyncMock())
    monkeypatch.setattr(manager, "_broadcast_session_updated", AsyncMock())
    monkeypatch.setattr(manager, "_on_state_change", AsyncMock())
    monkeypatch.setattr(manager, "_ensure_timeout_monitor_running", lambda: None)
    run_with_direct_writes(lambda: BaseAgentManager._register_and_start(manager, agent, "Resume", resume=True))
    assert manager._agents[session.id] is agent
    assert not title_run_is_current(final)
    # Even after the replacement ends, the old final authorization stays revoked.
    manager._agents.pop(session.id)
    assert not title_run_is_current(final)


@pytest.mark.parametrize("provider", list(Provider))
@pytest.mark.parametrize("reason", [
    "manual", "force", "archived", "shutdown", "startup-failed", "apply-settings", "switch-hybrid",
    "cron_restart_timeout", "timeout_starting", "timeout_user_turn", "timeout_assistant_turn", "cli-exit", None,
])
def test_dead_requests_only_deliberate_stop_after_real_manager_cleanup(monkeypatch, requests, provider, reason):
    def create():
        return Session.objects.create(id="closing", project=Project.objects.create(id="close-project"),
                                      provider=provider)

    # The same two rows for every reason of a provider: created once per run (see ``tests/row_snapshots.py``).
    session = own_copies(built_once(f"title_check_triggers.closing.{provider.value}", create))
    manager, agent = manager_agent(provider, session)
    now = timezone.now()
    agent.process_run = ProcessRun.objects.create(
        session_id=session.id, provider=provider, started_at=now, last_state_change_at=now,
        state=AgentState.USER_TURN.value,
    )
    agent._set_state(AgentState.DEAD)
    agent.kill_reason = reason
    recorded = []

    def record(session_id, *, closing=False, run=None):
        assert not write_lock_held()
        assert session_id not in manager._agents
        assert agent.process_run is None
        assert run is not None and run.agent is agent and run.final
        recorded.append((session_id, closing))

    monkeypatch.setattr(title_auto_task, "request_title_check", record)
    # Real writer: the closing request must be made once the write lock is released.
    run_with_writer(lambda: manager._on_state_change(agent))
    prepared_refresh(session)
    assert session.last_stopped_at is not None
    assert not ProcessRun.objects.filter(session_id=session.id).exists()
    assert recorded == ([(session.id, True)] if reason in {"manual", "force", "archived"} else [])


@pytest.mark.parametrize("provider", list(Provider))
@pytest.mark.parametrize("reason", ["manual", "force"])
def test_ephemeral_dead_never_requests_title(requests, provider, reason):
    session = SimpleNamespace(id="ephemeral", project_id="ephemeral-project")
    manager, agent = manager_agent(provider, session, ephemeral=True)
    agent._set_state(AgentState.DEAD)
    agent.kill_reason = reason
    run_with_direct_writes(lambda: manager._on_state_change(agent))
    assert requests == []
    assert not Session.objects.filter(id=session.id).exists()


@pytest.mark.parametrize("provider", list(Provider))
def test_user_turn_finished_does_not_request_title(monkeypatch, requests, provider):
    session = Session.objects.create(id="finished", project=Project.objects.create(id="finish-project"), provider=provider)
    manager, agent = manager_agent(provider, session)
    agent._set_state(AgentState.USER_TURN)
    if provider == Provider.CLAUDE_CODE:
        monkeypatch.setattr(manager, "_apply_pending_settings", AsyncMock())
    run_with_direct_writes(lambda: manager._on_state_change(agent))
    assert requests == []
    assert session.id in manager._agents


@pytest.mark.parametrize("already_dead", [False, True])
def test_archive_transition_requests_after_all_teardown(monkeypatch, requests, already_dead):
    from twicc.agent import registry
    from twicc import terminal

    session = Session.objects.create(id="archive", project=Project.objects.create(id="archive-project"))
    events = []

    async def kill(session_id, *, reason):
        assert session_id == session.id and reason == "archived"
        assert requests == []
        events.append("kill")
        return not already_dead

    def kill_tmux(scope):
        assert scope == f"s:{session.id}"
        assert requests == []
        assert not ProcessRun.objects.filter(session_id=session.id).exists()
        events.append("tmux")

    now = timezone.now()
    ProcessRun.objects.create(session_id=session.id, provider=session.provider, started_at=now,
                              last_state_change_at=now, state=AgentState.DEAD.value)
    monkeypatch.setattr(registry, "get_agent_manager_registry", lambda: SimpleNamespace(
        kill_agent=kill, active_session_ids=lambda: frozenset() if already_dead else frozenset({session.id}),
    ))
    monkeypatch.setattr(terminal, "kill_all_tmux_terminals", kill_tmux)
    # Real writer: the closing request must be made once the write lock is released.
    run_with_writer(lambda: apply_session_archived_change(session, True))
    prepared_refresh(session)
    assert session.archived is True
    assert events == ["kill", "tmux"]
    assert requests == [(session.id, True)]


@pytest.mark.parametrize("before,after", [(True, True), (True, False), (False, False)])
def test_archive_without_false_to_true_transition_requests_nothing(monkeypatch, requests, before, after):
    from twicc.agent import registry
    from twicc import terminal

    session = Session.objects.create(id="archive-repeat", project=Project.objects.create(id="archive-repeat-project"),
                                     archived=before)
    monkeypatch.setattr(registry, "get_agent_manager_registry", lambda: SimpleNamespace(
        kill_agent=AsyncMock(), active_session_ids=frozenset,
    ))
    monkeypatch.setattr(terminal, "kill_all_tmux_terminals", lambda scope: None)
    run_with_direct_writes(lambda: apply_session_archived_change(session, after))
    assert requests == []


@pytest.mark.parametrize("dry_run", [False, True])
def test_bulk_archive_requests_only_final_selected_ids(monkeypatch, requests, dry_run):
    from twicc import views

    project = Project.objects.create(id="bulk-project")
    Session.objects.bulk_create([
        Session(id=session_id, project=project, file_path=f"{session_id}.jsonl",
                **{"user_message_count": 1, "created_at": timezone.now(), "mtime": 0, **options})
        for session_id, options in [
            ("selected-one", {}), ("selected-two", {}), ("active", {}), ("became-active", {}),
            ("archived", {"archived": True}), ("pinned", {"pinned": "project"}),
            ("hidden", {"hidden": True}), ("subagent", {"type": SessionType.SUBAGENT}),
            ("empty", {"user_message_count": 0}), ("recent", {"mtime": 10**12}),
        ]
    ])
    snapshots = iter([frozenset({"active"}), frozenset({"active", "became-active"})])
    registry = SimpleNamespace(active_session_ids=lambda: next(snapshots))
    monkeypatch.setattr(views, "get_agent_manager_registry", lambda: registry)
    monkeypatch.setattr(views, "kill_all_tmux_terminals", lambda scope: None)
    request = RequestFactory().post("/api/sessions/bulk-archive/", data=orjson.dumps({
        "older_than": "2026-10-04T12:00:00Z", "scope": "project", "project_id": project.id,
        "dry_run": dry_run,
    }), content_type="application/json")

    async def scenario():
        response = await views.bulk_archive_sessions(request)
        if views._DETACHED_TASKS:
            await asyncio.gather(*views._DETACHED_TASKS)
        return orjson.loads(response.content)

    # Real writer: the closing requests must be made once the write lock is released.
    result = run_with_writer(scenario)
    assert result["count"] == (3 if dry_run else 2)
    assert set(requests) == (set() if dry_run else {("selected-one", True), ("selected-two", True)})
    archived = dict(Session.objects.filter(
        id__in=["selected-one", "active", "became-active"]).values_list("id", "archived"))
    assert archived == {"selected-one": not dry_run, "active": False, "became-active": False}


@pytest.mark.parametrize("provider", list(Provider))
def test_startup_initial_sync_does_not_request_title(provider_home, requests, provider):
    session_file(provider_home, provider, "startup-title")
    initial_sync = importlib.import_module(f"twicc.providers.{provider.value}.initial_sync")
    output = queue.Queue()
    initial_sync.sync_all(output)
    payloads = [payload for payload in output.queue if isinstance(payload, db_writer.CreateSessionPayload)]
    assert len(payloads) == 1

    async def scenario():
        for payload in payloads:
            await db_writer.run_under_db_write_lock(lambda payload=payload: db_writer._process_thread_message(payload))

    run_with_direct_writes(scenario)
    assert Session.objects.filter(id="startup-title").exists()
    assert SessionItem.objects.filter(session_id="startup-title").exists()
    assert requests == []
