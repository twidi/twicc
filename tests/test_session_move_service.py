import asyncio
import os
import threading
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, Mock

import pytest
from asgiref.sync import sync_to_async

from tests.statistics_threads import keep_writer_threads, to_kept_thread
from tests.test_session_move_targets import project
from twicc.agent import session_move_gate as gate
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.core.models import Project, ProjectlessFolder, Session, SessionMoveIntent, TimelineEvent, TimelineKind
from twicc.core.services import projectless_folders, session_move as moves, session_rehome, trust
from twicc.core.services.projectless_copy import CopyError, CopyReport, execute_copy
from twicc.paths import project_id_for_move
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.projects import ensure_projectless_project_sync
from twicc.providers import state
from twicc.providers.claude_code.agent import move_recovery
from twicc.providers.session_move import ProviderMoveResult
from twicc.request_origin import (
    ORIGIN_PAYLOAD_KEY, UI_ORIGIN, agent_cli_origin, human_cli_origin, mcp_external_origin, mcp_session_origin,
    origin_to_payload, rpc_origin,
)
from twicc.trust import ProjectTrustRow, TrustResolution

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


@pytest.fixture
def setup(tmp_path, monkeypatch, provider_home):
    journals = tmp_path / "db"
    source = project(tmp_path / "source", trust=True, trust_imported=True)
    dest = project(tmp_path / "dest", trust=True, trust_imported=True)
    session = Session.objects.create(pk="saved", project=source, file_path="saved.jsonl", provider=Provider.CLAUDE_CODE)
    monkeypatch.setattr("twicc.providers.db_writer._db_write_lock", asyncio.Lock())
    monkeypatch.setattr("twicc.providers.db_writer._db_writer_stop_event", asyncio.Event())
    monkeypatch.setattr(move_recovery, "get_db_dir", lambda: journals)
    monkeypatch.setattr(state, "_states", dict.fromkeys(Provider, state.ProviderState.RUNNING))
    monkeypatch.setattr(state, "read_synced_settings", lambda: {"disabledProviders": []})
    monkeypatch.setattr(gate, "_sessions", {})
    monkeypatch.setattr(moves, "_operations", {})
    monkeypatch.setattr(moves, "_witnesses", {})
    live = [None]
    monkeypatch.setattr(gate, "_live_agent", lambda _: live[0])
    monkeypatch.setattr(moves, "OBSERVATION_SECONDS", 0.1)
    adapter = SimpleNamespace(move_session=AsyncMock(), locate_session=AsyncMock(return_value="unknown"),
                              reconcile_live_policy=AsyncMock(return_value=True))
    monkeypatch.setattr(moves, "_adapter", lambda _: adapter)
    monkeypatch.setattr(trust, "_codex_write", AsyncMock())
    yield SimpleNamespace(src=source, dst=dest, sid=session.pk, live=live, adapter=adapter, journals=journals)
    session_rehome.take_pending_rehomes()


@pytest.mark.parametrize("provider", list(Provider))
@pytest.mark.parametrize("destination", [True, False, None, "inherit"])
@pytest.mark.parametrize("source_trust", [True, False, None])
async def test_trust_matrix_at_execution(setup, provider, destination, source_trust):
    s = setup
    await Session.objects.filter(pk=s.sid).aupdate(provider=provider)
    inherited = destination == "inherit"
    await Project.objects.filter(pk=s.src.pk).aupdate(trust=source_trust, trust_propagation=inherited)
    await Project.objects.filter(pk=s.dst.pk).aupdate(trust=None if inherited else destination,
                                                       worktree_of=s.src if inherited else None)
    preview = await moves.preview_move(s.sid, s.dst.pk)
    s.adapter.move_session.return_value = ProviderMoveResult("busy")
    op = moves.start_move("owner", "id", preview, None)
    await op.task
    trusted = (source_trust if inherited else destination) is True
    assert preview.allows_edit is (not trusted and (provider == Provider.CLAUDE_CODE or source_trust is True))
    if provider == Provider.CLAUDE_CODE and not trusted:
        assert op.phase == "needs_trust"
        s.adapter.move_session.assert_not_awaited()
    else:
        s.adapter.move_session.assert_awaited_once_with(preview.target, None, effective_trust=trusted,
                                                      before_dispatch=ANY)
    await s.dst.arefresh_from_db()
    assert s.dst.trust is (None if inherited else destination)


async def test_changed_trust_during_wait_needs_fresh_confirmation(setup):
    s = setup
    s.live[0] = SimpleNamespace(state=AgentState.ASSISTANT_TURN)
    preview = await moves.preview_move(s.sid, s.dst.pk)
    op = moves.start_move("owner", "id", preview, None, after_turn=True)
    assert not moves.cancel_move("different owner", "id")
    await Project.objects.filter(pk=s.dst.pk).aupdate(trust=False)
    s.live[0].state = AgentState.USER_TURN
    gate.state_changed(s.sid)
    await op.task
    assert (op.phase, op.edit_saved) == ("changed", False)
    s.adapter.move_session.assert_not_awaited()


async def test_watcher_first_and_timeout_after_commit(setup):
    s = setup
    agent = SimpleNamespace(state=AgentState.USER_TURN, set_project=Mock())
    s.live[0] = agent
    entered, release = asyncio.Event(), asyncio.Event()

    async def control(target, actual, **kwargs):
        assert actual is agent
        await kwargs["before_dispatch"](target)
        entered.set()
        await release.wait()
        return ProviderMoveResult("applied")

    s.adapter.move_session.side_effect = control
    op = moves.start_move("owner", "id", await moves.preview_move(s.sid, s.dst.pk), None)
    await asyncio.wait_for(entered.wait(), 2)
    outcome = await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    observed = (await SessionMoveIntent.objects.aget(pk=s.sid)).observed_at
    effect = asyncio.create_task(moves.observe_rehome(outcome, agent))
    await asyncio.sleep(0)
    assert not effect.done()
    release.set()
    assert await effect is agent
    await op.task
    assert op.phase == "succeeded"
    change = await TimelineEvent.objects.aget(session_id=s.sid, kind=TimelineKind.SESSION_PROJECT_CHANGED)
    assert (change.actor, change.via, change.occurred_at) == ("user", "ui", observed)


