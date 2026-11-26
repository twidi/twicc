"""Shared builders, spies and fixtures for the Codex async question tests.

Facts are ``QuestionFact`` tuples and states are schema-2 dicts, with ISO 8601 ``at`` strings.
``tests/conftest.py`` loads this module as a plugin, so its fixtures (``query_log``, ``broadcasts``) are global.
"""

import asyncio
import functools
import hashlib
import inspect
import itertools
import queue
import re
import sys
import threading
from contextlib import ExitStack, asynccontextmanager, contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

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
# A test that stores lines dated with these constants needs the markers
# `pytest.mark.usefixtures("frozen_now")` and `pytest.mark.frozen_now_at(FROZEN_AT)` (`FROZEN_AT` below:
# one day after T0). Without `frozen_now`, the real clock is more than 30 days after
# T0, so the content storage sees cold sessions (`cold_from_fields`, `src/twicc/core/content_storage/policy.py`).
T0 = datetime(2026, 10, 5, 9, 0, tzinfo=UTC)
# A question comes first, then the structured send admitted for it, then the user line.
Q_AT = T0 + 10 * SEC
FIXED_AT = Q_AT + 5 * SEC
AT = Q_AT + 20 * SEC
AT2 = AT + 60 * SEC
# Older than any timeline start, so the timeline capture skips a line with this timestamp.
BEFORE_TIMELINE_SINCE = datetime(2000, 1, 1, tzinfo=UTC)
# The timeline start of the ``codex_slice`` fixture: before every line dated with the constants above.
TIMELINE_SINCE = T0 - timedelta(days=1)
# The ``frozen_now_at`` instant of the tests that store lines dated with the constants above.
FROZEN_AT = datetime(2026, 10, 6, 9, 12, tzinfo=UTC)
# The Codex session of the ``codex_slice`` and ``codex_compute`` fixtures.
SID = "019f0000-0000-7000-8000-0000000000a8"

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
        {"questions": _questions()},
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
    """Replace the live entry of ``session_id`` directly: no row, no DB access.

    It stores a copy of ``state`` at once, without transaction and without end check.
    """
    question_live_set._store(session_id, question_live_set._entry_of(deepcopy(state)))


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


ANSWER_Q1 = answer("q1")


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


def _patch_cursor(log: QueryLog, setattr_) -> None:
    """Record every query of ``CursorWrapper`` (class level: every thread) into ``log``."""
    original_execute = CursorWrapper.execute
    original_executemany = CursorWrapper.executemany

    def execute(self, sql, params=None):
        log.record(sql)
        return original_execute(self, sql, params)

    def executemany(self, sql, param_list):
        log.record(sql)
        return original_executemany(self, sql, param_list)

    setattr_(CursorWrapper, "execute", execute)
    setattr_(CursorWrapper, "executemany", executemany)


@pytest.fixture
def query_log(monkeypatch) -> QueryLog:
    """Patch the cursor wrapper class, so the asgiref executor threads are seen too."""
    log = QueryLog()
    _patch_cursor(log, monkeypatch.setattr)
    return log


@contextmanager
def logged_queries():
    """``query_log`` for one block: the queries of every thread run inside it."""
    log = QueryLog()
    with ExitStack() as stack:
        _patch_cursor(log, lambda owner, name, value: stack.enter_context(mock.patch.object(owner, name, value)))
        yield log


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
    """Own the DB writer for a scenario: start it only when stopped, stop only a writer started here.

    It also binds the scenario loop to the live set, as the server start does: an end check can then
    schedule its deferred removal (``drain_scheduled_removals`` runs it).
    """
    question_live_set.bind_event_loop(asyncio.get_running_loop())
    owner = not db_writer.is_db_writer_started()
    if owner:
        db_writer.start_db_writer()
    try:
        yield
    finally:
        if owner:
            await db_writer.stop_db_writer()


@pytest.fixture
def outcome_writes(monkeypatch) -> list[dict]:
    """The calls of ``record_send_outcome`` (the agent and the manager import it at call time)."""
    from twicc.core.services import async_questions

    return spy(monkeypatch, async_questions, "record_send_outcome")


class RemovalWrites(list):
    """The calls of ``remove_done_send``, each with ``connection.in_atomic_block`` at its entry.

    ``gate`` (set by default) holds every scheduled removal task before it takes the writer lock: a held
    task owns neither the writer lock nor an asgiref thread.
    """

    def __init__(self) -> None:
        super().__init__()
        self.gate = asyncio.Event()
        self.gate.set()


