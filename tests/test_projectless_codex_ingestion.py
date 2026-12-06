"""Codex ingestion of projectless sessions: watcher, boot sync and re-home detection.

A Codex rollout whose cwd is inside a session folder belongs to the projectless
project, and its row stores the session folder. Design:
docs/plans/2026-12-05-projectless-sessions-design.md §4.1, §4.5. No test starts
Codex: the autouse fixture replaces the Codex wrappers of
``twicc.core.services.trust``.
"""

import asyncio
import queue
from unittest.mock import AsyncMock

import orjson
import pytest
from watchfiles import Change

from tests.live_sync_helpers import drain_live_sync
from tests.test_codex_thread_cwd import meta, turn
from twicc.core.enums import Provider
from twicc.core.models import Project, ProjectlessFolder, Session, SessionType, TimelineEvent, TimelineKind
from twicc.core.services import projectless_folders, trust
from twicc.core.services.projectless_folders import ensure_folder_sync
from twicc.core.services.session_rehome import take_pending_rehomes
from twicc.paths import path_to_project_id
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.projects import ensure_projectless_project_sync
from twicc.providers import db_writer, sessions_watcher
from twicc.providers.codex import initial_sync
from twicc.providers.codex.compute import CodexSessionCompute
from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher

pytestmark = pytest.mark.usefixtures("fresh_data_dir", "provider_home")

PL = PROJECTLESS_PROJECT_ID
ROOT_ID = "00000000-0000-4000-8000-000000000001"
OTHER_ID = "00000000-0000-4000-8000-000000000002"
CHILD_ID = "00000000-0000-4000-8000-000000000003"


@pytest.fixture(autouse=True)
def no_codex(monkeypatch):
    """Never start a Codex app-server."""
    monkeypatch.setattr(trust, "_codex_write", AsyncMock(return_value=True))
    monkeypatch.setattr(trust, "_codex_clear", AsyncMock(return_value=True))


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """No broadcast leaves the test; no re-home effect stays queued for the next one."""
    monkeypatch.setattr(projectless_folders, "get_channel_layer", lambda: None)
    monkeypatch.setattr(sessions_watcher, "broadcast_message", AsyncMock())
    yield
    take_pending_rehomes()


def folder(name):
    return f"{projectless_root()}/{name}"


def user_line(thread_id, text="Work"):
    """A user message of a paginated rollout: the live slice computes it at once."""
    return {"type": "event_msg", "timestamp": "2026-09-07T00:00:00Z", "payload": {
        "type": "item_completed", "thread_id": thread_id, "turn_id": "turn-1", "completed_at_ms": 1788739200000,
        "item": {"type": "UserMessage", "id": text, "content": [{"type": "text", "text": text, "text_elements": []}]},
    }}


def rollout(provider_home, session_id, cwd, parent=None):
    path = provider_home.codex / "sessions" / "2026" / "09" / "07" / f"rollout-{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    source = {"subagent": {"thread_spawn": {"parent_thread_id": parent}}} if parent else "cli"
    records = [
        {"type": "session_meta", "timestamp": "2026-09-07T00:00:00Z", "payload": {
            "id": session_id, "cwd": cwd, "source": source, "history_mode": "paginated",
        }},
        user_line(session_id),
    ]
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records))
    return path


def watch(watcher, path, change=Change.added):
    parsed = asyncio.run(watcher.parse_session_file(path))
    assert parsed is not None
    asyncio.run(watcher.sync_and_broadcast(path, parsed, change, None))
    return parsed


def boot_sync():
    messages = queue.Queue()
    initial_sync.sync_all(messages)
    handlers = {
        db_writer.CreateSessionPayload: db_writer._apply_create_session_payload,
        db_writer.UpdateSessionPayload: db_writer._apply_update_session_payload,
        db_writer.UpdateProjectMetadataPayload: db_writer._apply_update_project_metadata_payload,
        db_writer.RehomeSessionPayload: db_writer._apply_rehome_session_payload,
    }
    payloads = list(messages.queue)
    for payload in payloads:
        handlers[type(payload)](payload)
    return payloads


