"""Committed title maps cannot replace choices with stale placeholders or echoes."""

import asyncio
import queue
from types import SimpleNamespace
from unittest.mock import Mock

import orjson
import pytest

from django.db import transaction

from tests.live_sync_helpers import MERGE_RULES, merge_live_updates
from tests.statistics_threads import keep_writer_threads
from twicc import title_echo
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionItem, SessionType
from twicc.providers.claude_code import titles
from twicc.providers.claude_code.compute import get_compute
from twicc.providers.compute_base import BaseSessionCompute, ComputeApplyResult
from twicc.providers.live_sync import LiveSyncLimits, LiveSyncUpdates, RawLiveSlice

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def clean_guards(monkeypatch):
    monkeypatch.setattr(title_echo, "_automatic_title_echoes", {})
    keep_writer_threads(monkeypatch)


@pytest.fixture
def source():
    return Session.objects.create(id="source", project=Project.objects.create(id="title-compute-project"),
                                  provider=Provider.CLAUDE_CODE, user_message_count=1)


def user_line():
    return {"type": "user", "uuid": "user-one", "message": {"role": "user", "content": "First message"}}


def provider_line(target="source", title="Provider"):
    return {"type": "custom-title", "sessionId": target, "customTitle": title}


def full_message(source, lines):
    for number, line in enumerate(lines, 1):
        SessionItem.objects.create(session=source, line_num=number, content=orjson.dumps(line).decode())
    results = queue.Queue()
    get_compute().compute_session_metadata(source.id, results, run_id=0)
    messages = [orjson.loads(raw) for raw in list(results.queue)]
    return next(msg for msg in messages if msg["type"] == "session_complete")


def live_apply(source, lines, tmp_path):
    path = tmp_path / "source.jsonl"
    path.write_bytes(b"".join(orjson.dumps(line) + b"\n" for line in lines))
    return get_compute().sync_session_slice(source.id, path, limits=LiveSyncLimits()).updates


def test_full_compute_ships_separate_maps(source):
    msg = full_message(source, [user_line(), provider_line()])
    assert msg["placeholder_titles"] == {source.id: "First message"}
    assert msg["provider_titles"] == {source.id: "Provider"}
    assert "titles" not in msg


@pytest.mark.parametrize("path", ["full", "live"])
def test_stale_placeholder_cannot_replace_user_title(source, tmp_path, path):
    if path == "full":
        msg = full_message(source, [user_line()])
        Session.objects.filter(id=source.id).update(title="User choice", title_origin="user")
        result = BaseSessionCompute.apply_session_complete(msg)
    else:
        # Keep the compute snapshot from before the explicit writer commits.
        Session.objects.filter(id=source.id).update(title="User choice", title_origin="user")
        data = orjson.dumps(user_line()) + b"\n"
        file = tmp_path / "source.jsonl"
        file.write_bytes(data)
        with transaction.atomic():
            result = get_compute()._sync_session_slice(source, file, RawLiveSlice([data], len(data), False, len(data)))
    source.refresh_from_db()
    assert (source.title, source.title_origin) == ("User choice", "user")
    assert result.title_updated_session_ids == ()


@pytest.mark.parametrize("path", ["base", "claude", "full"])
def test_claude_manual_old_title_bypasses_legacy_text_echo_guard(source, path):
    Session.objects.filter(id=source.id).update(title="User choice", title_origin="user")
    title_echo.record_automatic_title_push(source.id, "Automatic")
    if path == "full":
        BaseSessionCompute.apply_session_complete({"session_id": source.id, "history_facts": [],
                                                   "provider_titles": {source.id: "Automatic"}})
    elif path == "base":
        BaseSessionCompute.apply_session_title(get_compute(), source.id, "Automatic")
    else:
        get_compute().apply_session_title(source.id, "Automatic")
    source.refresh_from_db()
    assert (source.title, source.title_origin) == ("Automatic", "user")