async def test_reapply_inherited_does_not_make_explicit(setup, monkeypatch):
    s = setup
    await Project.objects.filter(pk=s.src.pk).aupdate(trust_propagation=True)
    await Project.objects.filter(pk=s.dst.pk).aupdate(trust=None, trust_propagation=False, worktree_of=s.src)
    preview = await moves.preview_move(s.sid, s.dst.pk)
    writes = Mock()
    monkeypatch.setattr(trust, "_claude_write", writes)
    s.adapter.move_session.return_value = ProviderMoveResult("needs_trust", s.dst.directory, s.src.directory)
    first = moves.start_move("owner", "first", preview, None)
    await first.task
    writes.assert_not_called()
    with pytest.raises(moves.MoveError, match="invalid_challenge"):
        moves.start_move("other", "retry", preview, None, reapply=True)
    retry = moves.start_move("owner", "retry", await moves.preview_move(s.sid, s.dst.pk), None, reapply=True)
    await retry.task
    assert (retry.phase, retry.directory, retry.trust_root, retry.edit_saved) == (
        "needs_trust", s.dst.directory, s.src.directory, False)
    writes.assert_called_once_with(s.dst.directory, True)
    await s.dst.arefresh_from_db()
    assert (s.dst.trust, s.dst.trust_imported, s.dst.trust_propagation) == (None, True, False)


async def test_wider_root_never_written(setup, monkeypatch):
    s = setup
    await Project.objects.filter(pk=s.dst.pk).aupdate(trust=False)
    writes = Mock()
    monkeypatch.setattr(trust, "_claude_write", writes)
    s.adapter.move_session.return_value = ProviderMoveResult("needs_trust", s.dst.directory, "/wider/git/root")
    first = moves.start_move("owner", "first", await moves.preview_move(s.sid, s.dst.pk),
                             moves.TrustEdit(True, False))
    await first.task
    assert first.edit_saved
    retry = moves.start_move("owner", "retry", await moves.preview_move(s.sid, s.dst.pk), None, reapply=True)
    await retry.task
    assert retry.trust_root == "/wider/git/root"
    assert writes.call_count == 2 and all(call.args == (s.dst.directory, True) for call in writes.call_args_list)
    await s.dst.arefresh_from_db()
    assert (s.dst.trust, s.dst.trust_propagation) == (True, False)


@pytest.mark.parametrize("replace", [True, False])
async def test_replaced_agent_is_not_the_mover(setup, replace):
    s = setup
    original = SimpleNamespace(state=AgentState.USER_TURN, set_project=Mock())
    s.live[0] = original
    entered, release = asyncio.Event(), asyncio.Event()

    async def control(target, agent, **kwargs):
        await kwargs["before_dispatch"](target)
        entered.set()
        await release.wait()
        return ProviderMoveResult("applied" if replace else "failed")

    s.adapter.move_session.side_effect = control
    op = moves.start_move("owner", "id", await moves.preview_move(s.sid, s.dst.pk), None)
    await asyncio.wait_for(entered.wait(), 2)
    outcome = await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    if replace:
        s.live[0] = SimpleNamespace(state=AgentState.USER_TURN)
    effect = asyncio.create_task(moves.observe_rehome(outcome, s.live[0]))
    await asyncio.sleep(0)
    assert effect.done() is replace
    release.set()
    assert await effect is None
    await op.task
    assert op.phase == "awaiting_observation"
    assert gate.unconfirmed_destination(s.sid) == s.dst.pk
    change = await TimelineEvent.objects.aget(session_id=s.sid, kind=TimelineKind.SESSION_PROJECT_CHANGED)
    assert (change.actor, change.via) == (("user", "ui") if replace else ("system", None))


async def test_lost_event_runs_exact_watcher_path(setup, monkeypatch, provider_home):
    from twicc.providers.claude_code import sessions_watcher
    s = setup
    preview = await moves.preview_move(s.sid, s.dst.pk)
    s.adapter.move_session.return_value = ProviderMoveResult("applied")
    s.adapter.locate_session.return_value = "destination"
    seen = []

    async def process(path):
        seen.append(path)
        outcome = await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
        assert outcome
    monkeypatch.setattr(sessions_watcher, "get_watcher", lambda: SimpleNamespace(process_path=process))
    op = moves.start_move("owner", "id", preview, None)
    attempts = []

    async def held_send():
        async with gate.send_admission(s.sid, request_id="msg", origin="browser"):
            attempts.append(await moves._row_project(s.sid))

    await asyncio.gather(op.task, held_send())
    assert seen == [provider_home.claude / "projects" / s.dst.pk / (s.sid + ".jsonl")]
    assert op.phase == "succeeded"
    assert attempts == [s.dst.pk]


async def test_permanently_inconclusive_then_restart_at_destination(setup):
    s = setup
    op = moves.start_move("owner", "first", await moves.preview_move(s.sid, s.dst.pk), None)
    async def lose_reply(target, agent, **kwargs):
        await kwargs["before_dispatch"](target)
        return ProviderMoveResult("uncertain")
    s.adapter.move_session.side_effect = lose_reply
    await op.task
    assert (op.phase, op.settled) == ("awaiting_observation", True)
    with pytest.raises(gate.GateError, match="move_location_unconfirmed"):
        gate.new_ticket(s.sid, "drop", "msg")
    gate._sessions.clear()
    await move_recovery.restore()
    uncertain = await moves.reconcile_move(s.sid, s.dst.pk)
    assert uncertain == "awaiting_observation"
    await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    event = await TimelineEvent.objects.aget(session_id=s.sid, kind=TimelineKind.SESSION_PROJECT_CHANGED)
    assert (event.actor, event.via) == ("user", "ui")
    s.adapter.locate_session.return_value = "destination"
    assert await moves.reconcile_move(s.sid, s.dst.pk) == "succeeded"
    assert s.adapter.locate_session.await_args.args[0].source_id == s.src.pk
    assert gate.unconfirmed_destination(s.sid) is None
    assert await move_recovery.read_move_target(s.sid, s.dst.pk) is None
    assert s.adapter.move_session.await_count == 1
    s.adapter.reconcile_live_policy.assert_not_awaited()


@pytest.mark.parametrize("observe_first", [False, True])
@pytest.mark.parametrize("origin", [UI_ORIGIN, mcp_external_origin("connection", "client")])
async def test_restart_after_native_dispatch_publishes_exactly_one_observed_move(setup, observe_first, origin):
    from twicc.core.services.session_move_attribution import recover_dispatched_moves
    s = setup
    target = (await moves.preview_move(s.sid, s.dst.pk)).target
    await moves.note_move_dispatch(target, origin=origin)
    observe = sync_to_async(session_rehome.rehome_session_sync)
    changes = TimelineEvent.objects.filter(session_id=s.sid, kind=TimelineKind.SESSION_PROJECT_CHANGED)
    if observe_first:
        await observe(s.sid, s.dst.pk)
        assert not await changes.aexists()
    await recover_dispatched_moves()
    await observe(s.sid, s.dst.pk)
    await recover_dispatched_moves()
    assert await changes.values_list("actor", "via", "actor_ref", "actor_name").aget() == origin
    assert not await SessionMoveIntent.objects.filter(pk=s.sid).aexists()
    await observe(s.sid, s.src.pk)
    await observe(s.sid, s.dst.pk)
    assert await changes.filter(actor="system").acount() == 2


