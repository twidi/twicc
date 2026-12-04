"""TwiCC wrappers for the Codex SDK that preserve fine-grained approval/sandbox.

The public ``openai_codex`` SDK exposes ``AsyncCodex.thread_start``,
``AsyncCodex.thread_resume`` and ``AsyncThread.turn`` that only accept the
coarse :class:`openai_codex.ApprovalMode` enum (``deny_all`` /
``auto_review``) for permission control. TwiCC needs the full granularity
of :class:`AskForApproval` so the user-facing presets map exactly to their
intended wire combinations. The wrappers also carry ``approvals_reviewer``
explicitly: ordinary interactive modes route requests to TwiCC's user bridge,
while ``auto_review`` routes eligible requests to Codex's reviewer agent.

These subclasses add ``*_with_policy`` methods that bypass the high-level
mapping and build the typed JSON-RPC params directly. The returned
runtime objects (``AsyncThread`` subclass, ``AsyncTurnHandle``,
streaming, errors) are otherwise the upstream SDK ones — only the
parameter-build step is replaced.

PRIVATE SDK API: the implementation reaches into
``openai_codex._inputs._normalize_run_input`` / ``_to_wire_input`` and
into ``AsyncCodex._ensure_initialized`` / ``AsyncCodex._client``. The
goal helpers and ``inject_user_message`` additionally call
``AsyncCodex._client.request`` with raw ``thread/goal/*`` /
``thread/inject_items`` / ``thread/settings/update`` method strings — these
app-server RPCs have no generated SDK wrapper (only their notifications are
generated). See the memory ``reference_codex_sdk_update_procedure.md`` for the
upgrade checklist (these attribute paths must hold).

MEMORY: each SDK client routes app-server notifications through its
``MessageRouter``, which keeps a turn's events until every subscriber of the
turn has read them. Three private-API measures keep that bounded:

- ``turn_with_policy`` starts turns through ``_start_turn(for_handle=True)`` and
  gives the subscription to the ``AsyncTurnHandle``, as the SDK's own
  ``AsyncThread.turn`` does. The low-level ``turn_start()`` adds a hidden
  consumer that TwiCC never reads, so no event of the turn was ever released.
- ``fail_all`` (run by the reader thread when the transport closes) gets an
  exception without traceback, and each place that stores it then gets its
  own copy. The traceback holds the reader's frames, and so the client; a
  shared object also collects the frames of every consumer that raises it.
  Each live turn subscription stores that exception in its turn state, and
  the global ``weakref.finalize`` registry keeps that state alive: a closed
  client was never freed. ``TwiccAsyncCodex.close`` also drops the
  router state of completed turns and of hidden consumers.
- the turn-less notification queue (read only by ``next_notification()``,
  never called by TwiCC) keeps only its newest ``GLOBAL_NOTIFICATION_BACKLOG``
  items, without ever blocking the reader thread.

WAITS: the SDK's async classes run every blocking wait through
``asyncio.to_thread``, on asyncio's default executor (``min(32, CPUs + 4)``
threads for the whole process). A turn stream waits there for each event, so
for the whole turn; an RPC waits there until the app-server answers. Enough
Codex work at once queued every other ``to_thread`` job of TwiCC behind it.
Two private-API measures keep Codex off that executor:

- a turn stream waits without a thread. ``install_router_hygiene`` gives the
  router a :class:`_TurnCondition` (same lock), which also resolves asyncio
  futures when the SDK notifies it. :class:`TwiccAsyncTurnHandle` streams with
  :func:`next_turn_event`, which reads ``_TurnSubscription._cursor`` /
  ``_closed`` / ``_state`` and ``_TurnState.next_event`` / ``completed``.
  ``GoalContinuation`` does the same for the goal route queue.
- :class:`TwiccAsyncCodexClient` runs every other blocking call (its
  ``_call_sync``) on the dedicated ``twicc.blocking_waits.CODEX_WAITS`` pool.

READER: the SDK's reader thread parses every app-server line (one per
notification, response or server request). :class:`TwiccCodexClient` reads
the line as bytes and parses it with ``orjson``; it falls back to the stdlib
parser, so its result and errors stay the SDK's own. Every TwiCC client reads
through it: :class:`TwiccAsyncCodexClient` builds it as its ``_sync``.
"""

from __future__ import annotations

import asyncio
import copy
import json  # stdlib on purpose: ``TwiccCodexClient._read_message`` falls back to the SDK's parser
import logging
import queue
import threading
import traceback
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal

import orjson
from openai_codex import AsyncCodex, AsyncThread, AsyncTurnHandle, CodexConfig, RunInput
from openai_codex._inputs import _normalize_run_input, _to_wire_input
from openai_codex._message_router import MessageRouter, _TurnSubscription
from openai_codex.async_client import AsyncCodexClient
from openai_codex.client import CodexClient
from openai_codex.errors import CodexError, TransportClosedError
from openai_codex.generated.v2_all import (
    ApprovalsReviewer,
    AskForApproval,
    CollaborationMode,
    ReasoningEffort,
    SandboxMode,
    SandboxPolicy,
    ThreadApproveGuardianDeniedActionResponse,
    ThreadGoal,
    ThreadGoalMutationOrigin,
    ThreadResumeParams,
    ThreadResumeResponse,
    ThreadSetNameResponse,
    ThreadStartParams,
    TurnCompletedNotification,
    TurnStartParams,
    TurnSteerParams,
    TurnSteerResponse,
)
from openai_codex.models import Notification
from pydantic import BaseModel, ConfigDict

