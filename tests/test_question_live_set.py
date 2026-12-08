"""The in-memory live set of the Codex question sessions (design §5.4).

The tests without a ``django_db`` mark prove that the readers never touch the DB: pytest-django fails
any DB access there.
"""

import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest
from django.db import transaction

from tests.async_question_helpers import (
    AT,
    Q_AT,
    SEC,
    cid,
    make_rows,
    put_state,
    ready,
    send,
    state_with,
    tombstone,
)
from tests.cli_run_helpers import import_cli_run
from twicc.core.enums import Provider
from twicc.core.services import question_live_set
from twicc.core.services.question_live_set import (
    committed_state,
    compute_hint,
    fence,
    has_ready_batch_not_after,
    is_fenced,
    is_pending_client_id,
    load_live_set,
    memory_snapshot,
    replace_on_commit,
    reset_live_set,
    send_status,
    unpublished_send_for_client,
    wants_user_lines,
)
from twicc.providers.db_writer import DeleteSessionsPayload, _apply_delete_sessions_payload

STATE = state_with(ready("q1", line=3))


# -- Load ----------------------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_load_reads_the_whole_table_once(django_assert_num_queries):
    make_rows(["s1", "s2", "s3"])
    put_state("gone", STATE)
    with django_assert_num_queries(1):
        load_live_set()
    assert all(committed_state(sid) is not None for sid in ["s1", "s2", "s3"])
    assert committed_state("gone") is None  # The load replaces the whole set.


@pytest.mark.django_db(transaction=True)
def test_load_drops_every_fence():
    make_rows(["s1"])
    fence("s1", ["r1"])
    fence("gone", ["r2"])
    load_live_set()
    assert not is_fenced("s1", "r1")
    assert not is_fenced("gone", "r2")


@pytest.mark.django_db(transaction=True)
def test_load_indexes_the_client_ids():
    make_rows(["s1"], state=state_with(ready("q1", line=3), send("r1", status="prepared")))
    load_live_set()
    assert is_pending_client_id("s1", cid("r1"))
    assert unpublished_send_for_client("s1", cid("r1")) == "r1"


@pytest.mark.django_db(transaction=True)
def test_load_refuses_a_row_that_is_not_schema_2():
    make_rows(["s1"])
    make_rows(["old"], state={"schema": 1, "revision": 9, "facts": {}, "batches": {}})
    put_state("kept", STATE)
    with pytest.raises(RuntimeError, match=r"session old is not schema 2\. Migration 0183 is applied.*after a downgrade.*Convert or delete this row\."):
        load_live_set()
    assert committed_state("kept") == STATE  # A failed load leaves the set as it was.
    assert committed_state("s1") is None


def test_reset_gives_an_empty_set():
    put_state("s1", STATE)
    fence("s1", ["r1"])
    reset_live_set()
    assert committed_state("s1") is None
    assert not is_fenced("s1", "r1")


# -- Commit updates ------------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_replace_applies_at_commit_only():
    with pytest.raises(RuntimeError), transaction.atomic():
        replace_on_commit("s1", STATE)
        raise RuntimeError
    assert committed_state("s1") is None
    with transaction.atomic():
        replace_on_commit("s1", STATE)
        assert committed_state("s1") is None
    assert committed_state("s1") == STATE


@pytest.mark.django_db(transaction=True)
def test_stored_state_is_isolated_from_callers():
    state = state_with(ready("q1", line=3), send("r1", status="prepared"))
    original = deepcopy(state)
    with transaction.atomic():
        replace_on_commit("s1", state)
        state["sends"]["r1"]["status"] = "accepted"  # A caller changes its state before the commit.
        state["batches"].clear()
    assert committed_state("s1") == original
    assert is_pending_client_id("s1", cid("r1"))
    read = committed_state("s1")
    read["batches"]["q1"]["questions"].clear()
    read["sends"].clear()
    assert committed_state("s1") == original
    assert memory_snapshot("s1")["batches"] == [original["batches"]["q1"]]


@pytest.mark.django_db(transaction=True)
def test_malformed_state_raises_inside_the_transaction():
    with pytest.raises(KeyError), transaction.atomic():
        replace_on_commit("s1", {"schema": 2, "revision": 1, "batches": {}})
    assert committed_state("s1") is None


@pytest.mark.django_db(transaction=True)
def test_replace_updates_the_client_index():
    put_state("s1", state_with(ready("q1", line=3), send("r1", status="prepared")))
    with transaction.atomic():
        replace_on_commit("s1", state_with(ready("q1", line=3), send("r2", status="uncertain")))
    assert not is_pending_client_id("s1", cid("r1"))
    assert is_pending_client_id("s1", cid("r2"))


@pytest.mark.django_db(transaction=True)
def test_deleted_session_leaves_live_set_at_commit():
    make_rows(["s1", "s2"])
    load_live_set()
    with pytest.raises(RuntimeError), transaction.atomic():
        _apply_delete_sessions_payload(DeleteSessionsPayload(Provider.CODEX, ["s1"]))
        raise RuntimeError
    assert committed_state("s1") is not None  # Rolled back: the entry stays.
    _apply_delete_sessions_payload(DeleteSessionsPayload(Provider.CODEX, ["s1"]))
    assert committed_state("s1") is None
    assert committed_state("s2") is not None
    # Re-synced with the same id, the session has no stale entry.
    make_rows(["s1"], state=state_with(ready("q9", line=1)))
    assert committed_state("s1") is None


