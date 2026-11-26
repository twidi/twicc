"""Migration 0183: schema-1 ``AsyncQuestionState`` rows become schema-2 rows (design §5.12, §5.2).

The legacy states here are hand-built with the real schema-1 shapes (``send:`` facts as
``prepare_question_send`` wrote them, ``user:`` facts as the source extraction wrote them, journal facts).
No real data is stored in the repo.
"""

import importlib
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.db import connection, migrations
from django.db.migrations.loader import MigrationLoader
from django.test.utils import CaptureQueriesContext

from twicc.core.enums import Provider
from twicc.core.models import AsyncQuestionState, Project, Session
from twicc.providers.codex.question_rules import snapshot_of

from tests.async_question_helpers import table_count

MIGRATION = importlib.import_module("twicc.core.migrations.0183_async_question_state_schema2")

T0 = datetime(2026, 10, 5, 9, 0, tzinfo=UTC)
QUESTIONS = [{"index": 0, "title": "Keep the menu?", "options": ["Yes", "No"]}]


def at(line: float) -> str:
    """The source time of ``line``: line order and time order agree."""
    return (T0 + timedelta(seconds=line)).isoformat()


# -- Legacy (schema-1) facts ---------------------------------------------------------------------


def question(item_id: str, *, line: int, turn_id: str = "t1") -> list[dict]:
    return [
        {
            "key": f"question:{item_id}",
            "kind": "question",
            "at": at(line),
            "turn_id": turn_id,
            "item_id": item_id,
            "line": line,
            "data": {"source": "jsonl", "questions": deepcopy(QUESTIONS)},
        }
    ]


def human_line(line: int, *, origin: str = "human", client_id: str | None = None) -> list[dict]:
    item_id = f"u{line}"
    data = {"source": "jsonl", "origin": origin, "status": "accepted", "source_item_id": item_id}
    if origin == "internal":
        data["internal_successor"] = True
    if client_id is not None:
        data["client_message_id"] = client_id
    return [
        {
            "key": f"user:{item_id}",
            "kind": "user_submission",
            "at": at(line),
            "turn_id": "t1",
            "item_id": item_id,
            "line": line,
            "data": data,
        }
    ]


def send(
    request_id: str,
    *,
    status: str = "accepted",
    batch_ids=(),
    excluded=(),
    linked_line: int | None = None,
    records: bool = False,
    origin: str = "human",
    text: str = "answer",
    target_turn_id: str | None = None,
    delivery_route: str | None = None,
    client_id: str | None = None,
    retired: bool = False,
) -> list[dict]:
    """A ``send:`` fact as ``prepare_question_send`` / ``accept_question_send`` stored it, plus its linked line.

    ``status="not_admitted"`` is the fence of ``retire_unadmitted_question_sends``: ``rejected`` plus the flag.
    """
    client_id = f"cid-{request_id}" if client_id is None else client_id
    sent_at = at(linked_line - 0.5 if linked_line is not None else 11)
    boundary = {"at": sent_at, "line": None, "batch_ids": list(batch_ids), "excluded_batch_ids": list(excluded)}
    if retired:
        boundary |= {"settled_turn_ids": ["t0", "t1"], "group_ids": ["g1"]}
    data = {
        "request_id": request_id,
        "origin": origin,
        "origin_source": "live",
        "boundary": boundary,
        "status": "rejected" if status == "not_admitted" else status,
        "client_message_id": client_id,
        "source_item_id": f"u{linked_line}" if linked_line is not None else None,
        "target_turn_id": target_turn_id,
        "delivery_route": delivery_route,
        "text": text,
    }
    if status == "not_admitted":
        data["not_admitted"] = True
    if records:
        data["answer_records"] = [{"item_id": batch_ids[0], "question_index": 0, "answer": "Yes", "at": sent_at}]
        data["typed_text"] = "typed"
    facts = [
        {
            "key": f"send:{request_id}",
            "kind": "user_submission",
            "at": sent_at,
            "turn_id": None,
            "item_id": None,
            "line": None,
            "data": data,
        }
    ]
    if linked_line is not None:
        facts += human_line(linked_line, origin=origin, client_id=client_id)
    return facts