from twicc.blocking_waits import CODEX_WAITS


logger = logging.getLogger(__name__)

CODEX_FAST_SERVICE_TIER = "priority"
CODEX_STANDARD_SERVICE_TIER = "default"


def service_tier_from_fast_mode(fast_mode: bool | None) -> str | None:
    """Translate TwiCC's provider-neutral Fast switch to Codex's service tier."""
    if fast_mode is None:
        return None
    return CODEX_FAST_SERVICE_TIER if fast_mode else CODEX_STANDARD_SERVICE_TIER


_exclude_turns_fallback_logged = False

# Start of the message ``CodexClient.request`` builds for its runtime gate:
# ``f"{method} with {', '.join(supplied_fields)}: {exc}. ..."``. For
# ``thread/resume`` the only gated field is ``excludeTurns``.
_EXCLUDE_TURNS_GATE_PREFIX = "thread/resume with excludeTurns: "


def _runtime_rejects_exclude_turns(exc: CodexError) -> bool:
    """Whether ``exc`` is the SDK's client-side runtime gate on ``excludeTurns``.

    ``CodexClient.request`` checks the runtime version before it sends a
    ``thread/resume`` that carries ``excludeTurns``, and raises a bare
    ``CodexError`` chained from a ``ValueError``. Nothing reached the
    app-server, so a retry without the field is safe. Nothing else matches:
    not server-side errors (``JsonRpcError`` subclasses), not a closed
    transport, and not the reader's ``Invalid JSON-RPC line`` error (also a
    bare ``CodexError`` from a ``ValueError``), after which a retry would wait
    on a dead reader.
    """
    return (
        type(exc) is CodexError
        and isinstance(exc.__cause__, ValueError)
        and str(exc).startswith(_EXCLUDE_TURNS_GATE_PREFIX)
    )


async def resume_excluding_turns[T](resume: Callable[[bool], Awaitable[T]]) -> T:
    """Run a ``thread/resume`` that asks for no turns, with a fallback for old runtimes.

    Without ``excludeTurns`` the app-server returns the whole thread history
    (every turn and item) in one JSON-RPC line, which the SDK decodes and
    validates in TwiCC's process: hundreds of MB and seconds of CPU under the
    GIL for a long session. TwiCC uses only the thread id. ``excludeTurns``
    changes the response only, never the model context.

    ``resume(True)`` must send the flag; ``resume(False)`` must omit it. The
    fallback runs only when the SDK refuses the flag for the runtime version.
    """
    try:
        return await resume(True)
    except CodexError as exc:
        if not _runtime_rejects_exclude_turns(exc):
            raise
        global _exclude_turns_fallback_logged
        if not _exclude_turns_fallback_logged:
            _exclude_turns_fallback_logged = True
            logger.warning("Codex runtime does not accept excludeTurns, resuming with full history: %s", exc)
        return await resume(False)


# Provenance of every goal mutation TwiCC sends. Both callers (``/goal <objective>``
# and ``/goal clear``) run from an explicit user command. Codex records a
# user-origin edit in the model history as a user instruction; a request without
# ``origin`` does not count as user authorization. Never add an automatic path
# that reuses this value: it would forge user authorization.
_GOAL_ORIGIN_USER = ThreadGoalMutationOrigin.user.value


class _ThreadGoalEnvelope(BaseModel):
    """``thread/goal/{get,set}`` response — the thread's goal, or ``None``."""

    model_config = ConfigDict(populate_by_name=True)
    goal: ThreadGoal | None = None


class _ThreadGoalClearResponse(BaseModel):
    """``thread/goal/clear`` response — whether a goal was actually removed."""

    model_config = ConfigDict(populate_by_name=True)
    cleared: bool = False


class _ThreadInjectItemsResponse(BaseModel):
    """``thread/inject_items`` response — an empty envelope."""

    model_config = ConfigDict(populate_by_name=True)


class _ThreadSettingsUpdateResponse(BaseModel):
    """``thread/settings/update`` response — an empty envelope."""

    model_config = ConfigDict(populate_by_name=True)


async def steer_with_message_id(
    handle: AsyncTurnHandle, input: RunInput, *, client_user_message_id: str,
) -> TurnSteerResponse:
    """Steer through native parameters without creating another subscription."""
    await handle._codex._ensure_initialized()
    params = TurnSteerParams(
        thread_id=handle.thread_id, expected_turn_id=handle.id,
        input=_to_wire_input(_normalize_run_input(input)),
        client_user_message_id=client_user_message_id,
    )
    return await handle._codex._client.request(
        "turn/steer", params.model_dump(by_alias=True, exclude_none=True, mode="json"),
        response_model=TurnSteerResponse,
    )


