"""Private move protocol for an accepted, ordinary UI connection."""

import asyncio
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from contextlib import closing
from typing import NamedTuple
from weakref import WeakSet

from twicc.agent import session_move_gate as gate
from twicc.core.enums import Provider
from twicc.core.models import Session
from twicc.core.services import session_move as moves
from twicc.core.services.projectless_copy import CopyError, folder_has_entries, preview_copy
from twicc.core.services.session_move_targets import (
    MoveTarget, MoveTargetError, move_targets, require_move_target, visible_move_source,
)
from twicc.core.ui_messages import ui_message
from twicc.paths import get_db_dir
from twicc.projectless import is_projectless

# One selection and one challenge per connection. A long-lived tab cannot
# accumulate credentials. Durable proofs outlive the 10-minute result cache.
CREDENTIAL_SECONDS = 600
RECEIPT_SECONDS = 30 * 24 * 3600
MAX_RECEIPTS = 16384
# Paths per list of a copy report in a frame. The counts stay exact.
REPORT_LIST_LIMIT = 200
FIELDS = {
    "targets": set(), "preview": {"destination_id"}, "copy_preview": {"destination_id", "target"},
    "start": {"preview_id", "receipt", "edit", "after_turn", "challenge_id", "copy"},
    "status": {"receipt", "destination_id"}, "cancel": set(),
    "reconcile": {"receipt", "destination_id", "confirm_policy", "after_turn", "reconciliation_id"},
    "release_send": {"ticket_id", "project_id"},
    "check_send": {"send_id"},
}
ERROR_KEYS = {
    "invalid_move": "invalid", "invalid_edit": "edit", "invalid_challenge": "challenge",
    "invalid_target": "target", "move_busy": "busy", "move_changed": "changed", "source_changed": "changed",
    "session_not_found": "unavailable", "session_subagent": "unavailable", "session_stale": "unavailable",
    # ``session_hybrid``: legacy of the removed hybrid CLI mode (spec D1).
    "session_hybrid": "unavailable", "session_unavailable": "unavailable", "provider_unsupported": "unavailable",
    "provider_disabled": "unavailable", "move_location_unconfirmed": "pending", "move_cancelled": "cancelled",
    "move_send_retained": "held", "move_recovery_unavailable": "recovery",
    "copy_target_outside": "outside", "copy_target_invalid": "folder", "copy_failed": "copy",
    "copy_not_available": "nocopy",
}


def _error(code, phase="failed"):
    key = ERROR_KEYS.get(code, "failed")
    return {"phase": phase, "settled": True, "code": code, "ui_message": ui_message("backend.sessionMove." + key)}


def _identifier(value):
    if not isinstance(value, str) or not value or not value.isprintable():
        raise moves.MoveError("invalid_move")
    return value


def _wire_id(value):
    value = _identifier(value)
    if len(value) > 255:
        raise moves.MoveError("invalid_move")
    return value


def _digest(frame):
    receipt = frame.get("receipt")
    if not isinstance(receipt, str) or not re.fullmatch("[0-9a-f]{64}", receipt):
        raise moves.MoveError("invalid_move")
    return hashlib.sha256(bytes.fromhex(receipt)).digest()


class Binding(NamedTuple):
    session: str
    source: str
    destination: str
    owner: str
    digest: bytes


class Admission(NamedTuple):
    binding: Binding
    registered: asyncio.Event


_admissions: dict[str, Admission] = {}


