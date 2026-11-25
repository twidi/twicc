from __future__ import annotations

import asyncio
import contextlib
import queue
from pathlib import Path
from types import SimpleNamespace

import pytest
from watchfiles import Change

from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.providers.codex import background_compute
from twicc.providers.codex.background_compute import (
    CodexComputeCandidate,
    CodexComputeCoordinator,
    DeferredCandidate,
    FailedCandidate,
    PreparedCandidate,
)
from twicc.providers.codex.migration_gate import gate_for, is_migrating, request_rebuild
from twicc.providers.codex.rollout_migration import (
    CodexMigrationOutcome,
    HistoryMode,
    RolloutMigrationError,
    RolloutPreflight,
)
from twicc.providers.db_writer import ComputeApplied


def _coordinator():
    ctx = SimpleNamespace(compute_version=2, stop_event=asyncio.Event())
    return CodexComputeCoordinator(ctx, asyncio.Event())


@pytest.fixture
def rollout_path(tmp_path):
    path = tmp_path / "rollout-scheduler.jsonl"
    path.write_bytes(b"{}\n")
    return path


@pytest.mark.django_db(transaction=True)
def test_normal_superseded_apply_is_successful():
    async def scenario():
        coordinator = _coordinator()
        await coordinator._handle_applied(ComputeApplied("session", "superseded"))
        assert not coordinator.failed_this_run

    asyncio.run(scenario())


def test_migrated_superseded_apply_is_an_invariant_failure():
    async def scenario():
        coordinator = _coordinator()
        lease = gate_for("session")
        await lease.acquire()
        coordinator.migration_leases["session"] = lease
        coordinator.migrated_history.add("session")

        await coordinator._handle_applied(ComputeApplied("session", "superseded"))

        assert coordinator.failures["session"].phase == "metadata apply"
        assert not lease.locked()

    asyncio.run(scenario())


def test_active_candidate_defers_without_holding_gate(monkeypatch, rollout_path):
    async def scenario():
        coordinator = _coordinator()
        candidate = CodexComputeCandidate("active", rollout_path, SessionType.SESSION)
        monkeypatch.setattr(coordinator, "_source_mode", lambda *_args: _async_value(HistoryMode.LEGACY))
        monkeypatch.setattr(background_compute, "get_db_history_mode", lambda *_args: _async_value(HistoryMode.LEGACY))
        monkeypatch.setattr(background_compute, "_has_snapshot_anchor", lambda *_args: _async_value(False))
        monkeypatch.setattr(coordinator, "_is_agent_active", lambda _session_id: True)

        result = await coordinator.prepare_candidate(candidate)

        assert result == DeferredCandidate("active", "active")
        assert not gate_for("active").locked()

    asyncio.run(scenario())


def _async_value(value):
    async def result():
        return value

    return result()


def _clean_preflight() -> RolloutPreflight:
    return RolloutPreflight(1, 0, 0, 0, False, None, None)


def test_skipped_busy_clears_attempt_anchors(monkeypatch, rollout_path):
    async def scenario():
        coordinator = _coordinator()
        candidate = CodexComputeCandidate("busy", rollout_path, SessionType.SESSION)
        jobs = []
        monkeypatch.setattr(coordinator, "_source_mode", lambda *_args: _async_value(HistoryMode.LEGACY))
        monkeypatch.setattr(background_compute, "get_db_history_mode", lambda *_args: _async_value(HistoryMode.LEGACY))
        monkeypatch.setattr(background_compute, "_has_snapshot_anchor", lambda *_args: _async_value(False))
        monkeypatch.setattr(coordinator, "_is_agent_active", lambda _session_id: False)
        monkeypatch.setattr(background_compute, "preflight_rollout", lambda _path: _clean_preflight())

        async def submit(job_type, *_args):
            jobs.append(job_type.__name__)

        coordinator._submit_job = submit
        coordinator.runner = SimpleNamespace(
            run=lambda *_args: _async_value(CodexMigrationOutcome("skipped_busy", 0, None)),
            stop=lambda: _async_value(None),
        )

        result = await coordinator.prepare_candidate(candidate)

        assert result == DeferredCandidate("busy", "skipped_busy")
        assert jobs == ["CaptureSnapshotAnchorsJob", "ClearSnapshotAnchorsJob"]
        assert not gate_for("busy").locked()

    asyncio.run(scenario())


