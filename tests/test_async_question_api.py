"""Authenticated hydration and committed question updates for every browser."""

import asyncio
import builtins
import glob
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from django.db import transaction
from django.urls import Resolver404, resolve

from tests.async_question_helpers import open_question, record_calls, spy
from tests.async_question_helpers import resolve as resolve_by_line
from tests.db_write_helpers import run_with_direct_writes, run_with_writer
from tests.row_copies import own_copies
from tests.row_snapshots import built_once
from tests.statistics_threads import keep_writer_threads
from twicc import views
from twicc.auth.session_auth import bind_session
from twicc.core.enums import Provider
from twicc.core.models import AsyncQuestionState, Project, Session, SessionItem, SessionType
from twicc.core.prepared_models import prepared_refresh
from twicc.core.services import async_questions as service
from twicc.core.services import question_live_set
from twicc.providers.codex.agent.manager import CodexAgentManager

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def kept_writer_threads(monkeypatch):
    # A test starts a DB writer or a compute executor: its workers keep their connection and their compiled queries.
    keep_writer_threads(monkeypatch)


def question_url(session):
    return f"/api/projects/{session.project_id}/sessions/{session.id}/async-questions/"


def loaded(session_id, item_ids=()):
    """What a snapshot load answers: the live set, plus the session's widget flag."""
    widget = Session.objects.filter(id=session_id).values_list("question_widget", flat=True).first()
    return {**question_live_set.memory_snapshot(session_id, item_ids=item_ids), "widget_enabled": widget is not False}


def _session_rows():
    return Session.objects.create(
        id="api-session", project=Project.objects.create(id="api-project", directory="/tmp"),
        provider=Provider.CODEX, file_path="api.jsonl",
    )


@pytest.fixture
def session():
    # The same two rows for every test: created once per run (see ``tests/row_snapshots.py``).
    return own_copies(built_once("async_question_api.session", _session_rows))


@pytest.fixture
def ready_session(session):
    open_question(session.id, "q1", line=1)
    return session


@pytest.fixture
def authenticated_client(client, settings):
    settings.TWICC_PASSWORD_HASH = "test-password-hash"
    settings.TWICC_DEV_LOCAL_BYPASS = False
    auth = client.session
    bind_session(auth, settings.TWICC_PASSWORD_HASH)
    auth.save()
    return client


@pytest.fixture
def layer(monkeypatch):
    layer = SimpleNamespace(group_send=AsyncMock())
    monkeypatch.setattr("twicc.providers.codex.question_snapshots.get_channel_layer", lambda: layer)
    monkeypatch.setattr("twicc.core.services.session_update.get_channel_layer", lambda: layer)
    return layer


def updates(layer):
    return [call.args[1]["data"] for call in layer.group_send.await_args_list
            if call.args[1]["data"]["type"] == "async_questions_updated"]


def test_snapshot_requires_existing_authentication(client, session, settings):
    settings.TWICC_PASSWORD_HASH = "test-password-hash"
    settings.TWICC_DEV_LOCAL_BYPASS = False
    assert client.get(question_url(session)).status_code == 401


def test_authenticated_empty_snapshot_is_read_only(authenticated_client, session):
    result = authenticated_client.get(question_url(session))
    assert result.status_code == 200
    assert result.json() == {"revision": 0, "batches": [], "resolutions": {}, "widget_enabled": True}
    assert not AsyncQuestionState.objects.exists()


def test_snapshot_does_not_depend_on_loaded_message_range(authenticated_client, ready_session):
    result = authenticated_client.get(question_url(ready_session) + "?after=1000&before=2000").json()
    assert [batch["item_id"] for batch in result["batches"]] == ["q1"]
    assert result["revision"] > 0
    assert result == loaded(ready_session.id)


def test_snapshot_contains_ready_batches_and_only_the_asked_resolutions(authenticated_client, ready_session):
    open_question(ready_session.id, "q2", line=2)
    service.dismiss_question_batch(ready_session.id, "q1", request_id="dismiss-1")
    result = authenticated_client.get(question_url(ready_session)).json()
    assert [(batch["item_id"], batch["status"]) for batch in result["batches"]] == [("q2", "ready")]
    assert result["resolutions"] == {}
    asked = authenticated_client.get(question_url(ready_session) + "?item_ids=q1&item_ids=q2&item_ids=unknown").json()
    assert asked["resolutions"] == {"q1": {"status": "dismissed", "request_id": "dismiss-1"}}
    assert asked["batches"] == result["batches"]