class TwiccAsyncThread(AsyncThread):
    """``AsyncThread`` with ``turn_with_policy`` for fine-grained per-turn overrides.

    Its turns return a :class:`TwiccAsyncTurnHandle` (a stream without a thread).
    """

    initial_model: str | None = None
    start_response: Any = None

    async def turn(self, input: RunInput, **options: Any) -> TwiccAsyncTurnHandle:
        """The SDK's ``turn`` (and so ``run``), with a handle that streams without a thread.

        The inherited method returns a plain ``AsyncTurnHandle``, whose stream
        waits on the default executor. Its subscription moves to the TwiCC handle.
        """
        handle = await super().turn(input, **options)
        return TwiccAsyncTurnHandle(handle._codex, handle.thread_id, handle.id, _subscription=handle._subscription)

    async def turn_with_policy(
        self,
        input: RunInput,
        *,
        approval_policy: AskForApproval | None = None,
        approvals_reviewer: ApprovalsReviewer | None = None,
        sandbox_policy: SandboxPolicy | None = None,
        effort: ReasoningEffort | None = None,
        model: str | None = None,
        service_tier: str | None = None,
        client_user_message_id: str | None = None,
    ) -> AsyncTurnHandle:
        """Start a turn with fine-grained approval/sandbox overrides.

        Bypasses :class:`openai_codex.ApprovalMode` so the per-turn
        override carries the same preset granularity as the start /
        resume call. ``approvals_reviewer`` is explicit so switching permission
        mode can also switch between TwiCC's user bridge and Codex Auto-review.
        """
        await self._codex._ensure_initialized()
        wire_input = _to_wire_input(_normalize_run_input(input))
        params = TurnStartParams(
            thread_id=self.id,
            input=wire_input,
            client_user_message_id=client_user_message_id,
            approval_policy=approval_policy,
            approvals_reviewer=approvals_reviewer,
            effort=effort,
            model=model,
            sandbox_policy=sandbox_policy,
            service_tier=service_tier,
        )
        # The SDK's own ``AsyncThread.turn`` path: the subscription opened with
        # the ``turn/start`` request goes to the handle, so the handle is the
        # turn's only consumer. The low-level ``turn_start()`` would register a
        # second, hidden consumer that nothing reads: the router would then keep
        # every event of the turn for the client's life (see the module doc).
        started, subscription = await self._codex._client._start_turn(
            self.id, wire_input, params=params, for_handle=True,
        )
        return TwiccAsyncTurnHandle(self._codex, self.id, started.turn.id, _subscription=subscription)

    # ------------------------------------------------------------------
    # Goal RPCs (``thread/goal/{get,set,clear}``)
    #
    # Not part of the generated SDK surface — only the goal *notifications*
    # are generated. TwiCC drives the app-server RPCs directly through the
    # private client, mirroring how the SDK's own ``compact()`` reaches
    # ``thread/compact/start``. These are thin single-RPC helpers; the
    # set-vs-clear-vs-replace orchestration lives on ``CodexAgent``.
    # ------------------------------------------------------------------

    async def goal_get(self) -> ThreadGoal | None:
        """Read this thread's goal via ``thread/goal/get`` (``None`` when unset)."""
        await self._codex._ensure_initialized()
        response = await self._codex._client.request(
            "thread/goal/get",
            {"threadId": self.id},
            response_model=_ThreadGoalEnvelope,
        )
        return response.goal

    async def approve_guardian_denied_action(self, event: dict[str, Any]) -> None:
        """Record one exact Guardian-denied action as manually approved.

        Codex injects a developer authorization marker into the thread; when
        the action is retried, Auto-review can match that exact payload without
        treating similar actions as authorized. The app-server exposes this as
        a raw RPC but the Python SDK does not currently wrap it.
        """
        await self._codex._ensure_initialized()
        await self._codex._client.request(
            "thread/approveGuardianDeniedAction",
            {"threadId": self.id, "event": event},
            response_model=ThreadApproveGuardianDeniedActionResponse,
        )

    async def update_settings_with_policy(
        self,
        *,
        cwd: str | None = None,
        approval_policy: AskForApproval | None = None,
        approvals_reviewer: ApprovalsReviewer | None = None,
        sandbox_policy: SandboxPolicy | None = None,
        collaboration_mode: CollaborationMode | None = None,
        service_tier: str | None = None,
    ) -> None:
        """Update this loaded thread's next-turn settings without resuming it.

        The app-server's ``thread/settings/update`` RPC changes the loaded
        thread in place, without starting a turn or adding transcript items.
        A move sets cwd and its three policy fields together. Each setting is sent only when
        passed, so callers stay independent:

        - ``sandbox_policy`` — a new Codex thread gets its canonical id only
          after ``thread/start``, while TwiCC's scratch/artifact roots are
          scoped to that id. Calling ``thread/resume`` immediately is invalid
          before Codex has indexed the fresh rollout; this RPC is the intended
          hot path for binding the id-scoped writable roots.
        - ``collaboration_mode`` — switch the thread's collaboration mode
          (e.g. ``/plan`` → Plan) for subsequent turns. Serialized WITHOUT
          ``exclude_none``: ``settings.developer_instructions: null`` means
          "use Codex's built-in instructions for this mode" and must stay an
          explicit JSON ``null`` on the wire — dropping the key would change
          the protocol meaning. Same for ``reasoning_effort: null`` (let the
          mode preset / config decide).
        - ``service_tier`` — switch Standard/Fast routing for subsequent turns
          and Codex-owned continuations without creating a transcript item.
        """
        params: dict[str, Any] = {"threadId": self.id}
        if sandbox_policy is not None:
            params["sandboxPolicy"] = sandbox_policy.model_dump(
                by_alias=True,
                exclude_none=True,
            )
        if collaboration_mode is not None:
            params["collaborationMode"] = collaboration_mode.model_dump(
                by_alias=True,
                exclude_none=False,
                mode="json",
            )
        if service_tier is not None:
            params["serviceTier"] = service_tier
        if cwd is not None:
            params["cwd"] = cwd
        if approval_policy is not None:
            params["approvalPolicy"] = approval_policy.model_dump(by_alias=True, exclude_none=True, mode="json")
        if approvals_reviewer is not None:
            params["approvalsReviewer"] = approvals_reviewer.value
        if len(params) == 1:
            raise ValueError("update_settings_with_policy: nothing to update")
        await self._codex._ensure_initialized()
        await self._codex._client.request(
            "thread/settings/update",
            params,
            response_model=_ThreadSettingsUpdateResponse,
        )

    async def goal_set(self, objective: str) -> ThreadGoal | None:
        """Create or edit this thread's goal via ``thread/goal/set``.

        Sends only ``objective`` (+ ``threadId``) and ``origin: "user"``
        (the ``/goal`` command is a user action; see ``_GOAL_ORIGIN_USER``): on a thread with no goal
        this creates one (``status=active``, no budget, counters at 0); on an
        existing goal it edits the objective in place, keeping status, budget
        and counters. Budget and status are deliberately never sent — TwiCC's
        ``/goal`` surface is objective-only.
        """
        await self._codex._ensure_initialized()
        response = await self._codex._client.request(
            "thread/goal/set",
            {"threadId": self.id, "objective": objective, "origin": _GOAL_ORIGIN_USER},
            response_model=_ThreadGoalEnvelope,
        )
        return response.goal

    async def set_automatic_goal_status(self, status: str) -> ThreadGoal | None:
        await self._codex._ensure_initialized()
        response = await self._codex._client.request(
            "thread/goal/set", {"threadId": self.id, "status": status, "origin": "automatic"},
            response_model=_ThreadGoalEnvelope,
        )
        return response.goal

    async def goal_clear(self) -> bool:
        """Delete this thread's goal via ``thread/goal/clear``.

        Returns the server's ``cleared`` flag (``False`` when there was no
        goal to remove).
        """
        await self._codex._ensure_initialized()
        response = await self._codex._client.request(
            "thread/goal/clear",
            {"threadId": self.id, "origin": _GOAL_ORIGIN_USER},
            response_model=_ThreadGoalClearResponse,
        )
        return response.cleared

    async def inject_user_message(self, text: str) -> None:
        """Append a synthetic user message to the thread via ``thread/inject_items``.

        Appends a ``message`` (role=user) item without starting or steering a
        turn. A successful RPC response does not guarantee persistence after a
        failed turn; terminal error recovery reads task_complete.error instead.
        TwiCC uses this for command transcript gaps:

        - ``/goal clear`` and ``/compact`` write no "the user asked" rollout
          line, so their injected item is relabelled as a real ``user_message``;
        See ``CodexSessionCompute._transform_inline_provider`` for the
        rewrite.
        """
        await self.inject_message(text)

    async def inject_message(
        self,
        text: str,
        *,
        role: Literal["user", "developer"] = "user",
        thread_id: str | None = None,
    ) -> None:
        """Append one text ``message`` item to a thread via ``thread/inject_items``.

        Starts or steers no turn: during an active turn Codex queues the item
        as pending input for the next model request, otherwise it records it
        in the history. ``role="developer"`` carries TwiCC's auto-deny reason
        (``docs/plans/2026-11-23-codex-yolo-approval-auto-deny-spec.md`` §4).
        ``thread_id`` targets another thread of the same app-server (a
        sub-agent's); ``None`` means this thread. Like the goal RPCs,
        ``thread/inject_items`` has no generated SDK wrapper; errors (an
        ``openai_codex.errors.JsonRpcError``) propagate unchanged.
        """
        await self._codex._ensure_initialized()
        await self._codex._client.request(
            "thread/inject_items",
            {
                "threadId": thread_id or self.id,
                "items": [
                    {
                        "type": "message",
                        "role": role,
                        "content": [{"type": "input_text", "text": text}],
                    }
                ],
            },
            response_model=_ThreadInjectItemsResponse,
        )