def agent_send(request_id: str, **kwargs) -> list[dict]:
    return send(request_id, origin="agent", **kwargs)


def dismiss(request_id: str, item_id: str, *, line: float) -> list[dict]:
    return [
        {
            "key": f"dismiss:{request_id}",
            "kind": "dismiss",
            "at": at(line),
            "turn_id": None,
            "item_id": None,
            "line": None,
            "data": {"request_id": request_id, "batch_ids": [item_id]},
        }
    ]


def journal(turn_id: str, *, start: int, end: int) -> list[dict]:
    """The journal facts of one turn: start, owner, decision, return, end (real shapes)."""
    group = f"g-{turn_id}"
    return [
        {
            "key": f"history:turn_start:{turn_id}::{at(start)}",
            "kind": "history_context",
            "at": at(start),
            "turn_id": turn_id,
            "item_id": None,
            "line": start,
            "data": {"source": "jsonl", "event": "turn_start"},
        },
        {
            "key": f"owner:{group}",
            "kind": "live_owner",
            "at": at(start + 0.1),
            "turn_id": turn_id,
            "item_id": None,
            "line": None,
            "data": {"group_id": group, "root_turn_id": turn_id, "state": "pending"},
        },
        {
            "key": f"decision:{turn_id}",
            "kind": "settlement_decision",
            "at": at(start + 0.2),
            "turn_id": turn_id,
            "item_id": None,
            "line": None,
            "data": {"group_id": group, "turn_id": turn_id, "decision": "return", "successor_turn_id": None},
        },
        {
            "key": f"return:{group}",
            "kind": "control_return",
            "at": at(end - 0.1),
            "turn_id": turn_id,
            "item_id": None,
            "line": None,
            "data": {"group_id": group, "turn_ids": [turn_id], "outcome": "completed"},
        },
        {
            "key": f"end:{turn_id}",
            "kind": "turn_end",
            "at": at(end),
            "turn_id": turn_id,
            "item_id": None,
            "line": end,
            "data": {"source": "jsonl"},
        },
    ]


def legacy_state(*groups: list[dict], revision: int = 7, batches: dict | None = None) -> dict:
    facts = {fact["key"]: fact for group in groups for fact in group}
    return {"schema": 1, "revision": revision, "facts": facts, "batches": batches or {}}


def stored_batch(item_id: str, *, line: int, status: str, resolved: str | None, turn_id: str = "t1") -> dict:
    """A batch as the schema-1 reducer stored it."""
    return {
        "item_id": item_id,
        "turn_id": turn_id,
        "at": at(line),
        "line": line,
        "questions": deepcopy(QUESTIONS),
        "status": status,
        "resolved_request_id": resolved,
    }


def ready_shape(item_id: str, *, line: int, turn_id: str = "t1") -> dict:
    return {
        "item_id": item_id,
        "turn_id": turn_id,
        "at": at(line),
        "line": line,
        "status": "ready",
        "questions": deepcopy(QUESTIONS),
    }


def legacy_projection(batches: dict) -> dict:
    """Today's ``_snapshot`` mapping (``core/services/async_questions.py:63-75`` at ``6a060e357``).

    Today's reads reproject a stored ``collecting`` batch as ``ready`` (``reduce_question_state(stored, [])``
    before ``_snapshot``), so a batch that is neither sent nor dismissed maps to a ready batch.
    """
    ready, resolutions = [], {}
    for item_id, batch in batches.items():
        if batch["status"] in {"sent", "dismissed"}:
            resolutions[item_id] = {"status": batch["status"], "request_id": batch["resolved_request_id"]}
        else:
            ready.append({key: value for key, value in batch.items() if key != "resolved_request_id"} | {"status": "ready"})
    return {"batches": ready, "resolutions": resolutions}


USER_FACT = human_line(5)[0]

SCHEMA2 = {
    "schema": 2,
    "revision": 3,
    "batches": {"q1": {"item_id": "q1", "status": "sent", "request_id": "r1"}},
    "sends": {},
    "legacy_origins": {},
}