@pytest.fixture
def removal_writes(monkeypatch) -> RemovalWrites:
    from django.db import connection

    from twicc.core.services import async_questions

    calls = RemovalWrites()
    remove = async_questions.remove_done_send

    def recorded(session_id: str, request_id: str) -> None:
        calls.append({"session_id": session_id, "request_id": request_id, "in_atomic_block": connection.in_atomic_block})
        return remove(session_id, request_id)

    monkeypatch.setattr(async_questions, "remove_done_send", recorded)
    task = question_live_set.removal_task

    async def gated(session_id: str, request_id: str) -> None:
        await calls.gate.wait()
        await task(session_id, request_id)

    monkeypatch.setattr(question_live_set, "removal_task", gated)
    return calls


async def drain_scheduled_removals() -> None:
    """Run every deferred removal the end checks scheduled on the running loop, until none is left."""
    await asyncio.sleep(0)  # The callbacks of ``call_soon_threadsafe`` create the tasks.
    # Test-only access: production never waits for these tasks (a lost removal is checked again at the load).
    while tasks := set(question_live_set._removal_tasks):
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.sleep(0)


def removal_pending(session_id: str, request_id: str) -> bool:
    """The live-set mark of a scheduled removal of ``request_id``."""
    return question_live_set.removal_pending(session_id, request_id)


# -- In-flight structured send (a real agent over a fake SDK) -----------------------------------


def runtime_agent(harness):
    """A real ``CodexAgent`` of ``harness.session`` over a fake SDK, registered on ``harness.manager``.

    Returns ``(agent, sdk, thread, turn)``: ``thread.turn_with_policy`` returns ``turn``, whose stream
    ends when ``turn.finished`` is set.
    """
    from unittest.mock import AsyncMock

    from openai_codex import TextInput

    from twicc.agent import AgentState
    from twicc.providers.codex.agent.agent import CodexAgent
    from twicc.providers.helpers import AgentSettings

    sdk = SimpleNamespace(
        _client=SimpleNamespace(_sync=SimpleNamespace(_approval_handler=None)), _ensure_initialized=AsyncMock()
    )
    turn = SimpleNamespace(id="physical-turn", thread_id=harness.session.id, _codex=sdk)
    turn.finished = asyncio.Event()

    async def stream():
        await turn.finished.wait()
        if False:
            yield

    turn.stream = stream
    thread = SimpleNamespace(id=harness.session.id, turn_with_policy=AsyncMock(return_value=turn))
    agent = CodexAgent(
        harness.session.id, harness.session.project_id, "/tmp", AgentSettings(permission_mode="yolo"), sdk, thread
    )
    agent._set_state(AgentState.USER_TURN)
    agent._notify_state_change = AsyncMock()
    agent._broadcast_stream_event = AsyncMock()
    agent._handle_error = AsyncMock()
    agent._build_turn_input = AsyncMock(return_value=[TextInput("next")])
    agent.apply_agent_settings = AsyncMock()
    harness.manager._agents[harness.session.id] = agent
    return agent, sdk, thread, turn


async def stop_turn(agent) -> None:
    """Cancel the turn task of ``agent`` and wait for its end."""
    if agent._turn_task:
        agent._turn_task.cancel()
        await asyncio.gather(agent._turn_task, return_exceptions=True)


def _runtime(harness):
    """The real agent of ``harness``, built at its first in-flight send, then kept on ``harness.runtime``."""
    if getattr(harness, "runtime", None) is None:
        harness.runtime = runtime_agent(harness)
        harness.steer_requests = []
    return harness.runtime


def agent_send_count(harness) -> int:
    """The turn starts and the ``turn/steer`` requests the fake SDK received."""
    if getattr(harness, "runtime", None) is None:
        return 0
    _agent, _sdk, thread, _turn = harness.runtime
    return thread.turn_with_policy.await_count + len(harness.steer_requests)


# Seconds a scenario waits for a step that happens at once when the code is right (``until``, ``in_flight``).
BOUNDED_WAIT = 2


async def until(predicate, timeout: float = BOUNDED_WAIT) -> None:
    """Yield to the loop until ``predicate()`` is true; fail after ``timeout`` seconds instead of hanging."""

    async def poll() -> None:
        while not predicate():
            await asyncio.sleep(0)

    await asyncio.wait_for(poll(), timeout)


