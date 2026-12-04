"""Reserve a saved session's next turn without blocking its control lane.

All registry changes run synchronously on the backend event loop. The original
send task owns its payload, attachment refs and delivery receipt while parked.
"""

import asyncio
import logging
from collections import OrderedDict
from time import monotonic
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from uuid import uuid4

from twicc.thread_lanes import thread_lane_task

from .send_lanes import send_lane
from .states import AgentState


class GateError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(eq=False)
class Reservation:
    session_id: str
    request_id: str
    destination_project_id: str | None
    agent: object
    reconciliation_required: bool = False
    on_wait_change: object = None
    superseded_goal: bool = False
    executing: bool = False
    cancelled: bool = False
    boundary: object = None
    preparing: asyncio.Event | None = None
    permission_mode: str | None = None
    paused_goal: object = None


@dataclass(eq=False)
class Ticket:
    session_id: str
    request_id: str | None
    origin: str
    changes_goal: bool = False
    retryable: bool = False
    retrying: bool = False
    ticket_id: str = field(default_factory=lambda: str(uuid4()))
    retained: bool = False
    moved: bool = False
    permission_mode: str | None = None
    intercepted: bool = False
    expected_project: str | None = None
    release_checked: asyncio.Future | None = None
    delivery_result: asyncio.Future | None = None
    native: bool = False
    recovery: object = None
    on_retained: Callable[[str, str], None] | None = None
    browser_sender: str | None = None
    reconnected_reply: Callable[[dict], Awaitable[None]] | None = None

    def retain(self):
        self.retained = True
        self.intercepted = True
        if self.on_retained and self.request_id:
            self.on_retained(self.session_id, self.request_id)
            self.on_retained = None


@dataclass
class _Session:
    reservation: Reservation | None = None
    tickets: list[Ticket] = field(default_factory=list)
    admitting: Ticket | None = None
    maintenance: int = 0
    deferred_maintenance: Callable[[asyncio.Event], None] | None = None
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    failed: bool = False
    shutting_down: bool = False
    destination: str | None = None
    known: bool = True
    location_fence: bool = False
    generation: int = 0
    permission_mode: str | None = None
    paused_goal: object = None

    def notify(self):
        self.changed.set()
        self.changed = asyncio.Event()
        if self.reservation and self.reservation.on_wait_change and not self.reservation.executing:
            queued = sum(ticket is not self.admitting for ticket in self.tickets)
            self.reservation.on_wait_change(queued, bool(getattr(self.reservation.agent, "pending_requests", ())))
        if (self.deferred_maintenance and not self.reservation and self.known
                and all(ticket.retained for ticket in self.tickets)):
            schedule = self.deferred_maintenance
            self.deferred_maintenance = None
            schedule(_maintenance_shutdown)


# A scheduled settings check can outlive its idle session slot while it waits for the send lane.
_maintenance_shutdown = asyncio.Event()
_sessions: dict[str, _Session] = {}
_active: ContextVar = ContextVar("move_send_admission", default=None)


def _live_agent(session_id):
    from .registry import get_agent_manager_registry

    manager = get_agent_manager_registry().find_manager_for_session(session_id)
    return manager.get_live_agent(session_id) if manager else None


def state_changed(session_id):
    if (slot := _sessions.get(session_id)) and slot.reservation:
        slot.notify()


def _clean(session_id, slot):
    idle = not (slot.tickets or slot.reservation or slot.paused_goal or slot.maintenance)
    if slot.known and idle and _sessions.get(session_id) is slot:
        _sessions.pop(session_id, None)


def reserve(session_id, request_id, *, destination_project_id=None):
    slot = _sessions.setdefault(session_id, _Session())
    if slot.reservation:
        raise GateError("move_busy")
    if slot.failed and slot.destination != destination_project_id:
        raise GateError("move_send_retained")
    agent = _live_agent(session_id)
    reservation = Reservation(session_id, request_id, destination_project_id, agent)
    if hasattr(type(agent), "capture_move_boundary"):
        reservation.boundary = agent.capture_move_boundary()
    reservation.superseded_goal = any(t.changes_goal for t in slot.tickets if t is not slot.admitting)
    reservation.reconciliation_required = not slot.known
    reservation.paused_goal = slot.paused_goal
    reservation.permission_mode = slot.permission_mode
    for ticket in slot.tickets:
        if ticket is not slot.admitting:
            ticket.intercepted = True
        if ticket.expected_project:
            if not ticket.release_checked.done():
                ticket.release_checked.set_result(False)
            ticket.release_checked = None
            ticket.expected_project = None
            ticket.retain()
    slot.generation += 1
    slot.reservation = reservation
    _adopt_parked(session_id)
    slot.notify()
    return reservation