async def test_an_intervening_move_invalidates_the_requested_destination(setup):
    s = setup
    target = (await moves.preview_move(s.sid, s.dst.pk)).target
    await moves.note_move_dispatch(target, origin=UI_ORIGIN)
    observe = sync_to_async(session_rehome.rehome_session_sync)
    await observe(s.sid, "another-project")
    await observe(s.sid, s.src.pk)
    await observe(s.sid, s.dst.pk)
    await moves.settle_move_request(target, attribute_to_caller=True)
    changes = TimelineEvent.objects.filter(session_id=s.sid, kind=TimelineKind.SESSION_PROJECT_CHANGED)
    assert await changes.filter(actor="system").acount() == 3
    assert not await SessionMoveIntent.objects.filter(pk=s.sid).aexists()


async def test_uncertain_reply_verified_at_source_cannot_claim_a_later_move(setup):
    s = setup
    async def lose_reply(target, agent, **kwargs):
        await kwargs["before_dispatch"](target)
        return ProviderMoveResult("uncertain")
    s.adapter.move_session.side_effect = lose_reply
    s.adapter.locate_session.return_value = "source"
    op = moves.start_move("owner", "move", await moves.preview_move(s.sid, s.dst.pk), None)
    await op.task
    assert not await SessionMoveIntent.objects.filter(pk=s.sid).aexists()
    await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    change = await TimelineEvent.objects.aget(session_id=s.sid, kind=TimelineKind.SESSION_PROJECT_CHANGED)
    assert (change.actor, change.via) == ("system", None)


async def test_status_never_reasserts_codex_policy(setup):
    s = setup
    await Session.objects.filter(pk=s.sid).aupdate(provider=Provider.CODEX)
    s.live[0] = SimpleNamespace(state=AgentState.USER_TURN, project_id=s.src.pk, _untrusted=False)
    s.adapter.move_session.return_value = ProviderMoveResult("uncertain")
    op = moves.start_move("owner", "first", await moves.preview_move(s.sid, s.dst.pk), None)
    await op.task
    await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    s.adapter.locate_session.return_value = "destination"
    assert await moves.reconcile_move(s.sid, s.dst.pk) == "awaiting_observation"
    s.adapter.reconcile_live_policy.assert_not_awaited()
    retry = await moves.retry_reconciliation("owner", "new", s.sid, s.dst.pk)
    await retry.task
    assert retry.phase == "succeeded"
    s.adapter.reconcile_live_policy.assert_awaited_once_with(op.preview.target, s.live[0], effective_trust=True)
    assert s.adapter.move_session.await_count == 1


async def test_human_edit_wins_over_slow_provider_import(setup, monkeypatch):
    import threading
    from twicc.providers.claude_code import trust as claude_trust
    s = setup
    await Project.objects.filter(pk=s.dst.pk).aupdate(trust=None, trust_imported=False)
    entered, release = threading.Event(), threading.Event()

    def slow_seed(directory):
        entered.set()
        assert release.wait(5)
        return True

    monkeypatch.setattr(trust, "_seed_read", slow_seed)
    seed = asyncio.create_task(trust.resolve_project_trust(s.dst.pk))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        assert (await trust.decide_project_trust(s.dst.pk, False, False))["ok"]
    finally:
        release.set()
    assert (await seed)["state"] is False
    await asyncio.gather(*trust._projection_tasks)
    await s.dst.arefresh_from_db()
    assert (s.dst.trust, s.dst.trust_imported, s.dst.trust_propagation) == (False, True, False)
    assert claude_trust.read_trust(s.dst.directory) is False


async def test_slow_reset_cannot_overwrite_later_editor_decision(setup, monkeypatch):
    import threading
    from twicc.providers.claude_code import trust as claude_trust
    s = setup
    entered, release = threading.Event(), threading.Event()
    real_clear = trust._claude_clear

    def slow_clear(directory):
        entered.set()
        assert release.wait(5)
        real_clear(directory)

    monkeypatch.setattr(trust, "_claude_clear", slow_clear)
    monkeypatch.setattr(trust, "_codex_clear", AsyncMock())
    assert (await trust.decide_project_trust(s.dst.pk, None))["ok"]
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        assert (await trust.decide_project_trust(s.dst.pk, True, False))["ok"]
        await s.dst.arefresh_from_db()
        assert (s.dst.trust, s.dst.trust_propagation) == (True, False)
    finally:
        release.set()
    await asyncio.gather(*trust._projection_tasks)
    assert claude_trust.read_trust(s.dst.directory) is True


async def test_disabled_runtime_after_preview_skips_trust_and_provider(setup):
    s = setup
    await Project.objects.filter(pk=s.dst.pk).aupdate(trust=False)
    s.live[0] = SimpleNamespace(state=AgentState.ASSISTANT_TURN)
    preview = await moves.preview_move(s.sid, s.dst.pk)
    op = moves.start_move("owner", "id", preview, moves.TrustEdit(True, False), after_turn=True)
    state._states[preview.target.provider] = state.ProviderState.STOPPING
    s.live[0].state = AgentState.USER_TURN
    gate.state_changed(s.sid)
    await op.task
    assert (op.phase, op.error, op.edit_saved) == ("changed", "provider_disabled", False)
    await s.dst.arefresh_from_db()
    assert s.dst.trust is False
    s.adapter.move_session.assert_not_awaited()


async def test_cancelled_wait_releases_send_and_discards_edit(setup):
    s = setup
    await Project.objects.filter(pk=s.dst.pk).aupdate(trust=False)
    agent = SimpleNamespace(state=AgentState.ASSISTANT_TURN, pending_requests=())
    s.live[0] = agent
    snapshots = []
    preview = await moves.preview_move(s.sid, s.dst.pk)
    op = moves.start_move("owner", "id", preview, moves.TrustEdit(True, False), after_turn=True,
                          on_change=lambda op: snapshots.append((op.phase, op.queued_count, op.requires_response)))
    sent = []

    async def send():
        async with gate.send_admission(s.sid, origin="browser", request_id="msg"):
            sent.append(await moves._row_project(s.sid))

    dispatch = asyncio.create_task(send())
    await asyncio.sleep(0)
    agent.pending_requests = ("question",)
    gate.state_changed(s.sid)
    assert ("waiting", 1, True) in snapshots
    assert moves.cancel_move("owner", "id")
    await asyncio.gather(op.task, dispatch)
    assert sent == [s.src.pk]
    assert (op.phase, op.edit_saved) == ("cancelled", False)
    await s.dst.arefresh_from_db()
    assert s.dst.trust is False
    s.adapter.move_session.assert_not_awaited()