async def in_flight(harness, request_id: str, *, payload: dict, outcome: str, route: str = "scheduled",
                    during=None, text: str = "Answer"):
    """Send ``payload`` under ``request_id`` and hold the SDK call: ``during()`` runs while the send flies.

    The fake SDK call (a turn start for ``route="scheduled"``, a ``turn/steer`` for ``route="steer"``)
    waits until ``during()`` ends, then gives ``outcome``: ``"accepted"`` returns, ``"rejected"`` raises an
    explicit rejection, ``"uncertain"`` a timeout. Returns the send result, or re-raises the send error.
    """
    from openai_codex.errors import JsonRpcError
    from openai_codex.generated.v2_all import TurnSteerResponse

    from twicc.agent import AgentState
    from twicc.providers.helpers import AgentSettings

    if outcome not in {"accepted", "rejected", "uncertain"} or route not in {"scheduled", "steer"}:
        raise ValueError(f"unknown in-flight outcome or route: {outcome!r}, {route!r}")
    agent, sdk, thread, turn = _runtime(harness)
    entered, release = asyncio.Event(), asyncio.Event()

    async def provider_call() -> None:
        entered.set()
        await release.wait()
        if outcome == "rejected":
            raise JsonRpcError(-32602, "bad input")
        if outcome == "uncertain":
            raise TimeoutError("unknown delivery")

    if route == "scheduled":
        agent._set_state(AgentState.USER_TURN)

        async def open_turn(*args, **kwargs):
            await provider_call()
            return turn

        thread.turn_with_policy.side_effect = open_turn
    else:
        agent._set_state(AgentState.ASSISTANT_TURN)
        agent._current_turn = turn
        agent._current_turn_ready.set()

        async def request(method, params, **kwargs):
            assert method == "turn/steer"
            harness.steer_requests.append(params)
            await provider_call()
            return TurnSteerResponse(turn_id="physical-turn")

        sdk._client.request = request

    async with writer_scope():
        sending = asyncio.create_task(harness.manager.send_to_session(
            harness.session.id, harness.session.project_id, "/tmp", text, AgentSettings(),
            async_questions=payload, request_id=request_id, send_origin="human",
        ))
        try:
            # Every wait is bounded (``BOUNDED_WAIT``): a regression fails fast instead of hanging the run.
            waiting = asyncio.create_task(entered.wait())
            await asyncio.wait({sending, waiting}, timeout=BOUNDED_WAIT, return_when=asyncio.FIRST_COMPLETED)
            waiting.cancel()
            if during is not None:
                # A send that ends before its provider call would make ``during`` a vacuous check.
                assert entered.is_set(), "the send ended before its provider call"
                await asyncio.wait_for(during(), BOUNDED_WAIT)
            release.set()
            return await asyncio.wait_for(sending, BOUNDED_WAIT)
        finally:
            release.set()
            if not sending.done():
                await asyncio.wait({sending}, timeout=BOUNDED_WAIT)
                sending.cancel()
            await asyncio.gather(sending, return_exceptions=True)
            await stop_turn(agent)


def _apply_lines(session_id: str, lines: list[dict]) -> None:
    from twicc.core.services.async_questions import apply_source_facts
    from twicc.providers.codex.async_questions import extract_async_question_facts

    # The lines come after every question line of the session, as a reply does.
    state = question_live_set.committed_state(session_id) or {"batches": {}}
    first = max((batch.get("line") or 0 for batch in state["batches"].values()), default=0) + 1
    facts = [fact for line, record in enumerate(lines, first) for fact in extract_async_question_facts(record, line=line)]
    last = first + len(lines) - 1
    apply_source_facts(session_id, facts, group_lines=(first, last), last_line=last)


async def compute_only_apply(session_id: str, lines: list[dict]) -> None:
    """What a COMPUTE_ONLY batch apply does with ``lines`` (rollout records): no session gate."""
    from asgiref.sync import sync_to_async

    await db_writer.run_under_db_write_lock(lambda: sync_to_async(_apply_lines)(session_id, lines))


async def recovery_publication(session_id: str, client_id: str) -> None:
    """The ``record_publication`` call that ``_capture`` makes from a timeline recovery."""
    from asgiref.sync import sync_to_async

    from twicc.core.services.async_questions import record_publication

    await db_writer.run_under_db_write_lock(lambda: sync_to_async(record_publication)(session_id, client_id))


# -- Rollout lines (Codex canonical ``event_msg`` records, as a rollout file stores them) -------

_line_ids = itertools.count(1)


def _completed(item: dict, *, at: datetime, turn_id: str) -> dict:
    return {
        "timestamp": at.isoformat(),
        "type": "event_msg",
        "payload": {"type": "item_completed", "turn_id": turn_id, "item": item},
    }


def _event(kind: str, *, at: datetime = AT, turn_id: str = "t-reply", **data) -> dict:
    return {"timestamp": at.isoformat(), "type": "event_msg", "payload": {"type": kind, "turn_id": turn_id, **data}}