def _adopt_parked(session_id):
    # A settings restart may own a send while the session has no live agent.
    from twicc.providers.claude_code.agent.manager import get_claude_code_agent_manager
    get_claude_code_agent_manager().adopt_parked_for_move(session_id)


@contextmanager
def maintenance_admission(session_id, *, when_ready):
    """State callbacks may already own the manager lock. Never park that lock."""
    slot = _sessions.setdefault(session_id, _Session())
    if slot.shutting_down:
        yield False
        return
    if slot.reservation or not slot.known:
        # A settings recheck reads the latest values. One callback covers repeated idle notifications.
        slot.deferred_maintenance = when_ready
        yield False
        return
    slot.deferred_maintenance = None
    slot.maintenance += 1
    try:
        yield True
    finally:
        slot.maintenance -= 1
        slot.notify()
        _clean(session_id, slot)


def cancel_wait(reservation):
    slot = _sessions.get(reservation.session_id)
    if not slot or slot.reservation is not reservation or reservation.executing:
        return False
    reservation.cancelled = True
    slot.notify()
    return True


async def wait_until_movable(reservation, *, after_turn=True):
    slot = _sessions[reservation.session_id]
    prepared = False
    while True:
        if slot.shutting_down or reservation.cancelled or slot.reservation is not reservation:
            raise GateError("move_cancelled")
        agent = _live_agent(reservation.session_id)
        if agent is not reservation.agent:
            raise GateError("move_changed")
        if not after_turn and agent is not None and agent.state != AgentState.USER_TURN:
            raise GateError("move_changed")
        changed = slot.changed
        if slot.admitting is None and not slot.maintenance:
            _adopt_parked(reservation.session_id)
            if not prepared and agent and agent.state != AgentState.STARTING:
                prepared = True
                if hasattr(type(agent), "prepare_move_boundary"):
                    reservation.preparing = asyncio.Event()
                    try:
                        await agent.prepare_move_boundary(reservation)
                    finally:
                        reservation.preparing.set()
                    continue
            if prepared and hasattr(type(agent), "verify_move_boundary"):
                agent.verify_move_boundary(reservation)
            if agent is None or agent.state == AgentState.USER_TURN:
                reservation.executing = True
                return agent
        await changed.wait()


async def arm_location_change(reservation, target):
    """Persist the original target before control I/O. finish clears a confirmed fence."""
    from twicc.providers.claude_code.agent.move_recovery import begin_location_change

    _sessions[reservation.session_id].location_fence = True
    # SQLite runs on a worker thread. Let this commit settle before finish
    # clears the fence, including during task cancellation at shutdown.
    write = asyncio.create_task(begin_location_change(target))
    cancellation = None
    while not write.done():
        try:
            await asyncio.shield(write)
        except asyncio.CancelledError as exc:
            cancellation = exc
    write.result()
    if cancellation is not None:
        raise cancellation


async def finish(reservation, outcome, *, location_known=True):
    slot = _sessions.get(reservation.session_id)
    if not slot or slot.reservation is not reservation:
        return
    if reservation.preparing:
        await reservation.preparing.wait()
    if reservation.reconciliation_required or not location_known:
        outcome, location_known = "failed", False
    if reservation.superseded_goal:
        reservation.paused_goal = None
    try:
        if reservation.paused_goal and location_known:
            agent = _live_agent(reservation.session_id)
            if agent is not None:
                await agent.resume_move_goal(reservation)
                reservation.paused_goal = None
    except Exception:
        outcome = "failed"
        raise
    finally:
        persistence_error = None
        if not location_known or slot.location_fence:
            from twicc.providers.claude_code.agent.move_recovery import save_location_fence
            try:
                await save_location_fence(reservation.session_id, reservation.destination_project_id,
                                          uncertain=not location_known)
            except BaseException as exc:
                # The durable fence can no longer certify either result.
                outcome, location_known, persistence_error = "failed", False, exc
            slot.location_fence = not location_known
        slot.paused_goal = reservation.paused_goal
        slot.permission_mode = reservation.permission_mode
        # A cancelled retry cannot authorize sends kept after a previous failure.
        if outcome != "cancelled" or not slot.failed:
            slot.failed = outcome == "failed"
            slot.destination = reservation.destination_project_id
            slot.known = location_known
        for ticket in slot.tickets:
            if ticket is not slot.admitting:
                if slot.failed:
                    ticket.retain()
                else:
                    ticket.retained = False
                ticket.moved |= outcome == "success"
                if outcome == "success":
                    ticket.permission_mode = reservation.permission_mode
        slot.reservation = None
        slot.notify()
        _clean(reservation.session_id, slot)
        if persistence_error is not None:
            if isinstance(persistence_error, Exception):
                raise GateError("move_recovery_unavailable") from persistence_error
            raise persistence_error