async def test_busy_without_after_turn_consent_and_disallowed_edits(setup):
    s = setup
    s.live[0] = SimpleNamespace(state=AgentState.ASSISTANT_TURN)
    preview = await moves.preview_move(s.sid, s.dst.pk)
    with pytest.raises(moves.MoveError, match="invalid_edit"):
        moves.start_move("owner", "invalid", preview, moves.TrustEdit(False))
    op = moves.start_move("owner", "immediate", preview, None)
    await asyncio.wait_for(op.task, 1)
    assert op.phase == "changed"
    s.adapter.move_session.assert_not_awaited()


async def test_commit_seen_before_late_effect_keeps_exact_idle_agent(setup):
    s = setup
    agent = SimpleNamespace(state=AgentState.USER_TURN, set_project=Mock())
    s.live[0] = agent
    s.adapter.move_session.return_value = ProviderMoveResult("applied")
    observing = asyncio.Event()
    op = moves.start_move("owner", "id", await moves.preview_move(s.sid, s.dst.pk), None,
                          on_change=lambda op: observing.set() if op.phase == "awaiting_observation" else None)
    await asyncio.wait_for(observing.wait(), 2)
    outcome = await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    await asyncio.wait_for(op.task, 2)
    assert op.phase == "succeeded"
    assert await moves.observe_rehome(outcome, agent) is agent
    assert await moves.observe_rehome(outcome, SimpleNamespace(state=AgentState.USER_TURN)) is None


async def test_status_reconciles_destination_archived_after_apply(setup):
    s = setup
    s.adapter.move_session.return_value = ProviderMoveResult("applied")
    op = moves.start_move("owner", "first", await moves.preview_move(s.sid, s.dst.pk), None)
    await op.task
    assert (op.phase, op.settled) == ("awaiting_observation", True)
    await Project.objects.filter(pk=s.dst.pk).aupdate(archived=True)
    await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    s.adapter.locate_session.return_value = "destination"
    assert await moves.reconcile_move(s.sid, s.dst.pk) == "succeeded"
    s.adapter.move_session.assert_awaited_once()


@pytest.mark.parametrize("intact", [True, False])
@pytest.mark.parametrize("arrival,at_source", [
    ("status", False), ("restart_status", False), ("restart_event", False),
    ("before_initial_sync", False), ("after_initial_sync", False),
    ("before_initial_sync", True), ("after_initial_sync", True), ("restart_event", True),
])
async def test_status_catches_up_a_stale_destination_before_releasing_sends(
    setup, provider_home, monkeypatch, intact, arrival, at_source,
):
    import orjson
    from watchfiles import Change
    from twicc.providers import db_writer
    from twicc.providers.claude_code import initial_sync, session_move as adapter, sessions_watcher

    async def boot_sync():
        await to_kept_thread(initial_sync.sync_all, db_writer.get_thread_queue())
        drained = asyncio.get_running_loop().create_future()
        assert await db_writer.put_thread_message(db_writer.InitialSyncDoneMarker(Provider.CLAUDE_CODE, drained))
        assert await asyncio.wait_for(drained, 5) == 0

    s = setup
    s.adapter.move_session.return_value = ProviderMoveResult("uncertain")
    op = moves.start_move("owner", "move", await moves.preview_move(s.sid, s.dst.pk), None)
    await op.task
    recorded = s.src if at_source else s.dst
    filename = f"{recorded.pk}/{s.sid}.jsonl"
    if at_source:
        await Session.objects.filter(pk=s.sid).aupdate(file_path=filename)
    else:
        await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk, new_file_path=filename)
    original = provider_home.claude / "projects" / filename
    path = provider_home.claude / "projects" / s.dst.pk / (s.sid + ".jsonl")
    original.parent.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = orjson.dumps({"type": "user", "sessionId": s.sid, "uuid": "u1", "cwd": s.dst.directory,
                           "message": {"role": "user", "content": "hello"}}) + b"\n"
    original.write_bytes(record)
    watcher = sessions_watcher.ClaudeCodeSessionsWatcher()
    monkeypatch.setattr(sessions_watcher, "get_watcher", lambda: watcher)
    monkeypatch.setattr(moves, "OBSERVATION_SECONDS", 2)
    s.adapter.locate_session.side_effect = adapter.locate_session
    # Each parameter starts a DB writer: its workers keep their connection and their compiled statements.
    keep_writer_threads(monkeypatch)
    db_writer.start_db_writer()
    try:
        await watcher.process_path(original)
        original.unlink()
        watcher._enqueue(original, Change.deleted)
        await watcher._consumer_task
        assert await Session.objects.filter(pk=s.sid, project_id=recorded.pk, stale=True).aexists()
        assert gate.unconfirmed_destination(s.sid) == s.dst.pk
        if arrival != "status":
            watcher.stop_watcher()
            await watcher._drain_changes()
            watcher = sessions_watcher.ClaudeCodeSessionsWatcher()
            assert path not in watcher._replaced_paths
            gate._sessions.clear()
            await move_recovery.restore()
            assert gate.unconfirmed_destination(s.sid) == s.dst.pk
        if arrival == "after_initial_sync":
            await boot_sync()
        # Both files identify the session. Only the intact history can resume its offset.
        path.write_bytes(record if intact else record.replace(b"hello", b"other"))
        if arrival == "before_initial_sync":
            await boot_sync()
            assert await Session.objects.filter(pk=s.sid, stale=not intact).aexists()
        if arrival == "restart_event":
            watcher._enqueue(path, Change.added)
            await watcher._consumer_task
            assert await Session.objects.filter(pk=s.sid, stale=not intact).aexists()
        process = AsyncMock(wraps=watcher.process_path)
        monkeypatch.setattr(watcher, "process_path", process)
        assert await moves.reconcile_move(s.sid, s.dst.pk) == ("succeeded" if intact else "awaiting_observation")
        if intact and arrival not in ("before_initial_sync", "restart_event"):
            process.assert_awaited_once_with(path)
        else:
            process.assert_not_awaited()
        s.adapter.move_session.assert_awaited_once()
        assert gate.unconfirmed_destination(s.sid) == (None if intact else s.dst.pk)
        assert await Session.objects.filter(pk=s.sid, project_id=s.dst.pk if intact else recorded.pk, stale=not intact).aexists()
    finally:
        watcher.stop_watcher()
        await watcher._drain_changes()
        await session_rehome.wait_rehome_effects()
        await db_writer.stop_db_writer()