@pytest.mark.django_db(transaction=True)
def test_deleted_session_loses_its_fences():
    make_rows(["s1", "s2"])
    load_live_set()
    fence("s1", ["r1"])
    fence("s2", ["r2"])
    _apply_delete_sessions_payload(DeleteSessionsPayload(Provider.CODEX, ["s1"]))
    assert not is_fenced("s1", "r1")
    assert is_fenced("s2", "r2")


# -- Startup order -------------------------------------------------------------------------------


class _UvicornReached(Exception):
    """Raised where uvicorn would start: the startup steps under test are all behind."""


def record_startup_calls(monkeypatch, *, load_error: Exception | None = None) -> list[str]:
    """Replace the startup steps of ``twicc.cli.run`` by no-ops; record the named ones, in call order."""
    run = import_cli_run()
    order: list[str] = []

    async def noop(*args, **kwargs):
        return None

    def task_starter(name):
        def start(*args, **kwargs):
            order.append(name)
            return noop()

        return start

    def load():
        order.append("load_live_set")
        if load_error is not None:
            raise load_error

    def start_timeline_signal(loop):
        order.append("start_timeline_signal")

    def bind_event_loop(loop):
        order.append("bind_event_loop")

    async def start_all(shutdown_event, search_index_ready):
        order.append("start_all")

    def uvicorn_config(*args, **kwargs):
        raise _UvicornReached

    monkeypatch.setattr(question_live_set, "load_live_set", load)
    monkeypatch.setattr(question_live_set, "bind_event_loop", bind_event_loop)
    monkeypatch.setattr(run, "start_timeline_signal", start_timeline_signal)
    monkeypatch.setattr(run, "stop_timeline_signal", lambda: None)
    monkeypatch.setattr(run, "start_title_auto_task", task_starter("start_title_auto_task"))
    monkeypatch.setattr(run, "start_logical_turn_cleanup_task", task_starter("start_logical_turn_cleanup_task"))
    monkeypatch.setattr(
        "twicc.timeline_decision_task.start_timeline_decision_task", task_starter("start_timeline_decision_task")
    )
    monkeypatch.setattr("twicc.data_backups_watcher.run_data_backups_watcher", task_starter("data_backups"))
    monkeypatch.setattr(
        run,
        "get_orchestrator_registry",
        lambda: SimpleNamespace(start_all=start_all, request_thread_stop_all=lambda: None, wait_initial_sync_done=noop),
    )
    monkeypatch.setattr("uvicorn.Config", uvicorn_config)
    monkeypatch.setattr(run, "sync_all_providers", noop)
    monkeypatch.setattr(run, "init_manifest", lambda: None)
    monkeypatch.setattr(run, "init_help_manifest", lambda: None)
    monkeypatch.setattr(run, "_shared_watch_directories", list)
    monkeypatch.setattr("twicc.providers.db_writer.start_db_writer", lambda: None)
    monkeypatch.setattr("twicc.providers.db_writer.wait_db_writer_ready", noop)
    monkeypatch.setattr("twicc.providers.db_writer.stop_db_writer", noop)
    for name in (
        "twicc.mcp.oauth.storage.enforce_password_requirement",
        "twicc.agent.process_run_cleanup.cleanup_stale_process_runs",
        "twicc.core.services.session_move_attribution.recover_dispatched_moves",
        "twicc.providers.claude_code.agent.move_recovery.restore",
        "twicc.projects.refresh_all_project_directory_states",
        "twicc.shared_file_watch.start_shared_watch",
        "twicc.shared_file_watch.stop_shared_watch",
    ):
        monkeypatch.setattr(name, noop)
    monkeypatch.setattr("twicc.providers.state.apply_auto_enable_providers_bootstrap", lambda: None)
    monkeypatch.setattr("twicc.telemetry.state.apply_telemetry_settings_bootstrap", lambda: None)
    monkeypatch.setattr("twicc.legacy_hybrid.cleanup_legacy_hybrid_state", lambda: None)
    monkeypatch.setattr(
        "twicc.inline_artifacts.share_exports.get_inline_export_coordinator",
        lambda: SimpleNamespace(start=noop, stop=noop),
    )
    return order


def run_until_uvicorn() -> None:
    """Run the server body; it stops where uvicorn would start."""
    run = import_cli_run()
    server = getattr(run, "_run_server", run.run_server)
    with pytest.raises(_UvicornReached):
        asyncio.run(asyncio.wait_for(server(0), timeout=10))


def test_live_set_loaded_before_orchestrators(monkeypatch):
    order = record_startup_calls(monkeypatch)
    run_until_uvicorn()
    # The loop is bound first: the load schedules the removal of the structured sends that ended.
    assert order.index("bind_event_loop") < order.index("load_live_set")
    assert order.index("load_live_set") < order.index("start_timeline_signal") < order.index("start_all")
    assert order.index("load_live_set") < order.index("start_title_auto_task")
    assert order.index("load_live_set") < order.index("start_timeline_decision_task")