async def confirm_location(reservation, project_id, *, policy_confirmed):
    """The coordinator verifies native cwd and policy. Also require the current row and exact agent."""
    slot = _sessions.get(reservation.session_id)
    if not slot or slot.reservation is not reservation or not policy_confirmed or not project_id:
        return False
    row_project = await _project(reservation.session_id)
    if (row_project != project_id or slot.reservation is not reservation
            or _live_agent(reservation.session_id) is not reservation.agent):
        return False
    reservation.reconciliation_required = False
    slot.known = True
    return True


def note_move_permission(session_id, mode):
    """Remember the adapter's effective policy for pre-move sends only."""
    slot = _sessions.get(session_id)
    if slot and slot.reservation:
        slot.reservation.permission_mode = mode


def unconfirmed_destination(session_id):
    """Expose the retry target even when an uncertain session has no held sends."""
    slot = _sessions.get(session_id)
    return slot.destination if slot and not slot.known else None


def is_move_destination(session_id, project_id):
    """Does an active or unconfirmed move rely on this destination's native file?"""
    slot = _sessions.get(session_id)
    if slot is None:
        return False
    reservation = slot.reservation
    if reservation:
        return reservation.destination_project_id == project_id
    return not slot.known and slot.destination == project_id


def held_sends(session_id):
    slot = _sessions.get(session_id)
    return [
        {"ticket_id": t.ticket_id, "request_id": t.request_id, "origin": t.origin,
         **({"delivery_state": "held" if t.recovery.phase == "held" else "uncertain"} if t.recovery else {})}
        for t in slot.tickets if t.retained
    ] if slot else []


async def _project(session_id):
    from twicc.core.models import Session
    return await Session.objects.filter(pk=session_id, stale=False).values_list("project_id", flat=True).afirst()


async def send_here(session_id, ticket_id, project_id):
    slot = _sessions.get(session_id)
    if not slot or slot.reservation or not project_id:
        raise GateError("move_changed")
    generation = slot.generation
    if await _project(session_id) != project_id:
        raise GateError("move_changed")
    if _sessions.get(session_id) is not slot or slot.reservation or generation != slot.generation:
        raise GateError("move_changed")
    ticket = next((t for t in slot.tickets if t.ticket_id == ticket_id and t.retained), None)
    if not ticket:
        raise GateError("move_changed")
    if not slot.known:
        if slot.location_fence or not ticket.recovery or not await ticket.recovery.confirmed_project(project_id):
            raise GateError("move_changed")
    if (_sessions.get(session_id) is not slot or slot.reservation or generation != slot.generation
            or not ticket.retained):
        raise GateError("move_changed")
    slot.known = True
    ticket.expected_project = project_id
    ticket.retained = False
    checked = ticket.release_checked = asyncio.get_running_loop().create_future()
    result = ticket.delivery_result = asyncio.get_running_loop().create_future() if ticket.recovery else None
    slot.notify()
    if not await asyncio.shield(checked):
        raise GateError("move_changed")
    if result and (error := await asyncio.shield(result)):
        raise GateError(error)


def _can_enter(slot, ticket):
    if slot.reservation or ticket.retained:
        return False
    # Explicit send-here can select a single ticket among otherwise held sends.
    return next((t for t in slot.tickets if not t.retained and t is not slot.admitting), None) is ticket


async def _wait_for_release(slot, ticket, refs):
    from twicc.core.services.attachments import lifecycle

    while not _can_enter(slot, ticket):
        if slot.shutting_down:
            raise GateError("move_send_shutdown")
        event = slot.changed
        if refs:
            await asyncio.to_thread(lifecycle.touch_refs, refs, holder=lifecycle.HOLDER_SNAPSHOT)
            try:
                await asyncio.wait_for(event.wait(), 300)
            except TimeoutError:
                continue
        else:
            await event.wait()


def current_ticket(session_id):
    active = _active.get()
    if active and active[0] is asyncio.current_task() and active[1].session_id == session_id:
        return active[1]
    return None


async def release_provider_admission(session_id):
    """A drop may await its deferred receipt after the manager returns."""
    if current_ticket(session_id):
        await _active.get()[2].aclose()


def shutdown():
    """Wake parked callers before drop watchers and transports shut down."""
    global _maintenance_shutdown
    _maintenance_shutdown.set()
    _maintenance_shutdown = asyncio.Event()
    for slot in tuple(_sessions.values()):
        slot.shutting_down = True
        slot.deferred_maintenance = None
        slot.notify()


