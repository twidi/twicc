"""Shared builders, spies and fixtures for the Codex async question tests.

Facts are ``QuestionFact`` tuples and states are schema-2 dicts, with ISO 8601 ``at`` strings.
``tests/conftest.py`` loads this module as a plugin, so its fixtures (``query_log``, ``broadcasts``) are global.
"""

import functools
import hashlib
import inspect
import re
import sys
import threading
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime, timedelta

import orjson
import pytest
from django.db.backends.utils import CursorWrapper

from twicc.agent.exceptions import SendDeliveryError
from twicc.core.services import question_live_set
from twicc.providers import db_writer
from twicc.providers.codex import question_snapshots
from twicc.providers.codex.async_questions import QuestionFact
from twicc.providers.codex.client_ids import build_client_id

SEC = timedelta(seconds=1)
# A test that stores lines dated with these constants needs `pytest.mark.usefixtures("frozen_now")` plus
# `pytest.mark.frozen_now_at(<one day after T0>)`, as `tests/test_codex_async_question_lifecycle.py` does
# (it uses `datetime(2026, 10, 6, 9, 12)`). Without `frozen_now`, the real clock is more than 30 days after
# T0, so the content storage sees cold sessions (`cold_from_fields`, `src/twicc/core/content_storage/policy.py`).
T0 = datetime(2026, 10, 5, 9, 0, tzinfo=UTC)
# A question comes first, then the structured send admitted for it, then the user line.
Q_AT = T0 + 10 * SEC
FIXED_AT = Q_AT + 5 * SEC
AT = Q_AT + 20 * SEC
AT2 = AT + 60 * SEC
# Older than any timeline start, so the timeline capture skips a line with this timestamp.
BEFORE_TIMELINE_SINCE = datetime(2000, 1, 1, tzinfo=UTC)

QUESTION_TURN_ID = "t1"


def _questions() -> list[dict]:
    """The normalized questions of every helper-made question (``normalize_questions`` shape)."""
    return [{"index": 0, "title": "Keep the menu?", "options": ["Yes", "No"]}]


# -- Facts ---------------------------------------------------------------------------------------


def question(item_id: str, *, line: int | None = None, at: datetime = Q_AT) -> QuestionFact:
    return QuestionFact(
        f"question:{item_id}",
        "question",
        at.isoformat(),
        QUESTION_TURN_ID,
        item_id,
        line,
        {"source": "jsonl", "questions": _questions()},
    )


def user(
    item_id: str, *, line: int, at: datetime = AT, origin: str = "human", client_id: str | None = None
) -> QuestionFact:
    data = {"origin": origin, "source_item_id": item_id}
    if client_id is not None:
        data["client_message_id"] = client_id
    return QuestionFact(f"user:{item_id}", "user_submission", at.isoformat(), None, item_id, line, data)


# -- State entries -------------------------------------------------------------------------------


def ready(item_id: str, *, line: int, at: datetime = Q_AT) -> dict:
    return {
        "item_id": item_id,
        "turn_id": QUESTION_TURN_ID,
        "at": at.isoformat(),
        "line": line,
        "status": "ready",
        "questions": _questions(),
    }


def tombstone(item_id: str, status: str, request_id: str | None, *, also_sent=()) -> dict:
    entry = {"item_id": item_id, "status": status, "request_id": request_id}
    if also_sent:
        entry["also_sent"] = list(also_sent)
    return entry


def boundary(at: datetime, *, line: int | None = None, batch_ids=(), excluded=()) -> dict:
    return {"at": at.isoformat(), "line": line, "batch_ids": list(batch_ids), "excluded_batch_ids": list(excluded)}


def cid(request_id: str) -> str:
    """The human ``tw1-`` client id of ``request_id``, admitted at ``FIXED_AT``."""
    return build_client_id("human", FIXED_AT, request_id)