@pytest.mark.parametrize("path", ["live", "full"])
@pytest.mark.parametrize("origin", ["", "auto", "user"])
@pytest.mark.parametrize("old_title", [None, "Before", "Provider"])
def test_changed_target_ids_only_include_committed_changes(source, tmp_path, path, origin, old_title):
    target = Session.objects.create(
        id="target", project=source.project, file_path="target.jsonl", title=old_title, title_origin=origin,
    )
    lines = [provider_line(target.id), provider_line("missing")]
    if path == "live":
        result = live_apply(source, lines, tmp_path)
    else:
        result = BaseSessionCompute.apply_session_complete(full_message(source, lines))
    target.refresh_from_db()
    assert (target.title, target.title_origin) == ("Provider", "auto" if old_title is None else origin)
    assert result.title_updated_session_ids == (() if old_title == "Provider" else (target.id,))


@pytest.mark.parametrize("path", ["live", "full"])
def test_placeholder_then_provider_has_provider_precedence(source, tmp_path, path):
    lines = [provider_line(), user_line()]
    if path == "live":
        result = live_apply(source, lines, tmp_path)
    else:
        result = BaseSessionCompute.apply_session_complete(full_message(source, lines))
    source.refresh_from_db()
    assert (source.title, source.title_origin) == ("Provider", "auto")
    assert result.title_updated_session_ids == (source.id,)


def test_merged_slices_deduplicate_changed_targets():
    empty = LiveSyncUpdates.empty()
    assert empty.title_updated_session_ids == ()
    left = empty._replace(title_updated_session_ids=("b", "a"))
    right = empty._replace(title_updated_session_ids=("b", "c"))
    assert merge_live_updates(left, right).title_updated_session_ids == ("b", "a", "c")


def test_merged_slices_keep_the_folded_ancestor():
    empty = LiveSyncUpdates.empty()
    folded = empty._replace(folded_ancestor_id="root")
    assert merge_live_updates(folded, empty).folded_ancestor_id == "root"
    assert merge_live_updates(empty, folded).folded_ancestor_id == "root"
    assert merge_live_updates(empty, empty).folded_ancestor_id is None


def test_every_live_sync_field_has_a_merge_rule():
    assert set(MERGE_RULES) == set(LiveSyncUpdates._fields)


def test_merged_slices_keep_the_workflow_signals_of_both():
    empty = LiveSyncUpdates.empty()
    left = empty._replace(workflow_signals=("started",))
    right = empty._replace(workflow_signals=("ended",))
    assert merge_live_updates(left, right).workflow_signals == ("started", "ended")


@pytest.mark.parametrize("path", ["live", "full"])
@pytest.mark.parametrize("source_hidden", [False, True])
@pytest.mark.parametrize("target_state", ["changed", "unchanged", "echo", "hidden", "empty"])
def test_other_target_broadcasts_follow_target_visibility(
    source, tmp_path, monkeypatch, path, source_hidden, target_state,
):
    from watchfiles import Change
    from twicc import search
    from twicc.providers import db_writer
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
    from twicc.providers.sessions_watcher import ParsedSessionFile

    Session.objects.filter(id=source.id).update(hidden=source_hidden, title="Source", title_origin="user")
    source.refresh_from_db()
    target = Session.objects.create(
        id="target", project=source.project, provider=Provider.CLAUDE_CODE, file_path="target.jsonl",
        title="Provider" if target_state == "unchanged" else "Before", title_origin="user",
        user_message_count=0 if target_state == "empty" else 1, hidden=target_state == "hidden",
    )
    if target_state == "echo":
        title_echo.record_automatic_title_push(target.id, "Provider")
    lines = [user_line(), provider_line(target.id), provider_line(target.id), provider_line(source.id, "Source")]
    events = []

    async def capture(group, event):
        if path == "full":
            assert not db_writer._db_write_lock.locked()
        events.append(event["data"])

    channel = SimpleNamespace(group_send=capture)
    monkeypatch.setattr(db_writer, "get_channel_layer", lambda: channel)
    monkeypatch.setattr(search, "is_initialized", lambda: False)
    if path == "full":
        message = full_message(source, lines)
    else:
        file = tmp_path / "source.jsonl"
        file.write_bytes(b"".join(orjson.dumps(line) + b"\n" for line in lines))

    async def scenario():
        db_writer.start_db_writer()
        run_id = None
        try:
            if path == "full":
                run_id, _ = db_writer.arm_compute_completion(
                    Provider.CLAUDE_CODE, display_session_ids=set(), total_display=0,
                )
                await db_writer._process_compute_message({**message, "run_id": run_id})
            else:
                watcher = ClaudeCodeSessionsWatcher()
                parsed = ParsedSessionFile(source.project_id, source.id, SessionType.SESSION, str(file))
                await watcher._process_parsed_session_change(file, parsed, Change.modified, channel)
        finally:
            if run_id is not None:
                db_writer._compute_states.pop(run_id, None)
                db_writer._compute_done_events.pop(run_id, None)
            await db_writer.stop_db_writer()

    asyncio.run(scenario())
    target.refresh_from_db()
    assert (target.title, target.title_origin) == ("Provider", "user")
    updates = [event["session"] for event in events if event["type"] == "session_updated"]
    assert [s["id"] for s in updates].count(source.id) == (0 if source_hidden else 1)
    target_updates = [s for s in updates if s["id"] == target.id]
    assert len(target_updates) == (1 if target_state in {"changed", "echo"} else 0)
    if target_updates:
        assert (target_updates[0]["title"], target_updates[0]["title_origin"]) == ("Provider", "user")