# Turn-less notifications (``account/rateLimits/updated``, ``thread/status/changed``,
# ...) a client keeps for ``next_notification()``. TwiCC reads turn streams, the
# goal route and approval requests, never this queue: past this count the
# oldest item is dropped.
GLOBAL_NOTIFICATION_BACKLOG = 64


class _DroppingNotificationQueue(queue.Queue):
    """A ``queue.Queue`` that keeps only its newest ``max_items`` items.

    ``put`` never blocks: for ``queue.Queue`` the queue has no size limit
    (``maxsize`` 0), and its storage is a ``deque(maxlen=max_items)`` that
    drops the oldest item. Never use ``Queue(maxsize=...)`` here: once full, it
    blocks the SDK's single reader thread, so every response, turn event and
    approval request of the client.
    """

    def __init__(self, max_items: int) -> None:
        self._max_items = max_items
        super().__init__()

    def _init(self, maxsize: int) -> None:
        self.queue = deque(maxlen=self._max_items)


def _drop_tracebacks(exc: BaseException) -> None:
    """Clear the traceback of ``exc`` and of every exception chained to it or grouped in it.

    Messages, types, causes, contexts and groups stay: only the frames go.
    """
    pending = [exc]
    seen: set[int] = set()
    while pending:
        item = pending.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        item.__traceback__ = None
        pending.extend(linked for linked in (item.__cause__, item.__context__) if linked is not None)
        if isinstance(item, BaseExceptionGroup):
            pending.extend(item.exceptions)