# A browser may lose the ACK on its original socket and reconnect after
# delivery. Only move-intercepted browser sends need a replayable ACK.
_browser_acks = OrderedDict()


def remember_browser_ack(session_id, request_id):
    ticket = current_ticket(session_id)
    if ticket and ticket.intercepted:
        remember_recovered_ack(session_id, request_id, ticket.origin, sender=ticket.browser_sender)


def remember_recovered_ack(session_id, request_id, origin, *, sender=None):
    if origin == "browser" and isinstance(request_id, str) and request_id:
        key = session_id, request_id
        if sender is None and key in _browser_acks:
            sender = _browser_acks[key][1]
        _browser_acks[key] = monotonic(), sender
        _browser_acks.move_to_end(key)
        _prune_acks()


def _prune_acks():
    while _browser_acks:
        timestamp, _ = next(iter(_browser_acks.values()))
        if len(_browser_acks) <= 4096 and monotonic() - timestamp <= 600:
            break
        _browser_acks.popitem(last=False)


def browser_acknowledged(session_id, request_id):
    _prune_acks()
    return isinstance(request_id, str) and (session_id, request_id) in _browser_acks


def browser_send_state(session_id, request_id):
    """Check one known snapshot without changing its ticket or reply connection."""
    if browser_acknowledged(session_id, request_id):
        return "accepted"
    if slot := _sessions.get(session_id):
        for ticket in slot.tickets:
            if ticket.origin == "browser" and ticket.request_id == request_id:
                if ticket.retained:
                    return "held"
                return "delivering" if slot.admitting is ticket else "pending"
    return "untracked"


def resume_browser_sends(sender, on_retained, reply):
    """Reconnect this page to the existing tickets. Changing sockets never starts delivery."""
    sends = []
    for session, slot in _sessions.items():
        for ticket in slot.tickets:
            if ticket.browser_sender != sender or not ticket.request_id:
                continue
            ticket.on_retained = on_retained
            ticket.reconnected_reply = reply
            if ticket.intercepted:
                sends.append({"session_id": session, "request_id": ticket.request_id,
                              "state": "held" if ticket.retained else "pending"})
    _prune_acks()
    for (session, request), (_, owner) in _browser_acks.items():
        if owner == sender:
            sends.append({"session_id": session, "request_id": request, "state": "accepted"})
    return sends


_native_tasks: set[asyncio.Task] = set()


def restore_location_fence(session_id, destination):
    slot = _sessions.setdefault(session_id, _Session())
    slot.known = False
    slot.failed = slot.location_fence = True
    slot.destination = destination


def restore_native(record):
    slot = _sessions.setdefault(record.session, _Session())
    if any(ticket.ticket_id == record.ticket for ticket in slot.tickets):
        return
    slot.failed = True
    slot.known = False
    if not slot.location_fence:
        slot.destination = record.destination
    retain_native(record.session, record.request, record.origin, record.send, recovery=record)


def retain_native(session_id, request_id, origin, deliver, *, refs=(), recovery=None):
    ticket = new_ticket(session_id, origin, request_id, native=True)

    if recovery:
        ticket.ticket_id = recovery.ticket
        ticket.recovery = recovery

    async def replay():
        while True:
            async with send_admission(session_id, origin=origin, ticket=ticket, refs=refs):
                try:
                    after_admission = await deliver()
                    if ticket.delivery_result and not ticket.delivery_result.done():
                        ticket.delivery_result.set_result(None)
                    break
                except Exception:
                    if not recovery:
                        raise
                    # Keep ownership across a provider refusal or an ambiguous write.
                    # A retry checks the durable phase and exact native UUID first.
                    logging.getLogger(__name__).warning("Native move input retained for %s", session_id, exc_info=True)
                    slot = _sessions[session_id]
                    slot.failed = True
                    slot.destination = recovery.destination
                    for waiting in slot.tickets:
                        waiting.retain()
                    ticket.retrying = True
                    ticket.expected_project = None
                    if ticket.delivery_result and not ticket.delivery_result.done():
                        ticket.delivery_result.set_result("move_send_retained" if recovery.phase == "held" else "move_send_uncertain")

        if recovery and after_admission:
            await after_admission()

    task = thread_lane_task(f"move-send:{session_id}", replay())
    _native_tasks.add(task)

    def ended(task):
        _native_tasks.discard(task)
        if ticket.delivery_result and not ticket.delivery_result.done():
            ticket.delivery_result.set_result("move_send_shutdown")
        if not task.cancelled() and (exception := task.exception()):
            if not isinstance(exception, GateError) or exception.code != "move_send_shutdown":
                logging.getLogger(__name__).error("Withdrawn delivery failed for %s", session_id, exc_info=exception)

    task.add_done_callback(ended)


