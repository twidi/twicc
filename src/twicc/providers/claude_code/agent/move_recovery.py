"""Write-ahead recovery for a native Claude input that a move needs to withdraw.

The payload can include already-released inline attachments. Store it privately
before asking the CLI to cancel the UUID. A native hand-off whose outcome is
unknown remains fenced until its exact UUID can be reconciled.
"""

import asyncio
import base64
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import orjson

from twicc.agent import session_move_gate
from twicc.core.services.attachments.types import AttachmentContent, AttachmentManifest, ManifestEntry, NativePart
from twicc.paths import get_db_dir
from twicc.provider_homes import claude_projects_dir
from twicc.request_origin import RequestOrigin, origin_scope


# Refuse the withdrawal before native ownership changes when the journal is full.
MAX_SESSION_RECORDS = 128
MAX_SESSION_BYTES = 128 * 1024 * 1024
MAX_JOURNAL_BYTES = 512 * 1024 * 1024
MAX_RECORDS = 4096


def _path():
    return get_db_dir() / "native-move-inputs.sqlite3"


@contextmanager
def _connection():
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS inputs (
            ticket TEXT PRIMARY KEY, session TEXT NOT NULL, request TEXT, origin TEXT NOT NULL,
            logical TEXT NOT NULL, source TEXT NOT NULL, destination TEXT, phase TEXT NOT NULL,
            native TEXT NOT NULL, payload BLOB NOT NULL)""")
        db.execute("CREATE TABLE IF NOT EXISTS fences (session TEXT PRIMARY KEY, destination TEXT)")
        db.execute("""CREATE TABLE IF NOT EXISTS move_targets (
            session TEXT PRIMARY KEY, destination TEXT NOT NULL, target BLOB NOT NULL)""")
        db.execute("BEGIN IMMEDIATE")
        yield db


def _encode(kwargs, origin):
    kwargs = dict(kwargs)
    if content := kwargs.get("content"):
        parts = [
            [p.kind, p.media_type, isinstance(p.data, bytes),
             base64.b64encode(p.data).decode("ascii") if isinstance(p.data, bytes) else p.data]
            for p in content.native_parts
        ]
        manifest = content.manifest
        kwargs["content"] = [parts, manifest.owner, str(manifest.directory) if manifest.directory else None,
                             [list(entry) for entry in manifest.entries], content.user_text]
    return orjson.dumps([kwargs, list(origin)])


def _decode(raw):
    kwargs, origin = orjson.loads(raw)
    if encoded := kwargs.get("content"):
        parts, owner, directory, entries, text = encoded
        native = tuple(NativePart(kind, mime, base64.b64decode(value) if binary else value)
                       for kind, mime, binary, value in parts)
        manifest = AttachmentManifest(owner, Path(directory) if directory else None,
                                     tuple(ManifestEntry(*e) for e in entries))
        kwargs["content"] = AttachmentContent(native, manifest, text)
    return kwargs, RequestOrigin(*origin)


@dataclass
class Record:
    ticket: str
    session: str
    request: str | None
    origin: str
    logical: str
    source: str
    destination: str | None
    phase: str
    native: str

    async def set_phase(self, phase, native=None):
        native = native or self.native
        def write():
            with _connection() as db:
                changed = db.execute("UPDATE inputs SET phase=?, native=? WHERE ticket=?",
                                     (phase, native, self.ticket)).rowcount
                if changed != 1:
                    raise RuntimeError("Missing native move recovery record")
        await asyncio.to_thread(write)
        self.phase, self.native = phase, native

    async def forget(self):
        def remove():
            with _connection() as db:
                db.execute("DELETE FROM inputs WHERE ticket=?", (self.ticket,))
        await asyncio.to_thread(remove)

    async def reconcile(self):
        """Return delivered, held or uncertain. Absence of a UUID proves no delivery outcome."""
        if self.phase == "accepted":
            return "delivered"
        if self.phase == "held":
            return "held"
        if await asyncio.to_thread(_confirmed_user_input, self.session, self.native):
            return "delivered"
        agent = session_move_gate._live_agent(self.session)
        client = getattr(agent, "_client", None)
        if client is not None:
            try:
                reply = await client._query._send_control_request(
                    {"subtype": "cancel_async_message", "message_uuid": self.native}, timeout=10)
            except Exception:
                return "uncertain"
            if reply == {"cancelled": True, "message_uuid": self.native}:
                await self.set_phase("held")
                boundary = getattr(agent, "_move_boundary", None)
                if boundary and (delivery := boundary.pending.pop(self.native, None)):
                    agent._turn_trigger_forget_delivery(self.native)
                    await agent.withdraw_move_receipt(delivery)
                return "held"
        return "uncertain"

    async def confirmed_project(self, project_id):
        """After a restart, require independent native transcript and live cwd evidence."""
        from twicc.core.enums import Provider
        from twicc.core.models import Project
        from twicc.core.services.session_move_targets import MoveTarget
        from twicc.providers.claude_code.session_move import locate_session

        directories = {pk: directory async for pk, directory in Project.objects.filter(
            pk__in=[self.source, self.destination]).values_list("pk", "directory")}
        if project_id not in directories:
            return False
        target = MoveTarget(self.session, Provider.CLAUDE_CODE, self.source, directories.get(self.source),
                            self.destination, directories.get(self.destination))
        actual = await locate_session(target, session_move_gate._live_agent(self.session))
        return actual == ("source" if project_id == self.source else "destination")

    async def read_payload(self):
        def read():
            with _connection() as db:
                raw, = db.execute("SELECT payload FROM inputs WHERE ticket=?", (self.ticket,)).fetchone()
            return _decode(raw)
        return await asyncio.to_thread(read)

    async def complete(self, original_turn, cursor):
        if original_turn:
            from asgiref.sync import sync_to_async
            from twicc.providers.db_writer import run_under_db_write_lock
            await run_under_db_write_lock(lambda: sync_to_async(_settle_recovered_receipt)(self, cursor))
        await self.forget()
        session_move_gate.remember_recovered_ack(self.session, self.request, self.origin)

    async def send(self):
        from .manager import get_claude_code_agent_manager

        verdict = await self.reconcile()
        if verdict == "uncertain":
            raise session_move_gate.GateError("move_send_uncertain")
        kwargs, origin = await self.read_payload()
        original_turn, cursor = kwargs.get("withdrawn_turn"), kwargs.get("completion_cursor")
        if verdict == "delivered":
            await self.complete(original_turn, cursor)
            return
        if original_turn:
            # Repeat the write if the process stopped after the cancellation reply
            # and before the original receipt was marked pending.
            from twicc.core.models import LogicalTurnInput
            from twicc.providers.db_writer import run_under_db_write_lock
            await run_under_db_write_lock(lambda: LogicalTurnInput.objects.filter(
                pk=self.logical, turn_id=original_turn, turn__session_id=self.session,
                admission_cursor=cursor,
            ).aupdate(status="pending"))
        manager = get_claude_code_agent_manager()
        with origin_scope(origin):
            accepted = await manager._send_saved_content(self.session, kwargs, self.logical)
        if accepted is not True:
            raise session_move_gate.GateError("move_send_retained")
        if original_turn:
            # Release provider admission before the durable receipt can wait.
            # A crash at either side of the ACK still leaves a recoverable record.
            await self.set_phase("accepted")
            session_move_gate.remember_recovered_ack(self.session, self.request, self.origin)

            async def finish_receipt():
                from twicc.agent.exceptions import SendDeliveryError
                try:
                    await manager.wait_for_completion_input(self.logical)
                except SendDeliveryError:
                    pass
                await self.complete(original_turn, cursor)
            return finish_receipt
        await self.complete(original_turn, cursor)


def _settle_recovered_receipt(record, cursor):
    """Repair an exact binding or terminate its wait before discarding the payload."""
    from django.db import transaction
    from twicc.core.models import LogicalTurn, LogicalTurnInput
    from twicc.core.services.logical_turns import bind_turn_input

    with transaction.atomic():
        item = LogicalTurnInput.objects.filter(pk=record.logical, turn__session_id=record.session,
                                               admission_cursor=cursor).first()
        if item and item.status == "accepted":
            return
        matches = list(LogicalTurn.objects.filter(
            session_id=record.session, provider="claude_code", first_ref__kind="claude_uuid",
            first_ref__native_id=record.native,
        ).values_list("pk", flat=True)[:2])
        if len(matches) == 1:
            if item:
                LogicalTurnInput.objects.filter(pk=item.pk).update(turn_id=matches[0], status="accepted")
            else:
                bind_turn_input(token=record.logical, turn_id=str(matches[0]), admission_cursor=cursor, status="accepted")
        elif item:
            LogicalTurnInput.objects.filter(pk=item.pk).update(status="uncertain")


def _confirmed_user_input(session_id, native_uuid):
    if Path(session_id).name != session_id:
        return False
    root = claude_projects_dir()
    if not root.is_dir():
        return False
    for project in root.iterdir():
        try:
            with (project / (session_id + ".jsonl")).open("rb") as stream:
                for line in stream:
                    try:
                        row = orjson.loads(line)
                    except orjson.JSONDecodeError:
                        continue
                    if (isinstance(row, dict) and row.get("type") == "user" and row.get("sessionId") == session_id
                            and row.get("uuid") == native_uuid):
                        return True
        except (FileNotFoundError, NotADirectoryError):
            continue
    return False


async def prepare(agent, reservation, delivery):
    record = Record(str(uuid4()), reservation.session_id, delivery.request_id, delivery.ingress,
                    delivery.logical_id, agent.project_id, reservation.destination_project_id,
                    "withdrawing", delivery.uuid)
    kwargs = {**delivery.kwargs, "withdrawn_uuid": delivery.uuid}
    if item := getattr(agent, "_completion_inputs", {}).get(delivery.logical_id):
        kwargs["completion_cursor"] = item.admission_cursor
        if item.turn_id and getattr(agent, "_completion_persist_callback", None):
            kwargs["withdrawn_turn"] = str(item.turn_id)

    def save():
        raw = _encode(kwargs, delivery.origin)
        with _connection() as db:
            total, size, count, used = db.execute("""
                SELECT count(*), coalesce(sum(length(payload)),0),
                       count(*) FILTER (WHERE session=?), coalesce(sum(length(payload)) FILTER (WHERE session=?),0)
                FROM inputs""", (record.session, record.session)).fetchone()
            if (total >= MAX_RECORDS or count >= MAX_SESSION_RECORDS or size + len(raw) > MAX_JOURNAL_BYTES
                    or used + len(raw) > MAX_SESSION_BYTES):
                raise session_move_gate.GateError("move_recovery_full")
            db.execute("INSERT INTO inputs VALUES(?,?,?,?,?,?,?,?,?,?)", (
                record.ticket, record.session, record.request, record.origin, record.logical, record.source,
                record.destination, record.phase, record.native, raw,
            ))
    await asyncio.to_thread(save)
    return record


async def begin_location_change(target):
    """Record both ends and fence a crash before the first provider mutation."""
    def write():
        with _connection() as db:
            db.execute("INSERT OR REPLACE INTO move_targets VALUES(?, ?, ?)",
                       (target.session_id, target.destination_id, orjson.dumps(list(target))))
            db.execute("INSERT OR REPLACE INTO fences VALUES(?, ?)", (target.session_id, target.destination_id))
    await asyncio.to_thread(write)


async def read_move_target(session_id, destination):
    from twicc.core.services.session_move_targets import MoveTarget
    from twicc.core.enums import Provider

    def read():
        if not _path().exists():
            return None, None
        with _connection() as db:
            row = db.execute("SELECT target FROM move_targets WHERE session=? AND destination=?",
                             (session_id, destination)).fetchone()
            if row:
                return MoveTarget(*orjson.loads(row[0])), None
            # A crash while withdrawing a queued input precedes cwd control.
            # The input journal already recorded the exact endpoints.
            sources = db.execute("SELECT DISTINCT source FROM inputs WHERE session=? AND destination=?",
                                 (session_id, destination)).fetchall()
            return None, sources[0][0] if len(sources) == 1 else None
    target, source = await asyncio.to_thread(read)
    if target:
        return target._replace(provider=Provider(target.provider))
    if source:
        from twicc.core.models import Project
        paths = {pk: directory async for pk, directory in Project.objects.filter(
            pk__in=[source, destination]).values_list("pk", "directory")}
        if paths.get(destination):
            return MoveTarget(session_id, Provider.CLAUDE_CODE, source, paths.get(source), destination, paths[destination])
    return None



async def save_location_fence(session_id, destination, *, uncertain):
    def write():
        with _connection() as db:
            if uncertain:
                db.execute("INSERT OR REPLACE INTO fences VALUES(?, ?)", (session_id, destination))
            else:
                db.execute("DELETE FROM fences WHERE session=?", (session_id,))
                db.execute("DELETE FROM move_targets WHERE session=?", (session_id,))
    await asyncio.to_thread(write)


async def restore():
    """Restore FIFO ownership before provider or transport ingress starts."""
    def read():
        if not _path().exists():
            return [], []
        with _connection() as db:
            fences = db.execute("SELECT session, destination FROM fences").fetchall()
            return fences, [Record(*row) for row in db.execute(
                "SELECT ticket, session, request, origin, logical, source, destination, phase, native "
                "FROM inputs ORDER BY rowid")]

    fences, records = await asyncio.to_thread(read)
    for session, destination in fences:
        session_move_gate.restore_location_fence(session, destination)
    for record in records:
        if record.phase == "accepted" or (record.phase != "held" and await asyncio.to_thread(
                _confirmed_user_input, record.session, record.native)):
            kwargs, _ = await record.read_payload()
            await record.complete(kwargs.get("withdrawn_turn"), kwargs.get("completion_cursor"))
        else:
            session_move_gate.restore_native(record)
