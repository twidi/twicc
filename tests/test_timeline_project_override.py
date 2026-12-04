import pytest

from twicc.core.models import Project, Session, TimelineEvent, TimelineKind
from twicc.core.services.session_timeline import (
    EventSpec,
    clear_session_project_overrides,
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