def send(
    request_id: str,
    *,
    status: str,
    client_message_id: str | None = None,
    batch_ids=(),
    excluded=(),
    at: datetime = FIXED_AT,
    published: bool = False,
) -> dict:
    entry = {
        "request_id": request_id,
        "client_message_id": cid(request_id) if client_message_id is None else client_message_id,
        "boundary": boundary(at, batch_ids=batch_ids, excluded=excluded),
        "status": status,
    }
    if published:
        entry["published"] = True
    return entry


def state_with(*items: dict, legacy: dict | None = None, revision: int = 1) -> dict:
    """A schema-2 state: entries with a ``boundary`` are sends, the others are batches."""
    state = {"schema": 2, "revision": revision, "batches": {}, "sends": {}, "legacy_origins": dict(legacy or {})}
    for item in items:
        if "boundary" in item:
            state["sends"][item["request_id"]] = item
        else:
            state["batches"][item["item_id"]] = item
    return state


# -- Live set and rows ---------------------------------------------------------------------------


def put_state(session_id: str, state: dict) -> None:
    """Replace the live entry of ``session_id`` directly: no row, no DB access."""
    question_live_set._replace(session_id, state)


def make_rows(ids, *, state: dict | None = None) -> None:
    """A Codex session with a schema-2 question row for each id (default: one ready batch ``q1``)."""
    from twicc.core.enums import Provider
    from twicc.core.models import AsyncQuestionState, Project, Session, SessionType

    project = Project.objects.get_or_create(id="live-set-project", defaults={"directory": "/test/live-set"})[0]
    for session_id in ids:
        session = Session.objects.create(
            id=session_id,
            project=project,
            provider=Provider.CODEX,
            type=SessionType.SESSION,
            file_path=f"{session_id}.jsonl",
        )
        AsyncQuestionState.objects.create(session=session, state=state_with(ready("q1", line=1)) if state is None else state)


def store_row(session_id: str, state: dict) -> None:
    """Write the question row of ``session_id`` directly: the live set does not see it."""
    from twicc.core.models import AsyncQuestionState

    AsyncQuestionState.objects.update_or_create(session_id=session_id, defaults={"state": state})


def user_row(line: int, text: str, *, client_id: str | None = None, timestamp: datetime | None = None) -> dict:
    """The fields of a stored Codex ``UserMessage`` line (its record is the stored form)."""
    from twicc.core.enums import ItemKind

    at = AT if timestamp is None else timestamp
    item = {"type": "UserMessage", "id": f"u{line}", "content": [{"type": "text", "text": text}]}
    if client_id is not None:
        item["client_id"] = client_id
    record = {
        "timestamp": at.isoformat(),
        "type": "event_msg",
        "payload": {"type": "item_completed", "turn_id": "t-reply", "item": item},
    }
    return {"line_num": line, "kind": ItemKind.USER_MESSAGE, "content": orjson.dumps(record).decode(), "timestamp": at}


def store_rows(session_id: str, rows: list[dict], *, legacy: bool = False) -> None:
    """Store ``user_row`` lines as ``SessionItem`` rows of ``session_id``.

    Each row points to a plain current-content row, as ingestion stores it; with ``legacy``, the text
    stays in the legacy ``content`` column.
    """
    from twicc.core.models import SessionItem, SessionItemContent

    items = []
    for row in rows:
        if legacy:
            items.append(SessionItem(session_id=session_id, **row))
            continue
        raw = row["content"].encode()
        content = SessionItemContent.objects.create(
            sha256=hashlib.sha256(raw).digest(), payload=raw, codec="plain", raw_size=len(raw),
            dictionary_provider="codex", session_ids=[session_id],
        )
        items.append(SessionItem(session_id=session_id, **{**row, "content": ""}, current_content=content,
                                 original_content=content))
    SessionItem.objects.bulk_create(items)


def set_widget(session_id: str, enabled: bool) -> None:
    from twicc.core.models import Session

    Session.objects.filter(id=session_id).update(question_widget=enabled)


# -- Service builders (each write runs its commit callbacks, in any test transaction mode) -------


@contextmanager
def _committed():
    from django.test import TestCase

    with TestCase.captureOnCommitCallbacks(execute=True):
        yield