# --- watcher -----------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("compute_executor_started")
def test_watcher_new_rollout_in_folder(provider_home):
    path = rollout(provider_home, ROOT_ID, folder("abc123"))
    parsed = watch(CodexSessionsWatcher(), path)

    assert (parsed.project_id, parsed.projectless_folder) == (PL, folder("abc123"))
    session = Session.objects.get(pk=ROOT_ID)
    assert (session.project_id, session.projectless_folder) == (PL, folder("abc123"))
    assert ProjectlessFolder.objects.filter(path=folder("abc123")).exists()
    project = Project.objects.get(pk=PL)
    assert project.directory is None
    assert project.sessions_count == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("compute_executor_started")
def test_no_project_refresh_per_event(provider_home, monkeypatch):
    watcher = CodexSessionsWatcher()
    path = rollout(provider_home, ROOT_ID, folder("abc123"))
    watch(watcher, path)

    calls = []
    real_refresh = sessions_watcher.refresh_project

    async def refresh(project):
        calls.append(project.id)
        return await real_refresh(project)

    monkeypatch.setattr(sessions_watcher, "refresh_project", refresh)
    with path.open("ab") as stream:
        stream.write(orjson.dumps(user_line(ROOT_ID, "Again")) + b"\n")
    watch(watcher, path, Change.modified)
    # A new row in the existing projectless project takes the creation branch.
    watch(watcher, rollout(provider_home, OTHER_ID, folder("def456")))

    assert calls == []
    assert Session.objects.get(pk=OTHER_ID).projectless_folder == folder("def456")


# --- boot sync ---------------------------------------------------------------


@pytest.mark.django_db
def test_boot_sync_two_folders_one_project(provider_home):
    rollout(provider_home, ROOT_ID, folder("abc123"))
    rollout(provider_home, OTHER_ID, folder("def456"))
    boot_sync()

    rows = dict(Session.objects.values_list("id", "projectless_folder"))
    assert rows == {ROOT_ID: folder("abc123"), OTHER_ID: folder("def456")}
    assert set(Session.objects.values_list("project_id", flat=True)) == {PL}
    assert list(Project.objects.values_list("id", "directory")) == [(PL, None)]
    assert set(ProjectlessFolder.objects.values_list("path", flat=True)) == {folder("abc123"), folder("def456")}


@pytest.mark.django_db
def test_rollout_at_root_is_ordinary(provider_home):
    root = projectless_root()
    path = rollout(provider_home, ROOT_ID, root)
    parsed = asyncio.run(CodexSessionsWatcher().parse_session_file(path))
    assert (parsed.project_id, parsed.projectless_folder) == (path_to_project_id(root), None)

    boot_sync()
    session = Session.objects.get(pk=ROOT_ID)
    assert (session.project_id, session.projectless_folder) == (path_to_project_id(root), None)
    assert not Project.objects.filter(pk=PL).exists()
    assert not ProjectlessFolder.objects.exists()


@pytest.mark.django_db
def test_subagent_shares_folder_at_boot(provider_home):
    rollout(provider_home, ROOT_ID, folder("abc123"))
    rollout(provider_home, CHILD_ID, folder("abc123") + "/src", parent=ROOT_ID)
    boot_sync()

    child = Session.objects.get(pk=CHILD_ID)
    assert (child.type, child.parent_session_id) == (SessionType.SUBAGENT, ROOT_ID)
    assert (child.project_id, child.projectless_folder) == (PL, folder("abc123"))


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("compute_executor_started")
def test_subagent_shares_folder(provider_home):
    watcher = CodexSessionsWatcher()
    watch(watcher, rollout(provider_home, ROOT_ID, folder("abc123")))
    watch(watcher, rollout(provider_home, CHILD_ID, folder("abc123"), parent=ROOT_ID))

    child = Session.objects.get(pk=CHILD_ID)
    assert (child.type, child.parent_session_id) == (SessionType.SUBAGENT, ROOT_ID)
    assert (child.project_id, child.projectless_folder) == (PL, folder("abc123"))