def test_real_failure_after_anchor_does_not_clear_it(monkeypatch, rollout_path):
    async def scenario():
        coordinator = _coordinator()
        candidate = CodexComputeCandidate("broken", rollout_path, SessionType.SESSION)
        jobs = []
        monkeypatch.setattr(coordinator, "_source_mode", lambda *_args: _async_value(HistoryMode.LEGACY))
        monkeypatch.setattr(background_compute, "get_db_history_mode", lambda *_args: _async_value(HistoryMode.LEGACY))
        monkeypatch.setattr(background_compute, "_has_snapshot_anchor", lambda *_args: _async_value(False))
        monkeypatch.setattr(coordinator, "_is_agent_active", lambda _session_id: False)
        monkeypatch.setattr(background_compute, "preflight_rollout", lambda _path: _clean_preflight())

        async def submit(job_type, *_args):
            jobs.append(job_type.__name__)

        async def fail(*_args):
            raise RuntimeError("migration failed")

        coordinator._submit_job = submit
        coordinator.runner = SimpleNamespace(run=fail, stop=lambda: _async_value(None))

        result = await coordinator.prepare_candidate(candidate)

        assert isinstance(result, FailedCandidate)
        assert jobs == ["CaptureSnapshotAnchorsJob"]
        assert not gate_for("broken").locked()

    asyncio.run(scenario())


def test_cancellation_reaps_child_before_releasing_gate(monkeypatch, rollout_path):
    async def scenario():
        coordinator = _coordinator()
        candidate = CodexComputeCandidate("cancelled", rollout_path, SessionType.SESSION)
        run_entered = asyncio.Event()
        reaped = asyncio.Event()
        block = asyncio.Event()
        monkeypatch.setattr(coordinator, "_source_mode", lambda *_args: _async_value(HistoryMode.LEGACY))
        monkeypatch.setattr(background_compute, "get_db_history_mode", lambda *_args: _async_value(HistoryMode.LEGACY))
        monkeypatch.setattr(background_compute, "_has_snapshot_anchor", lambda *_args: _async_value(False))
        monkeypatch.setattr(coordinator, "_is_agent_active", lambda _session_id: False)
        monkeypatch.setattr(background_compute, "preflight_rollout", lambda _path: _clean_preflight())
        coordinator._submit_job = lambda *_args: _async_value(None)

        async def run(*_args):
            run_entered.set()
            await block.wait()

        async def stop():
            reaped.set()

        coordinator.runner = SimpleNamespace(run=run, stop=stop)
        task = asyncio.create_task(coordinator.prepare_candidate(candidate))
        await run_entered.wait()
        assert gate_for("cancelled").locked()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        assert reaped.is_set()
        assert not gate_for("cancelled").locked()

    asyncio.run(scenario())


def test_cancelled_migration_job_waits_for_db_settlement(monkeypatch):
    async def scenario():
        coordinator = _coordinator()
        submitted = asyncio.Event()
        jobs = []

        async def submit(job):
            jobs.append(job)
            submitted.set()
            return await asyncio.shield(job.future)

        monkeypatch.setattr(background_compute, "submit_async_job", submit)

        task = asyncio.create_task(
            coordinator._submit_job(
                background_compute.CaptureSnapshotAnchorsJob,
                "cancelled-db-job",
            )
        )
        await submitted.wait()
        task.cancel()
        await asyncio.sleep(0)

        assert not task.done()

        jobs[0].future.set_result(1)
        try:
            await task
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("Cancellation must propagate after the DB job settles")

    asyncio.run(scenario())


class _FakeCommandQueue:
    def __init__(self, done_future):
        self.commands = []
        self.done_future = done_future

    def put_nowait(self, command):
        self.commands.append(command)
        if command is None and not self.done_future.done():
            self.done_future.set_result(0)