def test_snapshot_load_makes_no_question_query(authenticated_client, ready_session, query_log):
    query_log.clear()
    body = authenticated_client.get(question_url(ready_session) + "?item_ids=q1").json()
    assert [batch["item_id"] for batch in body["batches"]] == ["q1"]
    assert query_log.count("core_asyncquestionstate") == 0


def test_load_returns_a_resolution_resolved_long_ago(authenticated_client, ready_session):
    resolve_by_line(ready_session.id, "q1", request_id="r1")
    for number in range(2, 30):
        open_question(ready_session.id, f"q{number}", line=2 * number)
        resolve_by_line(ready_session.id, f"q{number}")
    body = authenticated_client.get(question_url(ready_session) + "?item_ids=q1").json()
    assert body["batches"] == []
    assert body["resolutions"] == {"q1": {"status": "sent", "request_id": "r1"}}


def test_load_keeps_only_valid_item_ids(authenticated_client, ready_session, monkeypatch):
    calls = spy(monkeypatch, question_live_set, "memory_snapshot")
    longest = "x" * 128
    response = authenticated_client.get(
        question_url(ready_session) + f"?item_ids=&item_ids={'x' * 129}&item_ids={longest}&item_ids=q1"
    )
    assert response.status_code == 200
    assert list(calls[-1]["item_ids"]) == [longest, "q1"]
    many = "&".join(f"item_ids=id{number}" for number in range(150))
    assert authenticated_client.get(question_url(ready_session) + "?" + many).status_code == 200
    assert list(calls[-1]["item_ids"]) == [f"id{number}" for number in range(100)]


def test_load_revision_taken_before_session_row(authenticated_client, ready_session, monkeypatch):
    order = record_calls(monkeypatch, [(question_live_set, "memory_snapshot"), (views, "_resolve_session_or_404")])
    assert authenticated_client.get(question_url(ready_session)).status_code == 200
    assert order == ["memory_snapshot", "_resolve_session_or_404"]


def test_disabled_widget_retains_question_state(authenticated_client, ready_session):
    ready_session.question_widget = False
    ready_session.save(update_fields=["question_widget"])
    result = authenticated_client.get(question_url(ready_session)).json()
    assert result["widget_enabled"] is False
    assert result["batches"][0]["item_id"] == "q1"


def test_other_provider_returns_disabled_empty_snapshot(authenticated_client, session):
    session.provider = Provider.CLAUDE_CODE
    session.save(update_fields=["provider"])
    assert authenticated_client.get(question_url(session)).json() == {
        "revision": 0, "batches": [], "resolutions": {}, "widget_enabled": False,
    }


def test_other_provider_answers_empty_snapshot_even_with_a_live_entry(authenticated_client, ready_session):
    """The provider of the session row decides, not the live set (the row is read after it)."""
    Session.objects.filter(id=ready_session.id).update(provider=Provider.CLAUDE_CODE)
    assert authenticated_client.get(question_url(ready_session) + "?item_ids=q1").json() == {
        "revision": 0, "batches": [], "resolutions": {}, "widget_enabled": False,
    }


@pytest.mark.parametrize("field,value", [("hidden", True), ("type", SessionType.SUBAGENT),
                                       ("parent_session_id", "parent")])
def test_snapshot_rejects_hidden_sessions_and_subagents(authenticated_client, ready_session, field, value):
    """A live entry does not bypass the session scope: the row is still resolved."""
    session = ready_session
    if field == "parent_session_id":
        Session.objects.create(id="parent", project=session.project, provider=Provider.CODEX)
    setattr(session, field, value)
    session.save(update_fields=[field])
    assert authenticated_client.get(question_url(session)).status_code == 404