REAL_SHAPE_CASES = [
    pytest.param(
        legacy_state(
            journal("t1", start=2, end=20),
            human_line(3),
            question("q1", line=10),
            send("r1", batch_ids=["q1"], linked_line=30, client_id="r1", retired=True),
            journal("t2", start=29, end=40),
            batches={"q1": stored_batch("q1", line=10, status="sent", resolved="r1")},
        ),
        {"batches": [], "resolutions": {"q1": {"status": "sent", "request_id": "r1"}}},
        id="send-with-retired-boundary-keys-and-journal",
    ),
    pytest.param(
        legacy_state(
            journal("t1", start=2, end=12),
            question("q1", line=10),
            dismiss("d1", "q1", line=15),
            journal("t2", start=18, end=22),
            question("q2", line=20, turn_id="t2"),
            agent_send("r2", linked_line=25, client_id="r2"),
            batches={
                "q1": stored_batch("q1", line=10, status="dismissed", resolved="d1"),
                "q2": stored_batch("q2", line=20, status="ready", resolved=None, turn_id="t2"),
            },
        ),
        {
            "batches": [ready_shape("q2", line=20, turn_id="t2")],
            "resolutions": {"q1": {"status": "dismissed", "request_id": "d1"}},
        },
        id="dismissal-and-a-later-ready-batch",
    ),
    pytest.param(
        legacy_state(
            journal("t1", start=2, end=12),
            human_line(4),
            question("q1", line=10),
            batches={"q1": stored_batch("q1", line=10, status="collecting", resolved=None)},
        ),
        {"batches": [ready_shape("q1", line=10)], "resolutions": {}},
        id="collecting-batch",
    ),
    pytest.param(
        legacy_state(
            journal("t1", start=2, end=18),
            question("q1", line=10),
            human_line(12, origin="internal"),
            human_line(14, origin="agent"),
            human_line(16),
            question("q2", line=20),
            send("r2", batch_ids=["q2"], linked_line=22, client_id="r2"),
            batches={
                "q1": stored_batch("q1", line=10, status="sent", resolved=None),
                "q2": stored_batch("q2", line=20, status="sent", resolved="r2"),
            },
        ),
        {
            "batches": [],
            "resolutions": {"q1": {"status": "sent", "request_id": None}, "q2": {"status": "sent", "request_id": "r2"}},
        },
        id="plain-line-resolves-internal-and-agent-lines-do-not",
    ),
]


# -- Conversion ----------------------------------------------------------------------------------


def test_rows_without_batches_are_deleted():
    assert MIGRATION.convert_legacy_state({"schema": 1, "revision": 9, "facts": {"user:u": USER_FACT}, "batches": {}}) is None


def test_resolved_batches_become_tombstones_with_same_request_id():
    legacy = legacy_state(question("q1", line=10), send("r1", status="accepted", batch_ids=["q1"], linked_line=12))
    assert MIGRATION.convert_legacy_state(legacy)["batches"]["q1"] == {"item_id": "q1", "status": "sent", "request_id": "r1"}


def test_converted_state_has_the_schema_2_keys_and_keeps_the_revision():
    legacy = legacy_state(question("q1", line=10), send("r1", batch_ids=["q1"], linked_line=12), revision=8690)
    converted = MIGRATION.convert_legacy_state(legacy)
    assert converted == {
        "schema": 2,
        "revision": 8690,
        "batches": {"q1": {"item_id": "q1", "status": "sent", "request_id": "r1"}},
        "sends": {},
        "legacy_origins": {},
    }


def test_conversion_leaves_the_legacy_state_unchanged():
    legacy = legacy_state(
        question("q1", line=10), question("q2", line=20), send("r1", batch_ids=["q1"], excluded=["q2"], linked_line=30)
    )
    before = deepcopy(legacy)
    MIGRATION.convert_legacy_state(legacy)
    assert legacy == before


@pytest.mark.parametrize("legacy,expected", REAL_SHAPE_CASES)
def test_snapshot_parity_with_schema_1(legacy, expected):
    assert legacy_projection(legacy["batches"]) == expected
    new = snapshot_of(MIGRATION.convert_legacy_state(legacy), widget_enabled=True, item_ids=expected["resolutions"])
    assert (new["batches"], new["resolutions"]) == (expected["batches"], expected["resolutions"])