def test_full_broadcast_deduplicates_source_ancestor_and_targets(monkeypatch):
    from twicc.providers import db_writer

    sent = []

    async def capture(session_id):
        assert not db_writer._db_write_lock.locked()
        sent.append(session_id)

    monkeypatch.setattr(db_writer, "broadcast_session_updated", capture)
    monkeypatch.setattr(BaseSessionCompute, "apply_session_complete", staticmethod(
        lambda _: ComputeApplyResult("applied", "ancestor", ("source", "ancestor", "target", "target")),
    ))

    async def scenario():
        db_writer.start_db_writer()
        run_id, _ = db_writer.arm_compute_completion(Provider.CLAUDE_CODE, display_session_ids=set(), total_display=0)
        try:
            await db_writer._process_compute_message({
                "type": "session_complete", "provider": Provider.CLAUDE_CODE, "run_id": run_id,
                "session_id": "source",
            })
        finally:
            db_writer._compute_states.pop(run_id, None)
            db_writer._compute_done_events.pop(run_id, None)
            await db_writer.stop_db_writer()

    asyncio.run(scenario())
    assert sent == ["source", "ancestor", "target"]


def test_live_merged_slices_broadcast_changed_target_once(source, tmp_path, monkeypatch):
    from watchfiles import Change
    from twicc import search
    from twicc.providers import db_writer, sessions_watcher
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
    from twicc.providers.sessions_watcher import ParsedSessionFile

    target = Session.objects.create(id="target", project=source.project, provider=Provider.CLAUDE_CODE,
                                    file_path="target.jsonl", title="Before", title_origin="user", user_message_count=1)
    file = tmp_path / "source.jsonl"
    file.write_bytes(b"".join(orjson.dumps(line) + b"\n" for line in [
        provider_line(target.id, "Intermediate"), provider_line(target.id),
    ]))
    sent = []

    async def capture(group, event):
        sent.append(event["data"])

    def merged_sync(compute, session_id, path, limits, timeline_since, verified_final_refs=None, get_input_origins=None,
                    **rows):
        # Two slices: each reads its own session row (the watcher's row is the one before the first).
        first = compute.sync_session_slice(session_id, path, limits=LiveSyncLimits(max_lines=1),
                                           timeline_since=timeline_since, verified_final_refs=verified_final_refs,
                                           get_input_origins=get_input_origins)
        second = compute.sync_session_slice(session_id, path, limits=LiveSyncLimits(max_lines=1),
                                           timeline_since=timeline_since, verified_final_refs=verified_final_refs,
                                           get_input_origins=get_input_origins)
        assert first.updates.title_updated_session_ids == (target.id,)
        assert second.updates.title_updated_session_ids == (target.id,)
        return second._replace(updates=merge_live_updates(first.updates, second.updates))

    monkeypatch.setattr(sessions_watcher, "_sync_live_session_items", merged_sync)
    monkeypatch.setattr(search, "is_initialized", lambda: False)

    async def scenario():
        db_writer.start_db_writer()
        try:
            watcher = ClaudeCodeSessionsWatcher()
            parsed = ParsedSessionFile(source.project_id, source.id, SessionType.SESSION, str(file))
            await watcher._process_parsed_session_change(file, parsed, Change.modified,
                                                        SimpleNamespace(group_send=capture))
        finally:
            await db_writer.stop_db_writer()

    asyncio.run(scenario())
    updates = [event["session"] for event in sent if event["type"] == "session_updated"]
    target_updates = [session for session in updates if session["id"] == target.id]
    assert len(target_updates) == 1
    assert (target_updates[0]["title"], target_updates[0]["title_origin"]) == ("Provider", "user")