@pytest.mark.django_db(transaction=True)
def test_worker_dispatches_next_root_only_after_writer_ack(monkeypatch):
    project = Project.objects.create(id="dispatch-project")
    for sid in ["newest", "older"]:
        Session.objects.create(id=sid, project=project, provider=Provider.CODEX, compute_version=1, file_path=sid, mtime=2 if sid == "newest" else 1)
    # "older" is a question session with a prepared structured send: its job carries the compute hint.
    from tests.async_question_helpers import put_state, ready, send, state_with
    from twicc.core.services.question_live_set import compute_hint
    put_state("older", state_with(ready("q1", line=1), send("r1", status="prepared", batch_ids=["q1"])))
    older_hint = compute_hint("older")
    assert older_hint["client_ids"] and older_hint["known_ids"] == ["q1"]

    async def scenario():
        loop = asyncio.get_running_loop()
        done_future = loop.create_future()
        status_queue = queue.Queue()
        command_queue = _FakeCommandQueue(done_future)
        ctx = SimpleNamespace(
            compute_version=2,
            stop_event=asyncio.Event(),
            status_queue=status_queue,
            command_queue=command_queue,
            run_id=0,
        )
        coordinator = CodexComputeCoordinator(ctx, asyncio.Event())
        candidates = [
            CodexComputeCandidate("newest", SimpleNamespace(), SessionType.SESSION),
            CodexComputeCandidate("older", SimpleNamespace(), SessionType.SESSION),
        ]
        stale = {candidate.session_id for candidate in candidates}

        async def load(_version, *, forced_ids=frozenset(), source_ids=None):
            return [candidate for candidate in candidates if candidate.session_id in stale
                    and (source_ids is None or candidate.session_id in source_ids)]

        async def prepare(candidate):
            return PreparedCandidate(candidate.session_id, None, False)

        original_handle = coordinator._handle_applied

        async def handle_applied(signal):
            stale.discard(signal.session_id)
            await Session.objects.filter(pk=signal.session_id).aupdate(compute_version=2)
            await original_handle(signal)

        monkeypatch.setattr(background_compute, "_load_stale_candidates", load)
        monkeypatch.setattr(background_compute, "broadcast_startup_progress", lambda *_a, **_k: _async_value(None))
        monkeypatch.setattr(background_compute, "load_project_directories", lambda: None)
        monkeypatch.setattr(background_compute, "load_project_git_roots", lambda: None)
        monkeypatch.setattr(background_compute, "arm_compute_completion", lambda *_a, **_k: (1, done_future))
        monkeypatch.setattr(background_compute, "start_compute_process", lambda _ctx: None)

        async def stop_background_task(ctx):
            # Mirrors the real one: it sets ``ctx.stop_event``, the
            # coordinator's own exit condition. ``_finish_run`` must not use it.
            ctx.stop_event.set()

        monkeypatch.setattr(background_compute, "stop_background_task", stop_background_task)
        monkeypatch.setattr(background_compute, "stop_compute_worker", lambda _ctx: _async_value(None))
        coordinator.prepare_candidate = prepare
        coordinator._submit_job = lambda *_args: _async_value(None)
        coordinator._handle_applied = handle_applied

        task = asyncio.create_task(coordinator.run())
        await _wait_until(lambda: len(command_queue.commands) == 1)
        # A session without question row carries no question hint.
        assert command_queue.commands == [{"session_id": "newest", "tree_completion": {
            "root_id": "newest", "member_ids": ("newest",), "compute_version": 2}, "async_question_hint": None}]

        status_queue.put({"type": "computed", "session_id": "newest"})
        await _wait_until(lambda: "newest" in coordinator.computed_not_applied)
        assert len(command_queue.commands) == 1
        await coordinator.applied_queue.put(ComputeApplied("newest", "applied"))
        await _wait_until(lambda: len(command_queue.commands) == 2)
        assert command_queue.commands[1] == {"session_id": "older", "tree_completion": {
            "root_id": "older", "member_ids": ("older",), "compute_version": 2}, "async_question_hint": older_hint}

        status_queue.put({"type": "computed", "session_id": "older"})
        await coordinator.applied_queue.put(ComputeApplied("older", "applied"))
        # Nothing left: the worker is stopped (``None``), the coordinator stays
        # alive for runtime rebuild requests.
        await _wait_until(lambda: command_queue.commands[-1] is None)
        await _wait_until(lambda: coordinator.run_active is False)
        assert not task.done()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


def _legacy_setup(coordinator, monkeypatch, *, source=HistoryMode.LEGACY, database=HistoryMode.LEGACY):
    monkeypatch.setattr(coordinator, "_source_mode", lambda *_args: _async_value(source))
    monkeypatch.setattr(background_compute, "get_db_history_mode", lambda *_args: _async_value(database))
    monkeypatch.setattr(background_compute, "_has_snapshot_anchor", lambda *_args: _async_value(False))
    monkeypatch.setattr(coordinator, "_is_agent_active", lambda _session_id: False)
    monkeypatch.setattr(background_compute, "preflight_rollout", lambda _path: _clean_preflight())
    monkeypatch.setattr(background_compute, "prepare_full_history", lambda _path: SimpleNamespace(
        items=[(1, "{}")], last_offset=2, last_line=1, mtime=1.0,
    ))
    monkeypatch.setattr(background_compute.search, "is_initialized", lambda: False)
    jobs = []

    async def submit(job_type, *args):
        jobs.append((job_type.__name__, args))

    coordinator._submit_job = submit
    return jobs


