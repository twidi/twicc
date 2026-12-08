"""Session folders of projectless sessions: creation, trust decision, projection.

Design: docs/plans/2026-12-05-projectless-sessions-design.md §4.2–§4.3.
No test starts Codex: the autouse fixture replaces the Codex wrappers of
``twicc.core.services.trust``. A test that needs a failure sets its own stub.
"""

import asyncio
import os
from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import orjson
import pytest
from asgiref.sync import sync_to_async
from django.test import RequestFactory
from django.utils import timezone

from twicc import projectless, synced_settings, views
from twicc.core.enums import Provider
from twicc.core.models import Project, ProjectlessFolder, Session, SessionType
from twicc.core.services import projectless_folders as folders, trust
from twicc.paths import project_id_for_move
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.projects import ensure_projectless_project_sync
from twicc.provider_homes import claude_global_config_path, claude_projects_dir
from twicc.providers.claude_code import trust as claude_trust
from twicc.providers.codex import trust as codex_trust

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("fresh_data_dir", "provider_home")]

REAL_CLAUDE_WRITE = trust._claude_write
REAL_CODEX_WRITE = trust._codex_write
REAL_CLAUDE_CLEAR = trust._claude_clear
REAL_CODEX_CLEAR = trust._codex_clear


@pytest.fixture(autouse=True)
def no_codex(monkeypatch):
    """Never start a Codex app-server: both Codex wrappers succeed at once."""
    codex_write = AsyncMock(return_value=True)
    monkeypatch.setattr(trust, "_codex_write", codex_write)
    monkeypatch.setattr(trust, "_codex_clear", AsyncMock(return_value=True))
    return codex_write


@pytest.fixture(autouse=True)
def db_writer_lock(monkeypatch):
    """Let ``run_under_db_write_lock`` run without the DB writer task."""
    monkeypatch.setattr("twicc.providers.db_writer._db_write_lock", asyncio.Lock())
    monkeypatch.setattr("twicc.providers.db_writer._db_writer_stop_event", asyncio.Event())


@pytest.fixture(autouse=True)
def broadcasts(monkeypatch):
    """Record the frames sent to the ``updates`` group."""
    sent = []

    class Layer:
        async def group_send(self, group, message):
            sent.append((group, message))

    monkeypatch.setattr(folders, "get_channel_layer", lambda: Layer())
    return sent


def folder_frames(sent):
    return [message["data"] for group, message in sent
            if group == "updates" and message["data"]["type"] == "projectless_folder_updated"]


def set_trust_by_default(value):
    synced_settings.write_synced_settings({**synced_settings.read_synced_settings(), "projectlessTrustByDefault": value})


def claude_projects():
    path = claude_global_config_path()
    if not path.exists():
        return {}
    return orjson.loads(path.read_bytes()).get("projects", {})


def make_folder(name="abc123"):
    path = f"{projectless_root()}/{name}"
    os.makedirs(path)
    return path


async def new_folder():
    path = await sync_to_async(folders.reserve_session_folder)()
    await folders.create_session_folder(path)
    return path


async def row(path):
    return await ProjectlessFolder.objects.aget(path=path)


@pytest.mark.asyncio
async def test_create_folder(monkeypatch, broadcasts):
    claude_write = Mock()
    codex_write = AsyncMock(return_value=True)
    monkeypatch.setattr(trust, "_claude_write", claude_write)
    monkeypatch.setattr(trust, "_codex_write", codex_write)

    path = await new_folder()

    name = os.path.basename(path)
    assert os.path.dirname(path) == projectless_root()
    assert len(name) == 6 and set(name) <= set("abcdefghijklmnopqrstuvwxyz0123456789")
    assert os.path.isdir(path)
    folder = await row(path)
    assert (folder.trusted, folder.projected_claude, folder.projected_codex) == (False, False, False)
    assert folder_frames(broadcasts) == [{"type": "projectless_folder_updated", "path": path, "trusted": False}]
    claude_write.assert_not_called()
    codex_write.assert_not_called()


