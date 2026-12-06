"""Re-home into, out of and inside the projectless project.

Design: docs/plans/2026-12-05-projectless-sessions-design.md, built on
docs/plans/2026-12-04-session-rehome-design.md. No test starts Codex: the
autouse fixture replaces the Codex wrappers of ``twicc.core.services.trust``.
"""

import asyncio
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from django.utils import timezone

from tests.test_session_rehome import event, row
from twicc import projects, search, synced_settings, workspaces
from twicc.agent.registry import get_agent_manager_registry
from twicc.core.enums import Provider
from twicc.core.models import Project, ProjectlessFolder, Session, TimelineEvent, TimelineKind
from twicc.core.services import (
    artifact_bookmark_mutation, projectless_folders, session_rehome, session_update, session_visibility, trust,
)
from twicc.core.services.session_rehome import RehomeOutcome, rehome_session_sync, take_pending_rehomes
from twicc.git import resolve_worktree_main_repo
from twicc.paths import project_id_for_move
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.projects import ensure_projectless_project_sync
from twicc.provider_homes import claude_projects_dir
from twicc.providers import db_writer, subagents_signal

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("fresh_data_dir", "provider_home")]

PL = PROJECTLESS_PROJECT_ID
REAL_ENSURE_WORKTREE_LINK = projects.ensure_worktree_link
REAL_ENSURE_PROJECT_COLOR = projects.ensure_project_color


@pytest.fixture(autouse=True)
def no_codex(monkeypatch):
    """Never start a Codex app-server."""
    monkeypatch.setattr(trust, "_codex_write", AsyncMock(return_value=True))
    monkeypatch.setattr(trust, "_codex_clear", AsyncMock(return_value=True))


@pytest.fixture(autouse=True)
def folder_frames(monkeypatch):
    """Record the ``projectless_folder_updated`` frames of new folder rows."""
    sent = []

    class Layer:
        async def group_send(self, group, message):
            sent.append(message["data"])

    monkeypatch.setattr(projectless_folders, "get_channel_layer", lambda: Layer())
    return sent


def folder(name):
    return f"{projectless_root()}/{name}"


def transcript_folder(path):
    return project_id_for_move(Provider.CLAUDE_CODE, path)


def touch_sidecar(transcript, name="sub"):
    path = claude_projects_dir() / transcript / "s" / "subagents" / f"agent-{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def subagent(name, project="a", transcript="a"):
    return Session(id=name, project_id=project, provider="claude_code", parent_session_id="s", type="subagent",
                   file_path=f"{transcript}/s/subagents/agent-{name}.jsonl", stale=True)


def moves():
    return TimelineEvent.objects.filter(session_id="s", kind=TimelineKind.SESSION_PROJECT_CHANGED).count()


def counts():
    return dict(Project.objects.values_list("id", "sessions_count"))


def into_projectless(path):
    transcript = transcript_folder(path)
    touch_sidecar(transcript)
    return rehome_session_sync("s", PL, new_file_path=f"{transcript}/s.jsonl", projectless_folder=path)


@pytest.fixture
def setup():
    Project.objects.create(id="a", directory="/srv/a", sessions_count=1)
    ensure_projectless_project_sync()
    Session.objects.create(id="s", project_id="a", provider="claude_code", file_path="a/s.jsonl", stale=True,
                           created_at=timezone.now(), user_message_count=1)
    subagent("sub").save()
    event("s", "a")


def test_rehome_into_projectless(setup, folder_frames):
    synced_settings.write_synced_settings({**synced_settings.read_synced_settings(), "projectlessTrustByDefault": True})
    path = folder("abc123")
    transcript = transcript_folder(path)
    touch_sidecar(transcript)
    # The stated cwd and an explicit directory never become the project directory.
    Session.objects.filter(pk="s").update(stated_cwd=path)

    outcome = rehome_session_sync("s", PL, new_file_path=f"{transcript}/s.jsonl", directory=path,
                                  projectless_folder=path)

    assert (outcome.old_project_id, outcome.new_project_id, outcome.subagent_ids) == ("a", PL, ("sub",))
    root = row("s")
    assert (root.project_id, root.projectless_folder, root.file_path, root.stale) == (
        PL, path, f"{transcript}/s.jsonl", False,
    )
    sub = row("sub")
    assert (sub.project_id, sub.projectless_folder, sub.file_path, sub.stale) == (
        PL, path, f"{transcript}/s/subagents/agent-sub.jsonl", False,
    )
    assert ProjectlessFolder.objects.get(path=path).trusted is True
    assert folder_frames == [{"type": "projectless_folder_updated", "path": path, "trusted": True}]
    assert Project.objects.get(pk=PL).directory is None
    assert moves() == 1
    assert counts()["a"] == 0 and counts()[PL] == 1