def question_line(item_id: str, *, at: datetime = Q_AT) -> dict:
    """An async question of the agent: the helper question (``Keep the menu?``) with the item id ``item_id``."""
    item = {
        "type": "AgentMessage",
        "id": item_id,
        "delivery": "async",
        "phase": "final_answer",
        "content": [],
        "questions": [{"title": "Keep the menu?", "options": ["Yes", "No"]}],
    }
    return _completed(item, at=at, turn_id=QUESTION_TURN_ID)


def user_line(text: str, *, client_id: str | None = None, at: datetime = AT, timestamp: datetime | None = None) -> dict:
    """A user line; ``timestamp`` (default ``at``) dates the line.

    Its item id is ``u-<client_id>`` with a client id (so ``precreate_user_message_event`` can name it),
    else a new ``u<n>``.
    """
    item = {
        "type": "UserMessage",
        "id": f"u-{client_id}" if client_id is not None else f"u{next(_line_ids)}",
        "content": [{"type": "text", "text": text}],
    }
    if client_id is not None:
        # Codex rollout files write ``client_id``.
        item["client_id"] = client_id
    return _completed(item, at=at if timestamp is None else timestamp, turn_id="t-reply")


def assistant_line(text: str, *, at: datetime = AT) -> dict:
    """A final agent answer."""
    item = {"type": "AgentMessage", "id": f"a{next(_line_ids)}", "phase": "final_answer",
            "content": [{"type": "Text", "text": text}]}
    return _completed(item, at=at, turn_id="t-reply")


def turn_end_line(*, at: datetime = AT) -> dict:
    return _event("task_complete", at=at)


def goal_line(*, at: datetime = AT) -> dict:
    return _event("thread_goal_updated", at=at, goal={"id": "g1", "objective": "fix it", "status": "active"})


# -- Timeline ------------------------------------------------------------------------------------


def timeline_event_answers(session_id: str) -> list[list[dict]]:
    """The ``answers`` of the session's ``user_message.sent`` events (only the events that carry some)."""
    from twicc.core.models import TimelineEvent, TimelineKind

    events = TimelineEvent.objects.filter(session_id=session_id, kind=TimelineKind.USER_MESSAGE_SENT).order_by("id")
    return [event.data["answers"] for event in events if "answers" in event.data]


def saved_turn_end_with_ref(session_id: str, ref) -> None:
    """A saved ``turn.ended`` event that names ``ref`` (a ``NativeMessageRef``), as ``_saved_ref_groups`` reads it."""
    from twicc.core.services.session_timeline import record_event_sync

    record_event_sync("turn.ended", session_id=session_id, actor="agent", data={"message_refs": [ref._asdict()]})


def user_dedupe_key(session, records: list[dict]) -> str:
    """The ``msg:`` dedupe key ``_capture`` computes for the user group ``records`` (``timeline_messages.py``)."""
    from twicc.core.models import TimelineKind
    from twicc.core.services.message_sources import _canonical, _record
    from twicc.providers.helpers import get_provider_helpers

    identity = _canonical(session, _record(session, get_provider_helpers(session.provider), None, records[0]))
    key = [session.provider, TimelineKind.USER_MESSAGE_SENT, identity.kind, identity.native_id]
    return "msg:" + hashlib.sha256(orjson.dumps(key)).hexdigest()


def precreate_user_message_event(session_id: str, *, client_id: str) -> None:
    """The ``user_message.sent`` event of the ``user_line`` with ``client_id``, written before its line."""
    from twicc.core.models import Session, TimelineKind
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.request_origin import RequestOrigin

    session = Session.objects.get(pk=session_id)
    key = user_dedupe_key(session, [user_line("…", client_id=client_id)])
    data = {"text": "…", "source_refs": [], "source_line": 1, "storage_incarnation": session.storage_incarnation,
            "history_epoch": session.history_epoch}
    assert record_event_sync(TimelineKind.USER_MESSAGE_SENT, session_id=session_id, project_id=session.project_id,
                             provider=session.provider, occurred_at=AT, origin=RequestOrigin("external"),
                             dedupe_key=key, data=data) is not None


# -- Session state built from service calls ------------------------------------------------------


def tombstone_session(session_id: str, item_ids) -> None:
    """Open then resolve each batch of ``item_ids`` (by a human line outside the TwiCC send path)."""
    for index, item_id in enumerate(item_ids):
        open_question(session_id, item_id, line=2 * index + 1)
        resolve(session_id, item_id)


def resolve_by_outside_line(session_id: str, item_id: str) -> None:
    """Resolve the ready batch ``item_id`` by a human line without client id, after it."""
    resolve(session_id, item_id)


