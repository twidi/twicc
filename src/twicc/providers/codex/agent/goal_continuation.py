"""Consume runtime-owned goal turns and steer their physical IDs.

The SDK reader routes goal notifications before resolving RPC responses. Register
before goal/set: subscribing afterwards loses a fast first turn. Keep this SDK
private-API adapter here, outside the vendored package, for re-vendoring audits.
"""

from __future__ import annotations

import asyncio
import queue
import re
from collections.abc import AsyncIterator

from openai_codex import AsyncCodex
from openai_codex._inputs import RunInput, _normalize_run_input, _to_wire_input
from openai_codex._goal import _GoalOperationState
from openai_codex.errors import JsonRpcError
from openai_codex.generated.v2_all import ThreadGoalStatus, TurnSteerParams, TurnSteerResponse
from openai_codex.models import Notification

from ..provider_errors import CodexUiRuntimeError
from ..sdk_wrappers import AsyncWaiters

# Only explicit server rejections prove that retrying cannot duplicate input.
_TURN_MISMATCH = re.compile(r"expected active turn id `[^`]+` but found `[^`]+`")
GOAL_STEER_WAIT_SECONDS = 5.0


class _GoalRoute(_GoalOperationState):
    def is_finished(self) -> bool:
        # The SDK normally detaches at the first terminal goal event. TwiCC
        # can replace that goal while its stream consumer is still draining.
        # Keep this route until our consumer closes it, including across set/clear.
        return False


class _GoalNotifications(queue.Queue):
    """The goal route's notification queue, which also wakes its asyncio reader.

    Every ``put`` (a routed notification, ``fail``, the close marker) runs
    ``_put`` under the queue mutex.
    """

    def __init__(self) -> None:
        super().__init__()
        self.async_waiters = AsyncWaiters()

    def _put(self, item) -> None:
        super()._put(item)
        self.async_waiters.wake_all()


async def _next_goal_item(notifications: _GoalNotifications) -> Notification | BaseException:
    """``notifications.get()`` without a thread: the coroutine sleeps while the queue is empty.

    Every call suspends at least once, before it takes an item (as
    ``sdk_wrappers.next_turn_event``): a buffered backlog never drains in one
    loop slice, and a cancellation loses no item.
    """
    suspended = False
    while True:
        if suspended:
            try:
                return notifications.get_nowait()
            except queue.Empty:
                pass
        with notifications.mutex:
            waiter = None if notifications._qsize() else notifications.async_waiters.add()
        if waiter is None:
            await asyncio.sleep(0)
        else:
            try:
                await waiter
            except BaseException:
                with notifications.mutex:
                    notifications.async_waiters.discard(waiter)
                raise
        suspended = True


class GoalContinuation:
    def __init__(self, codex: AsyncCodex, thread_id: str) -> None:
        self.codex = codex
        self.thread_id = thread_id
        # A whole goal can last hours: its stream waits without a thread, never on
        # the default executor (see ``sdk_wrappers``, "WAITS").
        self.state = _GoalRoute(thread_id=thread_id, _notifications=_GoalNotifications())
        self.state.activate_turn_routing()
        codex._client._sync._router._register_goal(self.state)
        self.closed = False
        self.command_done = asyncio.Event()
        self.command_done.set()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.codex._client.unregister_goal_operation(self.state)
        self.state.finish()
        # Ends a stream still waiting for a notification: it raises the close marker.
        self.state.wake_notification_reader()

    async def _next_notification(self) -> Notification:
        """``_GoalOperationState.next_notification`` without a thread."""
        item = await _next_goal_item(self.state._notifications)
        if isinstance(item, BaseException):
            raise item
        return item

    async def steer(self, turn_input: RunInput, *, client_user_message_id: str | None = None) -> TurnSteerResponse:
        deadline = asyncio.get_running_loop().time() + GOAL_STEER_WAIT_SECONDS
        rejected_turn = None
        while True:
            if self.closed:
                raise CodexUiRuntimeError("Cannot steer: goal continuation has ended", "backend.codex.goalContinuationEnded")
            turn_id = self.state.current_turn()
            if turn_id is not None and turn_id != rejected_turn:
                try:
                    # Do not timeout the RPC and replay it: delivery would be ambiguous.
                    # Call the client directly rather than through an
                    # AsyncTurnHandle: since 0.155 its constructor opens a
                    # turn-notification subscription, and a handle built only to
                    # steer never drains it. This route already has its own
                    # consumer, so the subscription would buffer for nothing.
                    await self.codex._ensure_initialized()
                    if client_user_message_id is not None:
                        params = TurnSteerParams(
                            thread_id=self.thread_id, expected_turn_id=turn_id,
                            input=_to_wire_input(_normalize_run_input(turn_input)),
                            client_user_message_id=client_user_message_id,
                        )
                        return await self.codex._client.request(
                            "turn/steer", params.model_dump(by_alias=True, exclude_none=True, mode="json"),
                            response_model=TurnSteerResponse,
                        )
                    return await self.codex._client.turn_steer(
                        self.thread_id,
                        turn_id,
                        _to_wire_input(_normalize_run_input(turn_input)),
                    )
                except JsonRpcError as exc:
                    if exc.code != -32600 or not (
                        exc.message == "no active turn to steer" or _TURN_MISMATCH.fullmatch(exc.message)
                    ):
                        raise
                    rejected_turn = turn_id
            elif self.state.cleared or (self.state.status is not None and self.state.status != ThreadGoalStatus.active):
                raise CodexUiRuntimeError("Cannot steer: goal continuation has ended", "backend.codex.goalContinuationEnded")
            if asyncio.get_running_loop().time() >= deadline:
                raise CodexUiRuntimeError("Cannot steer: no active goal turn became available in time", "backend.codex.goalTurnUnavailable")
            # Read the router's state, not the slower UI stream consumer's handle.
            # This bounded wait creates no orphan blocking worker on cancellation.
            await asyncio.sleep(0.02)

    async def stream(self) -> AsyncIterator[Notification]:
        active_turn = None
        terminal = False
        try:
            while True:
                event = await self._next_notification()
                if event.method == "turn/started":
                    active_turn = event.payload.turn.id
                elif event.method == "turn/completed" and active_turn == event.payload.turn.id:
                    active_turn = None
                elif event.method == "thread/goal/updated":
                    terminal = event.payload.goal.status != ThreadGoalStatus.active
                elif event.method == "thread/goal/cleared":
                    terminal = True
                yield event
                if terminal and active_turn is None:
                    # A goal command may clear then replace the goal, or await
                    # transcript injection after clear. Do not settle midway.
                    await self.command_done.wait()
                    # The reader may already have queued a complete replacement
                    # goal. Drain those events before deciding to detach.
                    if not self.state._notifications.empty():
                        continue
                    if self.state.current_turn() is None and (
                        self.state.cleared
                        or (self.state.status is not None and self.state.status != ThreadGoalStatus.active)
                    ):
                        return
                    terminal = False
        finally:
            self.close()