@pytest.fixture
def ordered_coordinator(monkeypatch):
    from twicc.providers.claude_code import title_publication
    from twicc.providers.claude_code.title_sync import TitleSyncCoordinator

    coordinator = TitleSyncCoordinator()
    monkeypatch.setattr(title_publication, '_coordinator', coordinator)
    return coordinator


def attach_ordered(source, coordinator):
    from twicc.providers.claude_code.title_publication import attach_claude_process_locked, title_state_transaction
    with title_state_transaction():
        attach_claude_process_locked(source.id, 'process')
    source.refresh_from_db()


def rename_lines(title='A'):
    return [
        {'type': 'user', 'uuid': 'manual', 'message': {'role': 'user', 'content':
            f'<command-name>/rename</command-name><command-args>{title}</command-args>'}},
        {'type': 'user', 'uuid': 'success', 'parentUuid': 'manual', 'message': {'role': 'user', 'content':
            f'<local-command-stdout>Session renamed to: {title}</local-command-stdout>'}},
        provider_line(title=title),
    ]


@pytest.mark.parametrize('mode', ['live', 'full'])
def test_predecision_observation_cannot_restore_title(source, tmp_path, ordered_coordinator, mode):
    from twicc.providers.claude_code.title_publication import title_state_transaction
    from twicc.providers.claude_code.title_sync import SourceCursor, TitleObservation
    attach_ordered(source, ordered_coordinator)
    if mode == 'full':
        prepared = full_message(source, [provider_line(title='A')])
    with title_state_transaction():
        Session.objects.filter(pk=source.id).update(title='B', title_origin='auto')
        decision = ordered_coordinator.accept_decision(source.id, 'B')
        assert ordered_coordinator.start_dispatch(decision, SourceCursor(
            source.id, source.storage_incarnation, source.history_epoch, 1))
        ordered_coordinator.observe((TitleObservation(SourceCursor(source.id, source.storage_incarnation, source.history_epoch, 2),
                           source.id, 'title', 'B', None, None),))
        ordered_coordinator.acknowledge(decision, success=True, boundary=SourceCursor(
            source.id, source.storage_incarnation, source.history_epoch, 2))
    result = BaseSessionCompute.apply_session_complete(prepared) if mode == 'full' else live_apply(
        source, [provider_line(title='A')], tmp_path)
    source.refresh_from_db()
    assert (source.title, source.title_origin) == ('B', 'auto')
    assert result.title_updated_session_ids == ()


@pytest.mark.parametrize('mode', ['live', 'full'])
def test_manual_old_title_after_own_echo_is_preserved(source, tmp_path, ordered_coordinator, monkeypatch, mode):
    from twicc.providers.claude_code.title_publication import title_state_transaction
    from twicc.providers.claude_code.title_sync import SourceCursor
    attach_ordered(source, ordered_coordinator)
    Session.objects.filter(pk=source.id).update(title='B', title_origin='user')
    correction = Mock()
    monkeypatch.setattr(titles, 'rename_session_in_jsonl', correction)
    with title_state_transaction():
        decision = ordered_coordinator.accept_decision(source.id, 'B')
        assert ordered_coordinator.start_dispatch(decision, SourceCursor(
            source.id, source.storage_incarnation, source.history_epoch, 0))
    lines = [provider_line(title='B'), *rename_lines()]
    result = BaseSessionCompute.apply_session_complete(full_message(source, lines)) if mode == 'full' else live_apply(
        source, lines, tmp_path)
    source.refresh_from_db()
    assert (source.title, source.title_origin) == ('A', 'user')
    assert ordered_coordinator.current_decision(source.id) is None
    assert result.title_updated_session_ids == (source.id,)
    correction.assert_not_called()