async def test_later_root_decline_wins_over_subdirectory_materialization(setup, tmp_path, monkeypatch):
    s = setup
    root = await sync_to_async(project)(tmp_path / "git", trust=None, trust_imported=True)
    child = await sync_to_async(project)(tmp_path / "git" / "sub", trust=None, trust_imported=False)
    # The explicit ancestor lies above the Git repository.
    await Project.objects.filter(pk=s.src.pk).aupdate(directory=str(tmp_path), trust=True, trust_propagation=True)
    monkeypatch.setattr(trust, "_codex_root_key", lambda directory: root.directory if directory.startswith(
        root.directory) else directory)
    first, release, contender = asyncio.Event(), asyncio.Event(), asyncio.Event()
    writes = []

    class RootLock(asyncio.Lock):
        async def acquire(self):
            if self.locked():
                contender.set()
            return await super().acquire()

    lock = RootLock()
    monkeypatch.setitem(trust._projection_locks, root.directory, lock)

    async def write(key, trusted):
        if trusted:
            first.set()
            await release.wait()
        writes.append((key, trusted))
        if not trusted:
            contender.set()

    monkeypatch.setattr(trust, "_codex_write", write)
    assert (await trust.resolve_project_trust(child.pk))["state"] is True
    await asyncio.wait_for(first.wait(), 2)
    try:
        assert (await trust.decide_project_trust(root.pk, False, False))["ok"]
        await asyncio.wait_for(contender.wait(), 2)
        assert not writes
    finally:
        release.set()
        await asyncio.gather(*trust._projection_tasks)
    assert writes == [(root.directory, True), (root.directory, False)]


@pytest.mark.parametrize("case", ["untrusted", "unresolved", "native_root", "unregistered", "collision", "busy", "unavailable"])
async def test_command_refuses_with_reason_and_preserves_location(setup, tmp_path, case):
    from twicc.drop_requests_watcher import execute_drop_payload

    s = setup
    project_input = s.dst.pk
    code = "needs_trust"
    detail = s.dst.directory
    if case in ("untrusted", "unresolved"):
        await Project.objects.filter(pk=s.dst.pk).aupdate(trust=False if case == "untrusted" else None)
    elif case == "unavailable":
        code, detail = "session_unavailable", "invalid_session_metadata"
        await Session.objects.filter(pk=s.sid).aupdate(unavailable_reason=detail)
    elif case == "native_root":
        detail = "/wider/git/root"
        s.adapter.move_session.return_value = ProviderMoveResult("needs_trust", s.dst.directory, detail)
    elif case in ("unregistered", "collision"):
        directory = tmp_path / "new.project"
        directory.mkdir()
        if case == "collision":
            # Both directories have the same provider ID. Only the sibling is registered.
            await sync_to_async(project)(tmp_path / "new-project")
        project_input = str(directory)
        code, detail = "invalid_target", "existing"
    else:
        s.live[0] = SimpleNamespace(state=AgentState.ASSISTANT_TURN)
        code, detail = "move_busy", "turn"
    count = await Project.objects.acount()
    response = await execute_drop_payload({"session_id": s.sid, "project": project_input}, "session:move")
    assert response["status"] == "rejected", response
    error, = response["errors"]
    assert error["code"] == code
    assert detail in error["message"]
    assert await Session.objects.filter(pk=s.sid, project=s.src).aexists()
    assert await Project.objects.acount() == count
    if case != "native_root":
        s.adapter.move_session.assert_not_awaited()


async def test_command_codex_keeps_untrusted_destination(setup):
    from twicc.drop_requests_watcher import execute_drop_payload

    s = setup
    await Session.objects.filter(pk=s.sid).aupdate(provider=Provider.CODEX)
    await Project.objects.filter(pk=s.dst.pk).aupdate(trust=False)

    async def control(target, agent, *, effective_trust, before_dispatch):
        assert effective_trust is False
        await before_dispatch(target)
        await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
        return ProviderMoveResult("applied")

    s.adapter.move_session.side_effect = control
    response = await execute_drop_payload({"session_id": s.sid, "project": s.dst.pk}, "session:move")
    assert response["status"] == "updated", response
    await s.dst.arefresh_from_db()
    assert s.dst.trust is False


async def test_command_reports_trust_revoked_while_waiting(setup):
    from twicc.drop_requests_watcher import execute_drop_payload

    s = setup
    s.live[0] = SimpleNamespace(state=AgentState.ASSISTANT_TURN)
    pending = asyncio.create_task(execute_drop_payload(
        {"session_id": s.sid, "project": s.dst.pk, "after_turn": True}, "session:move"))
    async with asyncio.timeout(3):
        while not moves._operations:
            await asyncio.sleep(.01)
    await Project.objects.filter(pk=s.dst.pk).aupdate(trust=False)
    s.live[0].state = AgentState.USER_TURN
    gate.state_changed(s.sid)
    response = await pending
    assert response["status"] == "rejected"
    assert response["errors"][0]["code"] == "needs_trust"
    assert s.dst.directory in response["errors"][0]["message"]
    s.adapter.move_session.assert_not_awaited()


async def test_command_active_agent_cannot_wait_on_own_turn(setup):
    from twicc.drop_requests_watcher import execute_drop_payload
    from twicc.request_origin import ORIGIN_PAYLOAD_KEY, mcp_session_origin, origin_to_payload

    s = setup
    s.live[0] = SimpleNamespace(state=AgentState.ASSISTANT_TURN)
    payload = {"session_id": s.sid, "project": s.dst.pk, "after_turn": True,
               ORIGIN_PAYLOAD_KEY: origin_to_payload(mcp_session_origin(s.sid))}
    response = await asyncio.wait_for(execute_drop_payload(payload, "session:move"), 2)
    assert response["errors"][0]["code"] == "move_busy"
    assert not moves._operations


# --- projectless sessions (docs/plans/2026-12-05-projectless-sessions-design.md §4.5) ---


@pytest.fixture
def projectless(setup, fresh_data_dir, monkeypatch):
    """Turn the saved session into a projectless session; its session folder is untrusted."""
    monkeypatch.setattr(trust, "_codex_clear", AsyncMock())
    monkeypatch.setattr(projectless_folders, "get_channel_layer", lambda: None)
    folder = os.path.join(projectless_root(), "k3x9q2")
    os.makedirs(folder)
    ProjectlessFolder.objects.create(path=folder, trusted=False)
    home = ensure_projectless_project_sync()
    slot = project_id_for_move(Provider.CLAUDE_CODE, folder)
    Session.objects.filter(pk=setup.sid).update(project=home, projectless_folder=folder, cwd=folder,
                                                 file_path=f"{slot}/{setup.sid}.jsonl")
    return SimpleNamespace(folder=folder, slot=slot, project=home)