def open_question(session_id: str, item_id: str, *, line: int, at: datetime = Q_AT) -> None:
    """Open the batch ``item_id`` from its source line, as a live slice of that one line does."""
    from twicc.core.services.async_questions import apply_source_facts

    with _committed():
        apply_source_facts(session_id, [question(item_id, line=line, at=at)], group_lines=(line, line), last_line=line)


def resolve(session_id: str, item_id: str, *, request_id: str | None = None) -> None:
    """Resolve the ready batch ``item_id`` by a human line after it, outside the TwiCC send path.

    With ``request_id``, the line carries the human ``tw1-`` client id of a send admitted after the batch.
    """
    from twicc.core.services.async_questions import apply_source_facts

    batch = question_live_set.committed_state(session_id)["batches"][item_id]
    after = datetime.fromisoformat(batch["at"]) + SEC
    line = batch["line"] + 1
    client_id = None if request_id is None else build_client_id("human", after, request_id)
    fact = user(f"u-{item_id}", line=line, at=after, client_id=client_id)
    with _committed():
        apply_source_facts(session_id, [fact], group_lines=(line, line), last_line=line)


def dismiss(session_id: str, item_id: str) -> dict:
    from twicc.core.services.async_questions import dismiss_question_batch

    with _committed():
        return dismiss_question_batch(session_id, item_id, request_id=f"dismiss-{item_id}")


def prepare_structured(
    session_id: str, request_id: str, *, batch_ids, answers=None, attachments_only: bool = False
):
    """Prepare a structured send at ``FIXED_AT``; by default it answers the first question of each batch.

    ``attachments_only``: no text and no answer, as a send of attachments alone (only ``skipped`` records).
    """
    from twicc.core.services.async_questions import prepare_question_send

    if answers is None:
        answers = [] if attachments_only else [answer(item_id) for item_id in batch_ids]
    revision = question_live_set.memory_snapshot(session_id)["revision"]
    response = {"revision": revision, "batch_ids": list(batch_ids), "answers": list(answers)}
    with _committed():
        return prepare_question_send(
            session_id,
            "" if attachments_only else "Hello",
            response,
            request_id=request_id,
            client_id=cid(request_id),
            at=FIXED_AT.isoformat(),
        )


def answer(item_id: str, value: str = "Yes") -> dict:
    """An option answer to the first question of ``item_id``."""
    return {"item_id": item_id, "index": 0, "kind": "option", "value": value}


def structured_submission(request_id: str) -> dict:
    """The submission dict the manager builds for a stored structured send."""
    return {
        "request_id": request_id,
        "client_message_id": cid(request_id),
        "origin": "human",
        "status": "prepared",
        "recorded": True,
    }


def plain_submission(request_id: str, *, origin: str, admitted: datetime = AT) -> dict:
    """The submission dict the manager builds for a plain send admitted at ``admitted``."""
    return {
        "request_id": request_id,
        "client_message_id": build_client_id(origin, admitted, request_id),
        "origin": origin,
        "boundary": boundary(admitted),
        "status": "prepared",
        "recorded": False,
    }


def accept(session_id: str, request_id: str) -> None:
    """The ``accepted`` outcome of the structured send ``request_id``."""
    from twicc.core.services.async_questions import record_send_outcome

    with _committed():
        record_send_outcome(session_id, structured_submission(request_id), "accepted")


# -- Queries -------------------------------------------------------------------------------------


def _token(substring: str) -> re.Pattern:
    """Match ``substring`` as whole words: ``core_project`` does not match ``core_projectx``."""
    return re.compile(rf"(?<!\w){re.escape(substring)}(?!\w)")


def _unquoted(sql: object) -> str:
    return str(sql).replace('"', "")


class QueryLog:
    """The SQL of every query run while the fixture is active, from every thread."""

    def __init__(self) -> None:
        self.sql: list[str] = []
        self._lock = threading.Lock()

    def record(self, sql: object) -> None:
        with self._lock:
            self.sql.append(str(sql))

    def count(self, substring: str) -> int:
        """Queries whose SQL, without double quotes, holds ``substring`` as whole words."""
        if '"' in substring:
            # The SQL is matched without its quotes: a quoted argument would always count 0.
            raise ValueError(f"query_log.count() takes an unquoted SQL fragment, not {substring!r}")
        pattern = _token(substring)
        with self._lock:
            return sum(1 for sql in self.sql if pattern.search(_unquoted(sql)))

    def clear(self) -> None:
        with self._lock:
            self.sql.clear()


