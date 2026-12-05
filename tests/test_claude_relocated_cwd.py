import queue

import orjson
import pytest

from tests.live_sync_helpers import drain_live_sync
from twicc.core.models import Project, Session
from twicc.core.services.session_rehome import rehome_session_sync
from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
from twicc.providers.compute_base import CwdState


@pytest.fixture
def case(db, provider_home):
    project = Project.objects.create(id="-srv-b")
    session = Session.objects.create(id="s", project=project, file_path="-srv-b/s.jsonl")
    path = provider_home.claude / "projects" / session.file_path
    path.parent.mkdir(parents=True)
    return session, path


def relocated(cwd):
    return {"type": "relocated", "relocatedCwd": cwd}


def ingest(case, *records):
    session, path = case
    with path.open("ab") as stream:
        for record in records:
            stream.write(orjson.dumps(record) + b"\n")
    drain_live_sync(ClaudeCodeSessionCompute(), session, path)


def rebuild(session):
    compute = ClaudeCodeSessionCompute()
    results = queue.Queue()
    compute.compute_session_metadata(session.id, results, run_id=0)
    assert compute.apply_session_complete(orjson.loads(results.get_nowait())).outcome == "applied"
    session.refresh_from_db()


def test_relocated_sets_the_session_cwd(case):
    ingest(case, {"type": "user", "cwd": "/srv/a"}, relocated("/srv/b"))
    assert (case[0].cwd, case[0].stated_cwd) == ("/srv/b", "/srv/b")


def test_ordinary_lines_reuse_the_cwd_state_until_the_directory_changes():
    compute = ClaudeCodeSessionCompute()

    def fold(state, cwd):
        row = {"type": "user", "cwd": cwd}
        return compute.fold_cwd(state, row, compute.extract_runtime_fields(row), "s")

    state = fold(CwdState(None, None, "/srv/a"), "/srv/a")
    assert state == ("/srv/a", "/srv/a", "/srv/a")
    assert fold(state, "/srv/a") is state
    assert fold(state, None) is state
    moved = fold(state, "/srv/b")
    assert moved == ("/srv/a", "/srv/b", "/srv/a")
    assert fold(moved, "/srv/b") is moved


def test_a_repeated_relocated_line_does_not_bring_the_cwd_back(case):
    ingest(case, relocated("/srv/b"))
    ingest(case, {"type": "user", "cwd": "/srv/b/wt"}, relocated("/srv/b"))
    assert case[0].cwd == "/srv/b/wt"


def test_a_second_move_counts(case):
    ingest(case, relocated("/srv/b"))
    ingest(case, relocated("/srv/c"))
    assert case[0].cwd == "/srv/c"


def test_a_full_compute_gives_the_same_cwd_as_the_live_slices(case):
    ingest(case, relocated("/srv/b"))
    ingest(case, {"type": "user", "cwd": "/srv/b/wt"}, relocated("/srv/b"))
    Session.objects.filter(pk="s").update(cwd=None, stated_cwd=None)
    rebuild(case[0])
    assert (case[0].cwd, case[0].stated_cwd) == ("/srv/b/wt", "/srv/b")


def test_relocated_sets_the_directory_of_the_project_it_encodes_to(case):
    ingest(case, {"type": "user", "cwd": "/srv/a"}, relocated("/srv/b"))
    assert Project.objects.get(pk="-srv-b").directory == "/srv/b"


def test_a_full_compute_never_writes_the_first_cwd_into_the_new_project(case):
    ingest(case, {"type": "user", "cwd": "/srv/a"}, relocated("/srv/b"))
    Project.objects.filter(pk="-srv-b").update(directory="/srv/b")
    rebuild(case[0])
    assert Project.objects.get(pk="-srv-b").directory == "/srv/b"


def test_the_rehome_core_takes_the_directory_from_the_stated_cwd_of_the_row(case):
    Session.objects.filter(pk="s").update(stated_cwd="/srv/zz")
    rehome_session_sync("s", "-srv-zz", new_file_path="-srv-zz/s.jsonl")
    assert Project.objects.get(pk="-srv-zz").directory == "/srv/zz"


def test_stated_directory_wins_when_both_paths_encode_to_the_project(case):
    Project.objects.filter(pk="-srv-b").update(directory="/srv/b")
    ingest(case, {"type": "user", "cwd": "/srv-b"}, relocated("/srv/b"))
    assert Project.objects.get(pk="-srv-b").directory == "/srv/b"


@pytest.mark.asyncio
async def test_compute_notifications_use_the_stated_directory_for_the_same_project(monkeypatch):
    from unittest.mock import AsyncMock

    from twicc import projects
    from twicc.core.enums import Provider
    from twicc.providers import db_writer
    from twicc.providers.compute_base import ComputeApplyResult

    state = db_writer._ComputeProviderState(Provider.CLAUDE_CODE, 1, set(), 0)
    monkeypatch.setitem(db_writer._compute_states, state.run_id, state)
    monkeypatch.setattr(db_writer, "broadcast_session_updated", AsyncMock())
    async def run_locked(operation, **kwargs):
        return await operation()

    monkeypatch.setattr(db_writer, "run_under_storage_write_lock", run_locked)
    effects = []
    for module, name in ((db_writer, "auto_add_project_to_workspaces"),
                         (projects, "ensure_worktree_link"), (projects, "ensure_project_color")):
        effect = AsyncMock()
        monkeypatch.setattr(module, name, effect)
        effects.append(effect)

    message = {"run_id": state.run_id, "session_id": "s", "project_id": "-srv-b",
               "project_directory": "/srv-b", "stated_cwd": "/srv/b"}
    await db_writer._complete_compute_result(message, ComputeApplyResult("applied"), state, 0, 0)
    for effect in effects:
        effect.assert_awaited_once_with("-srv-b", "/srv/b")