def test_missing_sqlite_metadata_registers_the_thread_then_retries(monkeypatch, rollout_path):
    async def scenario():
        coordinator = _coordinator()
        candidate = CodexComputeCandidate("unknown", rollout_path, SessionType.SESSION)
        jobs = _legacy_setup(coordinator, monkeypatch)
        outcomes = [
            CodexMigrationOutcome("failed", 0, "thread unknown is missing its SQLite metadata", "missing_sqlite_metadata"),
            CodexMigrationOutcome("migrated", 10, None),
        ]
        runs, registered = [], []

        async def run(session_id, path):
            runs.append(session_id)
            return outcomes.pop(0)

        async def register(session_id, path):
            registered.append(session_id)

        coordinator.runner = SimpleNamespace(run=run, stop=lambda: _async_value(None))
        monkeypatch.setattr(background_compute, "register_thread_with_codex", register)

        result = await coordinator.prepare_candidate(candidate)

        assert isinstance(result, PreparedCandidate)
        assert result.migrated_history is True
        assert runs == ["unknown", "unknown"]
        assert registered == ["unknown"]
        assert [name for name, _ in jobs] == ["CaptureSnapshotAnchorsJob", "ReplaceCodexHistoryJob"]
        assert gate_for("unknown").locked()
        assert is_migrating("unknown")
        result.migration_lease.release()
        coordinator._release_lease("unknown", replay=False)
        assert not is_migrating("unknown")

    asyncio.run(scenario())


def test_unreadable_rollout_is_flagged_unavailable(monkeypatch, rollout_path):
    async def scenario():
        coordinator = _coordinator()
        candidate = CodexComputeCandidate("corrupt", rollout_path, SessionType.SESSION)
        jobs = _legacy_setup(coordinator, monkeypatch)
        coordinator.runner = SimpleNamespace(
            run=lambda *_args: _async_value(
                CodexMigrationOutcome("failed", 0, "rollout metadata invalid", "invalid_session_metadata"),
            ),
            stop=lambda: _async_value(None),
        )

        result = await coordinator.prepare_candidate(candidate)

        assert isinstance(result, FailedCandidate)
        assert result.unavailable_reason == "codex_migration_failed:invalid_session_metadata"
        assert ("MarkSessionUnavailableJob", ("corrupt", "codex_migration_failed:invalid_session_metadata")) in jobs
        assert not gate_for("corrupt").locked()
        assert not is_migrating("corrupt")

    asyncio.run(scenario())


def test_environmental_codex_failure_is_not_flagged_unavailable(monkeypatch, rollout_path):
    async def scenario():
        coordinator = _coordinator()
        candidate = CodexComputeCandidate("busy-disk", rollout_path, SessionType.SESSION)
        jobs = _legacy_setup(coordinator, monkeypatch)
        coordinator.runner = SimpleNamespace(
            run=lambda *_args: _async_value(
                CodexMigrationOutcome("failed", 0, "publish failed", "rollout_publish_failed"),
            ),
            stop=lambda: _async_value(None),
        )

        result = await coordinator.prepare_candidate(candidate)

        assert isinstance(result, FailedCandidate)
        assert result.unavailable_reason is None
        assert all(name != "MarkSessionUnavailableJob" for name, _ in jobs)

    asyncio.run(scenario())


def test_missing_rollout_is_flagged_unavailable(monkeypatch, tmp_path):
    async def scenario():
        coordinator = _coordinator()
        candidate = CodexComputeCandidate("gone", tmp_path / "missing.jsonl", SessionType.SESSION)
        jobs = []

        async def submit(job_type, *args):
            jobs.append((job_type.__name__, args))

        coordinator._submit_job = submit

        result = await coordinator.prepare_candidate(candidate)

        assert isinstance(result, FailedCandidate)
        assert result.unavailable_reason == "rollout_missing"
        assert jobs == [("MarkSessionUnavailableJob", ("gone", "rollout_missing"))]

    asyncio.run(scenario())


def test_active_session_with_temporarily_missing_rollout_defers(tmp_path):
    async def scenario():
        coordinator = _coordinator()
        coordinator._is_agent_active = lambda sid: True
        candidate = CodexComputeCandidate("active", tmp_path / "missing.jsonl", SessionType.SESSION)
        result = await coordinator.prepare_candidate(candidate)
        assert result == DeferredCandidate("active", "active")

    asyncio.run(scenario())