def _detached_copy(exc: BaseException) -> BaseException:
    """A copy of ``exc`` with the same type, arguments, attributes, cause and context, and no traceback.

    Falls back to ``exc`` itself for an exception that its own arguments cannot rebuild.
    The copies share the cause and context objects. That is safe: ``_drop_tracebacks``
    cleared their frames, and nobody raises them, so no frame attaches to them later.
    Raising a copy inside an ``except`` block sets that copy's own ``__context__`` only.
    """
    try:
        clone = copy.copy(exc)
    except Exception:
        return exc
    if type(clone) is not type(exc):
        return exc
    clone.__cause__ = exc.__cause__
    clone.__context__ = exc.__context__
    clone.__suppress_context__ = exc.__suppress_context__
    clone.__traceback__ = None
    return clone


def _replace_in_queue(items: queue.Queue, exc: BaseException) -> None:
    """Replace every ``exc`` waiting in ``items`` by its own detached copy.

    The copies are made outside the queue's mutex (see the lock-order rule in
    ``install_router_hygiene``); a consumer may take ``exc`` in between.
    """
    with items.mutex:
        count = sum(1 for item in items.queue if item is exc)
    if not count:
        return
    copies = [_detached_copy(exc) for _ in range(count)]
    with items.mutex:
        for index, item in enumerate(items.queue):
            if item is exc and copies:
                items.queue[index] = copies.pop()


def _is_reply_write_failure(exc: BaseException) -> bool:
    """Whether ``exc`` is an I/O error of ``CodexClient._write_message`` (the answer to a server request).

    It happens when ``close()`` shuts the app-server's stdin while the reader
    thread answers an approval: a broken pipe or a write to a closed file.
    """
    if not isinstance(exc, (OSError, ValueError)):
        return False
    frame_tb = exc.__traceback__
    while frame_tb is not None:
        code = frame_tb.tb_frame.f_code
        if code.co_name == "_write_message" and frame_tb.tb_frame.f_globals.get("__name__") == "openai_codex.client":
            return True
        frame_tb = frame_tb.tb_next
    return False


