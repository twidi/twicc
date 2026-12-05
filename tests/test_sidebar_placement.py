"""Persist and validate the session relationship used by the sidebar."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
from django.db import transaction
from django.test import AsyncClient

from tests.db_write_helpers import run_with_direct_writes, run_with_writer
from twicc import search
from twicc.cli.topology import build_topology
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType, TimelineEvent
from twicc.core.services import session_update, session_visibility
from twicc.core.services.sidebar_placement import configured_parent_id, recover_deleted_sidebar_parents
from twicc.providers.db_writer import (
    DeleteSessionsPayload, _apply_delete_sessions_payload, _initial_sync_failures, _process_thread_message,
)

pytestmark = pytest.mark.django_db(transaction=True)

PLACEMENT_FIELDS = ("sidebar_parent_id", "sidebar_tree_root", "tree_detached", "tree_placement_revision")


@pytest.fixture
def make_session():
    project = Project.objects.create(id="sidebar-project", directory="/tmp/sidebar-project")

    def make(session_id, **kwargs):
        kwargs.setdefault("project", project)
        kwargs.setdefault("type", SessionType.SESSION)
        return Session.objects.create(
            id=session_id, file_path=f"{session_id}.jsonl", provider=Provider.CODEX, **kwargs,
        )

    return make


@pytest.fixture
def updates(monkeypatch):
    channel = SimpleNamespace(group_send=AsyncMock())
    monkeypatch.setattr(session_update, "get_channel_layer", lambda: channel)

    def rows():
        return [
            call.args[1]["data"]["session"]
            for call in channel.group_send.await_args_list
            if call.args[1]["data"]["type"] == "session_updated"
        ]

    return rows


def _url(session):
    return f"/api/projects/{session.project_id}/sessions/{session.id}/"


async def _apatch(session, body):
    return await AsyncClient().patch(_url(session), data=orjson.dumps(body), content_type="application/json")


def _patch(session, body):
    return run_with_direct_writes(lambda: _apatch(session, body))


def _move(session, parent):
    return _patch(session, {"sidebar_parent_id": parent.id if parent else None})


def _placement(row):
    return tuple(row[field] for field in PLACEMENT_FIELDS)


def _saved_placement(session):
    session.refresh_from_db()
    return tuple(getattr(session, field) for field in PLACEMENT_FIELDS)


def _detach_kinds(session):
    return list(
        TimelineEvent.objects.filter(session_id=session.id, kind__startswith="tree_detached.")
        .order_by("id").values_list("kind", flat=True)
    )


def _assert_error(response, status, code):
    assert response.status_code == status
    assert response.json()["ui_message"]["key"] == f"backend.sessions.sidebar_placement_{code}"


def test_cross_project_move_persists_without_changing_spawn(make_session, updates):
    spawner = make_session("a")
    source = make_session("b", spawned_by=spawner, spawn_root=spawner)
    other_project = Project.objects.create(id="other-project", directory="/tmp/other-project")
    target = make_session("c", project=other_project)

    response = _move(source, target)

    assert response.status_code == 200
    assert _placement(response.json()) == (target.id, False, False, 1)
    assert updates() == [response.json()]
    assert _saved_placement(source) == (target.id, False, False, 1)
    assert (source.project_id, source.spawned_by_id, source.spawn_root_id) == (
        spawner.project_id, spawner.id, spawner.id,
    )
    saved = asyncio.run(AsyncClient().get(_url(source)))
    assert saved.status_code == 200
    assert _placement(saved.json()) == (target.id, False, False, 1)
    assert _detach_kinds(source) == []


@pytest.mark.parametrize(("spawned", "detached"), [(True, True), (True, False), (False, False)])
def test_remove_manual_parent_preserves_detachment(make_session, spawned, detached):
    spawner = make_session("a") if spawned else None
    source = make_session("b", spawned_by=spawner, tree_detached=detached)
    target = make_session("c")

    moved = _move(source, target)
    assert moved.status_code == 200
    assert _placement(moved.json()) == (target.id, False, detached, 1)
    cleared = _move(source, None)
    assert cleared.status_code == 200
    assert _placement(cleared.json()) == (None, False, detached, 2)

    source.refresh_from_db()
    assert configured_parent_id(source) == ("a" if spawned and not detached else None)
    assert _detach_kinds(source) == []


def test_clear_manual_parent_clears_visual_root_fallback(make_session):
    spawner = make_session("a")
    source = make_session("b", spawned_by=spawner)
    Session.objects.filter(id=source.id).update(sidebar_tree_root=True, tree_placement_revision=2)

    response = _move(source, None)

    assert response.status_code == 200
    assert _placement(response.json()) == (None, False, False, 3)
    source.refresh_from_db()
    assert configured_parent_id(source) == spawner.id
    assert _detach_kinds(source) == []


def test_drop_on_spawner_and_legacy_actions_clear_manual_parent(make_session):
    spawner = make_session("a")
    source = make_session("b", spawned_by=spawner, tree_detached=True)
    target = make_session("c")

    assert _move(source, target).status_code == 200
    restored = _move(source, spawner)
    assert restored.status_code == 200
    assert _placement(restored.json()) == (None, False, False, 2)

    assert _move(source, target).status_code == 200
    detached = _patch(source, {"tree_detached": True})
    assert detached.status_code == 200
    assert _placement(detached.json()) == (None, False, True, 4)

    assert _move(source, target).status_code == 200
    attached = _patch(source, {"tree_detached": False})
    assert attached.status_code == 200
    assert _placement(attached.json()) == (None, False, False, 6)
    assert _detach_kinds(source) == ["tree_detached.ended", "tree_detached.started", "tree_detached.ended"]


@pytest.mark.parametrize("body", [
    None, [], ["title"], 1, True, "sidebar_parent_id",
    {"sidebar_parent_id": ""}, {"sidebar_parent_id": " "}, {"sidebar_parent_id": "a" * 256},
    {"sidebar_parent_id": {}}, {"sidebar_parent_id": 1}, {"sidebar_parent_id": False},
    {"sidebar_parent_id": "target", "pinned": "project"},
    {"sidebar_parent_id": "target", "archived": True},
])
def test_sidebar_parent_rejects_bad_requests(make_session, updates, body):
    source = make_session("source")
    make_session("target")

    _assert_error(_patch(source, body), 400, "bad_request")

    assert _saved_placement(source) == (None, False, False, 0)
    assert source.pinned is None
    assert source.archived is False
    assert updates() == []


@pytest.mark.parametrize("target_id", ["missing", "hidden", "subagent"])
def test_sidebar_parent_rejects_unavailable_targets(make_session, updates, target_id):
    source = make_session("source")
    make_session("hidden", hidden=True)
    make_session("subagent", type=SessionType.SUBAGENT, parent_session=source)

    _assert_error(_patch(source, {"sidebar_parent_id": target_id}), 404, "unavailable")

    assert _saved_placement(source) == (None, False, False, 0)
    assert updates() == []


@pytest.mark.parametrize("source_status", ["missing", "hidden", "different-project"])
@pytest.mark.parametrize("body", [{"sidebar_parent_id": "target"}, {"tree_detached": True}])
def test_placement_patch_rejects_an_unavailable_source(make_session, updates, source_status, body):
    source = make_session("source", hidden=source_status == "hidden")
    make_session("target")
    if source_status == "missing":
        Session.objects.filter(id=source.id).delete()
    elif source_status == "different-project":
        source.project = Project.objects.create(id="other-project", directory="/tmp/other-project")

    _assert_error(_patch(source, body), 404, "unavailable")

    unrelated = _patch(source, {"pinned": "project"})
    assert unrelated.status_code == 404
    assert unrelated.headers["Content-Type"].startswith("text/html")
    assert updates() == []


@pytest.mark.parametrize("body", [b"{", b"[]"])
def test_subagent_patch_preserves_the_immutable_error(make_session, body):
    parent = make_session("parent")
    subagent = make_session("child", type=SessionType.SUBAGENT, parent_session=parent)
    response = asyncio.run(AsyncClient().patch(
        f"{_url(parent)}subagent/{subagent.id}/", data=body, content_type="application/json",
    ))

    assert response.status_code == 400
    assert response.json()["ui_message"]["key"] == "backend.sessions.subagents_immutable"


def test_reject_cycle_for_move_clear_and_legacy_attach(make_session, updates, monkeypatch):
    spawner = make_session("a")
    child = make_session("b", spawned_by=spawner)
    target = make_session("c")
    monkeypatch.setattr(session_update, "ensure_provider_running", lambda provider: None)

    _assert_error(_move(spawner, spawner), 409, "cycle")
    _assert_error(_move(spawner, child), 409, "cycle")
    assert _move(child, target).status_code == 200
    assert _move(spawner, child).status_code == 200
    before = updates()

    _assert_error(_move(child, None), 409, "cycle")
    _assert_error(_move(child, spawner), 409, "cycle")
    _assert_error(_patch(child, {"tree_detached": False}), 409, "cycle")
    result = run_with_direct_writes(lambda: session_update.update_session_tree_detached_from_payload(
        {"session_id": child.id, "tree_detached": False},
    ))

    assert result.success is False
    assert result.errors[0].code == "sidebar_placement_cycle"
    assert _saved_placement(child) == (target.id, False, False, 1)
    assert _saved_placement(spawner) == (child.id, False, False, 1)
    assert updates() == before
    assert not TimelineEvent.objects.exists()


def test_deleted_manual_parent_restores_normal_placement(make_session):
    spawner = make_session("spawner")
    source = make_session("source", spawned_by=spawner)
    detached = make_session("detached", spawned_by=spawner, tree_detached=True)
    parent = make_session("parent")
    assert _move(source, parent).status_code == 200
    assert _move(detached, parent).status_code == 200

    assert _apply_delete_sessions_payload(DeleteSessionsPayload(Provider.CODEX, [parent.id])) == [parent.id]

    assert _saved_placement(source) == (None, False, False, 2)
    assert configured_parent_id(source) == spawner.id
    assert _saved_placement(detached) == (None, False, True, 2)
    assert configured_parent_id(detached) is None
    assert not TimelineEvent.objects.filter(kind__startswith="tree_detached.").exists()


def test_repair_reads_shared_ancestors_once(make_session, django_assert_num_queries):
    root = make_session("root")
    spawner = make_session("spawner", spawned_by=root)
    # After the manual parent is deleted, its surviving children have a null sidebar_parent.
    children = [make_session(f"child-{i:02}", spawned_by=spawner).id for i in range(50)]
    with transaction.atomic():
        # One read for the children, one per ancestor, and one bulk update.
        with django_assert_num_queries(4):
            assert recover_deleted_sidebar_parents(children) == children


def test_deleted_manual_parent_uses_visual_root_for_cycle(make_session):
    a = make_session("a")
    b = make_session("b", spawned_by=a, spawn_root=a)
    parent = make_session("parent")
    assert _move(b, parent).status_code == 200
    assert _move(a, b).status_code == 200

    assert _apply_delete_sessions_payload(DeleteSessionsPayload(Provider.CODEX, [parent.id])) == [parent.id]

    assert _saved_placement(b) == (None, True, False, 2)
    assert configured_parent_id(b) is None
    assert _saved_placement(a) == (b.id, False, False, 1)
    topology = build_topology(b, include_processes=False)
    assert topology["tree"] == {"id": a.id, "children": [{"id": b.id, "children": []}]}


def test_deleted_parent_batch_repairs_final_graph(make_session):
    p = make_session("p")
    q = make_session("q")
    a = make_session("a")
    b = make_session("b", spawned_by=a)
    c = make_session("c", spawned_by=b)
    d = make_session("d", spawned_by=p)
    for source, parent in [(b, p), (c, q), (a, c), (d, q), (p, q)]:
        assert _move(source, parent).status_code == 200

    assert _apply_delete_sessions_payload(DeleteSessionsPayload(Provider.CODEX, [q.id, p.id])) == [p.id, q.id]

    assert _saved_placement(a) == (c.id, False, False, 1)
    assert _saved_placement(b) == (None, False, False, 2)
    assert _saved_placement(c) == (None, True, False, 2)
    assert _saved_placement(d) == (None, False, False, 2)
    assert d.spawned_by_id is None
    assert [configured_parent_id(session) for session in (a, b, c, d)] == [c.id, a.id, None, None]


@pytest.mark.parametrize("index_failure", [None, "hidden-parent", "commit"], ids=["ok", "delete-error", "commit-error"])
def test_delete_dispatch_publishes_surviving_placements(make_session, monkeypatch, index_failure):
    parent = make_session("parent")
    hidden_parent = make_session("hidden-parent", hidden=True)
    source = make_session("source", sidebar_parent=parent, tree_placement_revision=7)
    hidden_source = make_session("hidden-source", hidden=True, sidebar_parent=hidden_parent)
    deleted_ids = [hidden_parent.id, parent.id]
    frames = []

    async def group_send(group, frame):
        assert group == "updates"
        assert not await Session.objects.filter(id__in=deleted_ids).aexists()
        frames.append(frame["data"])

    channel = SimpleNamespace(group_send=group_send)
    monkeypatch.setattr(session_update, "get_channel_layer", lambda: channel)
    monkeypatch.setattr(session_visibility, "get_channel_layer", lambda: channel)
    index_actions = []

    def run_index_action(action):
        index_actions.append(action)
        if action == index_failure:
            raise RuntimeError("index unavailable")

    monkeypatch.setattr(search, "is_initialized", lambda: True)
    monkeypatch.setattr(search, "delete_session_documents", run_index_action)
    monkeypatch.setattr(search, "commit", lambda: run_index_action("commit"))
    monkeypatch.setitem(_initial_sync_failures, Provider.CODEX, 0)

    run_with_direct_writes(lambda: _process_thread_message(DeleteSessionsPayload(Provider.CODEX, deleted_ids)))

    assert index_actions == ([hidden_parent.id] if index_failure == hidden_parent.id else [*deleted_ids, "commit"])
    assert _initial_sync_failures[Provider.CODEX] == int(index_failure is not None)
    assert [frame["type"] for frame in frames] == ["session_removed", "session_updated"]
    removed, updated = frames
    assert removed == {"type": "session_removed", "session_id": parent.id}
    assert updated["session"]["id"] == source.id
    assert _placement(updated["session"]) == (None, False, False, 8)
    assert _saved_placement(hidden_source) == (None, False, False, 1)


def test_two_opposite_moves_commit_once(make_session):
    a = make_session("a")
    b = make_session("b")

    async def request_both():
        return await asyncio.gather(
            _apatch(a, {"sidebar_parent_id": b.id}), _apatch(b, {"sidebar_parent_id": a.id}),
        )

    first, second = sorted(run_with_writer(request_both), key=lambda response: response.status_code)

    assert first.status_code == 200
    _assert_error(second, 409, "cycle")
    assert {_saved_placement(a), _saved_placement(b)} == {
        (None, False, False, 0), (first.json()["sidebar_parent_id"], False, False, 1),
    }


def test_same_direct_parent_is_a_noop(make_session):
    spawner = make_session("a")
    source = make_session("b", spawned_by=spawner)
    target = make_session("c")

    restored = _move(source, spawner)
    assert restored.status_code == 200
    assert _placement(restored.json()) == (None, False, False, 0)
    for _ in range(2):
        moved = _move(source, target)
        assert moved.status_code == 200
        assert _placement(moved.json()) == (target.id, False, False, 1)
    assert _saved_placement(source) == (target.id, False, False, 1)
    assert not TimelineEvent.objects.exists()


def test_legacy_combined_patch_keeps_placement_publication(make_session, updates):
    spawner = make_session("a")
    child = make_session("b", spawned_by=spawner)

    response = _patch(child, {"tree_detached": True, "pinned": "project"})
    assert response.status_code == 200
    assert _placement(response.json()) == (None, False, True, 1)
    assert response.json()["pinned"] == "project"
    assert len(updates()) == 2
    assert updates()[0]["pinned"] is None
    assert _placement(updates()[0]) == (None, False, True, 1)
    assert updates()[1] == response.json()

    assert _move(spawner, child).status_code == 200
    before = updates()
    response = _patch(child, {"tree_detached": False, "pinned": "all"})
    _assert_error(response, 409, "cycle")
    assert updates() == before
    child.refresh_from_db()
    assert child.pinned == "project"
    assert _detach_kinds(child) == ["tree_detached.started"]

    another_child = make_session("c", spawned_by=spawner)
    response = _patch(another_child, {"tree_detached": True, "pinned": "invalid"})
    assert response.status_code == 400
    assert _saved_placement(another_child) == (None, False, True, 1)
    assert len(updates()) == len(before) + 1
    assert _placement(updates()[-1]) == (None, False, True, 1)


@pytest.mark.parametrize("body", [
    {"sidebar_parent_id": "target"}, {"tree_detached": True}, {"tree_detached": True, "pinned": "project"},
])
@pytest.mark.parametrize("remove", [False, True])
def test_placement_reply_never_returns_newly_hidden_source(make_session, updates, monkeypatch, body, remove):
    source = make_session("source")
    make_session("target")
    read_session_row = session_update.read_session_row

    async def read_after_change(session_id):
        rows = Session.objects.filter(id=session_id)
        assert await rows.filter(tree_placement_revision=1).aexists()
        if remove:
            await rows.adelete()
        else:
            await rows.aupdate(hidden=True)
        return await read_session_row(session_id)

    monkeypatch.setattr(session_update, "read_session_row", read_after_change)

    _assert_error(_patch(source, body), 404, "unavailable")
    assert updates() == []