@pytest.mark.parametrize(("directory", "stated", "expected"), [
    ("/srv/zz", None, "/srv/zz"),
    (None, "/srv/zz", "/srv/zz"),
    (None, None, None),
    ("/srv/a", None, None),
])
def test_rehome_out_of_projectless(setup, directory, stated, expected):
    path = folder("abc123")
    into_projectless(path)
    Session.objects.filter(pk="s").update(stated_cwd=stated)

    outcome = rehome_session_sync("s", "-srv-zz", new_file_path="-srv-zz/s.jsonl", directory=directory)

    assert (outcome.old_project_id, outcome.new_project_id) == (PL, "-srv-zz")
    assert [(r.project_id, r.projectless_folder) for r in (row("s"), row("sub"))] == [("-srv-zz", None)] * 2
    assert Project.objects.get(pk="-srv-zz").directory == expected
    # TwiCC never deletes a folder or its decision.
    assert ProjectlessFolder.objects.filter(path=path).exists()
    assert moves() == 2


def test_move_between_folders(setup):
    first, second = folder("abc123"), folder("def456")
    into_projectless(first)
    take_pending_rehomes()
    Session.objects.filter(pk="s").update(stale=True)
    before = counts()
    # The provider moved the transcript and its sidecar.
    (claude_projects_dir() / transcript_folder(first) / "s" / "subagents" / "agent-sub.jsonl").unlink()
    transcript = transcript_folder(second)
    touch_sidecar(transcript)

    assert rehome_session_sync("s", PL, new_file_path=f"{transcript}/s.jsonl", projectless_folder=second) is None

    root = row("s")
    assert (root.project_id, root.file_path, root.stale, root.projectless_folder) == (
        PL, f"{transcript}/s.jsonl", False, second,
    )
    sub = row("sub")
    assert (sub.file_path, sub.stale, sub.projectless_folder) == (
        f"{transcript}/s/subagents/agent-sub.jsonl", False, second,
    )
    assert ProjectlessFolder.objects.filter(path=second).exists()
    assert moves() == 1
    assert counts() == before
    assert take_pending_rehomes() == [RehomeOutcome("s", "claude_code", PL, PL, ("sub",), False)]

    # Nothing changes: no write, no outcome.
    assert rehome_session_sync("s", PL, new_file_path=f"{transcript}/s.jsonl", projectless_folder=second) is None
    assert take_pending_rehomes() == []


def test_move_between_folders_codex_keeps_path(setup):
    first, second = folder("abc123"), folder("def456")
    Session.objects.filter(pk="s").update(provider="codex")
    rehome_session_sync("s", PL, projectless_folder=first)
    take_pending_rehomes()

    assert rehome_session_sync("s", PL, projectless_folder=second) is None

    root = row("s")
    assert (root.file_path, root.stale, root.projectless_folder) == ("a/s.jsonl", True, second)
    assert row("sub").projectless_folder is None
    assert take_pending_rehomes() == [RehomeOutcome("s", "codex", PL, PL, (), False)]


def test_ordinary_same_project_is_a_no_op(setup):
    assert rehome_session_sync("s", "a", new_file_path="a/other.jsonl") is None
    assert row("s").file_path == "a/s.jsonl"
    assert take_pending_rehomes() == []


def test_rehome_into_projectless_without_folder_is_refused(setup, monkeypatch):
    """No path heals a projectless row with no session folder: the re-home is refused."""
    # A mock logger: an earlier test of the suite can stop log propagation, which empties caplog.
    logger = Mock()
    monkeypatch.setattr(session_rehome, "logger", logger)
    assert rehome_session_sync("s", PL, new_file_path="other/s.jsonl") is None

    root = row("s")
    assert (root.project_id, root.projectless_folder, root.file_path) == ("a", None, "a/s.jsonl")
    assert row("sub").project_id == "a"
    assert moves() == 0
    assert take_pending_rehomes() == []
    logger.error.assert_called_once()
    assert "no session folder" in logger.error.call_args.args[0]


def test_writer_payload_carries_folder(setup):
    path = folder("abc123")
    transcript = transcript_folder(path)
    db_writer._apply_rehome_session_payload(db_writer.RehomeSessionPayload(
        Provider.CLAUDE_CODE, "s", PL, f"{transcript}/s.jsonl", path,
    ))
    assert (row("s").project_id, row("s").projectless_folder) == (PL, path)
    assert ProjectlessFolder.objects.filter(path=path).exists()


# --- effects ---------------------------------------------------------------------


