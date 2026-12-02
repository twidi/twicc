"""A user mutation sends the row the database holds after its write, not the row it loaded first.

A mutation (session PATCH, ``twicc update-session`` services, unhide, project PUT/PATCH) loads its row,
then waits for the DB write lock. A live slice (or a compute result, a statistics batch) that holds the
lock commits newer values in between. The broadcast and the HTTP response must carry those values:
serializing the row loaded at request start sends older values to every client, which then keep them
until the next frame of that row.
"""

import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
from asgiref.sync import sync_to_async
from django.test import RequestFactory

from twicc import search
from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.providers import db_writer
from tests.db_write_helpers import run_with_writer

pytestmark = pytest.mark.django_db(transaction=True)

SESSION_ID = "00000000-0000-4000-8000-0000000000f1"
PROJECT_ID = "fresh-row-project"

# The values a live slice commits while the mutation waits for the lock.
SLICE_VALUES = {"last_line": 42, "user_message_count": 7, "mtime": 2000.5, "context_usage": 12345}
PROJECT_VALUES = {"mtime": 3000.5, "sessions_count": 9}


@pytest.fixture
def rows():
    project = Project.objects.create(id=PROJECT_ID, directory="/tmp/fresh-row", mtime=1000.0, sessions_count=1)
    session = Session.objects.create(
        id=SESSION_ID, project=project, provider=Provider.CLAUDE_CODE, title="Before",
        last_line=10, user_message_count=2, mtime=1000.0, context_usage=100,
    )
    return project, session


@pytest.fixture
def frames(monkeypatch):
    """The ``updates`` group frames, by type."""
    from twicc import views
    from twicc.core.services import session_update, session_visibility
    from twicc.providers.claude_code import title_publication
    from twicc.providers.claude_code.title_sync import TitleSyncCoordinator

    channel = SimpleNamespace(group_send=AsyncMock())
    monkeypatch.setattr("channels.layers.get_channel_layer", lambda: channel)
    for module in (views, session_update, session_visibility):
        monkeypatch.setattr(module, "get_channel_layer", lambda: channel)
    monkeypatch.setattr(views, "ensure_provider_running", lambda *_: None)
    monkeypatch.setattr(session_update, "ensure_provider_running", lambda *_: None)
    monkeypatch.setattr(search, "is_initialized", lambda: False)
    monkeypatch.setattr(search, "areindex_session", AsyncMock())
    monkeypatch.setattr(title_publication, "_coordinator", TitleSyncCoordinator())
    monkeypatch.setattr(title_publication, "_worker", None)
    # Archiving kills the live agent: no agent runs here.
    from twicc.agent.registry import get_agent_manager_registry
    monkeypatch.setattr(get_agent_manager_registry(), "kill_agent", AsyncMock())

    def by_type(kind):
        return [call.args[1]["data"] for call in channel.group_send.call_args_list
                if call.args[1]["data"]["type"] == kind]
    return by_type


def _race(monkeypatch, loader_owner, loader_name, write):
    """Run ``mutate()`` while a slice holds the write lock; the slice commits ``write`` once the
    mutation has loaded its row (through ``loader_owner.loader_name``), then releases the lock.

    Returns a callable ``run(mutate)`` giving the mutation's result.
    """
    loaded = asyncio.Event()
    real_loader = getattr(loader_owner, loader_name)

    if inspect.iscoroutinefunction(real_loader):
        async def loader(*args, **kwargs):
            result = await real_loader(*args, **kwargs)
            loaded.set()
            return result
    else:
        # A sync step the mutation runs on the loop after its load (no DB access).
        def loader(*args, **kwargs):
            result = real_loader(*args, **kwargs)
            loaded.set()
            return result
    monkeypatch.setattr(loader_owner, loader_name, loader)

    def run(mutate):
        async def scenario():
            held = asyncio.Event()
            release = asyncio.Event()

            async def slice_holding_the_lock():
                held.set()
                await release.wait()
                await sync_to_async(write)()

            holder = asyncio.create_task(db_writer.run_under_db_write_lock(slice_holding_the_lock))
            await held.wait()
            mutation = asyncio.create_task(mutate())
            await loaded.wait()
            release.set()
            await holder
            return await mutation
        # The real writer: the mutation waits for the lock the slice holds.
        return run_with_writer(scenario)
    return run