def test_truncated_rollout_forces_history_replacement(monkeypatch, tmp_path):
    """A file shorter than last_offset was rewritten: replace even when both modes agree."""

    async def scenario():
        coordinator = _coordinator()
        rollout = tmp_path / "rollout.jsonl"
        rollout.write_bytes(b"{}\n")
        candidate = CodexComputeCandidate("rewritten", rollout, SessionType.SESSION, last_offset=500)
        jobs = _legacy_setup(coordinator, monkeypatch, source=HistoryMode.PAGINATED, database=HistoryMode.PAGINATED)

        async def never_run(*_args):
            raise AssertionError("a paginated source must not be migrated again")

        coordinator.runner = SimpleNamespace(run=never_run, stop=lambda: _async_value(None))

        result = await coordinator.prepare_candidate(candidate)

        assert isinstance(result, PreparedCandidate)
        assert result.migrated_history is True
        assert [name for name, _ in jobs] == ["CaptureSnapshotAnchorsJob", "ReplaceCodexHistoryJob"]
        result.migration_lease.release()
        coordinator._release_lease("rewritten", replay=False)

    asyncio.run(scenario())


def test_rebuild_request_lifts_the_per_run_failure(monkeypatch):
    from twicc.providers.codex import migration_gate

    monkeypatch.setattr(migration_gate, "_rebuild_requests", set())
    coordinator = _coordinator()
    coordinator.failed_this_run.add("retry-me")
    coordinator.failures["retry-me"] = FailedCandidate("retry-me", "phase", "error")
    coordinator.deferred.add("retry-me")
    coordinator._failure_counts["retry-me"] = 5
    coordinator._retry_at["retry-me"] = float("inf")
    coordinator._blocked_roots["retry-me"] = float("inf")

    request_rebuild("retry-me")
    coordinator._absorb_rebuild_requests()

    assert "retry-me" not in coordinator.failed_this_run
    assert "retry-me" not in coordinator.failures
    assert "retry-me" not in coordinator.deferred
    assert "retry-me" not in coordinator._failure_counts
    assert "retry-me" not in coordinator._retry_at
    assert not coordinator._blocked_roots


def test_released_session_is_replayed_through_the_callback():
    async def scenario():
        replayed = []

        async def on_released(session_id, path):
            replayed.append((session_id, path))

        ctx = SimpleNamespace(compute_version=2, stop_event=asyncio.Event())
        coordinator = CodexComputeCoordinator(ctx, asyncio.Event(), on_released)
        lease = gate_for("done")
        await lease.acquire()
        coordinator.migration_leases["done"] = lease
        coordinator.migration_paths["done"] = Path("/tmp/done.jsonl")

        coordinator._release_lease("done")
        await asyncio.sleep(0)

        assert replayed == [("done", Path("/tmp/done.jsonl"))]
        assert not lease.locked()

    asyncio.run(scenario())


async def _wait_until(predicate, timeout=1):
    async def wait():
        while not predicate():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(wait(), timeout=timeout)


def test_outcome_tally_feeds_the_ui_detail_line(monkeypatch):
    coordinator = _coordinator()
    assert coordinator._tally() == "Codex rollouts: nothing to migrate"
    assert coordinator._detail() is None

    coordinator._prepared["a"] = PreparedCandidate("a", None, True, kind="migrated", registered=True)
    coordinator._prepared["b"] = PreparedCandidate("b", None, True, kind="replaced")
    coordinator.deferred.add("c")
    # A fake logger rather than caplog: other tests disable logging globally.
    messages: list[str] = []

    def record(message, *args, **_kwargs):
        messages.append(message % args if args else message)

    monkeypatch.setattr(
        background_compute, "logger",
        SimpleNamespace(info=record, error=record, warning=record, exception=record, debug=record),
    )
    asyncio.run(coordinator._handle_applied(ComputeApplied("a", "applied")))
    asyncio.run(coordinator._handle_applied(ComputeApplied("b", "applied")))
    asyncio.run(coordinator._record_failure(FailedCandidate("d", "Codex migration", "boom", "rollout_missing")))
    asyncio.run(coordinator._record_failure(FailedCandidate("e", "history read", "boom")))

    assert coordinator._tally() == (
        "Codex rollouts: 1 migrated, 1 registered with Codex first, 1 rebuilt after an external rewrite, "
        "1 waiting for a running agent, 1 failed, 1 unavailable"
    )
    assert any("session a migrated by Codex and rebuilt (registered with Codex first)" in m for m in messages)
    assert any("session b rebuilt from its rewritten rollout" in m for m in messages)