@pytest.mark.parametrize("legacy,expected", REAL_SHAPE_CASES)
def test_replay_matches_the_stored_schema_1_batches(legacy, expected):
    """The frozen fold gives the batches today's reducer stored (``collecting`` reads back as ``ready``)."""
    replayed = MIGRATION._replay(*_replay_inputs(legacy))
    stored = {
        item_id: batch | {"status": "ready"} if batch["status"] == "collecting" else batch
        for item_id, batch in legacy["batches"].items()
    }
    assert replayed == stored


def _replay_inputs(legacy: dict) -> tuple[list[dict], list[dict]]:
    facts = dict(legacy["facts"])
    submissions = MIGRATION._submissions(facts)
    return MIGRATION._ordered(list(facts.values())), submissions


def test_linked_legacy_send_with_batch_ids_and_no_records_is_dropped():
    legacy = legacy_state(question("q1", line=10), send("r1", status="accepted", batch_ids=["q1"], linked_line=12))
    assert MIGRATION.convert_legacy_state(legacy)["sends"] == {}


def test_unlinked_prepared_send_is_kept_without_text_and_routes():
    legacy = legacy_state(
        question("q1", line=10),
        send("r1", status="prepared", batch_ids=["q1"], text="x", target_turn_id="t", delivery_route="steer"),
    )
    kept = MIGRATION.convert_legacy_state(legacy)["sends"]["r1"]
    assert set(kept) == {"request_id", "client_message_id", "boundary", "status", "published"}
    assert kept["status"] == "prepared" and kept["published"] is True and kept["client_message_id"] == "cid-r1"


def test_unlinked_send_with_records_is_kept_unpublished():
    legacy = legacy_state(question("q1", line=10), send("r1", status="accepted", batch_ids=["q1"], records=True))
    converted = MIGRATION.convert_legacy_state(legacy)
    assert converted["batches"]["q1"] == {"item_id": "q1", "status": "sent", "request_id": "r1"}
    kept = converted["sends"]["r1"]
    assert set(kept) == {"request_id", "client_message_id", "boundary", "status", "answer_records", "typed_text"}
    assert kept["answer_records"] == legacy["facts"]["send:r1"]["data"]["answer_records"]
    assert kept["typed_text"] == "typed"


def test_linked_send_with_records_is_published_and_dropped():
    legacy = legacy_state(question("q1", line=10), send("r1", batch_ids=["q1"], records=True, linked_line=12))
    assert MIGRATION.convert_legacy_state(legacy)["sends"] == {}


def test_linked_send_excluding_a_ready_batch_is_kept_without_retired_boundary_keys():
    legacy = legacy_state(
        question("q1", line=10),
        question("q2", line=20),
        send("r1", batch_ids=["q1"], excluded=["q2"], linked_line=30, retired=True),
    )
    converted = MIGRATION.convert_legacy_state(legacy)
    assert converted["batches"]["q2"]["status"] == "ready"
    assert converted["sends"]["r1"] == {
        "request_id": "r1",
        "client_message_id": "cid-r1",
        "boundary": {"at": at(29.5), "line": None, "batch_ids": ["q1"], "excluded_batch_ids": ["q2"]},
        "status": "accepted",
        "published": True,
    }


def test_linked_send_with_records_kept_for_its_exclusions_keeps_no_records():
    legacy = legacy_state(
        question("q1", line=10),
        question("q2", line=20),
        send("r1", batch_ids=["q1"], excluded=["q2"], records=True, linked_line=30),
    )
    kept = MIGRATION.convert_legacy_state(legacy)["sends"]["r1"]
    assert set(kept) == {"request_id", "client_message_id", "boundary", "status", "published"}
    assert kept["published"] is True


def test_unlinked_uncertain_send_is_kept():
    legacy = legacy_state(question("q1", line=10), send("r1", status="uncertain", batch_ids=["q1"]))
    converted = MIGRATION.convert_legacy_state(legacy)
    assert converted["batches"]["q1"]["status"] == "ready"
    assert converted["sends"]["r1"] == {
        "request_id": "r1",
        "client_message_id": "cid-r1",
        "boundary": {"at": at(11), "line": None, "batch_ids": ["q1"], "excluded_batch_ids": []},
        "status": "uncertain",
        "published": True,
    }


