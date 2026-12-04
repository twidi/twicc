import pytest
from django.db import transaction
from django.utils import timezone

from twicc.core.models import (
    ArtifactBookmark, Project, Session, StatisticsQueueEntry, TimelineActor, TimelineEvent, TimelineKind,
)
from twicc.core.services.session_rehome import (
    has_pending_rehome, rehome_session_sync, take_pending_rehomes, update_subagent_path_sync,
)
from twicc.core.services.session_timeline import EventSpec, record_event_sync, record_events_bulk_sync
from twicc.provider_homes import claude_projects_dir

pytestmark = pytest.mark.django_db(transaction=True)


def event(session, project):
    result = record_event_sync(TimelineKind.SESSION_CREATED, session_id=session, project_id=project,
                               actor=TimelineActor.SYSTEM, data={"origin": "sync"})
    assert result is not None
    return result


def child(name):
    return Session(id=name, project_id="a", provider="claude_code", parent_session_id="s", type="subagent",
                   file_path=f"a/s/subagents/agent-{name}.jsonl", stale=True)


@pytest.fixture
def setup(provider_home):
    Project.objects.create(id="a", directory="/srv/a", sessions_count=1)
    Project.objects.create(id="b", directory="/srv/b")
    Session.objects.create(id="s", project_id="a", provider="claude_code", file_path="a/s.jsonl",
                           stale=True, search_version=7, created_at=timezone.now(), user_message_count=1)
    child("sub").save()
    event("s", "a")


def row(name):
    return Session.objects.get(pk=name)


def move(project="b"):
    return rehome_session_sync("s", project, new_file_path=f"{project}/s.jsonl")


def test_root_and_subagents(setup):
    child("missing").save()
    path = claude_projects_dir() / "b/s/subagents/agent-sub.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    outcome = move()
    assert (outcome.old_project_id, outcome.new_project_id) == ("a", "b")
    assert set(outcome.subagent_ids) == {"sub", "missing"}
    root = row("s")
    assert (root.project_id, root.file_path, root.stale, root.search_version) == ("b", "b/s.jsonl", False, None)
    sub = row("sub")
    assert (sub.project_id, sub.file_path, sub.stale) == ("b", "b/s/subagents/agent-sub.jsonl", False)
    missing = row("missing")
    assert (missing.project_id, missing.file_path, missing.stale) == ("b", "a/s/subagents/agent-missing.jsonl", True)


def test_codex_only_moves_root_and_preserves_path(setup):
    Session.objects.update(provider="codex")
    assert rehome_session_sync("s", "b").subagent_ids == ()
    root = row("s")
    assert (root.project_id, root.file_path, root.stale) == ("b", "a/s.jsonl", True)
    assert row("sub").project_id == "a"


def test_sidebar_group_survives_move_without_moving_group_members(setup):
    Session.objects.create(id="group", project_id="a", file_path="a/group.jsonl")
    Session.objects.filter(pk="s").update(sidebar_parent_id="group", tree_placement_revision=2)
    Session.objects.create(id="member", project_id="a", file_path="a/member.jsonl", sidebar_parent_id="s")

    outcome = move()

    assert outcome.subagent_ids == ("sub",)
    root = row("s")
    assert (root.project_id, root.sidebar_parent_id, root.tree_placement_revision) == ("b", "group", 2)
    assert row("group").project_id == "a"
    member = row("member")
    assert (member.project_id, member.sidebar_parent_id) == ("a", "s")


def test_history_bookmark_counts_and_queue(setup):
    Project.objects.create(id="c")
    Session.objects.create(id="t", project_id="a", provider="codex", file_path="t.jsonl")
    other_project = event("s", "c")
    other_session = event("t", "a")
    sub_event = event("sub", "a")
    bookmark = ArtifactBookmark.objects.create(session_id="s", project_id="a", relative_path="doc.md", name="Doc")
    with transaction.atomic():
        move()
        assert list(Project.objects.filter(pk__in=("a", "b")).order_by("id").values_list("sessions_count", flat=True)) == [0, 1]
    for item in (other_project, other_session, sub_event, bookmark):
        item.refresh_from_db()
    assert (other_project.project_id, other_session.project_id, sub_event.project_id, bookmark.project_id) == (
        "c", "a", "b", "b",
    )
    assert any("a" in (e.former_project_ids or ()) for e in StatisticsQueueEntry.objects.all())