def new_ticket(session_id, origin, request_id=None, *, native=False, on_retained=None):
    slot = _sessions.setdefault(session_id, _Session())
    if request_id and any(t.request_id == request_id and t.origin == origin and (not native or t is not slot.admitting)
                          for t in slot.tickets):
        raise GateError("move_send_retained")
    if not slot.known and not native:
        raise GateError("move_location_unconfirmed")
    ticket = Ticket(session_id, request_id, origin, native=native, on_retained=on_retained,
                    intercepted=bool(slot.reservation or slot.failed))
    if slot.failed:
        ticket.retain()
    if native:
        # The provider had admitted this message before every unsent local ticket.
        index = next((i for i, t in enumerate(slot.tickets) if not t.native), len(slot.tickets))
        slot.tickets.insert(index, ticket)
    else:
        slot.tickets.append(ticket)
    if slot.reservation:
        slot.notify()
    return ticket


class MoveWon(BaseException):
    """Unwind a pre-admission lookup without rejecting or releasing its payload."""


def before_provider_admission(session_id):
    ticket = current_ticket(session_id)
    if ticket and ticket.retryable and _sessions[session_id].reservation:
        raise MoveWon


def dispatch(session_id, deliver, *, origin, request_id=None, refs=(), text=None, on_retained=None, browser_sender=None):
    """Take FIFO order in the ingress frame, before the detached task starts."""
    ticket = new_ticket(session_id, origin, request_id, on_retained=on_retained)
    ticket.browser_sender = browser_sender
    ticket.retryable = True
    if not refs and isinstance(text, str) and text.lstrip().startswith("/"):
        from twicc.providers.codex.agent.hardcoded_commands import parse_hardcoded_command
        command = parse_hardcoded_command(text)
        ticket.changes_goal = bool(command and command.name == "goal" and command.args)
        if ticket.changes_goal and (reservation := _sessions[session_id].reservation):
            reservation.superseded_goal = True
    return _dispatch(ticket, deliver, refs)


async def _dispatch(ticket, deliver, refs):
    while True:
        try:
            async with send_admission(ticket.session_id, origin=ticket.origin, refs=refs, ticket=ticket):
                return await deliver()
        except MoveWon:
            # Final location, plan, and permission resolution run again after release.
            continue


@asynccontextmanager
async def send_admission(session_id, *, origin, request_id=None, refs=(), ticket=None) -> AsyncIterator[Ticket]:
    ticket = ticket or new_ticket(session_id, origin, request_id)
    slot = _sessions[session_id]
    ticket.retrying = False
    try:
        queued = False
        while True:
            # Join the ordinary lane immediately on the no-move path. This
            # preserves the order of control barriers and draft-id aliases.
            if queued or slot.reservation or slot.failed or ticket.moved or ticket.native:
                await _wait_for_release(slot, ticket, refs)
            async with AsyncExitStack() as lease:
                await lease.enter_async_context(send_lane(session_id))
                if slot.shutting_down:
                    raise GateError("move_send_shutdown")
                if not _can_enter(slot, ticket):
                    queued = True
                    continue
                if ticket.expected_project:
                    grant = ticket.release_checked
                    project = await _project(session_id)
                    if ticket.release_checked is not grant or ticket.retained or slot.reservation:
                        continue
                    if project != ticket.expected_project:
                        ticket.retain()
                        ticket.expected_project = None
                        ticket.release_checked.set_result(False)
                        slot.notify()
                        continue
                    ticket.release_checked.set_result(True)
                if slot.reservation:
                    continue
                slot.admitting = ticket
                def released():
                    slot.admitting = None
                    if not ticket.retrying:
                        slot.tickets.remove(ticket)
                    slot.notify()
                lease.callback(released)
                token = _active.set((asyncio.current_task(), ticket, lease))
                try:
                    yield ticket
                except MoveWon:
                    if ticket.changes_goal and slot.reservation:
                        slot.reservation.superseded_goal = True
                    ticket.retrying = True
                    ticket.intercepted = True
                    raise
                finally:
                    _active.reset(token)
                return
    finally:
        if ticket.release_checked and not ticket.release_checked.done():
            ticket.release_checked.set_result(False)
        if not ticket.retrying and ticket in slot.tickets:
            slot.tickets.remove(ticket)
            slot.notify()
        _clean(session_id, slot)
