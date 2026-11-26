"""The Codex compaction history repair: persisted state (design §6)."""

from datetime import UTC, datetime

import pytest

from twicc.content_maintenance_task import read_sweep_state, record_sweep_state
from twicc.core.content_storage.compaction_repair import (
    RepairState,
    read_repair_state,
    write_repair_done,
    write_repair_hint,
)
from twicc.core.models import ContentCompressionSweep

# ``immediate_content_transaction()`` refuses to run inside the plain ``django_db`` atomic wrapper.
pytestmark = pytest.mark.django_db(transaction=True)

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


@pytest.fixture
def sweep_row():
    return ContentCompressionSweep.objects.create(pk=1, completed_at=NOW)


def test_state_is_none_without_a_sweep_row():
    assert read_repair_state() is None


def test_hint_and_marker_round_trip(sweep_row):
    write_repair_hint("s-42", frozenset())
    assert read_repair_state() == RepairState("s-42", None)
    write_repair_done(NOW, frozenset())
    assert read_repair_state() == RepairState("s-42", NOW)


def test_record_sweep_state_keeps_the_repair_columns(sweep_row):
    write_repair_hint("s-42", frozenset())
    write_repair_done(NOW, frozenset())
    record_sweep_state(frozenset(), {}, False, frozenset())
    assert read_repair_state() == RepairState("s-42", NOW)


def test_repair_writes_keep_the_sweep_columns(sweep_row):
    before = read_sweep_state()
    write_repair_hint(None, frozenset())
    assert read_sweep_state() == before