def _receipt(request, binding=None):
    """Atomically register a unique operation before any native side effect."""
    path = get_db_dir() / "session-move-receipts.sqlite3"
    if binding:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600, exist_ok=True)
    elif not path.exists():
        return None
    cutoff = int(time.time()) - RECEIPT_SECONDS
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS receipts (
            request TEXT PRIMARY KEY, session TEXT, source TEXT, destination TEXT, owner TEXT,
            digest BLOB UNIQUE, created INTEGER NOT NULL)""")
        if binding:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM receipts WHERE created < ?", (cutoff,))
            if db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] >= MAX_RECEIPTS:
                raise moves.MoveError("move_recovery_unavailable")
            try:
                db.execute("INSERT INTO receipts VALUES (?, ?, ?, ?, ?, ?, ?)", (request, *binding, int(time.time())))
            except sqlite3.IntegrityError:
                raise moves.MoveError("invalid_move") from None
        row = db.execute("SELECT session, source, destination, owner, digest FROM receipts "
                         "WHERE request=? AND created>=?", (request, cutoff)).fetchone()
        return Binding(*row) if row else None


def _visible(session):
    return Session.objects.filter(pk=session, hidden=False, parent_session_id__isnull=True)


def _copy_target(value):
    """A copy target relative to the destination directory, or ``None`` for its root."""
    if value is not None and (not isinstance(value, str) or not value.isprintable()):
        raise moves.MoveError("invalid_move")
    return value


def _copy(frame):
    """The copy request of a ``start`` frame: ``{"target": str | None, "overwrite": [str]}``."""
    copy = frame.get("copy")
    if copy is None:
        return None
    if not isinstance(copy, dict) or set(copy) != {"target", "overwrite"} or not isinstance(copy["overwrite"], list):
        raise moves.MoveError("invalid_move")
    if any(not isinstance(path, str) for path in copy["overwrite"]):
        raise moves.MoveError("invalid_move")
    return moves.CopyRequest(_copy_target(copy["target"]), frozenset(copy["overwrite"]))


def _report_lists(report):
    body = {}
    for name in ("copied", "overwritten", "skipped", "excluded"):
        paths = getattr(report, name)
        body[name] = list(paths[:REPORT_LIST_LIMIT])
        body[name + "_count"] = len(paths)
    return body


def _edit(frame, preview):
    edit = frame.get("edit")
    if edit is None:
        return None
    if (not preview.allows_edit or not isinstance(edit, dict) or "trusted" not in edit
            or set(edit) - {"trusted", "propagation"}
            or any(v is not None and type(v) is not bool for v in edit.values())):
        raise moves.MoveError("invalid_edit")
    value = moves.TrustEdit(edit["trusted"], edit.get("propagation"))
    if value.trusted is None and value.propagation is not None:
        raise moves.MoveError("invalid_edit")
    if preview.target.provider == Provider.CLAUDE_CODE:
        effective = preview.inherited_trust.state if value.trusted is None else value.trusted
        if effective is not True:
            raise moves.MoveError("invalid_edit")
    return value


class Selection(NamedTuple):
    token: str
    lookup: str
    preview: moves.MovePreview
    expires: float


class Challenge(NamedTuple):
    token: str
    op: moves.MoveOperation
    expires: float


class PolicyOffer(NamedTuple):
    token: str
    target: MoveTarget
    expires: float


class Feed:
    """Snapshots progress before execution advances. Subscribers have no control rights."""

    def __init__(self):
        self.listeners = WeakSet()

    def __call__(self, op):
        for socket in list(self.listeners):
            socket.changed(op)


class MoveSocket:
    def __init__(self, send):
        self.send = send
        self.owner = secrets.token_urlsafe(24)
        self.selection = None
        self.challenge = None
        self.selected = None
        self.epoch = 0
        self.policy_offer = None
        self.owned = {}
        self.feeds = set()
        self.pending = {}
        self.writer = None
        self.expiry_timer = None
        self.closed = False

    def close(self):
        self.closed = True
        if self.expiry_timer:
            self.expiry_timer.cancel()
        self.select(None)
        for op in self.owned:
            moves.cancel_move(self.owner, op.request_id)
        self.owned.clear()
        for feed in self.feeds:
            feed.listeners.discard(self)
        self.feeds.clear()
        self.pending.clear()
        if self.writer:
            self.writer.cancel()

    def expire_credentials(self):
        if self.expiry_timer:
            self.expiry_timer.cancel()
            self.expiry_timer = None
        now = time.monotonic()
        remaining = []
        for field in ("selection", "challenge", "policy_offer"):
            credential = getattr(self, field)
            if credential and credential.expires > now:
                remaining.append(credential.expires - now)
            else:
                setattr(self, field, None)
        if remaining:
            self.expiry_timer = asyncio.get_running_loop().call_later(min(remaining), self.expire_credentials)

    def select(self, destination):
        if destination != self.selected or destination is None:
            self.challenge = None
            self.policy_offer = None
            self.epoch += 1
        self.selected = destination
        self.selection = None

    async def deliver(self, session, request, body):
        if not await _visible(session).aexists():
            body = _error("session_not_found")
        if not self.closed:
            await self.send({"type": "session_move_result", "request_id": request, "session_id": session, **body})

    def snapshot(self, op):
        target = op.preview.target
        body = {"phase": op.phase, "settled": op.settled, "destination_id": target.destination_id,
                "edit_saved": op.edit_saved, "held_sends": gate.held_sends(target.session_id)}
        if op.phase == "waiting":
            body.update(queued_count=op.queued_count, requires_response=op.requires_response)
        if op.error:
            body.update(_error(op.error, op.phase))
        if op.phase == "needs_trust":
            body.update(directory=op.directory, trust_root=op.trust_root)
            if (self.challenge and self.challenge.op is op and self.challenge.expires > time.monotonic()):
                body["challenge_id"] = self.challenge.token
        if op.copy_report is not None:
            # Never the report's own error text: the UI message comes from the error code.
            body["copy_report"] = _report_lists(op.copy_report)
        return body

    def changed(self, op):
        session = op.preview.target.session_id
        if op.settled:
            if self.owned.get(op) == self.epoch and op.challenge:
                self.challenge = Challenge(secrets.token_urlsafe(24), op, time.monotonic() + CREDENTIAL_SECONDS)
                self.expire_credentials()
            self.owned.pop(op, None)
            self.feeds.discard(op.on_change)
        # A slow client needs only the most recent count for each waiting phase.
        key = session, op.request_id, op.phase
        self.pending[key] = self.snapshot(op), op.owner == self.owner
        if self.writer is None:
            self.writer = asyncio.create_task(self.drain())

    async def drain(self):
        try:
            while self.pending:
                session, request, phase = key = next(iter(self.pending))
                body, owner = self.pending.pop(key)
                code = body.get("code")
                if (owner and phase == "changed" and (code == "move_busy" or (code == "move_changed" and moves.session_is_busy(session)))
                        and self.selected == (session, body["destination_id"])
                        and await _visible(session).aexists()):
                    try:
                        body["preview"] = await self.preview(session, request, body["destination_id"])
                    except (MoveTargetError, moves.MoveError):
                        pass
                await self.deliver(session, request, body)
        finally:
            self.writer = None

    async def preview(self, session, request, destination):
        self.select((session, destination))
        epoch = self.epoch
        preview = await moves.preview_move(session, destination)
        target = preview.target
        copy_available = (is_projectless(target.source_id) and bool(target.source_directory)
                          and await asyncio.to_thread(folder_has_entries, target.source_directory))
        if self.epoch != epoch:
            raise moves.MoveError("move_changed")
        if self.challenge and self.challenge.op.challenge != preview:
            self.challenge = None
        token = secrets.token_urlsafe(24)
        self.selection = Selection(token, request, preview, time.monotonic() + CREDENTIAL_SECONDS)
        self.expire_credentials()
        return {"phase": "preview", "source_id": preview.target.source_id, "provider": preview.target.provider,
                "destination_id": destination, "preview_id": token, "source_trust": preview.source_trust._asdict(),
                "destination_trust": preview.destination_trust._asdict(), "inherited_trust": preview.inherited_trust._asdict(),
                "trusted": preview.destination.trust, "propagation": preview.destination.trust_propagation,
                "allows_edit": preview.allows_edit, "busy": moves.session_is_busy(session),
                "copy": {"available": copy_available}}

    async def copy_preview(self, session, destination, target):
        """What a copy of the session folder into ``destination`` would do. Never changes the selection."""
        source_id, _provider = await visible_move_source(session)
        move = await require_move_target(session, source_id, destination)
        if not is_projectless(move.source_id) or not move.source_directory:
            raise moves.MoveError("copy_not_available")
        try:
            # A walk of any size: never on the event loop.
            preview = await asyncio.to_thread(preview_copy, move.source_directory, move.destination_directory, target)
        except CopyError as error:
            raise moves.MoveError(error.code) from error
        return {"phase": "copy_preview", "destination_id": destination, "target": target,
                "entries": [entry._asdict() for entry in preview.entries],
                "new_count": preview.new_count, "truncated": preview.truncated}

    async def handle(self, frame):
        session = request = ""
        try:
            session = _wire_id(frame.get("session_id"))
            request = _wire_id(frame.get("request_id"))
            action = frame["type"].removeprefix("session_move_")
            if action not in FIELDS or set(frame) - FIELDS[action] - {"type", "session_id", "request_id"}:
                raise moves.MoveError("invalid_move")
            if not await _visible(session).aexists():
                raise moves.MoveError("session_not_found")
            body = await self.dispatch(action, frame, session, request)
        except (MoveTargetError, moves.MoveError, gate.GateError) as exc:
            body = _error(exc.code)
        except (OSError, sqlite3.Error):
            body = _error("move_recovery_unavailable")
        await self.deliver(session, request, body)

    async def dispatch(self, action, frame, session, request):
        if action == "check_send":
            return {"phase": "send_status", "send_state": gate.browser_send_state(session, _wire_id(frame.get("send_id")))}
        if action in ("preview", "copy_preview", "reconcile") and is_projectless(frame.get("destination_id")):
            # Never a move destination (spec §4.5). ``start`` uses the destination of its preview.
            raise MoveTargetError("invalid_target")
        if action == "targets":
            self.select(None)
            targets = await move_targets(session)
            current = targets.source_id
            if gate.unconfirmed_destination(session) == current:
                phase = await moves.reconcile_move(session, current)
                if phase == "awaiting_observation":
                    return await self.pending_location(session, current)
            return {"phase": "targets", "source_id": targets.source_id, "provider": targets.provider,
                    "target_ids": list(targets.target_ids), "worktree_parent_ids": list(targets.worktree_parent_ids),
                    "held_sends": gate.held_sends(session)}
        if action == "preview":
            return await self.preview(session, request, _identifier(frame.get("destination_id")))
        if action == "copy_preview":
            return await self.copy_preview(session, _identifier(frame.get("destination_id")),
                                           _copy_target(frame.get("target")))
        if action == "status":
            return await self.status(frame, session, request)
        if action == "release_send":
            await gate.send_here(session, _wire_id(frame.get("ticket_id")), _identifier(frame.get("project_id")))
            return {"phase": "released", "held_sends": gate.held_sends(session)}
        if action == "cancel":
            op = moves.get_move(self.owner, request)
            if op and op.preview.target.session_id == session:
                self.select(None)
                moves.cancel_move(self.owner, request)
                return self.snapshot(op)
            if self.selection and self.selection.lookup == request and self.selection.preview.target.session_id == session:
                self.select(None)
                return {"phase": "cancelled", "settled": True}
            raise moves.MoveError("invalid_move")
        return await self.start(action, frame, session, request)

    def subscribe(self, op):
        if op.on_change:
            self.feeds.add(op.on_change)
            op.on_change.listeners.add(self)

    async def binding(self, request):
        if pending := _admissions.get(request):
            if pending.binding.owner == self.owner:
                return pending.binding
            await pending.registered.wait()
        return await asyncio.to_thread(_receipt, request)

    async def status(self, frame, session, request):
        destination = _identifier(frame.get("destination_id"))
        digest = _digest(frame)
        binding = await self.binding(request)
        if (not binding or not hmac.compare_digest(binding.digest, digest)
                or (binding.session, binding.destination) != (session, destination)):
            raise moves.MoveError("invalid_move")
        op = moves.get_move(binding.owner, request)
        if op and not (op.settled and op.phase == "awaiting_observation"):
            self.subscribe(op)
            return self.snapshot(op)
        phase = await moves.reconcile_move(session, destination, source_id=binding.source)
        result = {"phase": phase, "settled": True, "destination_id": destination,
                  "edit_saved": op.edit_saved if op else None, "held_sends": gate.held_sends(session)}
        if phase == "awaiting_observation":
            result.update(await self.pending_location(session, destination, source=binding.source))
        if phase == "changed":
            result.update(_error("move_changed", phase))
        return result

    async def pending_location(self, session, destination, *, source=None):
        """Offer a new policy-only action on the visible session at its current project."""
        from twicc.providers.claude_code.agent.move_recovery import read_move_target

        result = {**_error("move_location_unconfirmed", "awaiting_observation"), "destination_id": destination}
        # ``hybrid=False``: legacy of the removed hybrid CLI mode (spec D1), such a row never moves.
        row = _visible(session).filter(project_id=destination, provider=Provider.CODEX, stale=False, hybrid=False)
        if gate.unconfirmed_destination(session) == destination and await row.aexists():
            target = await read_move_target(session, destination)
            if target and source in (None, target.source_id):
                token = secrets.token_urlsafe(24)
                self.policy_offer = PolicyOffer(token, target, time.monotonic() + CREDENTIAL_SECONDS)
                self.expire_credentials()
                result.update(can_reconcile=True, reconciliation_id=token, busy=moves.session_is_busy(session))
        return result

    async def start(self, action, frame, session, request):
        after = frame.get("after_turn")
        if type(after) is not bool:
            raise moves.MoveError("invalid_move")
        digest = _digest(frame)
        existing = moves.get_move(self.owner, request)
        if existing:
            binding = await self.binding(request)
            if not binding or binding.session != session or not hmac.compare_digest(binding.digest, digest):
                raise moves.MoveError("invalid_move")
            return self.snapshot(existing)
        feed = Feed()
        if action == "reconcile":
            from twicc.providers.claude_code.agent.move_recovery import read_move_target
            destination = _identifier(frame.get("destination_id"))
            offer = self.policy_offer
            if (not offer or offer.expires <= time.monotonic() or frame.get("reconciliation_id") != offer.token
                    or frame.get("confirm_policy") is not True or gate.unconfirmed_destination(session) != destination
                    or not await _visible(session).filter(project_id=destination, provider=Provider.CODEX).aexists()):
                raise moves.MoveError("invalid_move")
            target = await read_move_target(session, destination)
            if not target or target != offer.target:
                raise moves.MoveError("move_changed")
        else:
            selection = self.selection
            if (not selection or selection.token != frame.get("preview_id") or selection.lookup == request
                    or selection.expires <= time.monotonic() or selection.preview.target.session_id != session):
                raise moves.MoveError("invalid_move")
            preview = selection.preview
            target = preview.target
            edit = _edit(frame, preview)
            copy = _copy(frame)
            reapply = "challenge_id" in frame
            if reapply:
                challenge = self.challenge
                if (not challenge or challenge.expires <= time.monotonic() or frame["challenge_id"] != challenge.token
                        or challenge.op.challenge != preview or edit is not None):
                    raise moves.MoveError("invalid_challenge")
            if not after and moves.session_is_busy(session):
                return {**_error("move_busy", "changed"), "destination_id": target.destination_id, "edit_saved": False,
                        "preview": await self.preview(session, request, target.destination_id)}
        binding = Binding(session, target.source_id, target.destination_id, self.owner, digest)
        if await asyncio.to_thread(_receipt, request) or request in _admissions:
            raise moves.MoveError("invalid_move")
        registered = asyncio.Event()
        _admissions[request] = Admission(binding, registered)

        async def register():
            try:
                await asyncio.to_thread(_receipt, request, binding)
            except (OSError, sqlite3.Error):
                raise moves.MoveError("move_recovery_unavailable") from None
            finally:
                _admissions.pop(request, None)
                registered.set()

        try:
            if action == "reconcile":
                op = await moves.retry_reconciliation(self.owner, request, session, target.destination_id,
                                                      after_turn=after, on_change=feed, admit=register)
            else:
                op = moves.start_move(self.owner, request, preview, edit, reapply=reapply, after_turn=after,
                                      on_change=feed, admit=register, copy=copy)
        except BaseException:
            _admissions.pop(request, None)
            registered.set()
            raise
        self.selection = self.challenge = self.policy_offer = None
        self.owned[op] = self.epoch
        self.subscribe(op)
        return self.snapshot(op)