def install_router_hygiene(client: CodexClient) -> None:
    """Bound the turn-less queue of ``client`` and detach its transport failure from its frames.

    Call it before the client starts (its reader thread uses both). A second
    call does nothing. When the transport closes, the reader thread passes the
    exception it caught to ``MessageRouter.fail_all``, which stores that one
    object in every turn state, request waiter, goal route and queue. Its
    traceback holds the reader's frames, so ``client``. A turn subscription
    still alive then (a handle built but never streamed, a low-level consumer)
    has a ``weakref.finalize`` entry that holds its turn state, and the
    finalize registry is a GC root: the closed client, its approval handler
    (the whole agent) and every buffered event stayed in memory until the
    process ended.

    So the wrapper clears the traceback first, then gives each place that
    received the exception its own copy, without traceback. A consumer that
    raises its copy attaches its own frames (its turn handle, the request's
    client) to that copy only: a copy stored for a consumer that never reads
    it stays free of frames.

    It also gives the router a :class:`_TurnCondition`, so that a turn stream
    waits for its next event without a thread (see :func:`next_turn_event`).
    """
    router = client._router
    if getattr(router, "_twicc_hygiene_installed", False):
        return
    router._twicc_hygiene_installed = True
    router._global_notifications = _DroppingNotificationQueue(GLOBAL_NOTIFICATION_BACKLOG)
    # Same lock: every router method takes ``_lock`` or ``_turn_condition`` by attribute at
    # call time, and no thread waits on the original condition before the client starts.
    router._turn_condition = _TurnCondition(router._lock)
    fail_all = router.fail_all

    def fail_all_without_tracebacks(exc: BaseException) -> None:
        if _is_reply_write_failure(exc):
            # ``close()`` shut stdin while an approval answer was being written: expected.
            logger.debug("Codex SDK reader thread stopped: the server-request answer could not be written (%r)", exc)
        elif not isinstance(exc, TransportClosedError):
            # Not a plain transport close (an approval handler bug, an invalid
            # JSON-RPC line, ...): keep its frames in the log before they go.
            # Logged as text: a log record that keeps ``exc_info`` keeps the frames.
            logger.warning(
                "Codex SDK reader thread stopped on an unexpected error:\n%s",
                "".join(traceback.format_exception(exc)).rstrip(),
            )
        _drop_tracebacks(exc)
        # LOCK ORDER: never hold ``router._lock`` while taking a goal route's
        # ``_condition`` or a queue's mutex, and make the copies outside every
        # lock. A goal route can hold its ``_condition`` when a GC pass runs a
        # turn-subscription finalizer, which takes ``router._lock``: the
        # reverse order would deadlock the reader thread and its callers. The
        # original ``fail_all`` follows the same rule. A consumer may read the
        # shared exception before its copy lands: that costs memory, not
        # correctness. Every loop over a router container iterates a list: a GC
        # pass (any allocation) can run a finalizer that prunes ``_turn_states``.
        with router._lock:
            # Taken before ``fail_all`` clears these registries.
            waiters = [*list(router._response_waiters.values()), *list(router._login_notifications.values())]
            goal_routes = list(router._goal_operations.values())
        fail_all(exc)
        with router._lock:
            pending_threads = [
                thread_id for thread_id, failure in list(router._pending_turn_requests.items()) if failure is exc
            ]
            turn_slots = [
                (state, index)
                for state in list(router._turn_states.values())
                for index, event in list(state.events.items())
                if event is exc
            ]
        pending_copies = [_detached_copy(exc) for _ in pending_threads]
        turn_copies = [_detached_copy(exc) for _ in turn_slots]
        with router._lock:
            for thread_id, clone in zip(pending_threads, pending_copies, strict=True):
                if router._pending_turn_requests.get(thread_id) is exc:
                    router._pending_turn_requests[thread_id] = clone
            for (state, index), clone in zip(turn_slots, turn_copies, strict=True):
                if state.events.get(index) is exc:
                    state.events[index] = clone
        for waiter in (*waiters, router._global_notifications):
            _replace_in_queue(waiter, exc)
        for goal_route in goal_routes:
            clone = _detached_copy(exc)
            with goal_route._condition:
                if goal_route._failure is exc:
                    goal_route._failure = clone
            _replace_in_queue(goal_route._notifications, exc)

    router.fail_all = fail_all_without_tracebacks


def release_router_state(client: CodexClient) -> None:
    """Drop what the router of a closed ``client`` keeps for consumers that will never read it.

    Closes the hidden low-level turn consumers (their ``weakref.finalize``
    entries go with them), forgets the completed turn states and empties the
    turn-less queue. A turn still streaming keeps its state: a late
    ``fail_all`` must still reach its consumer, which would block forever
    otherwise. Live handles keep their own state object, so their stream
    behaves as before. The router stays usable if the client restarts.
    """
    router = getattr(client, "_router", None)
    if not isinstance(router, MessageRouter):
        return
    with router._lock:
        hidden_consumers = list(router._turn_notifications.values())
    for subscription in hidden_consumers:
        subscription.close()
    with router._lock:
        for turn_id, state in list(router._turn_states.items()):
            if state.completed:
                del router._turn_states[turn_id]
    while True:
        try:
            router._global_notifications.get_nowait()
        except queue.Empty:
            break


# ---------------------------------------------------------------------------
# Waits off the default executor (see the module doc, "WAITS")
# ---------------------------------------------------------------------------


def _resolve_waiter(waiter: asyncio.Future) -> None:
    if not waiter.done():
        waiter.set_result(None)


class AsyncWaiters:
    """asyncio futures that any thread resolves when the state they wait on changes.

    Not thread-safe by itself: its owner calls every method under its own lock,
    the same lock that guards the waited state. A coroutine checks the state and
    calls :meth:`add` under that lock, and every change of the state calls
    :meth:`wake_all` under it too: no wakeup gets lost in between.
    """

    __slots__ = ("_waiters",)

    def __init__(self) -> None:
        self._waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Future]] = []

    def __len__(self) -> int:
        return len(self._waiters)

    def add(self) -> asyncio.Future:
        """A new future of the running loop, resolved by the next :meth:`wake_all`."""
        loop = asyncio.get_running_loop()
        waiter = loop.create_future()
        self._waiters.append((loop, waiter))
        return waiter

    def discard(self, waiter: asyncio.Future) -> None:
        """Forget ``waiter`` (its coroutine was cancelled). No-op once woken."""
        self._waiters = [entry for entry in self._waiters if entry[1] is not waiter]

    def wake_all(self) -> None:
        """Resolve every waiter, from any thread, and forget them all."""
        waiters, self._waiters = self._waiters, []
        for loop, waiter in waiters:
            try:
                loop.call_soon_threadsafe(_resolve_waiter, waiter)
            except RuntimeError:
                pass   # its loop is closed: nothing awaits that future any more


class _TurnCondition(threading.Condition):
    """The router's turn condition, which also wakes the asyncio turn streams.

    The SDK notifies it, under the router lock, at every change a turn stream
    waits for: a routed turn event, ``fail_all``, a closed subscription.
    """

    def __init__(self, lock: threading.RLock) -> None:
        super().__init__(lock)
        self.async_waiters = AsyncWaiters()

    def notify(self, n: int = 1) -> None:
        super().notify(n)   # raises, as before, when the caller does not hold the lock
        self.async_waiters.wake_all()

    def notify_all(self) -> None:
        # CPython's ``notify_all`` calls ``notify``, which already woke the waiters: this
        # second wake finds an empty list. It stays so that no wakeup depends on that detail.
        super().notify_all()
        self.async_waiters.wake_all()


