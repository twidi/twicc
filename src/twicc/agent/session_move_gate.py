"""Reserve a saved session's next turn without blocking its control lane.

All registry changes run synchronously on the backend event loop. The original
send task owns its payload, attachment refs and delivery receipt while parked.
"""

import asyncio
import logging
from collections import OrderedDict
from time import monotonic
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from uuid import uuid4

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
    retryable: bool = False
    retrying: bool = False
    ticket_id: str = field(default_factory=lambda: str(uuid4()))
    retained: bool = False
    moved: bool = False
    permission_mode: str | None = None
    intercepted: bool = False
    expected_project: str | None = None
    release_checked: asyncio.Future | None = None
    native: bool = False


@dataclass
class _Session:
    reservation: Reservation | None = None
    tickets: list[Ticket] = field(default_factory=list)
    admitting: Ticket | None = None
    maintenance: int = 0
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    failed: bool = False
    shutting_down: bool = False
    destination: str | None = None
    known: bool = True
    permission_mode: str | None = None
    paused_goal: object = None

    def notify(self):
        self.changed.set()
        self.changed = asyncio.Event()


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
    if _sessions.get(session_id) is slot and not (slot.tickets or slot.reservation or slot.paused_goal or slot.maintenance):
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
    reservation.paused_goal = slot.paused_goal
    reservation.permission_mode = slot.permission_mode
    for ticket in slot.tickets:
        if ticket is not slot.admitting:
            ticket.intercepted = True
            if ticket.release_checked and not ticket.release_checked.done():
                ticket.release_checked.set_result(False)
                ticket.expected_project = None
                ticket.retained = True
    slot.reservation = reservation
    _adopt_parked(session_id)
    slot.notify()
    return reservation


def _adopt_parked(session_id):
    # A settings restart may own a send while the session has no live agent.
    from twicc.providers.claude_code.agent.manager import get_claude_code_agent_manager
    get_claude_code_agent_manager().adopt_parked_for_move(session_id)


@contextmanager
def maintenance_admission(session_id):
    """State callbacks may already own the manager lock. Never park that lock."""
    slot = _sessions.setdefault(session_id, _Session())
    if slot.reservation or slot.failed:
        yield False
        return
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


async def wait_until_movable(reservation):
    slot = _sessions[reservation.session_id]
    prepared = False
    while True:
        if reservation.cancelled or slot.reservation is not reservation:
            raise GateError("move_cancelled")
        agent = _live_agent(reservation.session_id)
        if agent is not reservation.agent:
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


async def finish(reservation, outcome, *, location_known=True):
    slot = _sessions.get(reservation.session_id)
    if not slot or slot.reservation is not reservation:
        return
    if reservation.preparing:
        await reservation.preparing.wait()
    try:
        if reservation.paused_goal and location_known:
            agent = _live_agent(reservation.session_id)
            if agent is not None:
                await agent.resume_move_goal(reservation.paused_goal)
                reservation.paused_goal = None
    except Exception:
        outcome = "failed"
        raise
    finally:
        slot.paused_goal = reservation.paused_goal
        slot.permission_mode = reservation.permission_mode
        # A cancelled retry cannot authorize sends kept after a previous failure.
        if outcome != "cancelled" or not slot.failed:
            slot.failed = outcome == "failed"
            slot.destination = reservation.destination_project_id
            slot.known = location_known
        for ticket in slot.tickets:
            if ticket is not slot.admitting:
                ticket.retained = slot.failed
                ticket.moved |= outcome == "success"
                if outcome == "success":
                    ticket.permission_mode = reservation.permission_mode
        slot.reservation = None
        slot.notify()
        _clean(reservation.session_id, slot)


def note_move_permission(session_id, mode):
    """Remember the adapter's effective policy for pre-move sends only."""
    slot = _sessions.get(session_id)
    if slot and slot.reservation:
        slot.reservation.permission_mode = mode


