import asyncio
import queue
from pathlib import Path

import orjson
import pytest

from tests.live_sync_helpers import drain_live_sync
from tests.test_watcher_one_hop_slice import _channel
from tests.test_codex_thread_cwd import meta, settings, turn
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType, TimelineEvent, TimelineKind
from twicc.providers.codex.compute import CodexSessionCompute


@pytest.fixture
def case(db, tmp_path):
    path = tmp_path / "thread.jsonl"
    project = Project.objects.create(id="-srv-a", directory="/srv/a")
    session = Session.objects.create(id="thread", project=project, file_path=str(path), provider=Provider.CODEX)

    def ingest(*records):
        with path.open("ab") as stream:
            for record in records:
                stream.write(orjson.dumps(record) + b"\n")
        drain_live_sync(CodexSessionCompute(), session, path)
        return session

    return session, ingest


def test_a_turn_in_another_cwd_rehomes_the_session(case):
    session, ingest = case
    ingest(meta(), turn("/srv/b"))
    assert session.project_id == "-srv-b"
    assert session.project.directory == "/srv/b"


def test_a_resume_without_turn_rehomes_the_session(case):
    assert case[1](meta(), settings("/srv/b")).project_id == "-srv-b"


def test_a_fork_stays_in_the_project_of_its_own_cwd(case):
    parent_project = Project.objects.create(id="-srv-parent")
    parent = Session.objects.create(id="parent", project=parent_project, provider=Provider.CODEX)
    fork = case[1](meta("/srv/fork", forked_from_id="parent"), meta("/srv/parent", "parent"), turn("/srv/parent"))
    parent.refresh_from_db()
    assert (fork.project_id, parent.project_id) == ("-srv-fork", "-srv-parent")


def test_an_old_cwd_change_is_picked_up_at_the_next_observation(case):
    session, ingest = case
    Session.objects.filter(pk=session.pk).update(cwd="/srv/b")
    assert ingest(turn("/srv/b")).project_id == "-srv-b"


def full_compute_message(case):
    session, ingest = case
    Project.objects.create(id="-srv-b")
    Session.objects.filter(pk=session.pk).update(project_id="-srv-b")
    ingest(meta("/srv/b"), turn("/srv/b"))
    Session.objects.filter(pk=session.pk).update(project_id="-srv-a")
    Project.objects.filter(pk="-srv-b").delete()
    results = queue.Queue()
    CodexSessionCompute().compute_session_metadata(session.id, results, run_id=0)
    return orjson.loads(results.get_nowait())


def test_a_full_compute_rehomes_too_and_keeps_the_directory_of_b(case):
    session, _ = case
    msg = full_compute_message(case)
    assert CodexSessionCompute.apply_session_complete(msg).outcome == "applied"
    session.refresh_from_db()
    assert (session.project_id, session.project.directory) == ("-srv-b", "/srv/b")


def test_a_codex_subagent_row_is_never_rehomed(case):
    session, ingest = case
    Session.objects.filter(pk=session.pk).update(type=SessionType.SUBAGENT)
    assert ingest(turn("/srv/b")).project_id == "-srv-a"


def test_a_thread_cwd_inside_the_same_project_changes_nothing(case):
    case[1](meta(), turn("/srv/a"))
    assert not TimelineEvent.objects.filter(kind=TimelineKind.SESSION_PROJECT_CHANGED).exists()


def completed(item):
    return {"type": "event_msg", "timestamp": "2026-10-04T12:00:00Z", "payload": {
        "type": "item_completed", "thread_id": "thread", "turn_id": "turn-1",
        "completed_at_ms": 1784214000000, "item": item,
    }}


def test_a_plan_doc_event_in_the_slice_that_rehomes_keeps_the_rewritten_paths(case):
    session, ingest = case
    entry = {"path": "docs/p.md", "exists": False, "created_at": None, "updated_at": None, "source": "detected"}
    Session.objects.filter(pk=session.pk).update(plan_paths=[entry])
    ingest(turn("/srv/b"), completed({
        "type": "FileChange", "id": "patch", "status": "completed", "stdout": "Success.", "stderr": "",
        "changes": {"/srv/b/docs/new-plan.md": {"type": "add"}},
    }))
    assert {entry["path"] for entry in session.plan_paths} == {"/srv/a/docs/p.md", "docs/new-plan.md"}


@pytest.mark.django_db(transaction=True)
def test_frames_of_a_rehomed_codex_session_carry_the_row_project(case, compute_executor_started):
    from watchfiles import Change
    from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher
    from twicc.providers.sessions_watcher import ParsedSessionFile

    session, ingest = case
    ingest(meta())
    path = Path(session.file_path)
    watcher = CodexSessionsWatcher()
    for cwd in ("/srv/b", None):
        records = [completed({"type": "UserMessage", "id": str(cwd), "content": [
            {"type": "text", "text": "hello", "text_elements": []},
        ]})]
        if cwd:
            records.insert(0, turn(cwd))
        with path.open("ab") as stream:
            for record in records:
                stream.write(orjson.dumps(record) + b"\n")
        parsed = ParsedSessionFile("-srv-a", session.id, SessionType.SESSION, str(path))
        sent = []
        asyncio.run(watcher.sync_and_broadcast(path, parsed, Change.modified, _channel(sent)))
        assert next(frame for frame in sent if frame["type"] == "session_items_added")["project_id"] == "-srv-b"
        assert next(frame for frame in sent if frame["type"] == "project_updated")["project"]["id"] == "-srv-b"


