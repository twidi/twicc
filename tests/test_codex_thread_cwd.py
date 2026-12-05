import orjson
import pytest

from tests.live_sync_helpers import drain_live_sync
from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.providers.codex.compute import CodexSessionCompute
from twicc.providers.compute_base import CwdState


@pytest.fixture
def thread(db, tmp_path):
    path = tmp_path / "thread.jsonl"
    project = Project.objects.create(id="-srv-a")
    session = Session.objects.create(id="thread", project=project, file_path=str(path), provider=Provider.CODEX)

    def ingest(*lines):
        with path.open("ab") as stream:
            for line in lines:
                stream.write(orjson.dumps(line) + b"\n")
        # A fresh compute instance also exercises recovery of fork metadata after restart.
        drain_live_sync(CodexSessionCompute(), session, path)
        return session

    return ingest


def meta(cwd="/srv/a", thread_id="thread", **fields):
    return {"type": "session_meta", "payload": {"id": thread_id, "cwd": cwd, **fields}}


def turn(cwd):
    return {"type": "turn_context", "payload": {"cwd": cwd}}


def settings(cwd, **fields):
    return {"type": "event_msg", "payload": {
        "type": "thread_settings_applied", "thread_settings": {"cwd": cwd}, **fields,
    }}


def test_a_resume_with_another_cwd_and_no_turn_changes_the_cwd(thread):
    assert thread(meta(), turn("/srv/a"), settings("/srv/b")).cwd == "/srv/b"


def test_repeated_settings_reuse_state_but_can_restore_the_declared_cwd():
    compute = CodexSessionCompute()
    compute._latch_fork_fields(meta(), session_id="thread", line_num=1)

    def fold(state, row):
        return compute.fold_cwd(state, row, compute.extract_runtime_fields(row), "thread")

    state = fold(CwdState(None, None, None), meta())
    declared = fold(state, settings("/srv/a"))
    assert declared == ("/srv/a", "/srv/a", "/srv/a")
    assert fold(declared, settings("/srv/a")) is declared
    moved = fold(declared, turn("/srv/b"))
    assert moved == ("/srv/a", "/srv/b", "/srv/a")
    assert fold(moved, settings("/srv/a")) == declared


def test_a_turn_cwd_still_counts_for_a_plain_thread(thread):
    assert thread(meta(), turn("/srv/b")).cwd == "/srv/b"


def test_a_fork_ignores_the_lines_copied_from_its_parent(thread):
    session = thread(meta(forked_from_id="parent"), meta("/srv/p", "parent"),
                     turn("/srv/p"), settings("/srv/p", thread_id="parent"), settings("/srv/p"))
    assert (session.cwd, session.stated_cwd) == ("/srv/a", None)


def test_the_parent_session_meta_is_ignored_when_it_comes_in_a_later_slice(thread):
    thread(meta(forked_from_id="parent"))
    assert thread(meta("/srv/p", "parent")).cwd == "/srv/a"


def test_a_fork_counts_its_own_lines_after_its_settings_line(thread):
    session = thread(meta(forked_from_id="parent"), settings("/srv/b", thread_id="thread"), turn("/srv/c"))
    assert (session.cwd, session.stated_cwd) == ("/srv/c", "/srv/b")


def test_the_fork_rule_holds_across_live_slices(thread):
    thread(meta(forked_from_id="parent"), settings("/srv/b", thread_id="thread"))
    session = thread(turn("/srv/c"))
    assert (session.cwd, session.stated_cwd) == ("/srv/c", "/srv/b")
