import queue

import pytest

from twicc.core.models import Project, Session
from twicc.core.services.session_rehome import take_pending_rehomes
from twicc.providers import db_writer
from twicc.providers.claude_code import initial_sync


pytestmark = pytest.mark.django_db
LINE = '{"type":"user","message":{"role":"user","content":"hello"}}\n'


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
    }
    for payload in payloads:
        handlers[type(payload)](payload)
    return stats, payloads


@pytest.fixture
def tree(provider_home):
    projects = provider_home.claude / "projects"
    (projects / "a").mkdir(parents=True)
    (projects / "b").mkdir()
    (projects / "a/s.jsonl").write_text(LINE)
    sync()
    yield projects
    take_pending_rehomes()


def test_move_preserves_cursor_and_precedes_project_payloads(tree):
    (tree / "a/s.jsonl").rename(tree / "b/s.jsonl")
    with (tree / "b/s.jsonl").open("a") as transcript:
        transcript.write(LINE)
    stats, payloads = sync()
    session = Session.objects.get(pk="s")
    assert (session.project_id, session.file_path, session.stale) == ("b", "b/s.jsonl", False)
    assert (stats["sessions_created"], stats["items_added"], session.last_line) == (0, 1, 2)
    assert isinstance(payloads[0], db_writer.RehomeSessionPayload)


def test_move_into_unknown_project_with_new_and_existing_subagents(tree):
    old_sidecar = tree / "a/s/subagents"
    old_sidecar.mkdir(parents=True)
    (old_sidecar / "agent-a1.jsonl").write_text(LINE)
    sync()
    assert not Project.objects.filter(pk="b").exists()
    (tree / "a/s").rename(tree / "b/s")
    (tree / "a/s.jsonl").rename(tree / "b/s.jsonl")
    (tree / "b/s/subagents/agent-a2.jsonl").write_text(LINE)
    stats, payloads = sync()
    assert stats["sessions_created"] == 1
    assert set(Session.objects.values_list("project_id", flat=True)) == {"b"}
    assert Session.objects.get(pk="a1").file_path == "b/s/subagents/agent-a1.jsonl"
    assert Session.objects.get(pk="a2").parent_session_id == "s"
    assert not any(isinstance(p, db_writer.UpdateSubagentPathPayload) for p in payloads)


@pytest.mark.parametrize("keep_original", [True, False])
def test_copies_and_ambiguous_destinations_are_skipped(tree, keep_original):
    (tree / "b/s.jsonl").write_text(LINE * 2)
    if not keep_original:
        (tree / "c").mkdir()
        (tree / "a/s.jsonl").rename(tree / "c/s.jsonl")
    _, payloads = sync()
    assert not any(isinstance(p, (db_writer.RehomeSessionPayload, db_writer.CreateSessionPayload)) for p in payloads)
    session = Session.objects.get(pk="s")
    assert (session.project_id, session.stale, session.last_line) == ("a", not keep_original, 1)


def test_late_subagent_move_uses_parent_even_if_child_project_differs(tree):
    folder = tree / "a/s/subagents"
    folder.mkdir(parents=True)
    (folder / "agent-ab.jsonl").write_text(LINE)
    sync()
    (tree / "a/s.jsonl").rename(tree / "b/s.jsonl")
    sync()
    Session.objects.filter(pk="ab").update(project_id="a")
    (tree / "a/s").rename(tree / "b/s")
    stats, _ = sync()
    assert stats["sessions_created"] == 0
    assert Session.objects.get(pk="ab").file_path == "b/s/subagents/agent-ab.jsonl"


def test_project_folders_are_scanned_once(tree, monkeypatch):
    calls = []
    scan_sessions = initial_sync.scan_sessions

    def scan(folder):
        calls.append(folder)
        return scan_sessions(folder)

    monkeypatch.setattr(initial_sync, "scan_sessions", scan)
    sync()
    assert sorted(calls) == ["a", "b"]