def test_snapshot_rejects_wrong_project_and_unknown_session(authenticated_client, session):
    assert authenticated_client.get(question_url(session).replace("api-project", "wrong-project")).status_code == 404
    assert authenticated_client.get(question_url(session).replace("api-session", "unknown")).status_code == 404


def test_snapshot_is_get_only(authenticated_client, session):
    assert authenticated_client.post(question_url(session)).status_code == 405


def test_snapshot_has_no_subagent_or_share_route(session):
    endpoint = resolve(question_url(session)).func
    assert resolve("/share/token/async-questions/").func is not endpoint
    with pytest.raises(Resolver404):
        resolve(f"/api/projects/{session.project_id}/sessions/parent/subagent/{session.id}/async-questions/")


def dismiss_ws(monkeypatch, session, *, item_id="q1", request_id="dismiss-1", manager=None):
    from twicc.asgi import WSConsumer

    manager = manager or CodexAgentManager()
    monkeypatch.setattr("twicc.providers.codex.ws.get_agent_manager_registry",
                        lambda: SimpleNamespace(get=lambda *_: manager))
    monkeypatch.setattr("twicc.providers.codex.ws.ensure_provider_running", lambda *_: None)
    consumer = WSConsumer()
    consumer.send_json = AsyncMock()

    async def run():
        await consumer.receive_json({"type": "codex_dismiss_async_question", "session_id": session.id,
                                     "item_id": item_id, "request_id": request_id})

    run_with_direct_writes(run)
    return consumer


def test_ws_dismiss_uses_gated_manager_and_correlated_ack(monkeypatch, ready_session):
    """The ack forwards the manager's snapshot unchanged."""
    snapshot = loaded(ready_session.id, ["q1"])
    manager = SimpleNamespace(dismiss_async_question=AsyncMock(return_value=snapshot))
    consumer = dismiss_ws(monkeypatch, ready_session, manager=manager)
    manager.dismiss_async_question.assert_awaited_once_with(ready_session.id, "q1", request_id="dismiss-1")
    consumer.send_json.assert_awaited_once_with({"type": "async_question_dismissed", "session_id": ready_session.id,
                                               "item_id": "q1", "request_id": "dismiss-1", "snapshot": snapshot})


def test_ws_dismiss_preserves_transcript_and_never_starts_turn(monkeypatch, ready_session, layer):
    original = '{"type":"event_msg","payload":{"text":"Keep the menu?"}}'
    SessionItem.objects.create(session=ready_session, line_num=1, content=original)
    manager = CodexAgentManager()
    manager.send_to_session = AsyncMock()
    consumer = dismiss_ws(monkeypatch, ready_session, manager=manager)
    manager.send_to_session.assert_not_awaited()
    assert SessionItem.objects.get(session=ready_session).content == original
    expected = {"q1": {"status": "dismissed", "request_id": "dismiss-1"}}
    assert consumer.send_json.await_args.args[0]["snapshot"]["resolutions"] == expected
    assert updates(layer)[0]["snapshot"]["resolutions"] == expected
    assert len(updates(layer)) == 1


@pytest.mark.parametrize("resolution", ["dismissed", "sent"])
def test_ws_dismiss_resolved_known_batch_is_idempotent(monkeypatch, ready_session, layer, resolution):
    if resolution == "dismissed":
        service.dismiss_question_batch(ready_session.id, "q1", request_id="first")
    else:
        resolve_by_line(ready_session.id, "q1", request_id="first")
    prior = loaded(ready_session.id, ["q1"])
    assert prior["resolutions"] == {"q1": {"status": resolution, "request_id": "first"}}
    layer.group_send.reset_mock()
    consumer = dismiss_ws(monkeypatch, ready_session, request_id="second")
    frame = consumer.send_json.await_args.args[0]
    assert frame["type"] == "async_question_dismissed"
    assert frame["request_id"] == "second"
    assert frame["snapshot"] == prior
    layer.group_send.assert_not_awaited()


