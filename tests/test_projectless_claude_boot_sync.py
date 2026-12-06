"""Claude Code boot sync of projectless sessions.

A Claude Code transcript lives under the transcript folder that Claude Code
derives from the working directory. At boot, every transcript of a session
folder joins the projectless project, and its row stores the session folder.
The folder name alone cannot say it (a lookalike path gives the same name):
a row is the authority for its recorded path, and the stated cwd decides for
any other file. Design: docs/plans/2026-12-05-projectless-sessions-design.md.
No test starts Codex: the autouse fixture replaces the Codex wrappers of
``twicc.core.services.trust``.
"""

import os
import queue
import shutil
from unittest.mock import AsyncMock, Mock

import orjson
import pytest

from twicc import projectless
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
from twicc.core.services import projectless_folders, trust
from twicc.core.services.session_rehome import take_pending_rehomes
from twicc.paths import project_id_for_move
from twicc.projectless import PROJECTLESS_PROJECT_ID, claude_folder_may_be_projectless, projectless_root
from twicc.projects import ensure_projectless_project_sync
from twicc.providers import db_writer
from twicc.providers.claude_code import initial_sync

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fresh_data_dir")]

PL = PROJECTLESS_PROJECT_ID


@pytest.fixture(autouse=True)
def no_codex(monkeypatch):
    """Never start a Codex app-server; no folder broadcast leaves the test; no queued re-home effect."""
    monkeypatch.setattr(trust, "_codex_write", AsyncMock(return_value=True))
    monkeypatch.setattr(trust, "_codex_clear", AsyncMock(return_value=True))
    monkeypatch.setattr(projectless_folders, "get_channel_layer", lambda: None)
    yield
    take_pending_rehomes()


@pytest.fixture
def projects(provider_home):
    path = provider_home.claude / "projects"
    path.mkdir()
    return path


@pytest.fixture
def membership(monkeypatch):
    """Count the transcript reads of the boot sync (the real function runs)."""
    spy = Mock(wraps=projectless.claude_transcript_membership)
    monkeypatch.setattr(initial_sync, "claude_transcript_membership", spy)
    return spy


def no_read(monkeypatch):
    """Fail the test at any transcript read of the boot sync."""
    monkeypatch.setattr(
        initial_sync, "claude_transcript_membership", Mock(side_effect=AssertionError("transcript read")),
    )


def sync():
    messages = queue.Queue()
    stats = initial_sync.sync_all(messages)
    payloads = list(messages.queue)
    handlers = {
        db_writer.CreateSessionPayload: db_writer._apply_create_session_payload,
        db_writer.UpdateSessionPayload: db_writer._apply_update_session_payload,
        db_writer.MarkSessionsStalePayload: db_writer._apply_mark_sessions_stale_payload,
        db_writer.UpdateProjectMetadataPayload: db_writer._apply_update_project_metadata_payload,
        db_writer.ResolveProjectGitRootsPayload: db_writer._apply_resolve_git_roots_payload,
        db_writer.RehomeSessionPayload: db_writer._apply_rehome_session_payload,
        db_writer.UpdateSubagentPathPayload: db_writer._apply_update_subagent_path_payload,
        db_writer.UpsertWorkflowPayload: db_writer._apply_upsert_workflow_payload,
    }
    for payload in payloads:
        handlers[type(payload)](payload)
    return stats, payloads


def folder(name):
    return f"{projectless_root()}/{name}"


def lookalike(name):
    """A directory next to the projectless root, whose path only looks like a session folder."""
    return f"{os.path.dirname(projectless_root())}/{name}"


def transcript_folder(directory):
    """The Claude Code folder name of a working directory."""
    return project_id_for_move(Provider.CLAUDE_CODE, directory)


def transcript(projects, directory, name="s"):
    return projects / transcript_folder(directory) / f"{name}.jsonl"


def relative(projects, path):
    return str(path.relative_to(projects))