@pytest.mark.django_db
def test_boot_gives_rows_of_another_root_back_to_their_project(provider_home):
    """Spec §6.1/§6.2: a session folder outside the current root becomes an ordinary project."""
    old_folder = "/srv/old-data/projectless/abc123"
    ordinary = path_to_project_id(old_folder)
    path = rollout(provider_home, ROOT_ID, old_folder)
    boot_sync()
    # The database of another data dir: the row is projectless, its folder under that dir's root.
    Session.objects.filter(pk=ROOT_ID).update(
        project=ensure_projectless_project_sync(), projectless_folder=old_folder, cwd=old_folder,
    )
    Project.objects.filter(pk=ordinary).delete()
    with path.open("ab") as stream:
        stream.write(orjson.dumps(user_line(ROOT_ID, "Again")) + b"\n")

    payloads = boot_sync()

    session = Session.objects.get(pk=ROOT_ID)
    assert (session.project_id, session.projectless_folder, session.last_line) == (ordinary, None, 3)
    assert Project.objects.get(pk=ordinary).directory == old_folder
    rehomes = [p for p in payloads if isinstance(p, db_writer.RehomeSessionPayload)]
    assert [(p.session_id, p.new_project_id, p.new_file_path) for p in rehomes] == [(ROOT_ID, ordinary, None)]

    # The next boot has nothing to re-home.
    payloads = boot_sync()
    assert not any(isinstance(p, db_writer.RehomeSessionPayload) for p in payloads)


# --- re-home detection -------------------------------------------------------


@pytest.fixture
def projectless_case(db, tmp_path):
    path = tmp_path / "thread.jsonl"
    ensure_projectless_project_sync()
    ensure_folder_sync(folder("abc123"))
    session = Session.objects.create(
        id="thread", project_id=PL, file_path=str(path), provider=Provider.CODEX, projectless_folder=folder("abc123"),
    )

    def ingest(*records):
        with path.open("ab") as stream:
            for record in records:
                stream.write(orjson.dumps(record) + b"\n")
        drain_live_sync(CodexSessionCompute(), session, path)
        return session

    return ingest


def moves():
    return TimelineEvent.objects.filter(session_id="thread", kind=TimelineKind.SESSION_PROJECT_CHANGED).count()


def test_turn_cwd_to_other_folder(projectless_case):
    session = projectless_case(meta(folder("abc123")), turn(folder("def456")))
    assert (session.project_id, session.projectless_folder) == (PL, folder("def456"))
    assert ProjectlessFolder.objects.filter(path=folder("def456")).exists()
    assert moves() == 0


def test_turn_cwd_into_subdirectory(projectless_case):
    session = projectless_case(meta(folder("abc123")), turn(folder("abc123") + "/src/app"))
    assert (session.project_id, session.projectless_folder) == (PL, folder("abc123"))
    assert not ProjectlessFolder.objects.exclude(path=folder("abc123")).exists()
    assert moves() == 0


def test_turn_cwd_from_project_into_folder(db, tmp_path):
    path = tmp_path / "thread.jsonl"
    project = Project.objects.create(id="-srv-a", directory="/srv/a")
    session = Session.objects.create(id="thread", project=project, file_path=str(path), provider=Provider.CODEX)
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in (meta(), turn(folder("abc123")))))
    drain_live_sync(CodexSessionCompute(), session, path)

    assert (session.project_id, session.projectless_folder) == (PL, folder("abc123"))
    assert ProjectlessFolder.objects.filter(path=folder("abc123")).exists()
    assert Project.objects.get(pk=PL).directory is None
    assert moves() == 1


def test_turn_cwd_from_folder_into_project(projectless_case):
    session = projectless_case(meta(folder("abc123")), turn("/srv/b"))
    assert (session.project_id, session.projectless_folder) == ("-srv-b", None)
    assert Project.objects.get(pk="-srv-b").directory == "/srv/b"


def test_full_compute_follows_the_cwd_to_other_folder(projectless_case):
    session = Session.objects.get(pk="thread")
    # The live slice sees no change: the row already names the new folder.
    Session.objects.filter(pk="thread").update(projectless_folder=folder("def456"))
    projectless_case(meta(folder("abc123")), turn(folder("def456")))
    Session.objects.filter(pk="thread").update(projectless_folder=folder("abc123"))
    results = queue.Queue()
    compute = CodexSessionCompute()
    compute.compute_session_metadata(session.id, results, run_id=0)

    assert compute.apply_session_complete(orjson.loads(results.get_nowait())).outcome == "applied"
    session.refresh_from_db()
    assert (session.project_id, session.projectless_folder) == (PL, folder("def456"))
    assert ProjectlessFolder.objects.filter(path=folder("def456")).exists()
    assert moves() == 0