@pytest.mark.django_db(transaction=True)
def test_final_summary_waits_for_the_in_flight_subagent(monkeypatch):
    """The last top-level session may be classified while a subagent is still applying."""

    coordinator = _coordinator()
    Session.objects.create(id="parent", project=Project.objects.create(id="progress-project"),
                           provider=Provider.CODEX, compute_version=2)
    coordinator.initial_ids = {"parent"}
    coordinator._initial_total = 1
    coordinator._prepared["parent"] = PreparedCandidate("parent", None, True, kind="migrated")
    coordinator._prepared["child"] = PreparedCandidate("child", None, True, kind="migrated", registered=True)
    coordinator.computed_not_applied.add("child")
    messages: list[str] = []

    def record(message, *args, **_kwargs):
        messages.append(message % args if args else message)

    monkeypatch.setattr(
        background_compute, "logger",
        SimpleNamespace(info=record, error=record, warning=record, exception=record, debug=record),
    )
    monkeypatch.setattr(background_compute, "broadcast_startup_progress", lambda *_a, **_k: _async_value(None))
    monkeypatch.setattr("twicc.search_indexing_task.request_session_reindex", lambda _session_id: None)

    asyncio.run(coordinator._handle_applied(ComputeApplied("parent", "applied")))
    assert coordinator.initial_done.is_set()
    assert not any("initial pass complete" in m for m in messages)

    asyncio.run(coordinator._handle_applied(ComputeApplied("child", "applied")))
    [summary] = [m for m in messages if "initial pass complete" in m]
    assert "2 migrated, 1 registered with Codex first" in summary


@pytest.mark.django_db(transaction=True)
def test_ui_detail_line_counts_top_level_sessions_done_and_set_aside(monkeypatch):
    """The user-facing line: done / total like the bar, plus what is set aside."""

    coordinator = _coordinator()
    project = Project.objects.create(id="progress-project")
    for sid in ["a", "b"]:
        Session.objects.create(id=sid, project=project, provider=Provider.CODEX, compute_version=2, file_path=sid)
    coordinator.initial_ids = {"a", "b", "c", "already-paginated"}
    coordinator._initial_total = 4
    # Only the sessions whose rollout was legacy at startup are counted; a
    # paginated one that merely needs a recompute is not "migrating".
    coordinator._legacy_ids = {"a", "b", "c", "sub"}
    monkeypatch.setattr(background_compute, "broadcast_startup_progress", lambda *_a, **_k: _async_value(None))
    monkeypatch.setattr(
        background_compute, "logger",
        SimpleNamespace(info=lambda *_a, **_k: None, error=lambda *_a, **_k: None),
    )

    async def scenario():
        assert coordinator._detail() == "Migrating Codex legacy sessions (0 / 3)"

        coordinator._record_outcome("a", "migrated")
        await coordinator._classify_initial("a")
        # A subagent's outcome never moves the top-level counters.
        coordinator._record_outcome("sub", "migrated")
        assert coordinator._detail() == "Migrating Codex legacy sessions (1 / 3)"

        coordinator.deferred.add("b")
        coordinator._record_outcome("b", None, log="deferred")
        await coordinator._classify_initial("b")
        await coordinator._record_failure(FailedCandidate("c", "Codex migration", "boom", "rollout_missing"))
        assert coordinator._detail() == "Migrating Codex legacy sessions (1 / 3, 2 set aside)"

        # The deferred session comes back and succeeds.
        coordinator.deferred.discard("b")
        coordinator._record_outcome("b", "migrated")
        await coordinator._classify_initial("b")
        assert coordinator._detail() == "Migrating Codex legacy sessions (2 / 3, 1 set aside)"

        # The paginated session's outcome does not move the line.
        coordinator._record_outcome("already-paginated", "compute")
        await coordinator._classify_initial("already-paginated")
        assert coordinator._detail() == "Migrating Codex legacy sessions (2 / 3, 1 set aside)"

    asyncio.run(scenario())


def test_ui_detail_line_is_hidden_when_nothing_is_legacy() -> None:
    """A compute-version bump on a migrated store must not say "Migrating"."""

    coordinator = _coordinator()
    coordinator.initial_ids = {"a", "b"}
    coordinator._initial_total = 2
    coordinator._legacy_ids = set()
    coordinator._record_outcome("a", "compute")
    assert coordinator._detail() is None
    assert coordinator._tally() == "Codex rollouts: 1 recomputed"


def test_startup_progress_carries_the_detail_line():
    from twicc import startup_progress

    startup_progress._current_progress.clear()
    assert startup_progress.set_startup_progress(
        "background_compute", 3, 10, provider="codex", detail="Codex rollouts: 3 migrated",
    )
    [state] = startup_progress.get_startup_progress()
    assert state["detail"] == "Codex rollouts: 3 migrated"
    # Replaced, never accumulated; absent by default.
    assert startup_progress.set_startup_progress("background_compute", 4, 10, provider="codex")
    assert startup_progress.get_startup_progress()[0]["detail"] is None
    startup_progress._current_progress.clear()