@pytest.mark.parametrize("item_id", ["missing", ["q1"], ""])
def test_ws_dismiss_errors_are_correlated(monkeypatch, ready_session, layer, item_id):
    consumer = dismiss_ws(monkeypatch, ready_session, item_id=item_id)
    frame = consumer.send_json.await_args.args[0]
    assert frame["type"] == "error"
    assert frame["code"] == ("async_questions_stale" if item_id == "missing" else "async_questions_invalid")
    assert frame["request_id"] == "dismiss-1"
    assert frame["session_id"] == ready_session.id
    layer.group_send.assert_not_awaited()


def test_dismiss_publication_waits_for_commit_and_discards_rollback(ready_session, layer):
    with transaction.atomic():
        service.dismiss_question_batch(ready_session.id, "q1", request_id="rollback")
        layer.group_send.assert_not_awaited()
        transaction.set_rollback(True)
    layer.group_send.assert_not_awaited()
    assert loaded(ready_session.id)["batches"][0]["status"] == "ready"
    with transaction.atomic():
        expected = service.dismiss_question_batch(ready_session.id, "q1", request_id="committed")
        layer.group_send.assert_not_awaited()
    assert updates(layer)[0]["snapshot"] == expected


def test_hidden_session_dismiss_does_not_broadcast(ready_session, layer):
    ready_session.hidden = True
    ready_session.save(update_fields=["hidden"])
    service.dismiss_question_batch(ready_session.id, "q1", request_id="hidden")
    layer.group_send.assert_not_awaited()


def settings_update(monkeypatch, session, setting):
    from twicc.core.services import session_update

    monkeypatch.setattr(session_update, "ensure_provider_running", lambda *_: None)
    monkeypatch.setattr("twicc.agent.registry.get_agent_manager_registry", lambda: SimpleNamespace(
        get=lambda *_: SimpleNamespace(get_agent_info=lambda *_: None)))
    return run_with_direct_writes(lambda: session_update.update_session_settings_from_payload(
        {"session_id": session.id, "updates": {"question_widget": setting}}))


def test_widget_toggle_orders_older_hydration_response(authenticated_client, ready_session, monkeypatch, layer):
    old_hydration = authenticated_client.get(question_url(ready_session)).json()
    batches = AsyncQuestionState.objects.get(session=ready_session).state["batches"]
    assert settings_update(monkeypatch, ready_session, False).success
    changed = updates(layer)[0]["snapshot"]
    assert changed["revision"] > old_hydration["revision"]
    assert old_hydration["widget_enabled"] is True
    assert changed["widget_enabled"] is False
    assert changed == authenticated_client.get(question_url(ready_session)).json()
    assert AsyncQuestionState.objects.get(session=ready_session).state["batches"] == batches
    assert len(updates(layer)) == 1
    layer.group_send.reset_mock()
    assert settings_update(monkeypatch, ready_session, None).success
    enabled = updates(layer)[0]["snapshot"]
    assert enabled["widget_enabled"] is True
    assert enabled["revision"] > changed["revision"]
    assert len(updates(layer)) == 1


@pytest.mark.parametrize("existing,setting", [(None, True), (False, False), (True, None)])
def test_effectively_unchanged_widget_does_not_publish_or_bump_revision(session, monkeypatch, layer, existing, setting):
    session.question_widget = existing
    session.save(update_fields=["question_widget"])
    prior = loaded(session.id)
    assert settings_update(monkeypatch, session, setting).success
    assert updates(layer) == []
    assert loaded(session.id) == prior


def test_browser_settings_only_updates_publish_once(monkeypatch, ready_session, layer):
    from twicc import asgi

    monkeypatch.setattr(asgi, "ensure_provider_running", lambda *_: None)
    monkeypatch.setattr(asgi, "get_project_directory", AsyncMock(return_value="/tmp"))
    manager = SimpleNamespace(get_agent_info=lambda *_: None, send_to_session=AsyncMock())
    monkeypatch.setattr(asgi, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda *_: manager))
    consumer = asgi.WSConsumer()
    consumer.send_json = AsyncMock()
    consumer.channel_layer = layer
    # Hidden frontend settings are left alone by a browser send: the stored value stays.
    ready_session.question_widget = False
    ready_session.save(update_fields=["question_widget"])
    before = loaded(ready_session.id)
    run_with_direct_writes(lambda: consumer._handle_send_message_admitted({
        "session_id": ready_session.id, "project_id": ready_session.project_id,
        "text": "", "request_id": "settings", "question_widget": False,
    }, ()))
    assert updates(layer) == []
    prepared_refresh(ready_session)
    assert ready_session.question_widget is False
    assert loaded(ready_session.id) == before
    manager.send_to_session.assert_not_awaited()


