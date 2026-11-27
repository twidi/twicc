"""The turn trigger kind: its family, its views and its payload (spec 2026-11-27-timeline-turn-triggers §5, §7)."""

from twicc.core.models import TimelineKind
from twicc.core.services.timeline_filters import _WITHOUT_TURNS_EXCLUDED, FAMILIES, view_kinds
from twicc.core.timeline import PAYLOAD_TYPES, TurnTriggerData, validate_data


def test_trigger_kind_is_in_the_triggers_family():
    assert FAMILIES["triggers"] == (TimelineKind.TURN_TRIGGER_RECEIVED,)


def test_messages_view_holds_triggers_and_activity_keeps_them():
    assert TimelineKind.TURN_TRIGGER_RECEIVED in view_kinds("messages")
    assert TimelineKind.TURN_TRIGGER_RECEIVED not in _WITHOUT_TURNS_EXCLUDED


def test_trigger_payload_type():
    assert PAYLOAD_TYPES[TimelineKind.TURN_TRIGGER_RECEIVED] is TurnTriggerData


def test_trigger_payload_drops_absent_fields():
    data = validate_data(TimelineKind.TURN_TRIGGER_RECEIVED, {"source": "cron", "text": "x"})
    assert data == {"source": "cron", "text": "x"}
    # Only None is absent: a zero or an empty value is kept.
    data = validate_data(
        TimelineKind.TURN_TRIGGER_RECEIVED, {"source": "attachments_only", "attachment_count": 0, "source_refs": []},
    )
    assert data == {"source": "attachments_only", "attachment_count": 0, "source_refs": []}