def held_sends(session_id):
    slot = _sessions.get(session_id)
    return [
        {"ticket_id": t.ticket_id, "request_id": t.request_id, "origin": t.origin}
        for t in slot.tickets if t.retained
    ] if slot else []


async def _project(session_id):
    from twicc.core.models import Session
    return await Session.objects.filter(pk=session_id).values_list("project_id", flat=True).afirst()


async def send_here(session_id, ticket_id, project_id):
    slot = _sessions.get(session_id)
    if not slot or slot.reservation or not slot.known or not project_id:
        raise GateError("move_changed")
    if await _project(session_id) != project_id:
        raise GateError("move_changed")
    if _sessions.get(session_id) is not slot or slot.reservation or not slot.known:
        raise GateError("move_changed")
    ticket = next((t for t in slot.tickets if t.ticket_id == ticket_id and t.retained), None)
    if not ticket:
        raise GateError("move_changed")
    ticket.expected_project = project_id
    ticket.retained = False
    checked = ticket.release_checked = asyncio.get_running_loop().create_future()
    slot.notify()
    if not await asyncio.shield(checked):
        raise GateError("move_changed")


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
    for slot in tuple(_sessions.values()):
        slot.shutting_down = True
        slot.notify()


# A browser may lose the ACK on its original socket and reconnect after
# delivery. Only move-intercepted browser sends need a replayable ACK.
_browser_acks = OrderedDict()


def remember_browser_ack(session_id, request_id):
    ticket = current_ticket(session_id)
    if ticket and ticket.intercepted and isinstance(request_id, str) and request_id:
        _browser_acks[session_id, request_id] = monotonic()
        _prune_acks()


def _prune_acks():
    while _browser_acks:
        timestamp = next(iter(_browser_acks.values()))
        if len(_browser_acks) <= 4096 and monotonic() - timestamp <= 600:
            break
        _browser_acks.popitem(last=False)


def browser_acknowledged(session_id, request_id):
    _prune_acks()
    return isinstance(request_id, str) and (session_id, request_id) in _browser_acks


_native_tasks: set[asyncio.Task] = set()


def retain_native(session_id, request_id, origin, deliver, *, refs=()):
    ticket = new_ticket(session_id, origin, request_id, native=True)

    async def replay():
        async with send_admission(session_id, origin=origin, ticket=ticket, refs=refs):
            await deliver()

    task = asyncio.create_task(replay())
    _native_tasks.add(task)

    def ended(task):
        _native_tasks.discard(task)
        if not task.cancelled() and (exception := task.exception()):
            logging.getLogger(__name__).error("Withdrawn delivery failed for %s", session_id, exc_info=exception)

    task.add_done_callback(ended)


def new_ticket(session_id, origin, request_id=None, *, native=False):
    slot = _sessions.setdefault(session_id, _Session())
    if request_id and any(t.request_id == request_id and t.origin == origin and (not native or t is not slot.admitting)
                          for t in slot.tickets):
        raise GateError("move_send_retained")
    ticket = Ticket(session_id, request_id, origin, retained=slot.failed, native=native,
                    intercepted=bool(slot.reservation or slot.failed))
    if native:
        # The provider had admitted this message before every unsent local ticket.
        index = next((i for i, t in enumerate(slot.tickets) if not t.native), len(slot.tickets))
        slot.tickets.insert(index, ticket)
    else:
        slot.tickets.append(ticket)
    return ticket


class MoveWon(BaseException):
    """Unwind a pre-admission lookup without rejecting or releasing its payload."""


def before_provider_admission(session_id):
    ticket = current_ticket(session_id)
    if ticket and ticket.retryable and _sessions[session_id].reservation:
        raise MoveWon


def dispatch(session_id, deliver, *, origin, request_id=None, refs=()):
    """Take FIFO order in the ingress frame, before the detached task starts."""
    ticket = new_ticket(session_id, origin, request_id)
    ticket.retryable = True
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
                    project = await _project(session_id)
                    if ticket.retained or slot.reservation:
                        continue
                    if project != ticket.expected_project:
                        ticket.retained = True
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