def test_widget_settings_transaction_discards_snapshot_after_rollback(ready_session, layer):
    from twicc.core.services.session_update import persist_session_settings

    prior = loaded(ready_session.id)
    with transaction.atomic():
        persist_session_settings(ready_session.id, {"question_widget": False})
        layer.group_send.assert_not_awaited()
        transaction.set_rollback(True)
    assert loaded(ready_session.id) == prior
    layer.group_send.assert_not_awaited()
    with transaction.atomic():
        persist_session_settings(ready_session.id, {"question_widget": False})
        layer.group_send.assert_not_awaited()
    assert len(updates(layer)) == 1


def test_other_provider_settings_do_not_create_question_state(session, monkeypatch, layer):
    session.provider = Provider.CLAUDE_CODE
    session.save(update_fields=["provider"])
    assert settings_update(monkeypatch, session, False).success
    assert updates(layer) == []
    assert not AsyncQuestionState.objects.exists()


def test_committed_dismissal_identity_exists_before_broadcast_and_ack(monkeypatch, ready_session):
    from twicc.asgi import WSConsumer

    observations = []

    async def publish(*args):
        from asgiref.sync import sync_to_async

        stored = await sync_to_async(lambda: AsyncQuestionState.objects.get(session=ready_session).state)()
        assert stored["batches"]["q1"] == {"item_id": "q1", "status": "dismissed", "request_id": "identity"}
        observations.append("broadcast")

    async def acknowledge(frame):
        assert frame["type"] == "async_question_dismissed"
        assert frame["snapshot"]["resolutions"]["q1"]["request_id"] == frame["request_id"] == "identity"
        observations.append("ack")

    monkeypatch.setattr("twicc.providers.codex.question_snapshots.get_channel_layer",
                        lambda: SimpleNamespace(group_send=publish))
    monkeypatch.setattr("twicc.providers.codex.ws.ensure_provider_running", lambda *_: None)
    manager = CodexAgentManager()
    monkeypatch.setattr("twicc.providers.codex.ws.get_agent_manager_registry",
                        lambda: SimpleNamespace(get=lambda *_: manager))
    consumer = WSConsumer()
    consumer.send_json = acknowledge
    run_with_direct_writes(lambda: consumer.receive_json({
        "type": "codex_dismiss_async_question", "session_id": ready_session.id,
        "item_id": "q1", "request_id": "identity",
    }))
    assert observations == ["broadcast", "ack"]

@pytest.mark.parametrize("sync_ready", [False, True])
def test_existence_probe_preserves_hidden_and_waits_for_successful_sync(authenticated_client, session, monkeypatch, sync_ready):
    session.hidden = True
    session.save(update_fields=["hidden"])
    monkeypatch.setattr("twicc.providers.state.get_enabled_providers", lambda: {Provider.CODEX})
    orchestrator = SimpleNamespace(initial_sync_succeeded=sync_ready, initial_sync_done=SimpleNamespace(is_set=lambda: True))
    monkeypatch.setattr("twicc.orchestrator.get_orchestrator_registry", lambda: SimpleNamespace(get=lambda _: orchestrator))
    result = authenticated_client.post("/api/async-questions/existence/", {
        "session_ids": [session.id, "deleted-session"],
    }, content_type="application/json")
    assert result.status_code == 200
    assert result.json() == {"sessions": {session.id: "present", "deleted-session": "deleted" if sync_ready else "unknown"}}


def test_recovery_routes_require_authentication(client, session, settings):
    settings.TWICC_PASSWORD_HASH = "test-password-hash"
    settings.TWICC_DEV_LOCAL_BYPASS = False
    for url in ("/api/async-questions/existence/", question_url(session) + "reconcile/"):
        assert client.post(url, {}, content_type="application/json").status_code == 401