@pytest.mark.asyncio
async def test_create_refuses_existing_folder_and_root():
    path = make_folder()
    with pytest.raises(FileExistsError):
        await folders.create_session_folder(path)
    with pytest.raises(ValueError):
        await folders.create_session_folder(projectless_root())


def test_reserve_writes_nothing():
    path = folders.reserve_session_folder()
    assert os.path.dirname(path) == projectless_root()
    assert not os.path.exists(projectless_root()) or not os.listdir(projectless_root())
    assert not ProjectlessFolder.objects.exists()


@pytest.mark.asyncio
async def test_create_uses_setting(no_codex):
    set_trust_by_default(True)
    path = await new_folder()
    assert (await row(path)).trusted is True

    await folders.ensure_folder_projected(path, Provider.CLAUDE_CODE)

    projects = claude_projects()
    assert projects[path]["hasTrustDialogAccepted"] is True
    assert projectless_root() not in projects
    folder = await row(path)
    assert (folder.projected_claude, folder.projected_codex) == (True, False)
    no_codex.assert_not_called()


@pytest.mark.asyncio
async def test_projection_once_per_provider(monkeypatch, no_codex):
    claude_write = Mock()
    monkeypatch.setattr(trust, "_claude_write", claude_write)
    path = await new_folder()

    await folders.ensure_folder_projected(path, Provider.CLAUDE_CODE)
    await folders.ensure_folder_projected(path, Provider.CLAUDE_CODE)
    claude_write.assert_called_once_with(path, False)
    no_codex.assert_not_called()

    await folders.ensure_folder_projected(path, Provider.CODEX)
    no_codex.assert_awaited_once_with(os.path.realpath(path), False)
    folder = await row(path)
    assert (folder.projected_claude, folder.projected_codex) == (True, True)


@pytest.mark.asyncio
async def test_set_folder_trust_projects_both(monkeypatch, no_codex):
    claude_write = Mock()
    monkeypatch.setattr(trust, "_claude_write", claude_write)
    path = await new_folder()

    await folders.set_folder_trust(path, True)

    claude_write.assert_called_once_with(path, True)
    no_codex.assert_awaited_once_with(os.path.realpath(path), True)
    folder = await row(path)
    assert (folder.trusted, folder.projected_claude, folder.projected_codex) == (True, True, True)


@pytest.mark.asyncio
async def test_projection_creates_the_missing_row(no_codex):
    set_trust_by_default(True)
    path = make_folder()
    assert not await ProjectlessFolder.objects.filter(path=path).aexists()

    await folders.ensure_folder_projected(path, Provider.CLAUDE_CODE)

    folder = await row(path)
    assert (folder.trusted, folder.projected_claude) == (True, True)
    assert claude_projects()[path]["hasTrustDialogAccepted"] is True


@pytest.mark.asyncio
async def test_failed_projection_retries(monkeypatch, no_codex):
    path = await new_folder()

    no_codex.return_value = False
    await folders.ensure_folder_projected(path, Provider.CODEX)
    assert (await row(path)).projected_codex is False
    await folders.ensure_folder_projected(path, Provider.CODEX)
    assert no_codex.await_count == 2

    claude_write = Mock(side_effect=OSError("disk full"))
    monkeypatch.setattr(trust, "_claude_write", claude_write)
    await folders.ensure_folder_projected(path, Provider.CLAUDE_CODE)
    assert (await row(path)).projected_claude is False
    await folders.ensure_folder_projected(path, Provider.CLAUDE_CODE)
    assert claude_write.call_count == 2


@pytest.mark.asyncio
async def test_set_folder_trust_keeps_failed_flags_false(monkeypatch, no_codex):
    monkeypatch.setattr(trust, "_claude_write", Mock(side_effect=OSError("disk full")))
    no_codex.return_value = False
    path = await new_folder()

    await folders.set_folder_trust(path, True)

    folder = await row(path)
    assert (folder.trusted, folder.projected_claude, folder.projected_codex) == (True, False, False)