@pytest.fixture
def effects(monkeypatch):
    Project.objects.create(id="a", directory="/srv/a")
    ensure_projectless_project_sync()
    Session.objects.create(id="s", project_id=PL, provider="claude_code", projectless_folder=folder("abc123"))
    sent = []
    calls = []

    async def send(group, frame):
        sent.append(frame["data"])
        calls.append(frame["data"]["type"])

    layer = SimpleNamespace(group_send=send)
    for module in (artifact_bookmark_mutation, session_rehome, session_update, session_visibility):
        monkeypatch.setattr(module, "get_channel_layer", lambda: layer)
    registry = get_agent_manager_registry()
    update = Mock(side_effect=lambda *args, **kwargs: calls.append("update"))
    stop = AsyncMock(side_effect=lambda *args: calls.append("stop"))
    state = AsyncMock()
    reindex = AsyncMock()
    hooks = {name: AsyncMock() for name in ("ensure_project_color", "ensure_worktree_link")}
    auto_add = AsyncMock()
    monkeypatch.setattr(registry, "update_rehomed_agent", update)
    monkeypatch.setattr(registry, "stop_rehomed_agent", stop)
    monkeypatch.setattr(session_visibility, "_broadcast_live_process_state", state)
    monkeypatch.setattr(subagents_signal, "note_subagent_changed", Mock())
    monkeypatch.setattr(search, "areindex_session", reindex)
    for name, mock in hooks.items():
        monkeypatch.setattr(projects, name, mock)
    monkeypatch.setattr(workspaces, "auto_add_project_to_workspaces", auto_add)
    return SimpleNamespace(sent=sent, calls=calls, update=update, stop=stop, state=state, reindex=reindex,
                           hooks=hooks, auto_add=auto_add)


def run(old, new):
    session_rehome._pending_rehomes.append(RehomeOutcome("s", "claude_code", old, new, ("sub",), False))
    asyncio.run(session_rehome.run_pending_rehome_effects())


def test_effects_between_folders(effects):
    effects.update.side_effect = lambda *args, **kwargs: effects.calls.append("update") or "updated"
    run(PL, PL)
    effects.update.assert_called_once_with("s", PL, folder("abc123"))
    assert effects.calls == ["update", "session_updated"]
    # The subagent rows changed path and folder too: their open views refresh.
    subagents_signal.note_subagent_changed.assert_called_once_with("sub")
    effects.state.assert_awaited_once_with("s")
    effects.stop.assert_not_awaited()
    effects.reindex.assert_not_awaited()
    effects.auto_add.assert_not_awaited()
    for hook in effects.hooks.values():
        hook.assert_not_awaited()


@pytest.mark.parametrize(("final", "broadcast"), [("updated", True), ("stopped", False)])
def test_effects_between_folders_idle_agent(effects, final, broadcast):
    effects.update.side_effect = lambda *args, **kwargs: effects.calls.append("update") or "idle"
    effects.stop.side_effect = lambda *args: effects.calls.append("stop") or final
    run(PL, PL)
    effects.stop.assert_awaited_once_with("s", PL, folder("abc123"), "claude_code")
    assert effects.calls == ["update", "session_updated", "stop"]
    assert effects.state.await_count == (1 if broadcast else 0)


def test_effects_into_projectless_use_folder(effects):
    effects.update.side_effect = lambda *args, **kwargs: effects.calls.append("update") or "idle"
    run("a", PL)
    effects.update.assert_called_once_with("s", PL, folder("abc123"))
    effects.stop.assert_awaited_once_with("s", PL, folder("abc123"), "claude_code")
    assert effects.sent[-1] == {"type": "session_rehomed", "session_id": "s", "old_project_id": "a",
                                "new_project_id": PL}
    effects.reindex.assert_awaited_once_with("s")


def test_effects_out_of_projectless_use_project_directory(effects):
    Session.objects.filter(pk="s").update(project_id="a", projectless_folder=None)
    run(PL, "a")
    effects.update.assert_called_once_with("s", "a", "/srv/a")
    for hook in effects.hooks.values():
        hook.assert_awaited_once_with("a", "/srv/a")


def git(*args, cwd):
    # Never signed: a developer's ``commit.gpgsign`` would start gpg for each commit.
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True)


def test_effects_into_projectless_skip_project_hooks(effects, tmp_path):
    # The session folder is a linked git worktree of a repository.
    repo = tmp_path / "repo"
    repo.mkdir()
    git("init", "-q", cwd=repo)
    git("commit", "-q", "--allow-empty", "-m", "init", cwd=repo)
    path = folder("abc123")
    os.makedirs(projectless_root(), exist_ok=True)
    git("worktree", "add", "-q", path, cwd=repo)
    assert os.path.realpath(resolve_worktree_main_repo(path)) == os.path.realpath(repo)
    # The real hooks: a call with the folder would link the projectless project to the repository.
    effects.hooks["ensure_worktree_link"].side_effect = REAL_ENSURE_WORKTREE_LINK
    effects.hooks["ensure_project_color"].side_effect = REAL_ENSURE_PROJECT_COLOR
    run("a", PL)
    for hook in effects.hooks.values():
        hook.assert_not_awaited()
    effects.auto_add.assert_not_awaited()
    assert Project.objects.get(pk=PL).worktree_of_id is None