@pytest.mark.parametrize("ids", [[], [""], ["x" * 129], [None], ["x"] * 101, "x"])
def test_recovery_routes_validate_bounded_ids(authenticated_client, session, ids):
    assert authenticated_client.post("/api/async-questions/existence/", {"session_ids": ids},
                                     content_type="application/json").status_code == 400
    assert authenticated_client.post(question_url(session) + "reconcile/", {"request_ids": ids},
                                     content_type="application/json").status_code == 400


@pytest.mark.parametrize("field,value", [("hidden", True), ("type", SessionType.SUBAGENT),
                                        ("provider", Provider.CLAUDE_CODE)])
def test_request_reconciliation_retains_session_scope(authenticated_client, session, field, value):
    setattr(session, field, value)
    session.save(update_fields=[field])
    assert authenticated_client.post(question_url(session) + "reconcile/", {"request_ids": ["request"]},
                                     content_type="application/json").status_code == 404


def test_request_reconciliation_rejects_wrong_project(authenticated_client, session):
    wrong = question_url(session).replace(session.project_id, "wrong-project") + "reconcile/"
    assert authenticated_client.post(wrong, {"request_ids": ["request"]}, content_type="application/json").status_code == 404


def test_reconcile_view_reads_no_project(authenticated_client, ready_session, monkeypatch, query_log):
    manager = CodexAgentManager()
    calls = []
    original = manager.reconcile_question_sends

    async def reconcile(*args, **kwargs):
        calls.append((args, kwargs))
        return await original(*args, **kwargs)

    monkeypatch.setattr(manager, "reconcile_question_sends", reconcile)
    monkeypatch.setattr(views, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda _: manager))
    query_log.clear()
    response = authenticated_client.post(question_url(ready_session) + "reconcile/", {"request_ids": ["r1", "r1"]},
                                         content_type="application/json")
    assert response.status_code == 200
    assert response.json() == {"requests": {"r1": "not_admitted"}, "snapshot": {"resolutions": {}}}
    assert calls == [((ready_session.id, ["r1"]), {})]
    assert question_live_set.is_fenced(ready_session.id, "r1")
    assert query_log.count("core_project") == 0
    assert query_log.count("core_asyncquestionstate") == 0

@pytest.mark.parametrize("producer_fails,failed_payloads,inventory_complete", [
    (False, 0, 1), (True, 0, 1), (False, 1, 1), (False, 0, 0), (False, 0, None),
])
def test_existence_cleanup_waits_for_successful_producer_and_writer_drain(
    monkeypatch, producer_fails, failed_payloads, inventory_complete,
):
    from twicc.providers.codex import orchestrator as module

    async def run():
        orch = module.CodexOrchestrator()
        marker_seen = asyncio.Event()
        marker = None

        def produce(*args, **kwargs):
            if producer_fails:
                raise RuntimeError("Producer failed")
            return {"inventory_complete": inventory_complete} if inventory_complete is not None else {}

        async def put(message, stop):
            nonlocal marker
            marker = message
            marker_seen.set()
            return True

        monkeypatch.setattr(module, "_count_total_sessions", lambda: 0)
        monkeypatch.setattr(module, "sync_all", produce)
        monkeypatch.setattr(module, "broadcast_startup_progress", AsyncMock())
        monkeypatch.setattr("twicc.providers.db_writer.get_thread_queue", lambda: None)
        monkeypatch.setattr("twicc.providers.db_writer.put_thread_message", put)
        task = asyncio.create_task(orch._initial_sync_task())
        await asyncio.wait_for(marker_seen.wait(), 1)
        assert not getattr(orch, "initial_sync_succeeded", False)
        assert not orch.initial_sync_done.is_set()
        marker.done_future.set_result(failed_payloads)
        await task
        assert orch.initial_sync_done.is_set()
        assert orch.initial_sync_succeeded is (not producer_fails and failed_payloads == 0 and inventory_complete == 1)

    asyncio.run(run())


def test_disabled_provider_never_proves_absence(authenticated_client, monkeypatch):
    monkeypatch.setattr("twicc.providers.state.get_enabled_providers", lambda: set())
    response = authenticated_client.post("/api/async-questions/existence/", {"session_ids": ["missing"]},
                                         content_type="application/json")
    assert response.json() == {"sessions": {"missing": "unknown"}}