@pytest.mark.asyncio
async def test_projection_reads_the_row_under_the_lock(monkeypatch):
    claude_write = Mock()
    monkeypatch.setattr(trust, "_claude_write", claude_write)
    path = await new_folder()
    await ProjectlessFolder.objects.filter(path=path).aupdate(trusted=True)
    contender = asyncio.Event()

    class FolderLock(asyncio.Lock):
        async def acquire(self):
            if self.locked():
                contender.set()
            return await super().acquire()

    lock = FolderLock()  # the map holds weak references only
    monkeypatch.setitem(trust._projection_locks, os.path.realpath(path), lock)

    await lock.acquire()
    task = asyncio.ensure_future(folders.ensure_folder_projected(path, Provider.CLAUDE_CODE))
    try:
        await asyncio.wait_for(contender.wait(), 2)
        await ProjectlessFolder.objects.filter(path=path).aupdate(trusted=False)
    finally:
        lock.release()
    await asyncio.wait_for(task, 5)

    claude_write.assert_called_once_with(path, False)


def draw_names(monkeypatch, *names):
    """Make the random folder names come out in the given order."""
    characters = iter("".join(names))
    monkeypatch.setattr(projectless.secrets, "choice", lambda alphabet: next(characters))


def test_reserve_skips_taken_claude_folder(monkeypatch):
    draw_names(monkeypatch, "first1", "secnd2")
    root = projectless_root()
    (claude_projects_dir() / project_id_for_move(Provider.CLAUDE_CODE, f"{root}/first1")).mkdir(parents=True)

    assert folders.reserve_session_folder() == f"{root}/secnd2"


def test_reserve_skips_existing_folder(monkeypatch):
    draw_names(monkeypatch, "first1", "secnd2")
    make_folder("first1")

    assert folders.reserve_session_folder() == f"{projectless_root()}/secnd2"


def test_reserve_skips_rows_sessions_and_disk_names(monkeypatch):
    """A name named by a folder row or a session row is taken even with no folder on disk."""
    draw_names(monkeypatch, "aaaaaa", "bbbbbb", "cccccc", "dddddd")
    root = projectless_root()
    project = ensure_projectless_project_sync()
    ProjectlessFolder.objects.create(path=f"{root}/aaaaaa", trusted=False)
    Session.objects.create(id="s1", project=project, provider=Provider.CODEX, file_path="1.jsonl",
                           projectless_folder=f"{root}/bbbbbb")
    make_folder("cccccc")

    assert not os.path.exists(f"{root}/aaaaaa")
    assert not os.path.exists(f"{root}/bbbbbb")
    assert folders.reserve_session_folder() == f"{root}/dddddd"


def test_reserve_reuses_a_name_listed_in_an_old_temporary_folder_list(monkeypatch, fresh_data_dir):
    """A name listed in an old ``projectless-temporary.json`` is reusable (spec 2026-12-07 D7).

    The list does not reserve the name: the name is free when nothing else
    takes it (no folder, no Claude project dir, no folder row, no session row).
    """
    draw_names(monkeypatch, "first1", "secnd2")
    listed = f"{projectless_root()}/first1"
    (fresh_data_dir / "projectless-temporary.json").write_bytes(
        orjson.dumps({"folders": [{"path": listed, "listed_at": 1.0, "run_id": "draft"}]}),
    )

    assert folders.reserve_session_folder() == listed


@pytest.mark.django_db
def test_first_sight_broadcasts(broadcasts, django_capture_on_commit_callbacks):
    path = f"{projectless_root()}/abc123"
    with django_capture_on_commit_callbacks(execute=True):
        folders.ensure_folder_sync(path)
        assert folder_frames(broadcasts) == []  # sent after the commit only
    assert folder_frames(broadcasts) == [{"type": "projectless_folder_updated", "path": path, "trusted": False}]

    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        folders.ensure_folder_sync(path)
    assert callbacks == []
    assert len(folder_frames(broadcasts)) == 1


def test_no_import_from_provider_files():
    path = make_folder()
    claude_trust.write_trust(path, True)

    assert folders.ensure_folder_sync(path).trusted is False