async def _set_folder_trust(folder, trusted):
    await ProjectlessFolder.objects.filter(path=folder).aupdate(trusted=trusted)


@pytest.mark.parametrize("provider", list(Provider))
@pytest.mark.parametrize("folder_trusted", [False, True])
async def test_source_trust_is_folder_decision(setup, projectless, provider, folder_trusted):
    s = setup
    await Session.objects.filter(pk=s.sid).aupdate(provider=provider)
    await _set_folder_trust(projectless.folder, folder_trusted)
    # The decision of the projectless project row itself never counts.
    await Project.objects.filter(pk=PROJECTLESS_PROJECT_ID).aupdate(trust=not folder_trusted)

    preview = await moves.preview_move(s.sid, s.dst.pk)

    assert preview.target.source_directory == projectless.folder
    assert preview.source == ProjectTrustRow(PROJECTLESS_PROJECT_ID, projectless.folder, None, folder_trusted, False)
    assert preview.source_trust == TrustResolution(folder_trusted, PROJECTLESS_PROJECT_ID, "self")
    assert preview.destination_trust.state is True
    assert not preview.allows_edit
    # The execution rebuilds the same snapshot: the provider is asked, the preview did not change.
    s.adapter.move_session.return_value = ProviderMoveResult("busy")
    op = moves.start_move("owner", "id", preview, None)
    await op.task
    assert (op.phase, op.error) == ("changed", "move_busy")
    s.adapter.move_session.assert_awaited_once()


async def test_folder_decision_change_after_preview_is_a_change(setup, projectless):
    s = setup
    preview = await moves.preview_move(s.sid, s.dst.pk)
    await _set_folder_trust(projectless.folder, True)
    op = moves.start_move("owner", "id", preview, None)
    await op.task
    assert (op.phase, op.error) == ("changed", "move_changed")
    s.adapter.move_session.assert_not_awaited()


async def test_move_out_keeps_other_sessions(setup, projectless):
    s = setup
    await Session.objects.acreate(pk="neighbor", project=projectless.project, provider=Provider.CLAUDE_CODE,
                                  file_path=f"{projectless.slot}/neighbor.jsonl",
                                  projectless_folder=projectless.folder, cwd=projectless.folder)

    async def control(target, agent, **kwargs):
        assert (target.source_directory, target.source_slot) == (projectless.folder, projectless.slot)
        await kwargs["before_dispatch"](target)
        await sync_to_async(session_rehome.rehome_session_sync)(
            s.sid, s.dst.pk, new_file_path=f"{s.dst.pk}/{s.sid}.jsonl")
        return ProviderMoveResult("applied")

    s.adapter.move_session.side_effect = control
    op = moves.start_move("owner", "id", await moves.preview_move(s.sid, s.dst.pk), None)
    await op.task

    assert op.phase == "succeeded"
    moved = await Session.objects.values_list("project_id", "projectless_folder").aget(pk=s.sid)
    assert moved == (s.dst.pk, None)
    neighbor = await Session.objects.values_list("project_id", "projectless_folder").aget(pk="neighbor")
    assert neighbor == (PROJECTLESS_PROJECT_ID, projectless.folder)
    assert await ProjectlessFolder.objects.filter(path=projectless.folder).aexists()
    assert os.path.isdir(projectless.folder)


async def test_reconciled_move_out_leaves_no_folder(setup, projectless):
    s = setup

    async def lose_reply(target, agent, **kwargs):
        await kwargs["before_dispatch"](target)
        return ProviderMoveResult("uncertain")

    s.adapter.move_session.side_effect = lose_reply
    op = moves.start_move("owner", "first", await moves.preview_move(s.sid, s.dst.pk), None)
    await op.task
    assert (op.phase, op.settled) == ("awaiting_observation", True)
    recorded = await move_recovery.read_move_target(s.sid, s.dst.pk)
    assert (recorded.source_directory, recorded.source_slot) == (projectless.folder, projectless.slot)

    await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    s.adapter.locate_session.return_value = "destination"
    assert await moves.reconcile_move(s.sid, s.dst.pk) == "succeeded"
    assert await Session.objects.values_list("project_id", "projectless_folder").aget(pk=s.sid) == (s.dst.pk, None)
    assert gate.unconfirmed_destination(s.sid) is None


async def test_recorded_reconciliation_after_rehome_has_no_source(setup, projectless):
    s = setup
    target = (await moves.preview_move(s.sid, s.dst.pk)).target
    await moves.note_move_dispatch(target, origin=UI_ORIGIN)
    await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    await moves.settle_move_request(target, attribute_to_caller=True)
    s.adapter.locate_session.return_value = "destination"

    assert await moves.reconcile_move(s.sid, s.dst.pk) == "succeeded"
    located = s.adapter.locate_session.await_args.args[0]
    assert (located.source_id, located.source_directory, located.source_slot) == (PROJECTLESS_PROJECT_ID, None, None)
    assert (located.destination_id, located.destination_directory) == (s.dst.pk, s.dst.directory)


async def test_reconcile_at_source_reads_folder_decision(setup, projectless):
    s = setup
    await Session.objects.filter(pk=s.sid).aupdate(provider=Provider.CODEX)
    await _set_folder_trust(projectless.folder, True)
    s.live[0] = SimpleNamespace(state=AgentState.USER_TURN, project_id=PROJECTLESS_PROJECT_ID, _untrusted=False)
    s.adapter.move_session.return_value = ProviderMoveResult("uncertain")
    op = moves.start_move("owner", "first", await moves.preview_move(s.sid, s.dst.pk), None)
    await op.task
    assert op.phase == "awaiting_observation"

    s.adapter.locate_session.return_value = "source"
    assert await moves.reconcile_move(s.sid, s.dst.pk) == "changed"
    assert gate.unconfirmed_destination(s.sid) is None


