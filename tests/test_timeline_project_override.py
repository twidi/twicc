from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import IntegrityError, transaction

from twicc.core.models import Project, Session, TimelineEvent, TimelineKind
from twicc.core.services.session_timeline import (
    EventSpec,
    _current_project_overrides,
    clear_session_project_overrides,
    committed_session_project,
    record_event_sync,
    record_events_bulk_sync,
    set_session_project_override,
)

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def projects():
    Project.objects.create(id="a")
    Project.objects.create(id="b")


def test_an_event_written_with_the_old_project_is_stored_with_the_new_one(projects):
    set_session_project_override(["s"], "b")

    record_event_sync(TimelineKind.HIDDEN_STARTED, session_id="s", project_id="a", provider="claude_code")

    assert TimelineEvent.objects.get(session_id="s").project_id == "b"


def test_other_sessions_keep_the_project_of_the_caller(projects):
    set_session_project_override(["s"], "b")

    record_event_sync(TimelineKind.HIDDEN_STARTED, session_id="t", project_id="a", provider="claude_code")

    assert TimelineEvent.objects.get(session_id="t").project_id == "a"


def test_a_later_override_replaces_the_first(projects):
    set_session_project_override(["s"], "b")
    set_session_project_override(["s"], "a")

    record_event_sync(TimelineKind.HIDDEN_STARTED, session_id="s", project_id="b", provider="claude_code")

    assert TimelineEvent.objects.get(session_id="s").project_id == "a"


@pytest.mark.parametrize("roll_back", [False, True])
def test_only_the_moving_connection_sees_the_project_before_commit(roll_back):
    def project():
        return _current_project_overrides().get("s", "a")

    with ThreadPoolExecutor(max_workers=1) as other:
        with transaction.atomic():
            set_session_project_override(["s"], "b")
            assert project() == "b"
            assert other.submit(project).result() == "a"
            assert committed_session_project("s", "a") == "a"
            transaction.set_rollback(roll_back)
        expected = "a" if roll_back else "b"
        assert project() == other.submit(project).result() == expected
        assert committed_session_project("s", "a") == expected


def test_rollback_to_an_outer_savepoint_restores_its_projects():
    with transaction.atomic():
        set_session_project_override(["s"], "b")
        outer = transaction.savepoint_create()
        set_session_project_override(["s"], "c")
        transaction.savepoint_create()
        set_session_project_override(["sub"], "c")
        transaction.savepoint_rollback(outer)
        assert _current_project_overrides().get("s") == "b"
        assert "sub" not in _current_project_overrides()
        set_session_project_override(["s"], "d")
        transaction.savepoint_rollback(outer)
        transaction.savepoint_commit(outer)
    assert committed_session_project("s", "a") == "b"
    assert committed_session_project("sub", "a") == "a"


def test_failed_commit_discards_the_move():
    with pytest.raises(IntegrityError), transaction.atomic():
        set_session_project_override(["s"], "b")
        # SQLite checks this foreign key at commit.
        Session.objects.create(id="s", project_id="missing", provider="codex")
    assert _current_project_overrides().get("s", "a") == "a"
    assert committed_session_project("s", "a") == "a"


def test_clear_restores_the_project_of_the_caller(projects):
    set_session_project_override(["s"], "b")
    clear_session_project_overrides()

    record_event_sync(TimelineKind.HIDDEN_STARTED, session_id="s", project_id="a", provider="claude_code")

    assert TimelineEvent.objects.get(session_id="s").project_id == "a"


def test_bulk_writes_apply_the_override_per_session(projects):
    set_session_project_override(iter(["s", "sub"]), "b")
    specs = [
        EventSpec(TimelineKind.HIDDEN_STARTED, session_id=session_id, project_id="a", provider="claude_code")
        for session_id in ("s", "sub", "t")
    ]

    assert record_events_bulk_sync(specs) == 3
    assert dict(TimelineEvent.objects.values_list("session_id", "project_id")) == {"s": "b", "sub": "b", "t": "a"}


@pytest.mark.parametrize("moving", [False, True])
def test_timeline_writes_do_not_inspect_commit_callbacks(projects, moving, django_assert_num_queries):
    class Callback:
        called = False

        @property
        def session_project_changes(self):
            pytest.fail("A timeline write inspected an unrelated commit callback")

        def __call__(self):
            self.called = True

    callback = Callback()
    with transaction.atomic():
        transaction.on_commit(callback)
        if moving:
            set_session_project_override(["s"], "b")
        # Each insert needs only its savepoint, the insert, and the release.
        with django_assert_num_queries(3):
            row = record_event_sync(TimelineKind.HIDDEN_STARTED, session_id="s", project_id="a", provider="codex")
        assert row.project_id == ("b" if moving else "a")
        with django_assert_num_queries(3):
            assert record_events_bulk_sync([
                EventSpec(TimelineKind.HIDDEN_STARTED, session_id="s", project_id="a", provider="codex"),
            ]) == 1
        assert not callback.called
    assert callback.called
    assert list(TimelineEvent.objects.values_list("project_id", flat=True)) == [row.project_id] * 2


def test_final_message_resolution_uses_the_new_project(projects):
    session = Session.objects.create(
        id="s", project_id="b", provider="codex", file_path="b/s.jsonl",
        storage_incarnation="source", history_epoch=0,
    )
    scope = {"storage_incarnation": "source", "history_epoch": 0}
    ending = record_event_sync(
        TimelineKind.TURN_ENDED, session_id=session.id, project_id="b", provider="codex",
        actor="agent", dedupe_key="ending", data={"final_message": {"state": "pending", **scope}},
    )
    assert ending is not None
    set_session_project_override(["s"], "b")

    resolved = record_event_sync(
        TimelineKind.TURN_ENDED, session_id=session.id, project_id="a", provider="codex",
        occurred_at=ending.occurred_at, dedupe_key="ending", final_message_resolution={"state": "none", **scope},
    )

    assert resolved is not None
    assert resolved.pk == ending.pk
    ending.refresh_from_db()
    assert ending.data["final_message"] == {"state": "none", **scope}
