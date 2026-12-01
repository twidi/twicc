"""The fixed cost of a live slice: what every slice runs, whatever its size.

A one-line slice of a long-lived (certified) session paid about ten Django QuerySet compilations for
statements whose shape never changes, and some for statements that never ran (an empty ``__in``).
Those reads now run as prepared statements (``twicc.core.prepared_queries``) or not at all.

- The golden test replays real-shaped slices and compares, after each slice, short records of every
  durable effect (storage state, items, session, statistics queue, promotion wakeups). The records in
  ``tests/fixtures/live_slice_fixed_cost.json`` were recorded with the code before this change.
- The budget tests pin the statements, the QuerySet compilations and the subprocesses of a one-line
  slice of a certified root.
- The unit tests define the rules of the rewritten reads.

Regenerate the fixture after an intended change with ``TWICC_UPDATE_FIXTURES=1``.
"""

from __future__ import annotations

import os
import sys
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import orjson
import pytest
from django.db import connection, transaction
from django.db.models.sql.query import Query
from django.test.utils import CaptureQueriesContext

from twicc.core.content_storage.policy import CONTENT_STORAGE_VERSION
from twicc.core.enums import Provider
from twicc.core.models import (
    ContentDictionary, Project, Session, SessionItem, SessionItemContent, SessionType, StatisticsQueueEntry,
)
from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
from twicc.providers import db_writer
from twicc.providers.codex.compute import CodexSessionCompute
from twicc.providers.live_sync import LiveSyncLimits

from tests.codex_agent_run_fixtures import ALL_FIXTURES, PROJECT_ID, ROOT, T0
from tests.test_live_sync_session_reads import SliceReplay, certify, is_certified

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("frozen_now")]

FIXTURE = Path(__file__).parent / "fixtures" / "live_slice_fixed_cost.json"
CLAUDE_ROOT = "22222222-2222-4222-8222-222222222222"


# ---------------------------------------------------------------------------
# Claude lines
# ---------------------------------------------------------------------------


def claude(kind: str, seconds: int, uuid: str, parent: str | None, *, content, message_id: str | None = None,
           usage: dict | None = None, **extra) -> str:
    message = {"role": kind, "content": content}
    if message_id is not None:
        message.update(id=message_id, model="claude-opus-5-5")
    if usage is not None:
        message["usage"] = usage
    return orjson.dumps({
        "type": kind, "uuid": uuid, "parentUuid": parent, "sessionId": CLAUDE_ROOT,
        "timestamp": T0.replace(second=seconds).isoformat().replace("+00:00", "Z"),
        "message": message, **extra,
    }).decode()