@pytest.mark.asyncio
async def test_set_folder_trust_changes_one_folder(monkeypatch, broadcasts):
    calls = []
    monkeypatch.setattr(trust, "_claude_write", lambda directory, trusted: calls.append((directory, trusted)))
    first = await new_folder()
    second = await new_folder()
    broadcasts.clear()

    await folders.set_folder_trust(first, True)

    assert (await row(first)).trusted is True
    assert (await row(second)).trusted is False
    assert calls == [(first, True)]
    assert folder_frames(broadcasts) == [{"type": "projectless_folder_updated", "path": first, "trusted": True}]


@pytest.mark.asyncio
async def test_projection_refuses_root_and_subdirectory(monkeypatch):
    claude_write = Mock()
    monkeypatch.setattr(trust, "_claude_write", claude_write)
    folder = await new_folder()

    with pytest.raises(ValueError):
        await folders.set_folder_trust(projectless_root(), True)
    with pytest.raises(ValueError):
        await folders.set_folder_trust(f"{folder}/sub", True)
    # The start path never raises: it logs and writes nothing.
    await folders.ensure_folder_projected(projectless_root(), Provider.CLAUDE_CODE)
    await folders.ensure_folder_projected(f"{folder}/sub", Provider.CLAUDE_CODE)

    claude_write.assert_not_called()
    assert not await ProjectlessFolder.objects.exclude(path=folder).aexists()


def test_frozen_at_creation():
    path = make_folder()
    folders.ensure_folder_sync(path)
    set_trust_by_default(True)

    assert folders.ensure_folder_sync(path).trusted is False
    assert folders.folder_trusted(path) is False


def test_folder_session_count_reads_the_projectless_project(django_assert_num_queries):
    """Root sessions of the projectless project only, through the project filter (no folder index)."""
    path = f"{projectless_root()}/abc123"
    project = ensure_projectless_project_sync()
    Project.objects.create(id="-srv-a", directory="/srv/a")
    Session.objects.create(id="s1", project=project, provider=Provider.CODEX, file_path="1.jsonl",
                           projectless_folder=path)
    Session.objects.create(id="s2", project=project, provider=Provider.CODEX, file_path="2.jsonl",
                           projectless_folder=path, type=SessionType.SUBAGENT, parent_session_id="s1")
    # A row of another project never keeps a folder; the count ignores one anyway.
    Session.objects.create(id="s3", project_id="-srv-a", provider=Provider.CODEX, file_path="3.jsonl",
                           projectless_folder=path)

    with django_assert_num_queries(1) as queries:
        assert folders.folder_session_count(path) == 1
    assert '"project_id" = ' in queries.captured_queries[0]["sql"]


def test_unknown_folder_uses_setting():
    path = f"{projectless_root()}/abc123"
    assert folders.folder_trusted(path) is False
    set_trust_by_default(True)
    assert folders.folder_trusted(path) is True
    assert folders.folder_trusted(None) is False
    assert not ProjectlessFolder.objects.exists()


@pytest.mark.asyncio
async def test_project_is_untrusted_by_directory():
    path = await new_folder()
    is_untrusted = sync_to_async(trust.project_is_untrusted)

    assert await is_untrusted(PROJECTLESS_PROJECT_ID, directory=f"{path}/sub") is True
    await folders.set_folder_trust(path, True)
    assert await is_untrusted(PROJECTLESS_PROJECT_ID, directory=f"{path}/sub") is False
    assert await is_untrusted(PROJECTLESS_PROJECT_ID, directory=None) is True
    assert await trust.resolve_project_trust(PROJECTLESS_PROJECT_ID, directory=path) == {
        "state": True, "source_id": PROJECTLESS_PROJECT_ID, "via": "self"}
    assert (await trust.resolve_project_trust(PROJECTLESS_PROJECT_ID))["state"] is False