@pytest.mark.parametrize("failure", [
    "unreadable", "invalid_json", "empty", "missing_id", "enumeration", "root_enumeration",
    "file_stat", "root_stat", "content_read", "payload_read", "orphan",
])
def test_real_incomplete_inventory_preserves_missing_drafts_after_clean_writer_drain(
    authenticated_client, monkeypatch, tmp_path, failure,
):
    from twicc.providers.codex import initial_sync

    sessions_dir = tmp_path / "sessions"
    day = sessions_dir / "2026" / "10" / "06"
    day.mkdir(parents=True)
    path = day / "rollout-retained-session.jsonl"
    path.write_bytes(b'{"type":"session_meta","payload":{"id":"retained-session","cwd":"/tmp"}}\n')
    if failure == "invalid_json":
        path.write_bytes(b"{unfinished\n")
    elif failure == "empty":
        path.write_bytes(b"")
    elif failure == "missing_id":
        path.write_bytes(b'{"type":"session_meta","payload":{"cwd":"/tmp"}}\n')
    elif failure in ("unreadable", "content_read", "payload_read"):
        original_open = builtins.open
        reads = 0

        def read_error(file, *args, **kwargs):
            nonlocal reads
            if file == path:
                reads += 1
                if reads >= {"unreadable": 1, "content_read": 2, "payload_read": 3}[failure]:
                    raise PermissionError("rollout read denied")
            return original_open(file, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", read_error)
    elif failure in ("enumeration", "root_enumeration"):
        original_scandir = os.scandir
        blocked_directory = day if failure == "enumeration" else sessions_dir

        def scan_error(directory):
            if os.fspath(directory) == str(blocked_directory):
                raise PermissionError("rollout inventory denied")
            return original_scandir(directory)

        monkeypatch.setattr(os, "scandir", scan_error)
        # Python's glob captures os.scandir at import time; exercise that boundary too.
        monkeypatch.setattr(glob._StringGlobber, "scandir", staticmethod(scan_error))
    elif failure in ("file_stat", "root_stat"):
        original_stat = type(path).stat
        blocked_path = path if failure == "file_stat" else sessions_dir

        def stat_error(file, *args, **kwargs):
            if file == blocked_path:
                raise PermissionError("rollout stat denied")
            return original_stat(file, *args, **kwargs)

        monkeypatch.setattr(type(path), "stat", stat_error)
    elif failure == "orphan":
        path.write_bytes(
            b'{"type":"session_meta","payload":{"id":"retained-session","cwd":"/tmp",'
            b'"source":{"subagent":{"thread_spawn":{"parent_thread_id":"missing-parent"}}}}}\n'
        )
    monkeypatch.setattr(initial_sync, "codex_sessions_dir", lambda: sessions_dir)
    assert not Session.objects.exists()

    orch, drain_results = run_real_inventory(monkeypatch)

    assert drain_results == [0]
    assert orch.initial_sync_done.is_set()
    result = authenticated_client.post("/api/async-questions/existence/", {
        "session_ids": ["retained-session"],
    }, content_type="application/json")
    assert result.status_code == 200
    # The browser's retained-draft cleanup acts only on deleted evidence.
    assert result.json() == {"sessions": {"retained-session": "unknown"}}
    assert not orch.initial_sync_succeeded


def run_real_inventory(monkeypatch):
    """Run the real producer, orchestrator, writer and completion marker."""
    from twicc.providers import db_writer
    from twicc.providers.codex import orchestrator

    drain_results = []
    original_put = db_writer.put_thread_message

    async def observe_marker(message, stop):
        admitted = await original_put(message, stop)
        message.done_future.add_done_callback(lambda future: drain_results.append(future.result()))
        return admitted

    monkeypatch.setattr(db_writer, "put_thread_message", observe_marker)
    monkeypatch.setattr(orchestrator, "broadcast_startup_progress", AsyncMock())
    orch = orchestrator.CodexOrchestrator()
    monkeypatch.setattr("twicc.providers.state.get_enabled_providers", lambda: {Provider.CODEX})
    monkeypatch.setattr("twicc.orchestrator.get_orchestrator_registry", lambda: SimpleNamespace(get=lambda _: orch))
    # Real writer: it consumes the producer's payloads and resolves the completion marker.
    run_with_writer(orch._initial_sync_task)
    return orch, drain_results


@pytest.mark.parametrize("inventory", ["missing_directory", "empty", "healthy", "partial"])
def test_real_complete_inventory_authorizes_only_missing_ids(
    authenticated_client, monkeypatch, tmp_path, inventory,
):
    from twicc.providers.codex import initial_sync

    sessions_dir = tmp_path / "sessions"
    if inventory != "missing_directory":
        sessions_dir.mkdir()
    if inventory in ("healthy", "partial"):
        (sessions_dir / "rollout-present.jsonl").write_bytes(
            b'{"type":"session_meta","payload":{"id":"present-session","cwd":"/tmp"}}\n'
        )
    if inventory == "partial":
        (sessions_dir / "rollout-invalid.jsonl").write_bytes(b"{unfinished\n")
    monkeypatch.setattr(initial_sync, "codex_sessions_dir", lambda: sessions_dir)
    orch, drain_results = run_real_inventory(monkeypatch)
    assert drain_results == [0]
    assert orch.initial_sync_succeeded is (inventory != "partial")
    assert orch.initial_sync_done.is_set()
    if inventory in ("healthy", "partial"):
        Session.objects.filter(id="present-session").update(hidden=True)
    result = authenticated_client.post("/api/async-questions/existence/", {
        "session_ids": ["present-session", "missing-session"],
    }, content_type="application/json")
    assert result.json() == {"sessions": {
        "present-session": "present" if inventory in ("healthy", "partial") else "deleted",
        "missing-session": "unknown" if inventory == "partial" else "deleted",
    }}


@pytest.mark.parametrize("failure", [None, "metadata_read", "metadata_parse", "content_read"])
def test_real_existing_inventory_distinguishes_unchanged_from_failed_reads(
    authenticated_client, monkeypatch, tmp_path, failure,
):
    from twicc.providers.codex import initial_sync

    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    path = sessions_dir / "rollout-existing.jsonl"
    path.write_bytes(b'{"type":"session_meta","payload":{"id":"existing-session","cwd":"/tmp"}}\n')
    Session.objects.create(
        id="existing-session", project=Project.objects.create(id="existing-project", directory="/tmp"),
        provider=Provider.CODEX, file_path=path.name, hidden=True,
        compute_version=None if failure in ("metadata_read", "metadata_parse") else 1,
        mtime=path.stat().st_mtime if failure is None else 0,
        last_offset=path.stat().st_size if failure is None else 0,
    )
    if failure == "metadata_parse":
        path.write_bytes(b"{unfinished\n")
    elif failure:
        original_open = builtins.open
        reads = 0

        def read_error(file, *args, **kwargs):
            nonlocal reads
            if file == path:
                reads += 1
                if failure == "content_read" or reads == 1:
                    raise PermissionError("existing rollout read denied")
            return original_open(file, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", read_error)
    monkeypatch.setattr(initial_sync, "codex_sessions_dir", lambda: sessions_dir)
    orch, drain_results = run_real_inventory(monkeypatch)
    assert drain_results == [0]
    result = authenticated_client.post("/api/async-questions/existence/", {
        "session_ids": ["existing-session", "missing-session"],
    }, content_type="application/json")
    assert result.json() == {"sessions": {
        "existing-session": "present", "missing-session": "unknown" if failure else "deleted",
    }}
    assert orch.initial_sync_succeeded is (failure is None)


def test_interrupted_real_inventory_never_proves_absence(monkeypatch, tmp_path):
    import queue
    import threading

    from twicc.providers.codex import initial_sync

    monkeypatch.setattr(initial_sync, "codex_sessions_dir", lambda: tmp_path)
    stop = threading.Event()
    stop.set()
    stats = initial_sync.sync_all(queue.Queue(), stop_event=stop)
    assert stats["inventory_complete"] == 0