@pytest.fixture
def query_log(monkeypatch) -> QueryLog:
    """Patch the cursor wrapper class, so the asgiref executor threads are seen too."""
    log = QueryLog()
    original_execute = CursorWrapper.execute
    original_executemany = CursorWrapper.executemany

    def execute(self, sql, params=None):
        log.record(sql)
        return original_execute(self, sql, params)

    def executemany(self, sql, param_list):
        log.record(sql)
        return original_executemany(self, sql, param_list)

    monkeypatch.setattr(CursorWrapper, "execute", execute)
    monkeypatch.setattr(CursorWrapper, "executemany", executemany)
    return log


def table_count(ctx, verb: str, table: str) -> int:
    """Queries of a ``CaptureQueriesContext`` (one thread) on ``table``; ``verb`` is ``"ANY"`` or a SQL verb."""
    pattern = _token(table)
    return sum(
        1
        for query in ctx.captured_queries
        if pattern.search(_unquoted(query["sql"]))
        and (verb == "ANY" or query["sql"].lstrip().upper().startswith(verb.upper()))
    )


# -- Spies ---------------------------------------------------------------------------------------


def _wrap(original, before):
    """Call ``before(args, kwargs)``, then the original; keep a coroutine function a coroutine function."""
    if inspect.iscoroutinefunction(original):

        @functools.wraps(original)
        async def wrapper(*args, **kwargs):
            before(args, kwargs)
            return await original(*args, **kwargs)

    else:

        @functools.wraps(original)
        def wrapper(*args, **kwargs):
            before(args, kwargs)
            return original(*args, **kwargs)

    return wrapper


def spy(monkeypatch, module, name: str) -> list[dict]:
    """Record the keyword arguments of each call of ``module.name``, then call through."""
    calls: list[dict] = []
    monkeypatch.setattr(module, name, _wrap(getattr(module, name), lambda _args, kwargs: calls.append(dict(kwargs))))
    return calls


def record_calls(monkeypatch, targets) -> list[str]:
    """Record the names of the calls of each ``(module, name)`` target, in call order, then call through."""
    order: list[str] = []
    for module, name in targets:
        monkeypatch.setattr(
            module, name, _wrap(getattr(module, name), lambda _args, _kwargs, name=name: order.append(name))
        )
    return order


@pytest.fixture
def broadcasts(monkeypatch) -> list[dict]:
    """Record each question snapshot publication as ``{"session_id", "snapshot"}``, at call time."""
    published: list[dict] = []

    def publish(session_id: str, snapshot: dict) -> None:
        published.append({"session_id": session_id, "snapshot": snapshot})

    # Today's callers import it inside their body (the module attribute covers them); a caller that
    # imports it at module level holds its own attribute, so patch every loaded copy.
    name = "publish_question_snapshot_on_commit"
    original = getattr(question_snapshots, name)
    for module_name, module in list(sys.modules.items()):
        if (module_name == "twicc" or module_name.startswith("twicc.")) and getattr(module, name, None) is original:
            monkeypatch.setattr(module, name, publish)
    return published


# -- Send path -----------------------------------------------------------------------------------


@contextmanager
def raises_code(code: str):
    """Expect a ``SendDeliveryError`` with this ``code``; its message is free text."""
    with pytest.raises(SendDeliveryError) as error:
        yield error
    assert error.value.code == code


@asynccontextmanager
async def writer_scope():
    """Own the DB writer for a scenario: start it only when stopped, stop only a writer started here."""
    owner = not db_writer.is_db_writer_started()
    if owner:
        db_writer.start_db_writer()
    try:
        yield
    finally:
        if owner:
            await db_writer.stop_db_writer()