@pytest.mark.asyncio
async def test_root_project_never_projects_trust(monkeypatch):
    for name, real in (("_claude_write", REAL_CLAUDE_WRITE), ("_codex_write", REAL_CODEX_WRITE),
                       ("_claude_clear", REAL_CLAUDE_CLEAR), ("_codex_clear", REAL_CODEX_CLEAR)):
        monkeypatch.setattr(trust, name, real)
    native = {"claude": Mock(), "codex": AsyncMock()}
    monkeypatch.setattr(claude_trust, "_mutate_trust", native["claude"])
    monkeypatch.setattr(codex_trust, "_write_value", native["codex"])
    root = projectless_root()
    os.makedirs(root)
    await sync_to_async(Project.objects.create)(id="-root-project", directory=root)
    await sync_to_async(ensure_projectless_project_sync)()

    await trust._project_decision(root, True, root)
    await trust._clear_project_entries(root, root)
    native["claude"].assert_not_called()
    native["codex"].assert_not_called()

    for project_id in ("-root-project", PROJECTLESS_PROJECT_ID):
        assert await trust.decide_project_trust(project_id, True) == {"ok": False, "error": "projectless_project"}
    assert await Project.objects.filter(trust__isnull=False).acount() == 0


@pytest.mark.parametrize("view", ["project_trust_resolve", "project_trust_decide", "project_icon_manage"])
@pytest.mark.asyncio
async def test_views_refuse_the_projectless_project(view):
    await sync_to_async(ensure_projectless_project_sync)()
    request = RequestFactory().post("/", data=b'{"trusted": true}', content_type="application/json")

    response = await getattr(views, view)(request, PROJECTLESS_PROJECT_ID)

    assert response.status_code == 400
    assert orjson.loads(response.content)["ui_message"]["key"] == "backend.projects.projectless_read_only"


def test_session_dirs_cleanup_ignores_root(fresh_data_dir):
    from twicc.session_dirs_cleanup_task import _prune_stale_session_dirs

    for base in ("artifacts", "scratch"):
        (fresh_data_dir / base).mkdir()
    project = ensure_projectless_project_sync()
    path = make_folder()
    old = timezone.now() - timedelta(days=40)
    Session.objects.create(
        id="old-projectless", project=project, provider=Provider.CLAUDE_CODE, file_path="x/old-projectless.jsonl",
        type=SessionType.SESSION, archived=True, projectless_folder=path,
        created_at=old, last_updated_at=old, last_started_at=old, last_stopped_at=old,
    )
    stamp = old.timestamp()
    os.utime(path, (stamp, stamp))
    os.utime(projectless_root(), (stamp, stamp))

    _prune_stale_session_dirs()

    assert os.path.isdir(path)


# --- Claude Code environment ------------------------------------------------------------------


@pytest.mark.parametrize("case", ["projectless_folder", "project"])
def test_claude_run_keeps_auto_memory(monkeypatch, tmp_path, case):
    """The Claude agent never sets ``CLAUDE_CODE_DISABLE_AUTO_MEMORY`` (spec 2026-12-07 D8).

    Only the hermetic environment of TwiCC's own model calls sets it.
    """
    from tests.agent_start_helpers import start_claude_agent

    cwd = make_folder() if case == "projectless_folder" else str(tmp_path)

    env = start_claude_agent(monkeypatch, cwd).options.env

    assert "CLAUDE_CODE_DISABLE_AUTO_MEMORY" not in env


def test_claude_run_gets_the_normal_options(monkeypatch, tmp_path):
    """Every Claude agent runs the persistent path (spec 2026-12-07 D8).

    The plugin, the TwiCC MCP server, session persistence, the cron hook, the work dirs
    and the SDK logging are all on; the MCP config is not strict.
    """
    from tests.agent_start_helpers import start_claude_agent
    from twicc.agent.plugin import get_plugin_dir

    options, agent, patch_logging = start_claude_agent(monkeypatch, str(tmp_path), mcp=True)

    assert options.plugins == [{"type": "local", "path": str(get_plugin_dir())}]
    assert options.strict_mcp_config is False
    assert options.mcp_servers
    assert "no-session-persistence" not in options.extra_args
    assert not {"CronCreate", "CronDelete", "CronList"} & set(options.disallowed_tools)
    assert [h.matcher for h in options.hooks["PostToolUse"]].count("CronCreate|CronDelete") == 1
    agent._resolve_and_create_work_dirs.assert_awaited_once()
    patch_logging.assert_called_once()