@pytest.mark.parametrize("form", ["id", "root", "folder", "inside"])
async def test_command_refuses_projectless_destination(setup, projectless, form):
    from twicc.drop_requests_watcher import execute_drop_payload

    s = setup
    # An ordinary source: projectless is never a destination.
    await Session.objects.filter(pk=s.sid).aupdate(project=s.src, projectless_folder=None, file_path="saved.jsonl")
    inside = os.path.join(projectless.folder, "sub")
    os.makedirs(inside)
    requested = {"id": PROJECTLESS_PROJECT_ID, "root": projectless_root(),
                 "folder": projectless.folder, "inside": inside}[form]

    response = await execute_drop_payload({"session_id": s.sid, "project": requested}, "session:move")

    assert response["status"] == "rejected", response
    error, = response["errors"]
    assert (error["field"], error["code"]) == ("project", "projectless_destination")
    assert await Session.objects.filter(pk=s.sid, project=s.src).aexists()
    s.adapter.move_session.assert_not_awaited()


async def test_command_moves_projectless_source(setup, projectless):
    from twicc.drop_requests_watcher import execute_drop_payload

    s = setup

    async def control(target, agent, **kwargs):
        await kwargs["before_dispatch"](target)
        await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
        return ProviderMoveResult("applied")

    s.adapter.move_session.side_effect = control
    response = await execute_drop_payload({"session_id": s.sid, "project": s.dst.pk}, "session:move")

    assert response["status"] == "updated", response
    assert await Session.objects.values_list("project_id", "projectless_folder").aget(pk=s.sid) == (s.dst.pk, None)


# --- copy of the session folder (spec §4.5) ---


def _write(directory, relative, text="data"):
    path = os.path.join(directory, relative)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(text)


def _read(*parts):
    with open(os.path.join(*parts)) as handle:
        return handle.read()


def _rehome_on_apply(s, check=None):
    async def control(target, agent, **kwargs):
        if check:
            check()
        await kwargs["before_dispatch"](target)
        await sync_to_async(session_rehome.rehome_session_sync)(
            s.sid, s.dst.pk, new_file_path=f"{s.dst.pk}/{s.sid}.jsonl")
        return ProviderMoveResult("applied")
    return control


async def test_copy_runs_before_provider_move(setup, projectless):
    s = setup
    _write(projectless.folder, "notes/plan.md", "hello")
    seen = []
    s.adapter.move_session.side_effect = _rehome_on_apply(s, lambda: seen.append(
        _read(s.dst.directory, "notes", "plan.md")))

    op = moves.start_move("owner", "id", await moves.preview_move(s.sid, s.dst.pk), None,
                          copy=moves.CopyRequest(None))
    await op.task

    assert op.phase == "succeeded"
    assert seen == ["hello"]
    assert op.copy_report.copied == ("notes/plan.md",)
    # The session folder is never changed.
    assert _read(projectless.folder, "notes", "plan.md") == "hello"


async def test_copy_failure_stops_move(setup, projectless, monkeypatch):
    s = setup
    partial = CopyReport(("a.txt",), ("b.txt",), (), (), "[Errno 28] No space left on device")

    def fail(*args, **kwargs):
        raise CopyError("copy_failed", partial)

    monkeypatch.setattr(moves, "execute_copy", fail)
    op = moves.start_move("owner", "id", await moves.preview_move(s.sid, s.dst.pk), None,
                          copy=moves.CopyRequest(None))
    await op.task

    assert (op.phase, op.error, op.settled) == ("failed", "copy_failed", True)
    assert op.copy_report == partial
    s.adapter.move_session.assert_not_awaited()
    assert gate.unconfirmed_destination(s.sid) is None
    assert await Session.objects.filter(pk=s.sid, project_id=PROJECTLESS_PROJECT_ID).aexists()


async def test_other_move_errors_keep_their_phase(setup, projectless, monkeypatch):
    s = setup
    copies = Mock()
    monkeypatch.setattr(moves, "execute_copy", copies)
    preview = await moves.preview_move(s.sid, s.dst.pk)
    await _set_folder_trust(projectless.folder, True)
    op = moves.start_move("owner", "id", preview, None, copy=moves.CopyRequest(None))
    await op.task

    assert (op.phase, op.error, op.copy_report) == ("changed", "move_changed", None)
    copies.assert_not_called()
    s.adapter.move_session.assert_not_awaited()


async def test_copy_after_turn_includes_late_files(setup, projectless):
    s = setup
    _write(projectless.folder, "early.txt")
    await _set_folder_trust(projectless.folder, True)
    s.live[0] = SimpleNamespace(state=AgentState.ASSISTANT_TURN)
    s.adapter.move_session.return_value = ProviderMoveResult("busy")
    op = moves.start_move("owner", "id", await moves.preview_move(s.sid, s.dst.pk), None, after_turn=True,
                          copy=moves.CopyRequest(None))
    await asyncio.sleep(0.05)
    assert op.phase == "waiting"
    # The agent writes a file during its turn, after the preview.
    _write(projectless.folder, "late.txt")
    s.live[0].state = AgentState.USER_TURN
    gate.state_changed(s.sid)
    await op.task

    assert op.copy_report.copied == ("early.txt", "late.txt")
    assert os.path.isfile(os.path.join(s.dst.directory, "late.txt"))
    s.adapter.move_session.assert_awaited_once()


async def test_copy_refused_for_project_source(setup, monkeypatch):
    s = setup
    copies = Mock()
    monkeypatch.setattr(moves, "execute_copy", copies)
    preview = await moves.preview_move(s.sid, s.dst.pk)

    with pytest.raises(moves.MoveError, match="copy_not_available"):
        moves.start_move("owner", "id", preview, None, copy=moves.CopyRequest(None))

    assert not moves._operations
    assert gate.unconfirmed_destination(s.sid) is None
    copies.assert_not_called()
    # The same move without the copy runs.
    s.adapter.move_session.return_value = ProviderMoveResult("busy")
    op = moves.start_move("owner", "id", preview, None)
    await op.task
    s.adapter.move_session.assert_awaited_once()


@pytest.mark.parametrize("copy", [
    "all", moves.CopyRequest(1), moves.CopyRequest(None, {"a"}), moves.CopyRequest(None, frozenset({1})),
    moves.CopyRequest(None, frozenset(), 1),
])
async def test_copy_request_shape_is_checked(setup, projectless, copy):
    s = setup
    with pytest.raises(moves.MoveError, match="invalid_move"):
        moves.start_move("owner", "id", await moves.preview_move(s.sid, s.dst.pk), None, copy=copy)
    assert not moves._operations


