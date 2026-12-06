"""The revision guard of a compute apply runs the statement Django would run.

``BaseSessionCompute.guard_compute_revision`` takes up to five observed values, and each set of
given values has its own filters. The guard keeps one prepared statement per set
(``twicc.core.prepared_queries``): each must be the statement of the QuerySet, with the same
values, and give the same outcome.
"""

from itertools import combinations

import pytest
from django.db import connection
from django.db.models import F
from django.test.utils import CaptureQueriesContext

from twicc.core.models import Project, Session
from twicc.providers import compute_base
from twicc.providers.compute_base import BaseSessionCompute

pytestmark = pytest.mark.django_db

# Argument, lookup, stored value, in the order the guard filters.
OBSERVED = (
    ("observed_project_id", "project_id", "guard-project"),
    ("observed_last_offset", "last_offset__lte", 10),
    ("observed_incarnation", "storage_incarnation", "incarnation"),
    ("observed_epoch", "history_epoch", 2),
    ("observed_upper_line", "last_line__lte", 5),
)


@pytest.fixture
def session():
    project = Project.objects.create(id="guard-project", directory="/guard")
    return Session.objects.create(
        id="guarded", project=project, last_offset=10, last_line=5, history_epoch=2, storage_incarnation="incarnation",
    )


def guard(session_id, given):
    """Call the guard with ``given`` (by argument name); the offset is its one required observed value."""
    others = {name: value for name, value in given.items() if name != "observed_last_offset"}
    return BaseSessionCompute.guard_compute_revision(session_id, given.get("observed_last_offset"), **others)


def test_each_set_of_observed_values_runs_the_statement_of_the_queryset(session):
    for size in range(len(OBSERVED) + 1):
        for chosen in combinations(OBSERVED, size):
            # Every value current, then each one stale in turn.
            for stale in (None, *(name for name, _, _ in chosen)):
                given = {
                    name: value if name != stale else ("other" if isinstance(value, str) else value - 1)
                    for name, _, value in chosen
                }
                with CaptureQueriesContext(connection) as guarded:
                    outcome = guard(session.id, given)
                rows = Session.objects.filter(id=session.id)
                for name, lookup, _ in chosen:
                    rows = rows.filter(**{lookup: given[name]})
                with CaptureQueriesContext(connection) as expected:
                    updated = rows.update(last_offset=F("last_offset"))
                assert guarded[0]["sql"] == expected[0]["sql"]
                assert outcome == ("ok" if stale is None else "superseded")
                assert bool(updated) == (stale is None)
                # A refused guard reads once more, to tell a stale session from a missing one.
                assert len(guarded) == (1 if stale is None else 2)
    assert len(compute_base._REVISION_GUARDS) == 2 ** len(OBSERVED)


def test_missing_session_and_values_of_another_type(session):
    assert guard("absent", {"observed_last_offset": 10}) == "missing"
    # A value of another type than its field's is compared by the QuerySet, as before.
    assert guard(session.id, {"observed_last_offset": 10.0}) == "ok"
    assert guard(session.id, {"observed_last_offset": 9.5}) == "superseded"
    assert guard(session.id, {"observed_last_offset": 10, "observed_epoch": "2"}) == "ok"


@pytest.mark.parametrize(
    "given",
    [
        {"observed_last_offset": 2**63},
        {"observed_last_offset": -1},
        {"observed_last_offset": 10, "observed_epoch": 2**63},
        {"observed_last_offset": 10, "observed_upper_line": -1},
    ],
)
def test_an_integer_out_of_its_field_range_gets_the_statements_of_the_queryset(session, given):
    # Django drops (``<=`` a value above any stored one) or empties (a negative value) such a
    # comparison: SQLite could not even take a value from 2**63 on.
    rows = Session.objects.filter(id=session.id)
    for name, lookup, _ in OBSERVED:
        if name in given:
            rows = rows.filter(**{lookup: given[name]})
    with CaptureQueriesContext(connection) as expected:
        updated = rows.update(last_offset=F("last_offset"))
    with CaptureQueriesContext(connection) as guarded:
        outcome = guard(session.id, given)
    assert outcome == ("ok" if updated else "superseded")
    # The same statements, then the read that tells a stale session from a missing one.
    assert [query["sql"] for query in guarded.captured_queries[: len(expected)]] == [
        query["sql"] for query in expected.captured_queries
    ]
    assert len(guarded) == len(expected) + (0 if updated else 1)