def test_late_subagent_copy_does_not_append_to_recorded_transcript(tree):
    old_folder = tree / "a/s/subagents"
    old_folder.mkdir(parents=True)
    (old_folder / "agent-ab.jsonl").write_text(LINE)
    sync()
    (tree / "a/s.jsonl").rename(tree / "b/s.jsonl")
    sync()
    folder = tree / "b/s/subagents"
    folder.mkdir(parents=True)
    (folder / "agent-ab.jsonl").write_text(LINE * 2)
    stats, _ = sync()
    child = Session.objects.get(pk="ab")
    assert (child.file_path, child.last_line, stats["items_added"]) == ("a/s/subagents/agent-ab.jsonl", 1, 0)


def test_ambiguous_destinations_after_source_folder_disappears(tree):
    (tree / "c").mkdir()
    (tree / "a/s.jsonl").unlink()
    (tree / "a").rmdir()
    for folder in ("b", "c"):
        (tree / folder / "s.jsonl").write_text(LINE * 2)
    stats, payloads = sync()
    session = Session.objects.get(pk="s")
    assert session.stale
    assert (session.project_id, session.file_path, session.last_line) == ("a", "a/s.jsonl", 1)
    assert (stats["items_added"], stats["sessions_stale"]) == (0, 1)
    assert not any(isinstance(p, (db_writer.RehomeSessionPayload, db_writer.CreateSessionPayload)) for p in payloads)


def test_missing_project_and_transcript_mark_root_stale(tree):
    (tree / "a/s.jsonl").unlink()
    (tree / "a").rmdir()
    stats, _ = sync()
    assert Session.objects.get(pk="s").stale
    assert stats["sessions_stale"] == 1


def test_truncated_destination_keeps_history_and_source(tree):
    (tree / "a/s.jsonl").unlink()
    (tree / "b/s.jsonl").write_text("{}\n")
    stats, _ = sync()
    row = Session.objects.get(pk="s")
    assert (row.file_path, row.last_line, row.last_offset, row.stale) == ("a/s.jsonl", 1, len(LINE), True)
    assert stats["items_added"] == 0


def test_root_move_with_copied_sidecar_keeps_original_child(tree):
    for folder in ("a", "b"):
        sidecar = tree / folder / "s/subagents"
        sidecar.mkdir(parents=True)
        (sidecar / "agent-ab.jsonl").write_text(LINE * (1 if folder == "a" else 2))
    sync()
    (tree / "a/s.jsonl").rename(tree / "b/s.jsonl")
    stats, _ = sync()
    row = Session.objects.get(pk="ab")
    assert (row.project_id, row.file_path, row.last_line) == ("b", "a/s/subagents/agent-ab.jsonl", 1)
    assert stats["items_added"] == 0


@pytest.mark.parametrize("recorded_folder", ["a", "b"])
@pytest.mark.parametrize("intact", [True, False])
def test_restored_move_only_publishes_the_proven_native_prefix(tree, monkeypatch, recorded_folder, intact):
    from twicc.agent import session_move_gate as gate

    monkeypatch.setattr(gate, "_sessions", {})
    original = tree / "a/s.jsonl"
    restored = tree / "b/s.jsonl"
    if recorded_folder == "b":
        original.rename(restored)
        sync()
    else:
        original.unlink()
    Session.objects.filter(pk="s").update(stale=True)
    gate.restore_location_fence("s", "b")
    restored.write_text((LINE if intact else LINE.replace("hello", "other")) + LINE)
    stats, payloads = sync()
    row = Session.objects.get(pk="s")
    assert (row.project_id, row.stale, row.last_line) == (("b", False, 2) if intact else (recorded_folder, True, 1))
    assert stats["items_added"] == int(intact)
    updated = [p for p in payloads if isinstance(p, db_writer.UpdateSessionPayload)]
    assert bool(updated) is intact


def test_unrelated_stale_root_keeps_ordinary_boot_sync(tree, monkeypatch):
    from twicc.agent import session_move_gate as gate

    monkeypatch.setattr(gate, "_sessions", {})
    gate.restore_location_fence("another-session", "a")
    Session.objects.filter(pk="s").update(stale=True)
    (tree / "a/s.jsonl").write_text(LINE.replace("hello", "other"))
    sync()
    assert not Session.objects.get(pk="s").stale