def test_live_set_load_failure_stops_the_startup(monkeypatch):
    order = record_startup_calls(monkeypatch, load_error=OSError("disk"))
    run = import_cli_run()
    server = getattr(run, "_run_server", run.run_server)
    with pytest.raises(OSError, match="disk"):
        asyncio.run(asyncio.wait_for(server(0), timeout=10))
    assert order == ["bind_event_loop", "load_live_set"]


# -- Gates and hint ------------------------------------------------------------------------------


def test_gates_and_hint():
    put_state("s1", state_with(tombstone("q1", "sent", "r"), ready("q2", line=5), send("r7", status="prepared")))
    assert compute_hint("s1") == {"known_ids": ["q1", "q2"], "live": True, "client_ids": [cid("r7")]}
    put_state("s2", state_with(tombstone("q1", "sent", "r"), send("r8", status="uncertain")))
    assert not wants_user_lines("s2") and is_pending_client_id("s2", cid("r8"))
    assert compute_hint("s2") == {"known_ids": ["q1"], "live": False, "client_ids": [cid("r8")]}
    assert compute_hint("unknown") is None


def test_wants_user_lines():
    put_state("ready", state_with(ready("q1", line=5)))
    put_state("legacy", state_with(tombstone("q1", "sent", "r"), legacy={"cid-a": "agent"}))
    put_state("resolved", state_with(tombstone("q1", "dismissed", "d1")))
    assert wants_user_lines("ready")
    assert wants_user_lines("legacy")
    assert not wants_user_lines("resolved")
    assert not wants_user_lines("unknown")


def test_pending_client_id_needs_a_linkable_send():
    put_state(
        "s1",
        state_with(
            ready("q1", line=5),
            send("r1", status="prepared"),
            send("r2", status="accepted"),
            {**send("r3", status="uncertain"), "client_message_id": None},  # A migrated send without client id.
        ),
    )
    assert is_pending_client_id("s1", cid("r1"))
    assert not is_pending_client_id("s1", cid("r2"))
    assert not is_pending_client_id("s1", None)
    assert not is_pending_client_id("s1", "bare")
    assert not is_pending_client_id("unknown", cid("r1"))
    assert compute_hint("s1")["client_ids"] == [cid("r1")]  # No client id to extract for r3.


def test_has_ready_batch_not_after():
    put_state("s1", state_with(tombstone("q0", "sent", "r"), ready("q1", line=5, at=Q_AT)))
    assert has_ready_batch_not_after("s1", Q_AT.isoformat())
    assert has_ready_batch_not_after("s1", AT.isoformat())
    assert not has_ready_batch_not_after("s1", (Q_AT - SEC).isoformat())
    put_state("s2", state_with(tombstone("q1", "sent", "r")))
    assert not has_ready_batch_not_after("s2", AT.isoformat())
    assert not has_ready_batch_not_after("unknown", AT.isoformat())


def test_send_status_and_unpublished_send():
    put_state(
        "s1",
        state_with(
            ready("q1", line=5),
            send("r1", status="uncertain"),
            send("r2", status="accepted", published=True),
        ),
    )
    assert send_status("s1", "r1") == "uncertain"
    assert send_status("s1", "r2") == "accepted"
    assert send_status("s1", "r9") is None
    assert send_status("unknown", "r1") is None
    assert unpublished_send_for_client("s1", cid("r1")) == "r1"
    assert unpublished_send_for_client("s1", cid("r2")) is None
    assert unpublished_send_for_client("s1", cid("r9")) is None
    assert unpublished_send_for_client("unknown", cid("r1")) is None


def test_memory_snapshot():
    put_state("s1", state_with(tombstone("q1", "sent", "r1", also_sent=["r2"]), ready("q2", line=5), revision=7))
    assert memory_snapshot("s1", item_ids=["q1", "q3"]) == {
        "revision": 7,
        "batches": [ready("q2", line=5)],
        "resolutions": {"q1": {"status": "sent", "request_id": "r1", "also_sent": ["r2"]}},
    }
    assert memory_snapshot("s1")["resolutions"] == {}
    assert memory_snapshot("unknown", item_ids=["q1"]) == {"revision": 0, "batches": [], "resolutions": {}}


def test_fences_are_memory_only():
    fence("s1", ["r9"])
    fence("s1", ["r10"])
    assert is_fenced("s1", "r9") and is_fenced("s1", "r10") and not is_fenced("s1", "r8")
    assert not is_fenced("s2", "r9")


def test_has_state_and_read_committed_read_without_copy():
    from twicc.core.services.question_live_set import has_state, read_committed

    put_state("s1", state_with(ready("q1", line=1)))
    assert has_state("s1") and not has_state("unknown")
    seen = []
    assert read_committed("s1", lambda state: seen.append(state) or sorted(state["batches"])) == ["q1"]
    assert read_committed("s1", lambda state: state) is seen[0]  # the stored state itself: no copy
    assert read_committed("unknown", lambda state: state) is None