def usage(tokens: int) -> dict:
    return {"input_tokens": tokens, "output_tokens": 10, "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0}


def claude_conversation() -> list[str]:
    """A user turn, one API message split over two lines (two slices), a tool round trip, a title."""
    return [
        claude("user", 1, "u1", None, content="hello"),
        claude("assistant", 2, "a1", "u1", content=[{"type": "text", "text": "let me look"}],
               message_id="msg_a", usage=usage(100)),
        claude("assistant", 3, "a2", "a1", content=[{"type": "tool_use", "id": "toolu_1", "name": "Bash",
                                                     "input": {"command": "true"}}],
               message_id="msg_a", usage=usage(100)),
        claude("user", 4, "u2", "a2", content=[{"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}]),
        claude("assistant", 5, "a3", "u2", content=[{"type": "text", "text": "done"}],
               message_id="msg_b", usage=usage(200)),
        orjson.dumps({"type": "custom-title", "customTitle": "Renamed", "sessionId": CLAUDE_ROOT}).decode(),
        claude("user", 7, "u3", "a3", content="thanks"),
        claude("assistant", 8, "a4", "u3", content=[{"type": "text", "text": "you are"}],
               message_id="msg_c", usage=usage(300)),
        claude("assistant", 9, "a5", "a4", content=[{"type": "text", "text": "welcome"}],
               message_id="msg_c", usage=usage(300)),
    ]


@pytest.fixture
def line_costs(monkeypatch):
    """A deterministic price: the test database has no model prices."""
    import twicc.pricing

    monkeypatch.setattr(twicc.pricing, "calculate_line_cost",
                        lambda provider, token_usage, model_id, line_date: Decimal("0.000123"))


# ---------------------------------------------------------------------------
# Golden equivalence
# ---------------------------------------------------------------------------


class RecordingReplay(SliceReplay):
    """A :class:`SliceReplay` whose records also hold the items, the session rows and the statistics queue."""

    def sync(self, session_id, lines=(), *, active=None):
        super().sync(session_id, lines, active=active)
        ids = sorted(self.paths)
        record = self.records[-1]
        record["items"] = [
            [sid, line, kind, None if cost is None else str(cost), context, head, tail, level, message_id]
            for sid, line, kind, cost, context, head, tail, level, message_id in SessionItem.objects.filter(
                session_id__in=ids,
            ).order_by("session_id", "line_num").values_list(
                "session_id", "line_num", "kind", "cost", "context_usage", "group_head", "group_tail",
                "display_level", "message_id",
            )
        ]
        record["sessions"] = [
            [sid, title, origin, count, None if cost is None else str(cost), context, last_line]
            for sid, title, origin, count, cost, context, last_line in Session.objects.filter(
                id__in=ids,
            ).order_by("id").values_list(
                "id", "title", "title_origin", "user_message_count", "self_cost", "context_usage", "last_line",
            )
        ]
        record["statistics"] = [
            [root, forced, keys] for root, forced, keys in StatisticsQueueEntry.objects.order_by("id").values_list(
                "root_session_id", "force_cost_session_ids", "daily_keys",
            )
        ]
        StatisticsQueueEntry.objects.all().delete()


def claude_certified_root(replay: RecordingReplay) -> None:
    """Claude root: certified after its first message, then one slice per line, the last two together."""
    replay.session(CLAUDE_ROOT, Provider.CLAUDE_CODE)
    lines = claude_conversation()
    replay.sync(CLAUDE_ROOT, lines[:2])
    certify(CLAUDE_ROOT)
    for line in lines[2:7]:
        replay.sync(CLAUDE_ROOT, [line])
    replay.sync(CLAUDE_ROOT, lines[7:])
    assert is_certified(CLAUDE_ROOT)


def codex_certified_root(replay: RecordingReplay) -> None:
    """Codex root and child: the root certified after five lines, then one slice per line."""
    fixture = ALL_FIXTURES["t20_sequence"]()
    replay.codex(fixture)
    lines = fixture.session(ROOT).lines
    replay.sync(ROOT, lines[:5])
    certify(ROOT)
    for line in lines[5:]:
        replay.sync(ROOT, [line])
    for fixture_session in fixture.sessions:
        if fixture_session.session_id != ROOT:
            for line in fixture_session.lines:
                replay.sync(fixture_session.session_id, [line])


SCENARIOS = {scenario.__name__: scenario for scenario in (claude_certified_root, codex_certified_root)}


@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_live_slices_match_golden_record(scenario, tmp_path, django_capture_on_commit_callbacks, monkeypatch,
                                         effects, line_costs):
    replay = RecordingReplay(tmp_path, monkeypatch, django_capture_on_commit_callbacks, effects)
    SCENARIOS[scenario](replay)
    rendered = orjson.loads(orjson.dumps(replay.records))
    if os.environ.get("TWICC_UPDATE_FIXTURES") == "1":
        stored = orjson.loads(FIXTURE.read_bytes()) if FIXTURE.is_file() else {}
        stored[scenario] = rendered
        FIXTURE.write_bytes(orjson.dumps(stored, option=orjson.OPT_INDENT_2 | orjson.OPT_SORT_KEYS) + b"\n")
    stored = orjson.loads(FIXTURE.read_bytes())
    assert scenario in stored, "missing scenario in the fixture: run this test once with TWICC_UPDATE_FIXTURES=1"
    expected = stored[scenario]
    assert len(rendered) == len(expected)
    for number, (got, want) in enumerate(zip(rendered, expected, strict=True), start=1):
        for key in sorted(want):
            assert got[key] == want[key], f"slice {number}: {key} changed"


# ---------------------------------------------------------------------------
# One-line slice budgets of a certified root
# ---------------------------------------------------------------------------


class SliceCost:
    """What one slice ran: statements, QuerySet compilations, subprocesses."""

    def __init__(self, monkeypatch):
        self.compilations = 0
        self.subprocesses = 0
        self.sites: list[str] = []
        original = Query.get_compiler

        def get_compiler(query, *args, **kwargs):
            self.compilations += 1
            frame = sys._getframe(1)
            while frame is not None and "/twicc/" not in frame.f_code.co_filename:
                frame = frame.f_back
            if frame is not None:
                self.sites.append(f"{Path(frame.f_code.co_filename).name}:{frame.f_lineno}")
            return original(query, *args, **kwargs)

        monkeypatch.setattr(Query, "get_compiler", get_compiler)
        self._counting = False
        sys.addaudithook(self._audit)

    def _audit(self, event, args):
        if self._counting and event == "subprocess.Popen":
            self.subprocesses += 1

    def run(self, call):
        self.compilations = self.subprocesses = 0
        self.sites.clear()
        self._counting = True
        try:
            with CaptureQueriesContext(connection) as queries:
                call()
        finally:
            self._counting = False
        return [query["sql"] for query in queries.captured_queries]


def certified_root_slices(provider: str, tmp_path: Path) -> tuple[list[str], Path, str, object]:
    """A certified root synced up to its last line, the lines left and its compute."""
    project, _ = Project.objects.get_or_create(id=PROJECT_ID)
    if provider == Provider.CLAUDE_CODE:
        session_id, lines, compute = CLAUDE_ROOT, claude_conversation(), ClaudeCodeSessionCompute()
        # Two lines of each kind ahead: the warm-up slices compile every prepared shape the measure uses.
        head, rest = lines[:7], lines[7:]
    else:
        fixture = ALL_FIXTURES["t20_sequence"]()
        session_id, lines, compute = ROOT, fixture.session(ROOT).lines, CodexSessionCompute()
        head, rest = lines[:-1], lines[-1:]
    path = tmp_path / f"{session_id}.jsonl"
    path.touch()
    Session.objects.create(id=session_id, project=project, provider=provider, file_path=str(path),
                           type=SessionType.SESSION)
    with path.open("a", encoding="utf-8") as handle:
        handle.writelines(f"{line}\n" for line in head[:2])
    compute.sync_session_slice(session_id, path, limits=LiveSyncLimits())
    certify(session_id)
    for line in head[2:]:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{line}\n")
        compute.sync_session_slice(session_id, path, limits=LiveSyncLimits())
    return rest, path, session_id, compute


# Exact counts of one one-line slice of a certified hot root. Pinned with ``==``. Before the prepared
# reads (HEAD, same test): Claude 31 statements and 14 compilations, Codex 25 statements and 11 compilations.
# What remains compiled: the two bulk inserts (content row, item row). A Claude line of an API message
# already seen in an earlier slice adds one indexed read (its usage was counted there).
SLICE_BUDGETS = {
    Provider.CLAUDE_CODE: (30, 5),
    Provider.CODEX: (24, 4),
}


@pytest.mark.parametrize("provider", [Provider.CLAUDE_CODE, Provider.CODEX])
def test_certified_root_one_line_slice_budget(provider, tmp_path, monkeypatch, line_costs):
    rest, path, session_id, compute = certified_root_slices(provider, tmp_path)
    assert is_certified(session_id)
    cost = SliceCost(monkeypatch)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{rest[0]}\n")
    # As in production: the watcher runs every slice under the writer lease.
    token = db_writer._db_write_lock_lease.set(db_writer._LockLease())
    try:
        statements = cost.run(lambda: compute.sync_session_slice(session_id, path, limits=LiveSyncLimits()))
    finally:
        db_writer._db_write_lock_lease.reset(token)
    assert SessionItem.objects.filter(session_id=session_id, line_num=sum(1 for _ in path.open())).exists()
    assert is_certified(session_id), "the slice carries the certificate to its final epoch"
    assert (len(statements), cost.compilations) == SLICE_BUDGETS[provider], (cost.sites, "\n".join(statements))
    assert cost.subprocesses == 0
    # The proof of the new content rows is one read, not a count and an existence check.
    assert not [sql for sql in statements if sql.startswith('SELECT COUNT(*)')]


# ---------------------------------------------------------------------------
# Rules of the rewritten reads
# ---------------------------------------------------------------------------


def content_row(name: str, *, codec: str = "plain", dictionary=None) -> int:
    return SessionItemContent.objects.create(
        sha256=sha256(name.encode()).digest(), payload=name.encode(), codec=codec, dictionary=dictionary,
        raw_size=len(name),
    ).id


def test_bound_references_plaintext_rules():
    from twicc.core.content_storage.ingestion import _bound_references_plaintext

    dictionary = ContentDictionary.objects.create(provider="test-provider", version=999, format="zstd",
                                                  sha256=sha256(b"dictionary").digest(), payload=b"d")
    plain = [content_row(f"plain-{index}") for index in range(130)]
    compressed = content_row("compressed", codec="zstd")
    with_dictionary = content_row("with-dictionary", dictionary=dictionary)
    missing = max(plain + [compressed, with_dictionary]) + 1000

    assert _bound_references_plaintext(set())
    assert _bound_references_plaintext({plain[0], plain[1]})
    # Two batches of ids (one longer than a cached prepared shape), all plain.
    assert _bound_references_plaintext(set(plain))
    assert _bound_references_plaintext(set(plain[:70]))
    # A missing required slot, a missing row, a compressed row, a row with a dictionary: not proven.
    assert not _bound_references_plaintext({plain[0], None})
    assert not _bound_references_plaintext({None})
    assert not _bound_references_plaintext({plain[0], missing})
    assert not _bound_references_plaintext({plain[0], compressed})
    assert not _bound_references_plaintext({plain[0], with_dictionary})
    assert not _bound_references_plaintext({*plain, compressed})


def certified_session(epoch: int, verified: int) -> Session:
    project, _ = Project.objects.get_or_create(id=PROJECT_ID)
    return Session.objects.create(
        id=f"certified-{epoch}-{verified}", project=project, provider=Provider.CODEX, type=SessionType.SESSION,
        file_path=f"/certified/{epoch}-{verified}.jsonl",
        storage_incarnation="incarnation-1", content_storage_version=CONTENT_STORAGE_VERSION,
        content_state_epoch=epoch, plaintext_verified_epoch=verified,
    )


def verified_epoch(session: Session) -> int | None:
    return Session.objects.values_list("plaintext_verified_epoch", flat=True).get(pk=session.pk)


def test_carry_plaintext_certificate_moves_only_a_matching_certificate():
    from twicc.core.content_storage.state import carry_plaintext_certificate
    from twicc.core.content_storage.types import RootStorageSnapshot

    with transaction.atomic():
        session = certified_session(7, 5)
        # The certificate of epoch 5, carried to the current epoch 7.
        assert carry_plaintext_certificate(RootStorageSnapshot(session.id, "incarnation-1", 5))
        assert verified_epoch(session) == 7
        # Carried again from its new epoch: a no-op that still matches.
        assert carry_plaintext_certificate(RootStorageSnapshot(session.id, "incarnation-1", 7))
        assert verified_epoch(session) == 7
        # Another incarnation, or a certificate of another epoch, moves nothing.
        other = certified_session(9, 4)
        assert not carry_plaintext_certificate(RootStorageSnapshot(other.id, "incarnation-2", 4))
        assert not carry_plaintext_certificate(RootStorageSnapshot(other.id, "incarnation-1", 3))
        assert verified_epoch(other) == 4
        # A session whose epoch was cleared: its certificate follows the cleared epoch.
        unset = certified_session(1, 1)
        Session.objects.filter(pk=unset.pk).update(content_state_epoch=None)
        assert carry_plaintext_certificate(RootStorageSnapshot(unset.id, "incarnation-1", 1))
        assert verified_epoch(unset) is None
        # A session gone meanwhile has no certificate to carry.
        assert not carry_plaintext_certificate(RootStorageSnapshot("gone", "incarnation-1", 1))


def test_native_metadata_reads_current_values_with_converters():
    from twicc.core.content_storage.state import NATIVE_METADATA_FIELDS, _native_metadata_page, _native_metadata_shape

    session = certified_session(3, 3)
    names = NATIVE_METADATA_FIELDS
    first = next(_native_metadata_page([session.id], names))
    assert first["id"] == session.id and first["archived"] is False and first["content_state_epoch"] == 3
    Session.objects.filter(pk=session.pk).update(content_state_epoch=4, archived=True, last_updated_at=T0)
    # The shape is kept per thread; the values never are.
    assert _native_metadata_shape(names) is _native_metadata_shape(names)
    second = next(_native_metadata_page([session.id], names))
    assert (second["content_state_epoch"], second["archived"], second["last_updated_at"]) == (4, True, T0)
    assert second["last_updated_at"].tzinfo is not None


def test_empty_title_batches_read_nothing(monkeypatch):
    from twicc.providers.claude_code.title_publication import apply_claude_observations_locked
    from twicc.providers.compute_base import BaseSessionCompute

    cost = SliceCost(monkeypatch)
    statements = cost.run(lambda: (
        BaseSessionCompute._apply_title_maps({}, {}, lambda target_id, title: True),
        apply_claude_observations_locked(()),
    ))
    assert (statements, cost.compilations) == ([], 0)
    assert BaseSessionCompute._apply_title_maps({}, {}, lambda target_id, title: True) == ()
    assert apply_claude_observations_locked(()) == ()


def test_earlier_message_usage_rules():
    from twicc.providers.compute_base import _earlier_message_usage

    project, _ = Project.objects.get_or_create(id=PROJECT_ID)
    session = Session.objects.create(id="usage", project=project, provider=Provider.CLAUDE_CODE,
                                     type=SessionType.SESSION, file_path="/usage.jsonl")
    for line_num, message_id, context in ((1, "msg_a", None), (2, "msg_a", 50), (3, "msg_b", None), (4, "7", 9)):
        SessionItem.objects.create(session=session, line_num=line_num, content="{}", message_id=message_id,
                                   context_usage=context)
    assert _earlier_message_usage(session.id, "msg_a", 3)
    # Only lines before the given one count, and only lines with a usage.
    assert not _earlier_message_usage(session.id, "msg_a", 2)
    assert not _earlier_message_usage(session.id, "msg_b", 9)
    assert not _earlier_message_usage(session.id, "msg_z", 9)
    assert not _earlier_message_usage("other", "msg_a", 9)
    # A non-text message id compares as the field stores it.
    assert _earlier_message_usage(session.id, 7, 9)