def _slice_write():
    Session.objects.filter(id=SESSION_ID).update(**SLICE_VALUES)


def _assert_fresh(payload):
    assert {key: payload[key] for key in SLICE_VALUES} == SLICE_VALUES


def _patch(body):
    from twicc.views import session_detail
    request = RequestFactory().patch("/", data=orjson.dumps(body), content_type="application/json")
    return lambda: session_detail(request, PROJECT_ID, SESSION_ID)


@pytest.mark.parametrize("body", [
    {"pinned": "project"},
    {"archived": True, "pinned": None},
    {"mute_on_user_turn": True},
    {"tree_detached": True},
    {"layout": {"split": "h"}},
    {"browser_url": "https://example.com/"},
    {"title": "After"},
], ids=lambda body: "+".join(body))
def test_session_patch_sends_the_row_after_its_write(rows, frames, monkeypatch, body):
    from twicc import views
    run = _race(monkeypatch, views, "_resolve_session_or_404", _slice_write)
    response = run(_patch(body))

    assert response.status_code == 200
    _assert_fresh(orjson.loads(response.content))
    [frame] = frames("session_updated")
    _assert_fresh(frame["session"])
    # The mutation itself is in the frame too.
    stored = Session.objects.get(id=SESSION_ID)
    for key in body:
        if key == "title":
            assert frame["session"]["title"] == stored.title == "After"
        elif key == "layout":
            assert stored.layout == body["layout"]
        elif key == "browser_url":
            assert frame["session"]["browser_url"] == stored.browser_url
        else:
            assert frame["session"][key] == getattr(stored, key) == body[key]


@pytest.mark.parametrize("service, payload, field", [
    ("update_session_title_from_payload", {"title": "After"}, "title"),
    ("update_session_archived_from_payload", {"archived": True}, "archived"),
    ("update_session_pinned_from_payload", {"pinned": "all"}, "pinned"),
    ("update_session_mute_on_user_turn_from_payload", {"mute_on_user_turn": True}, "mute_on_user_turn"),
    ("update_session_tree_detached_from_payload", {"tree_detached": True}, "tree_detached"),
    ("update_session_settings_from_payload", {"updates": {"effort": "high"}}, "effort"),
    ("update_session_annotations_from_payload", {"operations": [{"op": "set", "path": ["k"], "value": 1}]},
     "annotations"),
], ids=lambda value: value if isinstance(value, str) and value.startswith("update_") else "")
def test_update_services_send_the_row_after_their_write(rows, frames, monkeypatch, service, payload, field):
    from twicc.core.services import session_update
    monkeypatch.setattr("twicc.synced_settings.read_synced_settings", dict)
    run = _race(monkeypatch, session_update, "_lookup_session_for_update", _slice_write)
    result = run(lambda: getattr(session_update, service)({"session_id": SESSION_ID, **payload}))

    assert result.success, result.errors
    [frame] = frames("session_updated")
    _assert_fresh(frame["session"])
    stored = Session.objects.get(id=SESSION_ID)
    assert frame["session"][field] == getattr(stored, field)


def test_unhide_sends_the_row_after_its_write(rows, frames, monkeypatch):
    from twicc.core.services import session_update
    Session.objects.filter(id=SESSION_ID).update(hidden=True)
    run = _race(monkeypatch, session_update, "_lookup_session_for_update", _slice_write)
    result = run(lambda: session_update.update_session_hidden_from_payload(
        {"session_id": SESSION_ID, "hidden": False}))

    assert result.success, result.errors
    [frame] = frames("session_updated")
    assert frame["session"]["hidden"] is False
    _assert_fresh(frame["session"])


def _project_write():
    Project.objects.filter(id=PROJECT_ID).update(**PROJECT_VALUES)