def write(path, *records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as stream:
        for record in records:
            stream.write(orjson.dumps(record) + b"\n")


def header(path):
    """A header line of a recent Claude Code transcript: no cwd."""
    write(path, {"type": "permission-mode", "permissionMode": "default", "sessionId": path.stem})


def user(path, cwd):
    uuid = str(path.stat().st_size if path.exists() else 0)
    write(path, {"type": "user", "cwd": cwd, "uuid": uuid, "message": {"role": "user", "content": "hello"}})


def relocate(path, cwd):
    write(path, {"type": "relocated", "relocatedCwd": cwd})


def rows():
    return {
        row.id: (row.project_id, row.file_path, row.projectless_folder, row.stale)
        for row in Session.objects.filter(provider=Provider.CLAUDE_CODE)
    }


def moves():
    return TimelineEvent.objects.filter(kind=TimelineKind.SESSION_PROJECT_CHANGED).count()


def two_folders(projects):
    """Two session folders, one transcript each; the second runs in a subdirectory."""
    first = transcript(projects, folder("abc123"), "s1")
    second = transcript(projects, folder("def456") + "/src", "s2")
    user(first, folder("abc123"))
    user(second, folder("def456") + "/src")
    return first, second


# --- grouping ------------------------------------------------------------------


def test_boot_two_folders_one_project(projects):
    first, second = two_folders(projects)
    sync()

    assert rows() == {
        "s1": (PL, relative(projects, first), folder("abc123"), False),
        "s2": (PL, relative(projects, second), folder("def456"), False),
    }
    assert list(Project.objects.values_list("id", "directory")) == [(PL, None)]
    assert set(ProjectlessFolder.objects.values_list("path", flat=True)) == {folder("abc123"), folder("def456")}


def test_boot_existing_rows_cost_no_read(projects, monkeypatch):
    first, _ = two_folders(projects)
    sync()
    user(first, folder("abc123"))
    no_read(monkeypatch)

    stats, _ = sync()
    assert stats["items_added"] == 1
    assert Session.objects.get(pk="s1").last_line == 2


def test_boot_no_false_move(projects):
    two_folders(projects)
    sync()
    before = rows()

    _, payloads = sync()
    assert rows() == before
    assert moves() == 0
    assert not any(isinstance(p, (db_writer.RehomeSessionPayload, db_writer.MarkSessionsStalePayload)) for p in payloads)


@pytest.mark.parametrize("directory", ["projectless-old/x", "projectless-abc123"])
def test_boot_lookalike_stays_ordinary(projects, membership, monkeypatch, directory):
    path = lookalike(directory)
    name = transcript_folder(path)
    assert claude_folder_may_be_projectless(name)
    user(transcript(projects, path, "s1"), path)
    if directory == "projectless-abc123":
        # The session folder abc123 gives the same Claude Code folder name.
        assert transcript_folder(folder("abc123")) == name
        user(transcript(projects, folder("abc123"), "s2"), folder("abc123"))
    sync()

    session = Session.objects.get(pk="s1")
    assert (session.project_id, session.projectless_folder) == (name, None)
    if directory == "projectless-abc123":
        assert rows()["s2"][:3] == (PL, f"{name}/s2.jsonl", folder("abc123"))
    assert membership.call_count == len(rows())

    no_read(monkeypatch)
    _, payloads = sync()
    assert Session.objects.get(pk="s1").project_id == name
    assert not any(isinstance(p, db_writer.RehomeSessionPayload) for p in payloads)


def test_boot_header_only_creates_no_row(projects):
    path = transcript(projects, folder("abc123"))
    header(path)
    stats, _ = sync()
    assert not Session.objects.exists()
    assert not Project.objects.exists()
    assert stats["sessions_created"] == 0

    user(path, folder("abc123"))
    sync()
    assert rows() == {"s": (PL, relative(projects, path), folder("abc123"), False)}
    assert set(Project.objects.values_list("id", flat=True)) == {PL}


def test_boot_unreadable_transcript_is_unknown(projects, monkeypatch):
    path = transcript(projects, folder("abc123"))
    user(path, folder("abc123"))
    monkeypatch.setattr(initial_sync, "claude_transcript_membership", Mock(side_effect=PermissionError(13, "denied")))
    sync()
    assert not Session.objects.exists()
    assert not Project.objects.exists()

    monkeypatch.setattr(initial_sync, "claude_transcript_membership", projectless.claude_transcript_membership)
    sync()
    assert rows() == {"s": (PL, relative(projects, path), folder("abc123"), False)}


def test_ordinary_folders_cost_no_read_and_no_query(projects, membership, django_assert_num_queries):
    (projects / "a").mkdir()
    ordinary = projects / "a" / "s.jsonl"
    user(ordinary, "/srv/a")
    inventory = {"a": {"s": ordinary}}
    with django_assert_num_queries(0):
        remap = initial_sync.remap_projectless_inventory(inventory)
    assert remap == (inventory, {}, ())
    assert membership.call_count == 0


# --- sidecars ------------------------------------------------------------------


def test_boot_subagents_and_workflows_found(projects):
    path = transcript(projects, folder("abc123"))
    user(path, folder("abc123"))
    sidecar = path.parent / "s"
    write(sidecar / "subagents" / "agent-a1.jsonl", {"type": "user", "message": {"role": "user", "content": "x"}})
    workflow = sidecar / "workflows" / "wf_1.json"
    workflow.parent.mkdir(parents=True)
    workflow.write_bytes(orjson.dumps({"runId": "wf_1"}))
    sync()

    child = Session.objects.get(pk="a1")
    assert (child.type, child.parent_session_id, child.project_id, child.projectless_folder) == (
        SessionType.SUBAGENT, "s", PL, folder("abc123"))
    assert child.file_path == f"{transcript_folder(folder('abc123'))}/s/subagents/agent-a1.jsonl"
    assert Workflow.objects.filter(session_id="s", run_id="wf_1").exists()

    # A subagent found under an existing parent takes its folder too.
    write(sidecar / "subagents" / "agent-a2.jsonl", {"type": "user", "message": {"role": "user", "content": "y"}})
    sync()
    child = Session.objects.get(pk="a2")
    assert (child.project_id, child.projectless_folder) == (PL, folder("abc123"))


# --- moves while TwiCC was stopped -----------------------------------------------


def test_boot_move_between_folders_while_stopped(projects):
    old = transcript(projects, folder("abc123"))
    user(old, folder("abc123"))
    write(old.parent / "s" / "subagents" / "agent-a1.jsonl", {"type": "user", "message": {"role": "user", "content": "x"}})
    sync()

    new = transcript(projects, folder("def456"))
    new.parent.mkdir(parents=True)
    old.rename(new)
    (old.parent / "s").rename(new.parent / "s")
    relocate(new, folder("def456"))
    user(new, folder("def456"))
    stats, payloads = sync()

    assert rows()["s"] == (PL, relative(projects, new), folder("def456"), False)
    assert Session.objects.get(pk="s").last_line == 3
    assert stats["items_added"] == 2
    child = Session.objects.get(pk="a1")
    assert (child.file_path, child.projectless_folder, child.stale) == (
        f"{transcript_folder(folder('def456'))}/s/subagents/agent-a1.jsonl", folder("def456"), False)
    assert ProjectlessFolder.objects.filter(path=folder("def456")).exists()
    assert moves() == 0
    assert isinstance(payloads[0], db_writer.RehomeSessionPayload)
    assert not any(isinstance(p, db_writer.UpdateSubagentPathPayload) for p in payloads)


def test_boot_truncated_move_between_folders_keeps_history(projects):
    old = transcript(projects, folder("abc123"))
    user(old, folder("abc123"))
    user(old, folder("abc123"))
    sync()

    new = transcript(projects, folder("def456"))
    old.unlink()
    relocate(new, folder("def456"))
    stats, _ = sync()

    assert rows()["s"] == (PL, relative(projects, old), folder("abc123"), True)
    assert (Session.objects.get(pk="s").last_line, stats["items_added"]) == (2, 0)


def test_boot_ambiguous_move_between_folders(projects):
    old = transcript(projects, folder("abc123"))
    user(old, folder("abc123"))
    sync()

    for name in ("def456", "ghi789"):
        copy = transcript(projects, folder(name))
        copy.parent.mkdir(parents=True)
        shutil.copyfile(old, copy)
        relocate(copy, folder(name))
    old.unlink()
    _, payloads = sync()

    assert rows() == {"s": (PL, relative(projects, old), folder("abc123"), True)}
    assert not any(isinstance(p, (db_writer.RehomeSessionPayload, db_writer.CreateSessionPayload)) for p in payloads)


def test_boot_duplicate_id_keeps_recorded_path(projects, membership):
    original = transcript(projects, folder("abc123"))
    user(original, folder("abc123"))
    sync()

    copy = transcript(projects, folder("def456"))
    copy.parent.mkdir(parents=True)
    shutil.copyfile(original, copy)
    relocate(copy, folder("def456"))
    membership.reset_mock()
    _, payloads = sync()

    assert rows() == {"s": (PL, relative(projects, original), folder("abc123"), False)}
    assert membership.call_count == 0
    assert set(Project.objects.values_list("id", flat=True)) == {PL}
    assert not any(isinstance(p, (db_writer.RehomeSessionPayload, db_writer.CreateSessionPayload)) for p in payloads)


def test_boot_new_duplicate_id_gives_one_row(projects):
    for name in ("abc123", "def456"):
        user(transcript(projects, folder(name)), folder(name))
    sync()

    first = transcript(projects, folder("abc123"))
    assert rows() == {"s": (PL, relative(projects, first), folder("abc123"), False)}
    assert set(Project.objects.values_list("id", flat=True)) == {PL}

    _, payloads = sync()
    assert rows() == {"s": (PL, relative(projects, first), folder("abc123"), False)}
    assert not any(isinstance(p, (db_writer.RehomeSessionPayload, db_writer.CreateSessionPayload)) for p in payloads)


def test_boot_move_into_projectless_while_stopped(projects):
    (projects / "a").mkdir()
    old = projects / "a" / "s.jsonl"
    user(old, "/srv/a")
    sync()
    assert rows()["s"][0] == "a"

    new = transcript(projects, folder("abc123"))
    new.parent.mkdir(parents=True)
    old.rename(new)
    relocate(new, folder("abc123"))
    sync()

    assert rows()["s"] == (PL, relative(projects, new), folder("abc123"), False)
    assert ProjectlessFolder.objects.filter(path=folder("abc123")).exists()
    assert moves() == 1


def test_boot_move_out_of_projectless_while_stopped(projects):
    old = transcript(projects, folder("abc123"))
    user(old, folder("abc123"))
    sync()

    (projects / "b").mkdir()
    new = projects / "b" / "s.jsonl"
    old.rename(new)
    relocate(new, "/srv/b")
    sync()

    assert rows()["s"] == ("b", "b/s.jsonl", None, False)
    assert moves() == 1


# --- rebuild and stale -------------------------------------------------------------


def test_boot_rebuild_gives_same_result(projects):
    two_folders(projects)
    sync()
    before = rows()

    Session.objects.all().delete()
    ProjectlessFolder.objects.all().delete()
    Project.objects.all().delete()
    sync()
    assert rows() == before
    assert set(ProjectlessFolder.objects.values_list("path", flat=True)) == {folder("abc123"), folder("def456")}


@pytest.mark.parametrize("both", [False, True])
def test_boot_stale_when_file_gone(projects, both):
    first, second = two_folders(projects)
    sync()

    first.unlink()
    if both:
        second.unlink()
    sync()
    assert Session.objects.get(pk="s1").stale
    assert Session.objects.get(pk="s2").stale is both


# --- rows of another data dir --------------------------------------------------------


OLD_FOLDER = "/srv/old-data/projectless/abc123"


def copied_projectless_row(slot):
    """Make the ordinary row ``s`` look like a row of a database copied from another data dir.

    The row and its subagent take the projectless project and a session folder
    under the other data dir's projectless root; the ordinary project row is
    gone, as in a database that never saw it.
    """
    project = ensure_projectless_project_sync()
    Session.objects.filter(pk__in=["s", "a1"]).update(project=project, projectless_folder=OLD_FOLDER)
    Project.objects.filter(pk=slot).delete()


def test_boot_gives_rows_of_another_root_back_to_their_folder(projects):
    """Spec §6.1/§6.2: a session folder outside the current root becomes an ordinary project."""
    path = transcript(projects, OLD_FOLDER)
    user(path, OLD_FOLDER)
    write(path.parent / "s" / "subagents" / "agent-a1.jsonl", {"type": "user", "message": {"role": "user", "content": "x"}})
    slot = transcript_folder(OLD_FOLDER)
    assert not claude_folder_may_be_projectless(slot)
    sync()
    copied_projectless_row(slot)
    # A line written while TwiCC was stopped.
    user(path, OLD_FOLDER)

    stats, payloads = sync()

    assert rows() == {
        "s": (slot, relative(projects, path), None, False),
        "a1": (slot, f"{slot}/s/subagents/agent-a1.jsonl", None, False),
    }
    assert stats["items_added"] == 1
    assert Session.objects.get(pk="s").last_line == 2
    assert Project.objects.get(pk=slot).directory == OLD_FOLDER
    assert moves() == 1
    rehomes = [p for p in payloads if isinstance(p, db_writer.RehomeSessionPayload)]
    assert [(p.session_id, p.new_project_id, p.new_file_path) for p in rehomes] == [("s", slot, None)]

    # The next boot has nothing to re-home.
    _, payloads = sync()
    assert not any(isinstance(p, db_writer.RehomeSessionPayload) for p in payloads)
    assert rows()["s"] == (slot, relative(projects, path), None, False)


def test_boot_row_of_another_root_moved_while_stopped(projects):
    """A row of another data dir whose transcript moved to a project goes there directly."""
    path = transcript(projects, OLD_FOLDER)
    user(path, OLD_FOLDER)
    slot = transcript_folder(OLD_FOLDER)
    sync()
    copied_projectless_row(slot)

    (projects / "b").mkdir()
    new = projects / "b" / "s.jsonl"
    path.rename(new)
    relocate(new, "/srv/b")
    _, payloads = sync()

    assert rows()["s"] == ("b", "b/s.jsonl", None, False)
    rehomes = [p for p in payloads if isinstance(p, db_writer.RehomeSessionPayload)]
    assert [(p.session_id, p.new_project_id) for p in rehomes] == [("s", "b")]
    assert not Project.objects.filter(pk=slot).exists()


# --- unknown membership ----------------------------------------------------------


def test_boot_unknown_membership_keeps_a_projectless_row(projects):
    """A projectless row never leaves projectless on a moved transcript that states no cwd."""
    old = transcript(projects, folder("abc123"))
    user(old, folder("abc123"))
    sync()

    new = transcript(projects, folder("def456"))
    old.unlink()
    # Long enough to continue the recorded history, whose length follows the path of the test directory.
    recorded = Session.objects.get(pk="s").last_offset
    header(new)
    while new.stat().st_size < recorded:
        header(new)
    _, payloads = sync()

    session = Session.objects.get(pk="s")
    assert (session.project_id, session.projectless_folder) == (PL, folder("abc123"))
    assert not Project.objects.filter(pk=transcript_folder(folder("def456"))).exists()
    assert not any(isinstance(p, db_writer.RehomeSessionPayload) for p in payloads)