# -- Live slice and batch compute of the Codex session ``SID`` ----------------------------------


@pytest.fixture
def codex_question_session(tmp_path):
    """The Codex root session ``SID``, with an empty rollout file in ``tmp_path``."""
    from twicc.core.enums import Provider
    from twicc.core.models import Project, Session, SessionType

    path = tmp_path / f"{SID}.jsonl"
    path.touch()
    project = Project.objects.get_or_create(id="question-paths-project", defaults={"directory": str(tmp_path)})[0]
    session = Session.objects.create(id=SID, project=project, provider=Provider.CODEX, type=SessionType.SESSION,
                                     file_path=str(path))
    return SimpleNamespace(session=session, path=path)


class CodexSlice:
    """Append rollout lines to the file of ``SID``, then sync them as the watcher does (``sync_session_slice``)."""

    def __init__(self, path) -> None:
        from twicc.providers.codex.compute import CodexSessionCompute

        self.compute = CodexSessionCompute()
        self.path = path
        self.lines: list[dict] = []

    def ingest(self, records: list[dict], *, timeline_since: datetime | None = TIMELINE_SINCE) -> None:
        from twicc.providers.live_sync import LiveSyncLimits

        with self.path.open("ab") as stream:
            for record in records:
                stream.write(orjson.dumps(record) + b"\n")
        self.lines.extend(records)
        while self.compute.sync_session_slice(
            SID, self.path, limits=LiveSyncLimits(500), timeline_since=timeline_since
        ).has_more:
            pass


@pytest.fixture
def codex_slice(codex_question_session) -> CodexSlice:
    return CodexSlice(codex_question_session.path)


_FROM_MEMORY = object()


class CodexCompute:
    """A batch compute of ``SID`` in this process, with the compute hint the main process would send."""

    def __init__(self) -> None:
        from twicc.providers.codex.compute import CodexSessionCompute

        self.compute = CodexSessionCompute()

    @staticmethod
    def store(session_id: str, lines: list[dict]) -> None:
        """Store ``lines`` as the rows 1..n of the session; a line already stored stays as it is."""
        from twicc.core.models import SessionItem

        stored = set(SessionItem.objects.filter(session_id=session_id).values_list("line_num", flat=True))
        SessionItem.objects.bulk_create([
            SessionItem(session_id=session_id, line_num=line, content=orjson.dumps(record).decode())
            for line, record in enumerate(lines, 1)
            if line not in stored
        ])

    def run(self, session_id: str, *, lines: list[dict] = (), hint=_FROM_MEMORY) -> dict:
        """The ``session_complete`` message of a compute of the stored rows (``lines`` stored first).

        ``hint`` defaults to ``compute_hint(session_id)`` read now, as the main process reads it at enqueue.
        """
        self.store(session_id, list(lines))
        self.compute._async_question_hint = question_live_set.compute_hint(session_id) if hint is _FROM_MEMORY else hint
        results = queue.Queue()
        self.compute.compute_session_metadata(session_id, results, run_id=0)
        messages = [orjson.loads(results.get_nowait()) for _ in range(results.qsize())]
        return next(message for message in messages if message["type"] == "session_complete")

    def apply(self, msg: dict):
        result = self.compute.apply_session_complete(msg)
        assert result.outcome == "applied", result
        return result

    def apply_queries(self, msg: dict, fragment: str) -> int:
        """Apply ``msg`` and count its queries that hold ``fragment`` (``QueryLog.count``), from every thread."""
        with logged_queries() as log:
            self.apply(msg)
        return log.count(fragment)


@pytest.fixture
def codex_compute(codex_question_session) -> CodexCompute:
    return CodexCompute()


class ExtractSpy:
    """The facts the Codex question extraction hooks return, in call order."""

    def __init__(self) -> None:
        self.facts: list[QuestionFact] = []

    @property
    def user_facts(self) -> list[QuestionFact]:
        return [fact for fact in self.facts if fact.kind == "user_submission"]


@pytest.fixture
def extract_spy(monkeypatch) -> ExtractSpy:
    from twicc.providers.codex.compute import CodexSessionCompute

    recorded = ExtractSpy()
    for name in ("extract_live_question_facts", "extract_batch_question_facts"):
        original = getattr(CodexSessionCompute, name)

        def wrapper(self, *args, _original=original, **kwargs):
            facts = _original(self, *args, **kwargs)
            recorded.facts.extend(facts)
            return facts

        monkeypatch.setattr(CodexSessionCompute, name, wrapper)
    return recorded