async def next_turn_event(subscription: _TurnSubscription) -> Notification:
    """``subscription.next()`` without a thread: the coroutine sleeps while the turn has no new event.

    ``_TurnSubscription.next`` blocks while its cursor is at the end of the turn
    events, the subscription is open and the turn is not completed. Under the
    router lock, this checks that same condition. When ``next`` would not
    block, it runs it (it returns the event or raises exactly as before).
    Otherwise it awaits a future that the router's :class:`_TurnCondition`
    resolves at the next change.

    Every call suspends at least once: an event already buffered is taken only
    after an ``asyncio.sleep(0)``. A backlog of thousands of events then never
    drains in one loop slice (the consumers do not always suspend). The
    suspension comes before ``next``: a cancellation there loses no event.
    """
    condition = subscription._router._turn_condition
    if not isinstance(condition, _TurnCondition):
        raise TypeError(
            "This Codex client's router has no async wakeups: build it as a TwiccAsyncCodex "
            "(install_router_hygiene), never wait for a turn event on a thread.",
        )
    suspended = False
    while True:
        with condition:
            state = subscription._state
            ready = subscription._closed or state.completed or subscription._cursor != state.next_event
            if ready and suspended:
                return subscription.next()
            waiter = None if ready else condition.async_waiters.add()
        if waiter is None:
            await asyncio.sleep(0)
        else:
            try:
                await waiter
            except BaseException:
                with condition:
                    condition.async_waiters.discard(waiter)
                raise
        suspended = True


class TwiccAsyncTurnHandle(AsyncTurnHandle):
    """``AsyncTurnHandle`` whose stream waits for events without a thread.

    The SDK's ``stream()`` runs each blocking ``_TurnSubscription.next`` through
    ``asyncio.to_thread``: one default-executor thread for the whole turn. This
    is the same loop, with :func:`next_turn_event` for the wait. ``run()`` (inherited) reads
    this stream.
    """

    __slots__ = ()

    async def stream(self) -> AsyncIterator[Notification]:
        await self._codex._ensure_initialized()
        try:
            while True:
                event = await next_turn_event(self._subscription)
                yield event
                if (
                    event.method == "turn/completed"
                    and isinstance(event.payload, TurnCompletedNotification)
                    and event.payload.turn.id == self.id
                ):
                    break
        finally:
            self._subscription.close()


class TwiccCodexClient(CodexClient):
    """``CodexClient`` whose reader thread parses each app-server line with ``orjson``.

    ``_read_message`` is the SDK's, with a binary ``readline`` and ``orjson.loads``
    instead of a text ``readline`` and ``json.loads``: it skips the UTF-8 decode
    of the line and parses about three times faster, on the reader thread that
    runs once per notification. When orjson refuses a line, the line goes
    through the SDK's exact path (UTF-8 decode, stdlib ``json.loads``), so the
    result and the errors stay the SDK's. orjson refuses what the stdlib accepts
    for ``NaN``/``Infinity``, lone surrogate escapes and nesting deeper than
    1024; the app-server (Rust ``serde_json``) writes none of them.

    Known differences, all on input the app-server never writes (it writes
    valid UTF-8, ends lines with ``\\n`` and escapes control characters):

    - an integer beyond 64 bits becomes a float (orjson);
    - a lone ``\\r`` does not end a line (text mode's universal newlines do);
      a valid ``\\r\\n`` line gives the same parsed message (an invalid one
      keeps its ``\\r`` in the ``CodexError`` text);
    - invalid UTF-8 raises the same ``UnicodeDecodeError``, at the bad line;
      the parent raises it when it decodes the pipe chunk, maybe one read
      earlier, with another position in the message.

    Reading ``stdout.buffer`` under the SDK's ``Popen(text=True)`` is safe:
    ``_read_message`` is the only code that reads the process stdout, from the
    start of the process (``tests/test_codex_stdout_reader.py`` checks it), so
    the ``TextIOWrapper`` never holds decoded text that the binary read would
    skip. stdin stays in text mode for the SDK's writes.

    Keep this method in step with ``CodexClient._read_message``: the tests pin
    the parent's source and compare both on real streams.
    """

    def _read_message(self) -> dict[str, Any]:
        if self._proc is None or self._proc.stdout is None:
            raise TransportClosedError("Codex process is not running")

        line = self._proc.stdout.buffer.readline()
        if not line:
            raise TransportClosedError(
                f"Codex process closed stdout. stderr_tail={self._stderr_tail()[:2000]}"
            )

        try:
            message = orjson.loads(line)
        except orjson.JSONDecodeError:
            # The SDK's own path, on the text its text-mode ``readline`` returns.
            text = line.decode("utf-8")
            try:
                message = json.loads(text)
            except json.JSONDecodeError as exc:
                raise CodexError(f"Invalid JSON-RPC line: {text!r}") from exc

        if not isinstance(message, dict):
            raise CodexError(f"Invalid JSON-RPC payload: {message!r}")
        return message