def test_repeated_moves_and_idempotence(setup):
    move()
    assert move() is None
    move("a")
    events = TimelineEvent.objects.filter(session_id="s").order_by("pk")
    assert list(events.values_list("project_id", flat=True)) == ["a", "a", "a"]
    moves = events.filter(kind=TimelineKind.SESSION_PROJECT_CHANGED, actor=TimelineActor.SYSTEM)
    assert list(moves.values_list("data", flat=True)) == [
        {"old_project_id": "a", "new_project_id": "b"}, {"old_project_id": "b", "new_project_id": "a"},
    ]


def test_pending_and_override_follow_commit(setup):
    move()
    assert take_pending_rehomes()[0].new_project_id == "b"
    with pytest.raises(RuntimeError), transaction.atomic():
        move("a")
        assert not has_pending_rehome()
        raise RuntimeError
    assert row("s").project_id == "b"
    assert event("sub", "a").project_id == "b"
    assert TimelineEvent.objects.filter(kind=TimelineKind.SESSION_PROJECT_CHANGED).count() == 1
    assert not has_pending_rehome()
    move("a")
    assert [o.new_project_id for o in take_pending_rehomes()] == ["a"]
    assert not has_pending_rehome()


@pytest.mark.parametrize(("directory", "expected"), [(None, None), ("/srv/zz", "/srv/zz"), ("/srv/a", None)])
def test_destination_directory(setup, directory, expected):
    rehome_session_sync("s", "-srv-zz", directory=directory)
    assert Project.objects.get(pk="-srv-zz").directory == expected


@pytest.mark.parametrize(("directory", "expected"), [(None, "docs/p.md"), ("/srv/a", "/srv/a/docs/p.md")])
def test_relative_plan_paths(setup, directory, expected):
    Project.objects.filter(pk="a").update(directory=directory)
    entry = {"path": "docs/p.md", "exists": False, "created_at": None, "updated_at": None, "source": "root"}
    Session.objects.filter(pk="s").update(plan_paths=[entry])
    move("unknown")
    assert row("s").plan_paths == [dict(entry, path=expected)]


def test_large_tree(setup, django_assert_max_num_queries):
    children = [child(str(i)) for i in range(300)]
    folder = claude_projects_dir() / "b/s/subagents"
    folder.mkdir(parents=True, exist_ok=True)
    for sub in children:
        (folder / f"agent-{sub.pk}.jsonl").touch()
    Session.objects.bulk_create(children)
    with django_assert_max_num_queries(40):
        move()
    assert Session.objects.filter(project_id="b", stale=False, file_path__startswith="b/s/subagents").count() == 300


def test_missing_root_subagent_and_late_sidecar(setup):
    assert rehome_session_sync("missing", "b") is None
    assert rehome_session_sync("sub", "b") is None
    assert not has_pending_rehome()
    assert not update_subagent_path_sync("missing", "b/missing")
    assert not update_subagent_path_sync("s", "b/s.jsonl")
    assert update_subagent_path_sync("sub", "b/sub")
    assert row("sub").stale is False
    assert not update_subagent_path_sync("sub", "b/sub")


def test_timeline_writes_follow_pending_moves_and_savepoint_rollback(setup):
    move()
    with transaction.atomic():
        move("a")
        assert event("s", "b").project_id == "a"
        with pytest.raises(RuntimeError), transaction.atomic():
            move("b")
            assert event("s", "a").project_id == "b"
            raise RuntimeError
        assert record_events_bulk_sync([
            EventSpec(TimelineKind.HIDDEN_STARTED, session_id="sub", project_id="b", provider="claude_code"),
        ]) == 1
        assert TimelineEvent.objects.get(session_id="sub").project_id == "a"
    assert event("sub", "b").project_id == "a"
    assert not TimelineEvent.objects.exclude(project_id="a").exists()