def test_send_without_batch_ids_or_records_is_dropped():
    legacy = legacy_state(question("q1", line=10), send("r1", status="prepared"))
    assert MIGRATION.convert_legacy_state(legacy)["sends"] == {}


@pytest.mark.parametrize("status", ["rejected", "not_admitted"])
def test_rejected_and_fenced_sends_are_dropped_and_not_also_sent(status):
    legacy = legacy_state(question("q1", line=10), human_line(12), send("r1", status=status, batch_ids=["q1"], records=True))
    converted = MIGRATION.convert_legacy_state(legacy)
    assert converted["sends"] == {} and "also_sent" not in converted["batches"]["q1"]


def test_accepted_send_of_an_already_resolved_batch_is_also_sent():
    legacy = legacy_state(
        question("q1", line=10),
        send("r1", batch_ids=["q1"], linked_line=12),
        send("r2", batch_ids=["q1"], linked_line=14),
    )
    assert MIGRATION.convert_legacy_state(legacy)["batches"]["q1"] == {
        "item_id": "q1",
        "status": "sent",
        "request_id": "r1",
        "also_sent": ["r2"],
    }


def test_accepted_send_of_a_dismissed_batch_is_also_sent():
    legacy = legacy_state(question("q1", line=10), dismiss("d1", "q1", line=11), send("r1", batch_ids=["q1"], linked_line=12))
    assert MIGRATION.convert_legacy_state(legacy)["batches"]["q1"] == {
        "item_id": "q1",
        "status": "dismissed",
        "request_id": "d1",
        "also_sent": ["r1"],
    }


def test_also_sent_skips_a_ready_batch_and_the_resolving_send():
    # Exclusion wins over selection (``_eligible``): q2 stays ready although r1 selects it.
    legacy = legacy_state(
        question("q1", line=10), question("q2", line=20), send("r1", batch_ids=["q1", "q2"], excluded=["q2"], linked_line=30)
    )
    converted = MIGRATION.convert_legacy_state(legacy)
    assert converted["batches"]["q1"] == {"item_id": "q1", "status": "sent", "request_id": "r1"}
    assert converted["batches"]["q2"]["status"] == "ready" and "also_sent" not in converted["batches"]["q2"]


def test_unlinked_agent_send_is_not_kept_as_structured():
    legacy = legacy_state(question("q1", line=10), agent_send("r4", status="prepared", batch_ids=["q1"], linked_line=None))
    converted = MIGRATION.convert_legacy_state(legacy)
    assert converted["sends"] == {} and converted["legacy_origins"] == {"cid-r4": "agent"}


def test_legacy_origins_after_a_ready_batch_and_unlinked():
    legacy = legacy_state(
        question("q1", line=10),
        agent_send("r2", linked_line=12),
        agent_send("r1", linked_line=8),
        agent_send("r3", linked_line=None),
    )
    assert MIGRATION.convert_legacy_state(legacy)["legacy_origins"] == {"cid-r2": "agent", "cid-r3": "agent"}


def test_legacy_origins_keep_internal_sends_and_skip_rejected_ones():
    legacy = legacy_state(
        question("q1", line=10),
        send("r1", origin="internal", status="uncertain"),
        agent_send("r2", status="rejected"),
    )
    assert MIGRATION.convert_legacy_state(legacy)["legacy_origins"] == {"cid-r1": "internal"}


LEGACY_ORIGIN_CASES = [
    legacy_state(question("q1", line=10), send("r1", batch_ids=["q1"], linked_line=12), agent_send("r2")),
    legacy_state(question("q1", line=10), dismiss("d1", "q1", line=11), agent_send("r2", linked_line=20)),
    legacy_state(question("q1", line=10), agent_send("r2")),
    *(case.values[0] for case in REAL_SHAPE_CASES),
]


@pytest.mark.parametrize("legacy", LEGACY_ORIGIN_CASES)
def test_legacy_origins_exist_only_with_a_ready_batch(legacy):
    converted = MIGRATION.convert_legacy_state(legacy)
    ready = [batch for batch in converted["batches"].values() if batch["status"] == "ready"]
    assert not converted["legacy_origins"] or ready