def test_offset_zero_forces_a_history_replacement(monkeypatch, tmp_path):
    """An interrupted replacement (last_offset 0, rows missing or partial) is repaired, never computed."""

    async def scenario():
        coordinator = _coordinator()
        rollout = tmp_path / "rollout.jsonl"
        rollout.write_bytes(b"{}\n")
        candidate = CodexComputeCandidate("interrupted", rollout, SessionType.SESSION, last_offset=0)
        jobs = _legacy_setup(coordinator, monkeypatch, source=HistoryMode.PAGINATED, database=HistoryMode.PAGINATED)

        async def never_run(*_args):
            raise AssertionError("a paginated source must not be migrated again")

        coordinator.runner = SimpleNamespace(run=never_run, stop=lambda: _async_value(None))
        result = await coordinator.prepare_candidate(candidate)
        assert isinstance(result, PreparedCandidate)
        assert result.kind == "replaced"
        assert [name for name, _ in jobs] == ["CaptureSnapshotAnchorsJob", "ReplaceCodexHistoryJob"]
        result.migration_lease.release()
        coordinator._release_lease("interrupted", replay=False)

        # No stored row at all (crash right after the delete slice): same repair.
        async def no_first_item(*_args):
            raise RolloutMigrationError("no stored first item")

        monkeypatch.setattr(background_compute, "get_db_history_mode", no_first_item)
        jobs.clear()
        result = await coordinator.prepare_candidate(candidate)
        assert isinstance(result, PreparedCandidate)
        assert [name for name, _ in jobs] == ["CaptureSnapshotAnchorsJob", "ReplaceCodexHistoryJob"]
        result.migration_lease.release()
        coordinator._release_lease("interrupted", replay=False)

    asyncio.run(scenario())


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('status_before_apply', [False, True])
def test_forced_rebuild_is_discovered_after_older_compute_restores_current_version(
    provider_home, monkeypatch, status_before_apply,
):
    import orjson
    from unittest.mock import AsyncMock
    from twicc.core.enums import Provider
    from twicc.core.models import Project, Session, SessionItem
    from twicc.providers import db_writer, sessions_watcher
    from twicc.providers.compute_executor import run_compute_sync
    from twicc.providers.codex import migration_gate
    from twicc.providers.codex.compute import get_compute
    from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher

    monkeypatch.setattr(migration_gate, '_rebuild_requests', set())
    compute = get_compute()
    sid = 'forced-scheduler'
    path = provider_home.codex / 'sessions' / '2026' / f'rollout-{sid}.jsonl'
    path.parent.mkdir(parents=True)
    meta = {'type': 'session_meta', 'payload': {'id': sid, 'cwd': '/tmp/p', 'history_mode': 'paginated'}}
    old = {'type': 'event_msg', 'payload': {'type': 'user_message', 'message': 'old'}}
    new = {'type': 'event_msg', 'payload': {'type': 'user_message', 'message': 'new and larger'}}
    records = [orjson.dumps(meta), orjson.dumps(old)]
    path.write_bytes(b'\n'.join(records) + b'\n')
    session = Session.objects.create(id=sid, provider=Provider.CODEX, project=Project.objects.create(id='p'),
        file_path=f'2026/{path.name}', last_offset=path.stat().st_size, last_line=2,
        compute_version=compute.compute_version - 1)
    for line, record in enumerate(records, 1):
        SessionItem.objects.create(session=session, line_num=line, content=record.decode())
    monkeypatch.setattr(background_compute, 'broadcast_startup_progress', AsyncMock())
    monkeypatch.setattr(sessions_watcher, 'broadcast_message', AsyncMock())
    monkeypatch.setattr('twicc.search_indexing_task.request_session_reindex', lambda _sid: None)
    # Shared-cache in-memory SQLite cannot overlap a table read and a write,
    # unlike the production WAL database. Serialize all coordinator reads,
    # including native-tree selection/completion, behind this test's applies.
    ordinary_reader = background_compute.sync_to_async

    def serialized_reader(function, *args, **kwargs):
        reader = ordinary_reader(function, *args, **kwargs)
        async def read(*call_args, **call_kwargs):
            return await db_writer.run_under_db_write_lock(lambda: reader(*call_args, **call_kwargs))
        return read

    monkeypatch.setattr(background_compute, 'sync_to_async', serialized_reader)

    async def run():
        watcher = CodexSessionsWatcher()
        ctx = SimpleNamespace(compute_version=compute.compute_version, stop_event=asyncio.Event(),
                              command_queue=queue.Queue(), run_id=0)
        coordinator = CodexComputeCoordinator(ctx, asyncio.Event(), on_migration_released=watcher.notify_migration_released)
        coordinator._is_agent_active = lambda _sid: False
        # Control worker transport only. Discovery, preparation, real compute,
        # final apply, reconstruction jobs, and release handling remain real.
        def start_run():
            coordinator.run_active = True
        async def finish_run():
            coordinator.run_active = False
        coordinator._start_run = start_run
        coordinator._finish_run = finish_run
        coordinator._retire_run = finish_run
        monkeypatch.setattr(background_compute, 'stop_background_task', AsyncMock())
        db_writer.start_db_writer()
        task = None
        try:
            await watcher._observe_source(path)
            task = asyncio.create_task(coordinator.run())
            await _wait_until(lambda: not ctx.command_queue.empty(), timeout=5)
            assert ctx.command_queue.get_nowait() == {'session_id': sid, 'tree_completion': {
                'root_id': sid, 'member_ids': (sid,), 'compute_version': compute.compute_version},
                'async_question_hint': None}
            assert coordinator._prepared[sid].kind == 'compute'
            assert not gate_for(sid).locked()
            result_queue = queue.Queue()
            await run_compute_sync(compute.compute_session_metadata, sid, result_queue, run_id=0)
            messages = [orjson.loads(result_queue.get_nowait()) for _ in range(result_queue.qsize())]
            [old_result] = [msg for msg in messages if msg['type'] == 'session_complete']

            replacement = path.with_suffix('.replacement')
            replacement.write_bytes(orjson.dumps(meta) + b'\n' + orjson.dumps(new) + b'\n')
            replacement.replace(path)
            watcher._enqueue(path, Change.modified)
            await watcher._consumer_task
            marked = await Session.objects.aget(id=sid)
            assert marked.compute_version is None and marked.last_offset == session.last_offset
            await _wait_until(lambda: sid in coordinator._forced_rebuild, timeout=5)
            assert ctx.command_queue.empty()
            if status_before_apply:
                await coordinator.events.put(('worker', {'type': 'computed', 'session_id': sid}))
                await _wait_until(lambda: sid in coordinator.computed_not_applied, timeout=5)
                assert ctx.command_queue.empty()

            applied = await db_writer.run_under_db_write_lock(
                lambda: run_compute_sync(compute.apply_session_complete, old_result),
            )
            assert applied.outcome == 'applied'
            assert (await Session.objects.aget(id=sid)).compute_version == compute.compute_version
            from tests.content_storage_helpers import read_current

            assert await run_compute_sync(lambda: read_current(
                SessionItem.objects.get(session_id=sid, line_num=2),
            )) == records[1].decode()
            await coordinator.events.put(('applied', ComputeApplied(sid, applied.outcome)))
            if not status_before_apply:
                await _wait_until(lambda: sid in coordinator.applied_before_computed, timeout=5)
                assert ctx.command_queue.empty()
                await coordinator.events.put(('worker', {'type': 'computed', 'session_id': sid}))

            await _wait_until(lambda: not ctx.command_queue.empty(), timeout=5)
            assert ctx.command_queue.get_nowait() == {'session_id': sid, 'tree_completion': {
                'root_id': sid, 'member_ids': (sid,), 'compute_version': compute.compute_version},
                'async_question_hint': None}
            assert coordinator._prepared[sid].kind == 'replaced'
            assert sid in coordinator._forced_rebuild
            assert gate_for(sid).locked()
            from twicc.core.content_storage.readers import aload_current, effective_current

            rebuilt_items = [item async for item in SessionItem.objects.filter(session_id=sid)
                             .order_by('line_num')]
            await aload_current(rebuilt_items)
            actual = [effective_current(item) for item in rebuilt_items]
            assert actual == [orjson.dumps(meta).decode(), orjson.dumps(new).decode()]
            await run_compute_sync(compute.compute_session_metadata, sid, result_queue, run_id=0)
            messages = [orjson.loads(result_queue.get_nowait()) for _ in range(result_queue.qsize())]
            [new_result] = [msg for msg in messages if msg['type'] == 'session_complete']
            applied = await db_writer.run_under_db_write_lock(
                lambda: run_compute_sync(compute.apply_session_complete, new_result),
            )
            await coordinator.events.put(('worker', {'type': 'computed', 'session_id': sid}))
            await coordinator.events.put(('applied', ComputeApplied(sid, applied.outcome)))
            await _wait_until(lambda: sid not in coordinator._prepared, timeout=5)
            await watcher._consumer_task
            assert sid not in coordinator._forced_rebuild
            assert not gate_for(sid).locked() and path not in watcher._replaced_paths
            assert watcher._queue.idle
        finally:
            try:
                if task is not None:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
            finally:
                try:
                    watcher.stop_watcher()
                    await watcher._drain_changes()
                finally:
                    await db_writer.stop_db_writer()
    asyncio.run(run())
