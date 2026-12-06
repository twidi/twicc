"""Claude Code live watcher of projectless sessions.

A Claude Code transcript lives under the transcript folder that Claude Code
derives from the working directory. When that directory is inside a session
folder, the row belongs to the projectless project and stores the session
folder. The transcript folder name alone cannot say it (a lookalike path gives
the same name): the stated cwd decides. Design:
docs/plans/2026-12-05-projectless-sessions-design.md. No test starts Codex: the
autouse fixture replaces the Codex wrappers of ``twicc.core.services.trust``.
"""
import os
import queue
from unittest.mock import AsyncMock, Mock

import orjson
import pytest
import pytest_asyncio
from asgiref.sync import sync_to_async
from watchfiles import Change

from tests.live_sync_helpers import drain_live_sync
from tests.statistics_threads import keep_writer_threads
from twicc import projectless, search
from twicc.core.enums import Provider
from twicc.core.models import (
    Project,
    ProjectlessFolder,
    Session,
    SessionType,
    TimelineEvent,
    TimelineKind,
    Workflow,
)
from twicc.core.services import projectless_folders, session_rehome, trust
from twicc.paths import get_data_dir, project_id_for_move
from twicc.pending_session_attributes import pop_pending_session_attributes, set_pending_session_attributes
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.providers import db_writer
from twicc.providers.claude_code import sessions_watcher as claude_watcher_module
from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
from twicc.providers.sessions_watcher import ParsedSessionFile

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("fresh_data_dir"),
]

PL = PROJECTLESS_PROJECT_ID


@pytest.fixture(autouse=True)
def no_codex(monkeypatch):
    """Never start a Codex app-server; no folder broadcast leaves the test; no search index."""
    monkeypatch.setattr(trust, "_codex_write", AsyncMock(return_value=True))
    monkeypatch.setattr(trust, "_codex_clear", AsyncMock(return_value=True))
    monkeypatch.setattr(projectless_folders, "get_channel_layer", lambda: None)
    monkeypatch.setattr(search, "areindex_session", AsyncMock())


@pytest.fixture
def membership(monkeypatch):
    """Count the transcript reads of the watcher (the real function runs)."""
    spy = Mock(wraps=projectless.claude_transcript_membership)
    monkeypatch.setattr(claude_watcher_module, "claude_transcript_membership", spy)
    return spy


@pytest_asyncio.fixture
async def watcher(provider_home, monkeypatch):
    # The writer of each test runs the same statements: its workers keep their compiled queries.
    keep_writer_threads(monkeypatch)
    instance = ClaudeCodeSessionsWatcher()
    instance.projects_dir.mkdir(parents=True, exist_ok=True)
    db_writer.start_db_writer()
    try:
        yield instance
    finally:
        await session_rehome.wait_rehome_effects()
        instance.stop_watcher()
        await instance._drain_changes()
        await db_writer.stop_db_writer()
        pop_pending_session_attributes("s")


def folder(name):
    return f"{projectless_root()}/{name}"


def transcript_folder(directory):
    """The Claude Code folder name of a working directory."""
    return project_id_for_move(Provider.CLAUDE_CODE, directory)