def test_resolved_session_drops_unlinked_non_human_sends():
    legacy = legacy_state(question("q1", line=10), send("r1", batch_ids=["q1"], linked_line=12), agent_send("r2"))
    assert MIGRATION.convert_legacy_state(legacy)["legacy_origins"] == {}


def test_schema_2_is_left_unchanged():
    assert MIGRATION.convert_legacy_state(SCHEMA2) is SCHEMA2


def test_migration_does_not_import_twicc():
    source = Path(MIGRATION.__file__).read_text()
    assert "from twicc" not in source and "import twicc" not in source


# -- forwards ------------------------------------------------------------------------------------


def _row(session_id: str, state: dict) -> AsyncQuestionState:
    project = Project.objects.get_or_create(id="migration-project", defaults={"directory": "/tmp"})[0]
    session = Session.objects.create(id=session_id, project=project, provider=Provider.CODEX, file_path=f"{session_id}.jsonl")
    return AsyncQuestionState.objects.create(session=session, state=state)


@pytest.mark.django_db
def test_forwards_converts_deletes_and_leaves_schema_2_rows():
    question_row = _row("with-question", legacy_state(question("q1", line=10), send("r1", batch_ids=["q1"], linked_line=12)))
    empty_row = _row("without-question", {"schema": 1, "revision": 9, "facts": {"user:u5": USER_FACT}, "batches": {}})
    schema2_row = _row("schema-2", deepcopy(SCHEMA2))
    apps = _historical_apps()

    MIGRATION.forwards(apps, SimpleNamespace(connection=connection))

    assert not AsyncQuestionState.objects.filter(id=empty_row.id).exists()
    question_row.refresh_from_db()
    assert question_row.state == {
        "schema": 2,
        "revision": 7,
        "batches": {"q1": {"item_id": "q1", "status": "sent", "request_id": "r1"}},
        "sends": {},
        "legacy_origins": {},
    }
    schema2_row.refresh_from_db()
    assert schema2_row.state == SCHEMA2
    # A second run changes nothing: every row is already schema 2.
    MIGRATION.forwards(apps, SimpleNamespace(connection=connection))
    assert set(AsyncQuestionState.objects.values_list("id", flat=True)) == {question_row.id, schema2_row.id}


def _historical_apps():
    return MigrationLoader(connection).project_state([("core", "0182_session_daily_created_index")]).apps


@pytest.mark.django_db
def test_forwards_writes_nothing_for_a_schema_2_row():
    row = _row("schema-2", deepcopy(SCHEMA2))
    apps = _historical_apps()
    with CaptureQueriesContext(connection) as ctx:
        MIGRATION.forwards(apps, SimpleNamespace(connection=connection))
    assert table_count(ctx, "UPDATE", "core_asyncquestionstate") == 0
    assert table_count(ctx, "DELETE", "core_asyncquestionstate") == 0
    row.refresh_from_db()
    assert row.state == SCHEMA2


@pytest.mark.django_db
def test_forwards_keeps_an_open_structured_send():
    row = _row("open-send", legacy_state(question("q1", line=10), send("r1", status="prepared", batch_ids=["q1"])))
    MIGRATION.forwards(_historical_apps(), SimpleNamespace(connection=connection))
    row.refresh_from_db()
    assert row.state["schema"] == 2
    assert row.state["batches"]["q1"]["status"] == "ready"
    assert row.state["sends"] == {
        "r1": {
            "request_id": "r1",
            "client_message_id": "cid-r1",
            "boundary": {"at": at(11), "line": None, "batch_ids": ["q1"], "excluded_batch_ids": []},
            "status": "prepared",
            "published": True,
        }
    }


def test_migration_depends_on_0182_and_has_a_noop_reverse():
    migration = MIGRATION.Migration("0183_async_question_state_schema2", "core")
    assert migration.dependencies == [("core", "0182_session_daily_created_index")]
    (operation,) = migration.operations
    assert operation.code is MIGRATION.forwards and operation.reverse_code is migrations.RunPython.noop