@pytest.mark.django_db(transaction=True)
def test_a_rehome_from_a_full_compute_runs_its_effects_without_another_event(case, monkeypatch):
    from twicc.core.services import session_rehome
    from twicc.providers import db_writer

    msg = full_compute_message(case)
    sent = []
    layer = _channel(sent)
    monkeypatch.setattr(session_rehome, "get_channel_layer", lambda: layer)

    async def scenario():
        db_writer.start_db_writer()
        try:
            applied = asyncio.Queue()
            run_id, done = db_writer.arm_compute_completion(Provider.CODEX, set(), 0, applied_queue=applied)
            db_writer.get_subprocess_queue().put(dict(msg, run_id=run_id))
            assert (await asyncio.wait_for(applied.get(), 10)).outcome == "applied"
            await session_rehome.wait_rehome_effects()
            assert any(frame["type"] == "session_rehomed" for frame in sent)
            db_writer.get_subprocess_queue().put({"type": "done", "provider": "codex", "run_id": run_id})
            await done
        finally:
            await db_writer.stop_db_writer()

    asyncio.run(scenario())


@pytest.mark.parametrize("full_compute", [False, True])
def test_move_cwd_replaces_a_colliding_destination_directory(case, full_compute):
    session, ingest = case
    Project.objects.create(id="-srv-b-c", directory="/srv/b-c")
    if full_compute:
        Session.objects.filter(pk=session.pk).update(project_id="-srv-b-c")
        ingest(meta(), turn("/srv/b/c"))
        Session.objects.filter(pk=session.pk).update(project_id="-srv-a")
        Project.objects.filter(pk="-srv-b-c").update(directory="/srv/b-c")
        results = queue.Queue()
        compute = CodexSessionCompute()
        compute.compute_session_metadata(session.id, results, run_id=0)
        assert compute.apply_session_complete(orjson.loads(results.get_nowait())).outcome == "applied"
        session.refresh_from_db()
    else:
        ingest(meta(), turn("/srv/b/c"))
    assert (session.project_id, session.project.directory) == ("-srv-b-c", "/srv/b/c")


@pytest.mark.parametrize("when", ["queued", "preparing", "prepared"])
def test_a_rehome_supersedes_a_compute_prepared_in_the_previous_project(case, when):
    from twicc.core.content_storage import extraction
    from twicc.core.services.session_rehome import rehome_session_sync

    session, ingest = case
    ingest(meta(), completed({
        "type": "FileChange", "id": "patch", "status": "completed", "stdout": "Success.", "stderr": "",
        "changes": {"/srv/a/docs/plan.md": {"type": "add"}},
    }))
    compute = CodexSessionCompute()
    results = queue.Queue()
    compute.compute_session_metadata(session.id, results, run_id=0)
    message = orjson.loads(results.get_nowait())
    if when == "preparing":
        operation = extraction.begin_compute_application(message)
    elif when == "prepared":
        message = extraction.prepare_compute_result(message)

    rehome_session_sync(session.pk, "-srv-b", directory="/srv/b")
    if when == "queued":
        assert compute.apply_session_complete(message).outcome == "superseded"
    elif when == "preparing":
        try:
            with pytest.raises(extraction.SupersededStorageResult, match="superseded"):
                batch = extraction.prepare_compute_batch(operation)
                extraction.publish_compute_batch(operation, batch, set())
        finally:
            extraction.close_compute_application(operation)
    else:
        assert compute._apply_session_complete_final(message).outcome == "superseded"
    session.refresh_from_db()
    assert session.project_id == "-srv-b"
    assert [entry["path"] for entry in session.plan_paths] == ["/srv/a/docs/plan.md"]


@pytest.mark.django_db(transaction=True)
def test_colliding_directory_and_rewritten_paths_commit_together(case):
    from django.db import transaction
    from twicc.core.services.session_rehome import rehome_session_sync
    from twicc.projects import get_project_directory, load_project_directories

    session, _ = case
    Project.objects.create(id="-srv-a-b", directory="/srv/a-b")
    entry = {"path": "b/docs/plan.md", "exists": False, "created_at": None, "updated_at": None, "source": "detected"}
    Session.objects.filter(pk=session.pk).update(plan_paths=[entry])
    load_project_directories()
    with pytest.raises(RuntimeError, match="roll back"), transaction.atomic():
        rehome_session_sync(session.pk, "-srv-a-b", directory="/srv/a/b")
        session.refresh_from_db()
        assert session.plan_paths[0]["path"] == "docs/plan.md"
        assert session.project.directory == "/srv/a/b"
        assert get_project_directory("-srv-a-b") == "/srv/a-b"
        raise RuntimeError("roll back")
    session.refresh_from_db()
    assert session.plan_paths == [entry]
    assert session.project_id == "-srv-a"
    assert Project.objects.get(pk="-srv-a-b").directory == get_project_directory("-srv-a-b") == "/srv/a-b"