def write(path, *records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as stream:
        for record in records:
            stream.write(orjson.dumps(record) + b"\n")


def header(path):
    """A header line of a recent Claude Code transcript: no cwd."""
    write(path, {"type": "permission-mode", "permissionMode": "default", "sessionId": "s"})


def user(path, cwd):
    uuid = str(path.stat().st_size if path.exists() else 0)
    write(path, {"type": "user", "cwd": cwd, "uuid": uuid, "message": {"role": "user", "content": "hello"}})


def relocate(path, cwd):
    write(path, {"type": "relocated", "relocatedCwd": cwd})


def transcript(watcher, directory, name="s"):
    return watcher.projects_dir / transcript_folder(directory) / f"{name}.jsonl"


async def event(watcher, path, change=Change.modified):
    watcher._enqueue(path, change)
    await watcher._consumer_task


def rename(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    source.rename(destination)


async def row(session_id="s"):
    return await Session.objects.filter(pk=session_id).afirst()


async def moves(session_id="s"):
    return await TimelineEvent.objects.filter(
        session_id=session_id, kind=TimelineKind.SESSION_PROJECT_CHANGED,
    ).acount()


async def projectless_root_row(watcher, directory):
    """A projectless row created by the watcher from a transcript with a cwd line."""
    path = transcript(watcher, directory)
    user(path, directory)
    await event(watcher, path, Change.added)
    session = await row()
    assert (session.project_id, session.projectless_folder) == (PL, directory)
    return path


# --- new rows ----------------------------------------------------------------


async def test_header_only_then_cwd(watcher, membership):
    path = transcript(watcher, folder("abc123"))
    header(path)
    await event(watcher, path, Change.added)

    assert await row() is None
    assert not await Project.objects.filter(pk=transcript_folder(folder("abc123"))).aexists()
    assert not await Project.objects.filter(pk=PL).aexists()

    user(path, folder("abc123"))
    await event(watcher, path)

    session = await row()
    assert (session.project_id, session.projectless_folder, session.file_path) == (
        PL, folder("abc123"), f"{transcript_folder(folder('abc123'))}/s.jsonl")
    assert (await Project.objects.aget(pk=PL)).directory is None
    assert await ProjectlessFolder.objects.filter(path=folder("abc123")).aexists()
    assert not await Project.objects.filter(pk=transcript_folder(folder("abc123"))).aexists()
    assert membership.call_count == 2


async def test_pending_folder_gives_row_at_first_event(watcher, membership):
    set_pending_session_attributes("s", projectless_folder=folder("abc123"))
    path = transcript(watcher, folder("abc123"))
    header(path)
    await event(watcher, path, Change.added)

    session = await row()
    assert (session.project_id, session.projectless_folder) == (PL, folder("abc123"))
    assert await ProjectlessFolder.objects.filter(path=folder("abc123")).aexists()
    membership.assert_not_called()


async def test_later_events_ingest_lines(watcher, membership):
    path = await projectless_root_row(watcher, folder("abc123"))
    assert membership.call_count == 1
    first = (await row()).last_line

    for _ in range(2):
        user(path, folder("abc123"))
        await event(watcher, path)

    session = await row()
    assert session.last_line == first + 2
    assert (session.project_id, session.projectless_folder) == (PL, folder("abc123"))
    assert membership.call_count == 1


async def test_lookalike_sibling_stays_ordinary(watcher):
    lookalike = str(get_data_dir() / "projectless-abc123")
    # The lookalike gives the Claude Code folder name of a real session folder.
    assert transcript_folder(lookalike) == transcript_folder(folder("abc123"))
    path = transcript(watcher, lookalike)
    user(path, lookalike)
    await event(watcher, path, Change.added)

    session = await row()
    assert (session.project_id, session.projectless_folder) == (transcript_folder(lookalike), None)
    assert not await Project.objects.filter(pk=PL).aexists()
    assert not await ProjectlessFolder.objects.aexists()


async def test_two_folders_one_project(watcher):
    for name, directory in (("s1", folder("abc123")), ("s2", folder("def456"))):
        path = transcript(watcher, directory, name)
        user(path, directory)
        await event(watcher, path, Change.added)

    rows = {session.id: (session.project_id, session.projectless_folder)
            async for session in Session.objects.all()}
    assert rows == {"s1": (PL, folder("abc123")), "s2": (PL, folder("def456"))}
    assert await Project.objects.acount() == 1
    assert await ProjectlessFolder.objects.acount() == 2


async def test_subagent_follows_parent(watcher):
    path = await projectless_root_row(watcher, folder("abc123"))
    sidecar = path.parent / "s" / "subagents" / "agent-abc.jsonl"
    user(sidecar, folder("abc123"))
    await event(watcher, sidecar, Change.added)

    child = await Session.objects.aget(pk="abc")
    assert (child.type, child.parent_session_id, child.project_id, child.projectless_folder) == (
        SessionType.SUBAGENT, "s", PL, folder("abc123"))


async def test_no_read_outside_prefix(watcher, monkeypatch):
    spy = Mock(side_effect=AssertionError("read outside the projectless prefix"))
    monkeypatch.setattr(claude_watcher_module, "claude_transcript_membership", spy)
    path = transcript(watcher, "/srv/a")
    user(path, "/srv/a")
    await event(watcher, path, Change.added)
    user(path, "/srv/a")
    await event(watcher, path)

    session = await row()
    assert (session.project_id, session.projectless_folder, session.last_line) == ("-srv-a", None, 2)
    spy.assert_not_called()


async def test_membership_is_read_outside_the_lock(watcher, monkeypatch):
    path = transcript(watcher, folder("abc123"))
    user(path, folder("abc123"))
    parsed = await watcher.parse_session_file(path)

    assert await watcher._existing_session(path, parsed) is None
    assert parsed.projectless_folder == folder("abc123")

    raising = Mock(side_effect=AssertionError("transcript read under the DB write lock"))
    monkeypatch.setattr(claude_watcher_module, "claude_transcript_membership", raising)
    assert await watcher._new_row_project_id(parsed, None) == PL

    # The whole event: the read stops being allowed as soon as ``_existing_session`` returns.
    monkeypatch.setattr(claude_watcher_module, "claude_transcript_membership", projectless.claude_transcript_membership)
    existing_session = watcher._existing_session

    async def then_forbid(*args):
        result = await existing_session(*args)
        monkeypatch.setattr(claude_watcher_module, "claude_transcript_membership", raising)
        return result

    monkeypatch.setattr(watcher, "_existing_session", then_forbid)
    await event(watcher, path, Change.added)
    session = await row()
    assert (session.project_id, session.projectless_folder) == (PL, folder("abc123"))
    raising.assert_not_called()


async def test_unreadable_transcript_creates_no_row(watcher, monkeypatch):
    monkeypatch.setattr(claude_watcher_module, "claude_transcript_membership",
                        Mock(side_effect=PermissionError("denied")))
    path = transcript(watcher, folder("abc123"))
    user(path, folder("abc123"))
    await event(watcher, path, Change.added)

    assert await row() is None
    assert not await Project.objects.aexists()


async def test_folder_written_only_for_a_projectless_row(watcher):
    """The base creation writes the folder only when the row's project is projectless."""
    project = await Project.objects.acreate(id="-srv-a")
    parsed = ParsedSessionFile("-srv-a", "s", SessionType.SESSION, "-srv-a/s.jsonl",
                               projectless_folder=folder("abc123"))
    session = await sync_to_async(watcher.create_session_sync)(parsed, project)

    assert session.projectless_folder is None
    assert (await row()).projectless_folder is None
    assert not await ProjectlessFolder.objects.aexists()


# --- moves -------------------------------------------------------------------


async def test_external_move_into_folder(watcher, membership):
    source = transcript(watcher, "/srv/a")
    user(source, "/srv/a")
    await event(watcher, source, Change.added)
    assert (await row()).project_id == "-srv-a"

    destination = transcript(watcher, folder("abc123"))
    relocate(source, folder("abc123"))
    rename(source, destination)
    await event(watcher, destination, Change.added)

    session = await row()
    assert (session.project_id, session.projectless_folder, session.file_path) == (
        PL, folder("abc123"), f"{transcript_folder(folder('abc123'))}/s.jsonl")
    assert await ProjectlessFolder.objects.filter(path=folder("abc123")).aexists()
    assert (await Project.objects.aget(pk=PL)).directory is None
    assert await moves() == 1
    assert membership.call_count == 1


async def test_unreadable_moved_transcript_waits(watcher, monkeypatch):
    """An I/O error on the moved transcript re-homes nothing; the next event moves it."""
    source = transcript(watcher, "/srv/a")
    user(source, "/srv/a")
    await event(watcher, source, Change.added)
    destination = transcript(watcher, folder("abc123"))
    relocate(source, folder("abc123"))
    rename(source, destination)
    monkeypatch.setattr(claude_watcher_module, "claude_transcript_membership",
                        Mock(side_effect=PermissionError("denied")))
    await event(watcher, destination, Change.added)

    session = await row()
    assert (session.project_id, session.file_path) == ("-srv-a", "-srv-a/s.jsonl")

    monkeypatch.setattr(claude_watcher_module, "claude_transcript_membership", projectless.claude_transcript_membership)
    user(destination, folder("abc123"))
    await event(watcher, destination)

    session = await row()
    assert (session.project_id, session.projectless_folder, session.file_path) == (
        PL, folder("abc123"), f"{transcript_folder(folder('abc123'))}/s.jsonl")


async def test_move_between_folders(watcher):
    source = await projectless_root_row(watcher, folder("abc123"))
    destination = transcript(watcher, folder("def456"))
    relocate(source, folder("def456"))
    rename(source, destination)
    await event(watcher, destination, Change.added)

    session = await row()
    assert (session.project_id, session.projectless_folder, session.file_path, session.stale) == (
        PL, folder("def456"), f"{transcript_folder(folder('def456'))}/s.jsonl", False)
    assert await ProjectlessFolder.objects.filter(path=folder("def456")).aexists()
    assert await moves() == 0


async def test_move_out_of_projectless(watcher):
    source = await projectless_root_row(watcher, folder("abc123"))
    destination = transcript(watcher, "/srv/a")
    relocate(source, "/srv/a")
    rename(source, destination)
    await event(watcher, destination, Change.added)

    session = await row()
    assert (session.project_id, session.projectless_folder, session.file_path) == (
        "-srv-a", None, "-srv-a/s.jsonl")
    assert await moves() == 1


async def test_event_on_recorded_path_is_not_a_move(watcher, membership):
    """The row is the authority for its recorded path: no relocation, no read."""
    path = await projectless_root_row(watcher, folder("abc123"))
    user(path, "/elsewhere")
    await event(watcher, path)

    session = await row()
    assert (session.project_id, session.projectless_folder) == (PL, folder("abc123"))
    assert membership.call_count == 1


async def test_rename_before_relocated_line(watcher):
    source = await projectless_root_row(watcher, folder("abc123"))
    destination = transcript(watcher, folder("def456"))
    rename(source, destination)
    await event(watcher, destination, Change.added)

    session = await row()
    # The transcript still states the old folder.
    assert (session.project_id, session.projectless_folder, session.file_path) == (
        PL, folder("abc123"), f"{transcript_folder(folder('def456'))}/s.jsonl")

    relocate(destination, folder("def456"))
    await event(watcher, destination)

    session = await row()
    assert (session.project_id, session.projectless_folder, session.file_path) == (
        PL, folder("def456"), f"{transcript_folder(folder('def456'))}/s.jsonl")
    assert await ProjectlessFolder.objects.filter(path=folder("def456")).aexists()
    assert await moves() == 0


async def test_rename_into_lookalike_before_relocated_line(watcher):
    """A move into ``<data_dir>/projectless-x`` seen before its ``relocated`` line leaves projectless after it."""
    lookalike = f"{os.path.dirname(projectless_root())}/projectless-x"
    name = transcript_folder(lookalike)
    assert projectless.claude_folder_may_be_projectless(name)
    source = await projectless_root_row(watcher, folder("abc123"))
    destination = transcript(watcher, lookalike)
    rename(source, destination)
    await event(watcher, destination, Change.added)

    # The transcript still states the session folder.
    session = await row()
    assert (session.project_id, session.projectless_folder, session.file_path) == (
        PL, folder("abc123"), f"{name}/s.jsonl")

    relocate(destination, lookalike)
    await event(watcher, destination)

    session = await row()
    assert (session.project_id, session.projectless_folder, session.file_path) == (name, None, f"{name}/s.jsonl")
    assert (await Project.objects.aget(pk=name)).directory == lookalike
    assert await moves() == 1


async def test_unknown_membership_keeps_a_projectless_row(watcher):
    """A projectless row never leaves projectless on a moved transcript that states no cwd."""
    source = await projectless_root_row(watcher, folder("abc123"))
    destination = transcript(watcher, folder("def456"))
    source.unlink()
    # Long enough to continue the recorded history, whose length follows the path of the test directory.
    recorded = (await row()).last_offset
    header(destination)
    while destination.stat().st_size < recorded:
        header(destination)
    await event(watcher, destination, Change.added)

    session = await row()
    assert (session.project_id, session.projectless_folder, session.file_path) == (
        PL, folder("abc123"), f"{transcript_folder(folder('abc123'))}/s.jsonl")
    assert not await Project.objects.filter(pk=transcript_folder(folder("def456"))).aexists()

    user(destination, folder("def456"))
    await event(watcher, destination)

    session = await row()
    assert (session.project_id, session.projectless_folder, session.file_path) == (
        PL, folder("def456"), f"{transcript_folder(folder('def456'))}/s.jsonl")
    assert await moves() == 0


async def test_rename_into_folder_before_relocated_line(watcher):
    source = transcript(watcher, "/srv/a")
    user(source, "/srv/a")
    await event(watcher, source, Change.added)
    destination = transcript(watcher, folder("abc123"))
    rename(source, destination)
    await event(watcher, destination, Change.added)

    # The transcript still states /srv/a: the project follows the transcript folder.
    session = await row()
    assert (session.project_id, session.projectless_folder) == (transcript_folder(folder("abc123")), None)

    relocate(destination, folder("abc123"))
    await event(watcher, destination)

    session = await row()
    assert (session.project_id, session.projectless_folder, session.file_path) == (
        PL, folder("abc123"), f"{transcript_folder(folder('abc123'))}/s.jsonl")
    assert await ProjectlessFolder.objects.filter(path=folder("abc123")).aexists()
    assert (await Project.objects.aget(pk=PL)).directory is None


async def test_full_compute_follows_the_stated_cwd_into_folder(watcher, monkeypatch):
    """The background apply of a changed stated cwd re-homes like the live slice."""
    name = transcript_folder(folder("abc123"))
    project = await Project.objects.acreate(id=name)
    session = await Session.objects.acreate(id="s", project=project, file_path=f"{name}/s.jsonl")
    path = watcher.projects_dir / name / "s.jsonl"
    user(path, "/srv/a")
    relocate(path, folder("abc123"))
    compute = ClaudeCodeSessionCompute()

    def rebuild():
        # The live slice stores the lines; the row forgets the stated cwd it applied.
        with monkeypatch.context() as patch:
            patch.setattr(ClaudeCodeSessionCompute, "detect_stated_cwd_change", lambda *args: None)
            drain_live_sync(compute, session, path)
        Session.objects.filter(pk="s").update(stated_cwd=None)
        assert Session.objects.get(pk="s").project_id == name
        results = queue.Queue()
        compute.compute_session_metadata("s", results, run_id=0)
        return compute.apply_session_complete(orjson.loads(results.get_nowait())).outcome

    assert await sync_to_async(rebuild)() == "applied"
    session = await row()
    assert (session.project_id, session.projectless_folder, session.stated_cwd) == (
        PL, folder("abc123"), folder("abc123"))
    assert await ProjectlessFolder.objects.filter(path=folder("abc123")).aexists()
    assert await moves() == 1


# --- workflows ---------------------------------------------------------------


async def test_workflow_paths_use_transcript_folder(watcher):
    path = await projectless_root_row(watcher, folder("abc123"))
    run = path.parent / "s"
    write(run / "subagents" / "workflows" / "wf_1" / "journal.jsonl",
          {"type": "result", "agentId": "a1", "result": "the full result"})
    envelope = {"runId": "wf_1", "workflowProgress": [
        {"type": "workflow_agent", "agentId": "a1", "resultPreview": "the fu…"},
    ]}
    wf_json = run / "workflows" / "wf_1.json"
    wf_json.parent.mkdir(parents=True)
    wf_json.write_bytes(orjson.dumps(envelope))

    layer = Mock(group_send=AsyncMock())
    assert await watcher.maybe_handle_special_change(wf_json, Change.added, layer)

    workflow = await Workflow.objects.aget(run_id="wf_1")
    assert workflow.session_id == "s"
    assert orjson.loads(workflow.raw_json)["workflowProgress"][0]["resultPreview"] == "the full result"
    assert layer.group_send.await_args.args[1]["data"]["project_id"] == PL

    # The boot backfill reads the same journal.
    await sync_to_async(db_writer._apply_upsert_workflow_payload)(db_writer.UpsertWorkflowPayload(
        provider=Provider.CLAUDE_CODE, session_id="s", run_id="wf_1", raw_json=orjson.dumps(envelope).decode(),
    ))
    workflow = await Workflow.objects.aget(run_id="wf_1")
    assert orjson.loads(workflow.raw_json)["workflowProgress"][0]["resultPreview"] == "the full result"