class TwiccAsyncCodexClient(AsyncCodexClient):
    """``AsyncCodexClient`` whose blocking calls run on ``CODEX_WAITS``, not the default executor.

    Each in-flight call holds one thread until the app-server answers. Above
    the pool's limit, Codex calls queue behind each other only.

    Its transport is a :class:`TwiccCodexClient` (``orjson`` reader).
    """

    def __init__(self, config: CodexConfig | None = None) -> None:
        super().__init__(config=config)
        # ``AsyncCodexClient.__init__`` builds a plain ``CodexClient`` and nothing
        # else. Nothing has started yet (no process, no thread): replace it.
        # ``CodexAgent`` and the hermetic runs patch ``_sync._approval_handler``
        # later, on this instance.
        self._sync = TwiccCodexClient(config=config)

    async def _call_sync(self, fn, /, *args, **kwargs):
        return await CODEX_WAITS.run(fn, *args, **kwargs)


class TwiccAsyncCodex(AsyncCodex):
    """``AsyncCodex`` whose ``*_with_policy`` methods return :class:`TwiccAsyncThread`.

    Every TwiCC client that runs turns is one, so the router hygiene (see the
    module doc) applies to all of them: interactive agents and hermetic calls.
    Its RPCs run on ``CODEX_WAITS`` and its turn streams wait without a
    thread (see the module doc, "WAITS").
    """

    def __init__(self, config: CodexConfig | None = None) -> None:
        super().__init__(config=config)
        # ``AsyncCodex.__init__`` builds a plain ``AsyncCodexClient``. Nothing has
        # started yet (no process, no thread): replace it by TwiCC's client.
        self._client = TwiccAsyncCodexClient(config=config)
        install_router_hygiene(self._client._sync)

    async def close(self) -> None:
        try:
            await super().close()
        finally:
            # Also on cancellation: CodexAgent bounds the close with a timeout.
            release_router_state(self._client._sync)

    async def thread_set_name(
        self,
        thread_id: str,
        name: str,
    ) -> ThreadSetNameResponse:
        """Rename a persisted thread without loading its rollout.

        The high-level SDK exposes ``set_name`` only on ``AsyncThread``, which
        tempts callers to run an unnecessary ``thread/resume`` just to obtain
        that object. Its typed client already exposes the underlying
        ``thread/name/set`` RPC, and the app-server applies it directly to the
        metadata store, so forward to that method instead.
        """
        await self._ensure_initialized()
        return await self._client.thread_set_name(thread_id, name)

    async def thread_start_with_policy(
        self,
        *,
        sandbox: SandboxMode | None = None,
        approval_policy: AskForApproval | None = None,
        approvals_reviewer: ApprovalsReviewer | None = None,
        cwd: str | None = None,
        config: dict[str, Any] | None = None,
        model: str | None = None,
        ephemeral: bool | None = None,
        developer_instructions: str | None = None,
        service_tier: str | None = None,
    ) -> TwiccAsyncThread:
        """Start a new thread with fine-grained approval/sandbox.

        ``developer_instructions`` lands in the thread rollout as a
        ``developer``-role message and is replayed on every subsequent
        turn, including after ``thread_resume`` (the Codex protocol keeps
        the original block when resume does not re-pass the field).
        """
        await self._ensure_initialized()
        params = ThreadStartParams(
            approval_policy=approval_policy,
            approvals_reviewer=approvals_reviewer,
            config=config,
            cwd=cwd,
            developer_instructions=developer_instructions,
            ephemeral=ephemeral,
            model=model,
            sandbox=sandbox,
            service_tier=service_tier,
        )
        started = await self._client.thread_start(params)
        thread = TwiccAsyncThread(self, started.thread.id)
        thread.initial_model = getattr(started, "model", None)
        thread.start_response = started
        return thread

    async def thread_resume_with_policy(
        self,
        thread_id: str,
        *,
        sandbox: SandboxMode | None = None,
        approval_policy: AskForApproval | None = None,
        approvals_reviewer: ApprovalsReviewer | None = None,
        cwd: str | None = None,
        config: dict[str, Any] | None = None,
        model: str | None = None,
        service_tier: str | None = None,
    ) -> TwiccAsyncThread:
        """Resume an existing thread with fine-grained approval/sandbox.

        The resumed thread's model is sticky server-side; leave ``model``
        unset to keep whichever model the thread was started with. The
        response carries no turns (see :func:`resume_excluding_turns`).
        """
        await self._ensure_initialized()

        async def resume(exclude_turns: bool) -> ThreadResumeResponse:
            params = ThreadResumeParams(
                thread_id=thread_id,
                approval_policy=approval_policy,
                approvals_reviewer=approvals_reviewer,
                config=config,
                cwd=cwd,
                exclude_turns=True if exclude_turns else None,
                model=model,
                sandbox=sandbox,
                service_tier=service_tier,
            )
            return await self._client.thread_resume(thread_id, params)

        resumed = await resume_excluding_turns(resume)
        return TwiccAsyncThread(self, resumed.thread.id)
