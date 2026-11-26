"""``record_event_sync_outcome`` tells a created, a found (dedupe) and a failed write apart (design test 18)."""

import pytest
from django.db import transaction
from django.db.models.query import QuerySet

from twicc.core.models import TimelineActor, TimelineEvent, TimelineKind
from twicc.core.services import session_timeline, timeline_signal
from twicc.core.services.session_timeline import record_event_sync, record_event_sync_outcome

KIND = TimelineKind.SESSION_CREATED
ARGS = {"session_id": "s1", "actor": TimelineActor.SYSTEM, "dedupe_key": "x1", "data": {"origin": "sync"}}


def boom(*args, **kwargs):
    raise ValueError("boom")


@pytest.fixture
def pokes(monkeypatch):
    calls = []
    monkeypatch.setattr(timeline_signal, "poke_on_commit", lambda **kwargs: calls.append(kwargs))
    return calls


@pytest.mark.django_db(transaction=True)
def test_record_event_sync_outcome_reports_created_found_failed(monkeypatch, pokes):
    created = record_event_sync_outcome(KIND, **ARGS)
    assert created.outcome == "created" and created.event is not None
    assert pokes == [{}]
    found = record_event_sync_outcome(KIND, **ARGS)
    assert found.outcome == "found" and found.event is None
    monkeypatch.setattr(session_timeline, "validate_data", boom)
    failed = record_event_sync_outcome(KIND, **{**ARGS, "dedupe_key": "x2"})
    assert failed.outcome == "failed" and failed.event is None
    assert pokes == [{}]  # only the real insert requested the signal
    assert TimelineEvent.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_dedupe_race_on_the_unique_index_reports_found(monkeypatch, pokes):
    assert record_event_sync_outcome(KIND, **ARGS).outcome == "created"
    # The pre-check misses the row (a concurrent writer): the unique index rejects the insert.
    real_exists, calls = QuerySet.exists, []

    def first_misses(self):
        calls.append(1)
        return False if len(calls) == 1 else real_exists(self)

    monkeypatch.setattr(QuerySet, "exists", first_misses)
    write = record_event_sync_outcome(KIND, **ARGS)
    assert write == session_timeline.EventWrite(None, "found")
    assert len(calls) == 2  # the pre-check, then the check of the collided row
    assert len(pokes) == 1 and TimelineEvent.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_outer_transaction_stays_usable_after_a_dedupe_or_failed_insert(monkeypatch, pokes):
    """A rejected insert inside a caller's transaction rolls back to its savepoint, not the whole block."""
    real_exists, calls = QuerySet.exists, []

    def first_misses(self):
        calls.append(1)
        return False if len(calls) == 2 else real_exists(self)

    with transaction.atomic():
        assert record_event_sync_outcome(KIND, **ARGS).outcome == "created"
        # The pre-check misses the row: the unique index rejects the insert (a dedupe IntegrityError).
        monkeypatch.setattr(QuerySet, "exists", first_misses)
        assert record_event_sync_outcome(KIND, **ARGS) == session_timeline.EventWrite(None, "found")
        monkeypatch.setattr(QuerySet, "exists", real_exists)
        # precision=None violates NOT NULL: an IntegrityError that is not a dedupe.
        failed = record_event_sync_outcome(KIND, **{**ARGS, "dedupe_key": "x3"}, precision=None)
        assert failed == session_timeline.EventWrite(None, "failed")
        # The outer transaction still accepts writes, and keeps the first one.
        assert record_event_sync_outcome(KIND, **{**ARGS, "dedupe_key": "x2"}).outcome == "created"
    assert TimelineEvent.objects.count() == 2


@pytest.mark.django_db(transaction=True)
def test_integrity_error_not_caused_by_the_dedupe_key_reports_failed(pokes):
    # precision=None violates NOT NULL: an IntegrityError while no row holds the key.
    write = record_event_sync_outcome(KIND, **ARGS, precision=None)
    assert write == session_timeline.EventWrite(None, "failed")
    assert pokes == [] and TimelineEvent.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_final_message_resolution_maps_its_result(monkeypatch):
    resolution = {"state": "none", "storage_incarnation": 1, "history_epoch": 1}
    args = {"session_id": "s1", "actor": "agent", "dedupe_key": "x1", "final_message_resolution": resolution}
    # A kind that is not a turn ending never resolves.
    assert record_event_sync_outcome(TimelineKind.TURN_STARTED, **args).outcome == "failed"
    ending = TimelineEvent(kind=TimelineKind.TURN_ENDED)
    monkeypatch.setattr(session_timeline, "_resolve_final_message", lambda *a, **k: ending)
    assert record_event_sync_outcome(TimelineKind.TURN_ENDED, **args) == session_timeline.EventWrite(ending, "found")
    monkeypatch.setattr(session_timeline, "_resolve_final_message", boom)
    assert record_event_sync_outcome(TimelineKind.TURN_ENDED, **args).outcome == "failed"


@pytest.mark.django_db(transaction=True)
def test_record_event_sync_keeps_its_contract(monkeypatch):
    event = record_event_sync(KIND, **ARGS)
    assert isinstance(event, TimelineEvent) and event.pk is not None
    assert record_event_sync(KIND, **ARGS) is None
    monkeypatch.setattr(session_timeline, "validate_data", boom)
    assert record_event_sync(KIND, **{**ARGS, "dedupe_key": "x2"}) is None