@pytest.mark.parametrize('mode', ['live', 'full'])
def test_apply_rollback_replays_manual_title_once(source, tmp_path, ordered_coordinator, monkeypatch, mode):
    from django.db import DatabaseError
    from twicc.core.models import TimelineEvent
    from tests.timeline_helpers import mark_known
    attach_ordered(source, ordered_coordinator)
    Session.objects.filter(pk=source.id).update(title='B', title_origin='user')
    mark_known(source.id, source.project_id)
    lines = rename_lines()
    message = full_message(source, lines) if mode == 'full' else None
    original = BaseSessionCompute._write_provider_title
    def fail_after_write(sid, title):
        original(sid, title)
        raise DatabaseError('Injected SQL phase failure')
    with monkeypatch.context() as patch:
        patch.setattr(BaseSessionCompute, '_write_provider_title', staticmethod(fail_after_write))
        with pytest.raises(DatabaseError):
            if mode == 'full':
                BaseSessionCompute.apply_session_complete(message)
            else:
                live_apply(source, lines, tmp_path)
    assert Session.objects.get(pk=source.id).title == 'B'
    assert not TimelineEvent.objects.filter(session_id=source.id, kind='title.changed').exists()
    if mode == 'full':
        BaseSessionCompute.apply_session_complete(message)
    else:
        source.refresh_from_db()
        live_apply(source, lines, tmp_path)
    assert Session.objects.get(pk=source.id).title == 'A'
    events = list(TimelineEvent.objects.filter(session_id=source.id, kind='title.changed'))
    assert len(events) == 1
    assert events[0].data['new'] == 'A'


def test_live_overflow_parent_is_recovered_after_storage_insert(source, tmp_path, ordered_coordinator):
    attach_ordered(source, ordered_coordinator)
    Session.objects.filter(pk=source.id).update(title='B', title_origin='user')
    lines = [rename_lines()[0] | {'uuid': f'command-{n}'} for n in range(130)]
    lines.append(rename_lines()[1] | {'parentUuid': 'command-0'})
    live_apply(source, lines, tmp_path)
    source.refresh_from_db()
    assert source.title == 'A'


@pytest.mark.parametrize('value', ['Legacy   title', 'L' * 201, 'L' * 250])
@pytest.mark.parametrize('existing', [False, True])
@pytest.mark.parametrize('mode', ['full', 'live'])
def test_historical_provider_title_retains_exact_representation(source, value, existing, mode, tmp_path):
    from tests.timeline_helpers import mark_known
    from twicc.core.models import TimelineEvent
    mark_known(source.id, source.project_id)
    Session.objects.filter(pk=source.id).update(title=value if existing else '', title_origin='')
    if mode == 'full':
        message = full_message(source, [provider_line(title=value)])
        BaseSessionCompute.apply_session_complete(message)
    else:
        live_apply(source, [provider_line(title=value)], tmp_path)
    source.refresh_from_db()
    assert source.title == value
    assert source.title_origin == ''
    if existing:
        assert not TimelineEvent.objects.filter(session_id=source.id, kind='title.changed').exists()


@pytest.mark.parametrize('mode', ['full', 'live'])
def test_empty_provider_title_cannot_clear_existing_title(source, mode, tmp_path):
    from tests.timeline_helpers import mark_known
    from twicc.core.models import TimelineEvent
    mark_known(source.id, source.project_id)
    Session.objects.filter(pk=source.id).update(title='Kept', title_origin='user')
    if mode == 'full':
        message = full_message(source, [provider_line(title='')])
        BaseSessionCompute.apply_session_complete(message)
    else:
        live_apply(source, [provider_line(title='')], tmp_path)
    source.refresh_from_db()
    assert (source.title, source.title_origin) == ('Kept', 'user')
    assert not TimelineEvent.objects.filter(session_id=source.id, kind='title.changed').exists()