async def test_reapply_never_copies_and_keeps_report(setup, projectless, monkeypatch):
    from twicc.core.services.session_move_socket import MoveSocket

    s = setup
    _write(projectless.folder, "notes.md")
    copies = Mock(wraps=execute_copy)
    monkeypatch.setattr(moves, "execute_copy", copies)
    monkeypatch.setattr(trust, "_claude_write", Mock())
    s.adapter.move_session.return_value = ProviderMoveResult("needs_trust", s.dst.directory, s.dst.directory)
    first = moves.start_move("owner", "first", await moves.preview_move(s.sid, s.dst.pk), None,
                             copy=moves.CopyRequest(None))
    await first.task
    assert first.phase == "needs_trust"
    assert first.copy_report.copied == ("notes.md",)

    s.adapter.move_session.return_value = None
    s.adapter.move_session.side_effect = _rehome_on_apply(s)
    # The dialog sends its copy request again with the answer: it is ignored.
    retry = moves.start_move("owner", "retry", await moves.preview_move(s.sid, s.dst.pk), None, reapply=True,
                             copy=moves.CopyRequest(None, overwrite_all=True))
    await retry.task

    assert retry.phase == "succeeded"
    copies.assert_called_once()
    assert retry.copy is None and retry.copy_report is first.copy_report
    snapshot = MoveSocket(AsyncMock()).snapshot(retry)
    assert snapshot["copy_report"]["copied"] == ["notes.md"]


async def test_revalidation_after_copy(setup, projectless, monkeypatch):
    s = setup
    _write(projectless.folder, "notes.md")
    started, release = threading.Event(), threading.Event()

    def slow_copy(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return execute_copy(*args, **kwargs)

    monkeypatch.setattr(moves, "execute_copy", slow_copy)
    op = moves.start_move("owner", "id", await moves.preview_move(s.sid, s.dst.pk), None,
                          copy=moves.CopyRequest(None))
    assert await asyncio.to_thread(started.wait, 2)
    # The copy runs off the event loop: the loop serves this change meanwhile.
    await Project.objects.filter(pk=s.dst.pk).aupdate(trust=False)
    release.set()
    await op.task

    assert (op.phase, op.error) == ("changed", "move_changed")
    assert op.copy_report.copied == ("notes.md",)
    s.adapter.move_session.assert_not_awaited()


async def test_cancel_during_copy_keeps_partial_report(setup, projectless, monkeypatch):
    s = setup
    started = threading.Event()

    def stoppable(*args, cancelled, **kwargs):
        started.set()
        assert cancelled.wait(5)
        return CopyReport(("a.txt",), (), (), (), "cancelled")

    monkeypatch.setattr(moves, "execute_copy", stoppable)
    op = moves.start_move("owner", "id", await moves.preview_move(s.sid, s.dst.pk), None,
                          copy=moves.CopyRequest(None))
    assert await asyncio.to_thread(started.wait, 2)
    op.task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await op.task

    assert (op.phase, op.error) == ("cancelled", "move_cancelled")
    assert op.copy_report == CopyReport(("a.txt",), (), (), (), "cancelled")
    s.adapter.move_session.assert_not_awaited()


@pytest.mark.parametrize("origin", [
    agent_cli_origin("caller"), mcp_session_origin("caller"), mcp_external_origin("connection", "Client"),
    rpc_origin("token"), None,
])
async def test_command_copy_human_cli_only(setup, projectless, origin):
    from twicc.drop_requests_watcher import execute_drop_payload

    s = setup
    _write(projectless.folder, "notes.md")
    _write(s.dst.directory, "kept.md", "destination")
    _write(projectless.folder, "kept.md", "source")
    s.adapter.move_session.side_effect = _rehome_on_apply(s)
    caller = {} if origin is None else {ORIGIN_PAYLOAD_KEY: origin_to_payload(origin)}

    for options in ({"copy_files": True}, {"copy_to": "sub"}, {"overwrite": True}):
        payload = {"session_id": s.sid, "project": s.dst.pk, **options, **caller}
        response = await execute_drop_payload(payload, "session:move")
        assert response["status"] == "rejected", response
        assert [error["code"] for error in response["errors"]] == ["copy_not_allowed"]
        assert "copy" not in response
    s.adapter.move_session.assert_not_awaited()
    assert not os.path.exists(os.path.join(s.dst.directory, "notes.md"))

    # A person at the CLI.
    payload = {"session_id": s.sid, "project": s.dst.pk, "copy_files": True,
               ORIGIN_PAYLOAD_KEY: origin_to_payload(human_cli_origin())}
    response = await execute_drop_payload(payload, "session:move")
    assert response["status"] == "updated", response
    assert response["copy"] == {"copied": ["notes.md"], "overwritten": [], "skipped": ["kept.md"], "excluded": []}
    assert _read(s.dst.directory, "kept.md") == "destination"


@pytest.mark.parametrize("options", [{"copy_to": "sub"}, {"overwrite": True}, {"copy_files": "yes"},
                                     {"copy_files": True, "copy_to": 3}])
async def test_command_copy_options_need_copy_files(setup, projectless, options):
    from twicc.drop_requests_watcher import execute_drop_payload

    s = setup
    payload = {"session_id": s.sid, "project": s.dst.pk, **options,
               ORIGIN_PAYLOAD_KEY: origin_to_payload(human_cli_origin())}
    response = await execute_drop_payload(payload, "session:move")
    assert [error["code"] for error in response["errors"]] == ["invalid_move"]
    s.adapter.move_session.assert_not_awaited()


async def test_command_reports_copy_after_provider_failure(setup, projectless):
    from twicc.drop_requests_watcher import execute_drop_payload

    s = setup
    _write(projectless.folder, "notes.md")
    _write(projectless.folder, "kept.md", "source")
    _write(os.path.join(s.dst.directory, "sub"), "kept.md", "destination")
    s.adapter.move_session.return_value = ProviderMoveResult("failed")
    payload = {"session_id": s.sid, "project": s.dst.pk, "copy_files": True, "copy_to": "sub", "overwrite": True,
               ORIGIN_PAYLOAD_KEY: origin_to_payload(human_cli_origin())}
    response = await execute_drop_payload(payload, "session:move")

    assert response["status"] == "rejected", response
    assert [error["code"] for error in response["errors"]] == ["move_failed"]
    # The copied files stay: no rollback.
    assert response["copy"] == {"copied": ["notes.md"], "overwritten": ["kept.md"], "skipped": [], "excluded": []}
    assert _read(s.dst.directory, "sub", "kept.md") == "source"


async def test_command_copy_refused_for_project_source(setup):
    from twicc.drop_requests_watcher import execute_drop_payload

    s = setup
    payload = {"session_id": s.sid, "project": s.dst.pk, "copy_files": True,
               ORIGIN_PAYLOAD_KEY: origin_to_payload(human_cli_origin())}
    response = await execute_drop_payload(payload, "session:move")
    assert [error["code"] for error in response["errors"]] == ["copy_not_available"]
    assert "copy" not in response
    s.adapter.move_session.assert_not_awaited()