def _assert_fresh_project(payload):
    assert {key: payload[key] for key in PROJECT_VALUES} == PROJECT_VALUES


def _project_request(method, body):
    from twicc.views import project_detail
    request = getattr(RequestFactory(), method)("/", data=orjson.dumps(body), content_type="application/json")
    return lambda: project_detail(request, PROJECT_ID)


@pytest.mark.parametrize("method, body", [
    ("put", {"name": "Fresh", "color": "#123456"}),
    ("patch", {"archived": True}),
])
def test_project_update_sends_the_row_after_its_write(rows, frames, monkeypatch, method, body):
    # The view loads its row with ``Project.objects.aget``: signal after that load.
    run = _race(monkeypatch, Project.objects, "aget", _project_write)
    response = run(_project_request(method, body))

    assert response.status_code == 200
    _assert_fresh_project(orjson.loads(response.content))
    [frame] = frames("project_updated")
    _assert_fresh_project(frame["project"])
    for key, value in body.items():
        assert frame["project"][key] == value


def test_worktree_unarchive_sends_the_row_after_its_write(rows, frames, monkeypatch):
    from twicc.core.services import worktree_creation
    Project.objects.filter(id=PROJECT_ID).update(archived=True)
    holder = SimpleNamespace(load=sync_to_async(lambda: Project.objects.get(id=PROJECT_ID)))
    run = _race(monkeypatch, holder, "load", _project_write)

    async def mutate():
        project = await holder.load()
        await worktree_creation._unarchive_if_needed(project)
    run(mutate)

    [frame] = frames("project_updated")
    assert frame["project"]["archived"] is False
    _assert_fresh_project(frame["project"])


@pytest.mark.parametrize("endpoint", ["refresh", "recreate"])
def test_project_directory_recheck_answers_the_row_after_its_write(rows, frames, monkeypatch, tmp_path, endpoint):
    from twicc import projects, views

    # The stored ``stale`` flag is wrong: the re-check writes it, after a concurrent write landed.
    directory = tmp_path / "project"
    if endpoint == "refresh":
        directory.mkdir()
    Project.objects.filter(id=PROJECT_ID).update(directory=str(directory), stale=endpoint == "refresh")
    # ``compute_project_stale`` runs after the load, before the write waits for the lock.
    run = _race(monkeypatch, projects, "compute_project_stale", _project_write)
    view = views.project_refresh_directory if endpoint == "refresh" else views.project_recreate_directory
    response = run(lambda: view(RequestFactory().post("/"), PROJECT_ID))

    assert response.status_code == 200
    payload = orjson.loads(response.content)
    assert payload["stale"] is False
    _assert_fresh_project(payload)


def _delete_after(monkeypatch, name):
    """Make ``session_update.<name>`` delete the session row once its write is done."""
    from twicc.core.services import session_update

    real = getattr(session_update, name)

    async def write_then_delete(session, *args, **kwargs):
        await real(session, *args, **kwargs)
        await sync_to_async(Session.objects.filter(id=SESSION_ID).delete)()
    monkeypatch.setattr(session_update, name, write_then_delete)


def test_a_service_sends_nothing_when_the_row_is_gone_after_its_write(rows, frames, monkeypatch):
    from twicc.core.services import session_update
    from tests.db_write_helpers import run_with_direct_writes

    _delete_after(monkeypatch, "apply_session_pinned_change")
    result = run_with_direct_writes(lambda: session_update.update_session_pinned_from_payload(
        {"session_id": SESSION_ID, "pinned": "all"}))

    assert result.success, result.errors
    assert frames("session_updated") == []


def test_the_patch_view_answers_its_own_row_when_the_row_is_gone_after_its_write(rows, frames, monkeypatch):
    from tests.db_write_helpers import run_with_direct_writes

    _delete_after(monkeypatch, "apply_session_pinned_change")
    response = run_with_direct_writes(_patch({"pinned": "all"}))

    assert response.status_code == 200
    payload = orjson.loads(response.content)
    assert (payload["id"], payload["pinned"]) == (SESSION_ID, "all")
    assert frames("session_updated") == []
