"""Best-effort, live-only message snapshots from complete native source groups."""

import hashlib
import logging
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import NamedTuple
from uuid import uuid4

import orjson
from django.db.models import Max, Q
from django.db.models.lookups import Exact
from django.utils import timezone

from twicc.agent.completion_types import NativeMessageRef, VerifiedMessageRef
from twicc.agent.semantic_types import DecisionRequest, SourceScope
from twicc.core.enums import ItemKind
from twicc.core.models import LogicalTurn, Session, SessionItem, SessionType, TimelineDecision, TimelineEvent, TimelineKind
from twicc.core.prepared_queries import PreparedValues
from twicc.core.query_hints import unindexed
from twicc.core.services.message_sources import _canonical, _dedupe_claude_records, _groups, _read, _read_parsed
from twicc.core.session_queries import message_items
from twicc.core.services.session_timeline import record_event_sync, record_event_sync_outcome
from twicc.core.services.timeline_compactions import capture_source_compaction_request
from twicc.providers.helpers import get_provider_helpers
from twicc.providers.message_text import parse_compaction_request
from twicc.request_origin import RequestOrigin, SYSTEM_ORIGIN, origin_from_payload

logger = logging.getLogger(__name__)
_MESSAGE_KINDS = (TimelineKind.USER_MESSAGE_SENT, TimelineKind.ASSISTANT_MESSAGE_SENT)


class FinalMessageResult(NamedTuple):
    resolved: bool
    event_id: int | None


# Turns a live slice reads its saved references from: the current one and the one before.
RECENT_TURNS = 2


_TURN_KINDS = (TimelineKind.TURN_STARTED, TimelineKind.TURN_ENDED)
# Turns a decision context reads per step, from the newest one back.
CONTEXT_TURN_PAGE = 5
# What a message decision keeps for its classifier context until the decision worker captures it.
# ``input_context`` and ``verified_refs`` are the copied history of decisions captured before
# :class:`TurnHistory`: the worker still reads them while such a decision is pending.
MESSAGE_CONTEXT_KEYS = ('context_origins', 'context_refs', 'context_turn_ceiling', 'input_context', 'verified_refs')


# The three fixed shapes ``_recent_turn_sources`` runs on every live slice (``twicc.core.prepared_queries``).
_TURN_FLOOR = PreparedValues(
    lambda session_id: TimelineEvent.objects.filter(session_id=session_id, kind=TimelineKind.TURN_STARTED)
    .order_by('-id').values_list('id')[RECENT_TURNS - 1:RECENT_TURNS],
    session_id='\0prepared-session',
)
_BOUNDARY_COLUMNS = ('id', 'data__message_refs', 'data__input_origins', 'provider')
_BOUNDARIES_SINCE = PreparedValues(
    lambda session_id, floor: TimelineEvent.objects.filter(session_id=session_id, kind__in=_TURN_KINDS)
    .filter(id__gte=floor).values_list(*_BOUNDARY_COLUMNS),
    session_id='\0prepared-session', floor=987654321,
)
_ALL_BOUNDARIES = PreparedValues(
    lambda session_id: TimelineEvent.objects.filter(session_id=session_id, kind__in=_TURN_KINDS)
    .values_list(*_BOUNDARY_COLUMNS),
    session_id='\0prepared-session',
)


def _recent_turn_sources(session_id):
    """The saved reference groups and input origins of the session's recent turn boundaries.

    A live slice indexes lines that just reached the source: their turn is the current one,
    or the one before when the watcher lags behind a new turn start. On a real database, every
    message the live path published found its saved refs and input origins at a boundary
    with no turn started since, but one, one turn back; older proofs only appeared at a
    backend start, for the startup recovery (``DecisionRuntime.recover_sources``), which reads
    its own window. The read starts at the second-to-last ``turn.started``, so it no longer
    grows with the session's history. Returns ``(groups, origins, ceiling)``; each origin comes
    with the provider of its event, as :func:`_saved_input_origins` filters them; ``ceiling`` is
    the newest boundary's id (0 without any), the :class:`TurnHistory` bound of a decision.
    """
    # Two plain statements: measured ~5 % faster on a real database than one statement with the
    # floor as a ``Coalesce(Subquery(...))``, whose compilation costs Django more than a round trip.
    floor = next((row[0] for row in _TURN_FLOOR(session_id=session_id)), None)
    rows = (_ALL_BOUNDARIES(session_id=session_id) if floor is None
            else _BOUNDARIES_SINCE(session_id=session_id, floor=floor))
    groups, origins, ceiling = [], [], 0
    for event_id, refs, entries, provider in rows:
        ceiling = max(ceiling, event_id)
        if refs:
            groups.append({NativeMessageRef(**ref) for ref in refs})
        origins.extend((provider, entry) for entry in entries or [])
    return groups, origins, ceiling


def _turn_ceiling(session_id):
    """The newest turn boundary's id, 0 without any."""
    return TimelineEvent.objects.filter(session_id=session_id, kind__in=_TURN_KINDS).order_by(
        '-id').values_list('id', flat=True).first() or 0


class TurnWindow(NamedTuple):
    """The journal turns a set of saved references belongs to, and the earliest of their openings.

    A turn's references only name its own messages, and every decision or published message that
    cites one is created after that turn opened: both times come from TwiCC's clock. On a real
    database, no reference of 943 turns was cited by a second turn, and the 570 decisions and
    1,763 published messages citing a turn's reference were all created after its opening. A
    caller without a window (``None``) reads the whole history.
    """

    turn_ids: frozenset[str]
    since: datetime


def turn_window(session_id, turn_ids) -> TurnWindow | None:
    """The window of ``turn_ids``, opened at their ``turn.started`` boundaries.

    ``None`` in ``turn_ids`` (a boundary without a turn key), or a turn without its start
    boundary, leaves the window unknown: ``None``.
    """
    turn_ids = frozenset(turn_ids)
    if not turn_ids or None in turn_ids:
        return None
    openings = dict(TimelineEvent.objects.filter(
        session_id=session_id, kind=TimelineKind.TURN_STARTED, dedupe_key__isnull=False,
        dedupe_key__in=_turn_keys(turn_ids, kinds=(TimelineKind.TURN_STARTED,)),
    ).values_list('dedupe_key', 'occurred_at'))
    if len(openings) != len(turn_ids):
        return None
    return TurnWindow(turn_ids, min(openings.values()))


def turn_key_id(dedupe_key):
    """The journal turn of a boundary's ``turn:<id>:<kind>`` key; None for any other key."""
    if not dedupe_key or not dedupe_key.startswith('turn:'):
        return None
    return dedupe_key.split(':')[1]


def _turn_keys(turn_ids, *, kinds=_TURN_KINDS):
    # ``record_logical_turn_boundary`` keys every journal boundary ``turn:<id>:<kind>``.
    return [f'turn:{turn_id}:{kind}' for turn_id in sorted(turn_ids) for kind in kinds]


def _window_boundaries(session_id, window):
    """The turn boundaries of ``window``, or of the whole session without one, in recording order."""
    query = TimelineEvent.objects.filter(session_id=session_id, kind__in=_TURN_KINDS)
    if window is not None:
        query = query.filter(dedupe_key__isnull=False, dedupe_key__in=_turn_keys(window.turn_ids))
    return query.order_by('id')


def _window_turns(session_id, window, *, unbound=False):
    """The journal turns of ``window`` (all of the session's without one); ``unbound`` adds the
    turns whose source scope is still unknown, which recovery always considers."""
    query = LogicalTurn.objects.filter(session_id=session_id)
    if window is not None:
        scope = Q(pk__in=window.turn_ids)
        if unbound:
            scope |= Q(storage_incarnation__isnull=True) | Q(history_epoch__isnull=True)
        query = query.filter(scope)
    return list(query)


def _published_message_refs(session_id, *, since=None):
    """The source references of the session's published messages, recorded since ``since``."""
    query = TimelineEvent.objects.filter(session_id=session_id, kind__in=_MESSAGE_KINDS)
    if since is not None:
        query = query.filter(recorded_at__gte=since)
    return {NativeMessageRef(**ref) for refs in query.values_list('data__source_refs', flat=True) for ref in refs or []}


class _SavedTurn(NamedTuple):
    id: int
    kind: str
    provider: str
    dedupe_key: str | None
    refs: list | None
    origins: list | None
    occurred_at: datetime


class TurnHistory:
    """The saved input origins and final proofs a classifier context reads, newest turns first.

    A message decision keeps only what exists in memory when it is captured: the live input
    origins (with the typed text snapshots), the runtime proofs, and the id of the newest turn
    boundary (``ceiling``). The decision worker reads the boundaries up to that id, outside the
    writer, :data:`CONTEXT_TURN_PAGE` turns at a time, only as far back as the examined messages
    need: :meth:`cover` stops at a turn that ended before the oldest of them. Every message of a
    turn is written before its end is recorded, so a message created after that end belongs to
    neither that turn nor an older one. Both times come from the machine's clock; an equal or a
    missing time keeps reading.
    """

    def __init__(self, session, *, ceiling, live_origins=(), runtime_refs=()):
        self.session = session
        self.live_origins = list(live_origins)
        self.runtime_refs = set(runtime_refs)
        self._upper = ceiling + 1
        self._exhausted = not ceiling
        self._rows: list[_SavedTurn] = []
        self._turns = []
        self._oldest_end = None
        self.origins = list(self.live_origins)
        self.verified = set(self.runtime_refs)

    @classmethod
    def from_payload(cls, session, payload):
        return cls(session, ceiling=payload['context_turn_ceiling'], live_origins=payload['context_origins'],
                   runtime_refs=[NativeMessageRef(**ref) for ref in payload['context_refs']])

    def cover(self, oldest):
        """Read back until no older turn can hold evidence for a message created at ``oldest``."""
        read = False
        while not self._exhausted and (oldest is None or self._oldest_end is None or self._oldest_end >= oldest):
            self._read_page()
            read = True
        if read:
            self._rebuild()

    def _read_page(self):
        session_id = self.session.id
        floor = next(iter(TimelineEvent.objects.filter(
            session_id=session_id, kind=TimelineKind.TURN_STARTED, id__lt=self._upper,
        ).order_by('-id').values_list('id', flat=True)[CONTEXT_TURN_PAGE - 1:CONTEXT_TURN_PAGE]), None)
        query = TimelineEvent.objects.filter(session_id=session_id, kind__in=_TURN_KINDS, id__lt=self._upper)
        if floor is None:
            self._exhausted = True
        else:
            query = query.filter(id__gte=floor)
            self._upper = floor
        rows = [_SavedTurn(*row) for row in query.values_list(
            'id', 'kind', 'provider', 'dedupe_key', 'data__message_refs', 'data__input_origins', 'occurred_at')]
        self._rows.extend(rows)
        for row in rows:
            if row.kind == TimelineKind.TURN_ENDED and (self._oldest_end is None or row.occurred_at < self._oldest_end):
                self._oldest_end = row.occurred_at
        # Every journal turn records its ``turn.started`` boundary with the key ``turn:<id>:<kind>``.
        turn_ids = {row.dedupe_key.split(':')[1] for row in rows
                    if row.kind == TimelineKind.TURN_STARTED and (row.dedupe_key or '').startswith('turn:')}
        if turn_ids:
            self._turns.extend(LogicalTurn.objects.filter(session_id=session_id, pk__in=turn_ids))

    def _rebuild(self):
        rows = sorted(self._rows, key=lambda row: row.id)
        groups = [{NativeMessageRef(**ref) for ref in row.refs} for row in rows if row.refs]
        saved = _current_saved_refs(self.session, groups, turns=self._turns)
        proof = _journal_final_proof(self.session, self._turns, saved, self.runtime_refs)
        self.origins = [*self.live_origins, *(entry for row in rows if row.provider == self.session.provider
                                              for entry in row.origins or [])]
        self.verified = {*saved, *proof, *self.runtime_refs}


def _saved_input_origins(session, window=None):
    # ``+provider``: a plain provider comparison drives ``idx_timeline_provider``, which walks every
    # event of the provider in the database; the session's turn boundaries are the rows to read.
    # A window's origins are its own turns': an origin names an input of the turn that saved it.
    return [entry for entries in _window_boundaries(session.id, window).filter(
        Exact(unindexed('provider'), session.provider),
    ).values_list('data__input_origins', flat=True) for entry in entries or []]


def _input_origin(session, first, aliases, origins):
    wanted = [ref._asdict() for ref in aliases]
    for entry in origins:
        if (entry.get('ref') not in wanted or first.line_num <= entry['source_floor']
                or entry['storage_incarnation'] not in (None, session.storage_incarnation)
                or entry['history_epoch'] not in (None, session.history_epoch)):
            continue
        raw = entry['origin']
        # These proofs come from TwiCC's own request capture, not a drop payload.
        origin = SYSTEM_ORIGIN if raw == SYSTEM_ORIGIN._asdict() else origin_from_payload(raw)
        if origin is not None:
            return origin
    return None


def _capture(session, records, *, timeline_since, verified=(), eligible=False, input_origins=(), fulfill=True,
             context_origins=(), context_refs=(), turn_ceiling=None):
    """Publish or admit one source group.

    ``verified`` and ``input_origins`` prove the group itself. An admitted decision keeps only
    the evidence its classifier context cannot read back later: ``context_origins``, the live
    input origins, and ``context_refs``, the runtime proofs. :class:`TurnHistory` reads the
    saved turns up to ``turn_ceiling`` (read here when the caller does not know it).
    """
    if not records or session.type != SessionType.SESSION:
        return
    records = sorted(records, key=lambda record: record[0].line_num)
    helpers = get_provider_helpers(session.provider)
    first = records[0][0]
    if not eligible and (timeline_since is None or first.timestamp is None or first.timestamp < timeline_since):
        return
    user = first.kind == ItemKind.USER_MESSAGE
    # A Codex TwiCC send carries its client id: the exact link to its stored structured send.
    client = next((ref for _, _, refs in records for ref in refs if ref.kind == 'codex_client'), None) if (
        user and session.provider == 'codex') else None
    if not user:
        if not any(item.kind == ItemKind.ASSISTANT_MESSAGE for item, _, _ in records):
            return
        verdicts = [helpers.is_final_assistant_message(parsed) for _, parsed, _ in records]
        if False in verdicts:
            return
        # A group ID cannot prove its terminal block is indexed. Only an exact
        # UUID (or a completed canonical Codex item) supplies that evidence.
        exact_proof = any(ref in verified and ref.kind != 'claude_message'
                          for _, _, refs in records for ref in refs)
        if True not in verdicts and not exact_proof:
            return
    selected = [(item, parsed, refs) for item, parsed, refs in records
                if item.kind == (ItemKind.USER_MESSAGE if user else ItemKind.ASSISTANT_MESSAGE)]
    parts = [helpers.extract_timeline_text_from_parsed(parsed) for _, parsed, _ in selected]
    text = '\n'.join(part for part in parts if part)
    if not text.strip():
        _never_published(session, client)
        return
    if user:
        from twicc.cli._drop_request.sender_header import SHELL_NOTICE_HEADER
        if text.lstrip().startswith(SHELL_NOTICE_HEADER):
            _never_published(session, client)
            return
    identity = _canonical(session, records[0])
    if identity is None:
        _never_published(session, client)
        return
    aliases = list(dict.fromkeys(ref for _, _, refs in records for ref in refs))
    if user and parse_compaction_request(text, session.provider) is not None:
        # A /compact command is a compaction request, never a message (timeline_compactions.py).
        origin = _input_origin(session, first, aliases, input_origins) or origin_from_payload(selected[0][1].get('_origin'))
        capture_source_compaction_request(session, text=text, occurred_at=first.timestamp, identity=identity,
                                          origin=origin)
        _never_published(session, client)
        return
    kind = TimelineKind.USER_MESSAGE_SENT if user else TimelineKind.ASSISTANT_MESSAGE_SENT
    digest = hashlib.sha256(orjson.dumps([session.provider, kind, identity.kind, identity.native_id])).hexdigest()
    # A user role alone proves no sender. Match the exact outgoing identity to
    # its captured request, including when indexing follows turn publication.
    origin = (_input_origin(session, first, aliases, input_origins)
              or origin_from_payload(selected[0][1].get('_origin'))) if user else None
    data = {'text': text, 'source_refs': [ref._asdict() for ref in aliases],
            'source_line': first.line_num, 'storage_incarnation': session.storage_incarnation,
            'history_epoch': session.history_epoch}
    dedupe_key = 'msg:' + digest
    if not user and session.provider == 'claude_code':
        from twicc.core.services.timeline_decisions import admit_decision, publish_message_if_ready
        # Published history is immutable and never enters semantic analysis.
        if TimelineEvent.objects.filter(session_id=session.id, dedupe_key=dedupe_key).exists():
            return
        scope = SourceScope(session.provider, session.storage_incarnation, session.history_epoch)
        row = _canonical_decision(session, identity_key=dedupe_key, observed_ref=identity)
        if row is None:
            now = timezone.now()
            payload = {'target': {'text': text}, 'message_refs': data['source_refs'],
                       'dedupe_key': dedupe_key, 'event_data': data,
                       'source_floor': first.line_num - 1, 'source_boundary': max(item.line_num for item, _, _ in records)}
            from twicc.providers.db_writer import _holds_db_write_lease
            context = {'context_origins': list(context_origins),
                       'context_refs': [ref._asdict() for ref in dict.fromkeys(context_refs)],
                       'context_turn_ceiling': _turn_ceiling(session.id) if turn_ceiling is None else turn_ceiling}
            if _holds_db_write_lease():
                # Ingestion captures the candidate only. The decision worker
                # reads its preceding context after releasing writer admission.
                payload.update(context_pending=True, **context)
            else:
                payload['previous_messages'] = capture_message_context(session, before=first.line_num,
                    occurred_at=first.timestamp, history=TurnHistory.from_payload(session, context))
            decision_id = admit_decision(DecisionRequest(str(uuid4()), 'message', session.id, scope,
                payload, now + timedelta(seconds=45), 'provider'), identity_key=dedupe_key,
                occurred_at=first.timestamp, not_before=now + timedelta(seconds=1))
        else:
            decision_id = str(row.pk)
        publish_message_if_ready(decision_id=decision_id)
    else:
        if client is not None:
            # The answers of a structured send wait for its line; the gate is in memory.
            from twicc.core.services.async_questions import submission_answers
            submitted = submission_answers(session.id, client.native_id)
            if submitted is not None:
                data['answers'], data['answers_typed_text'] = submitted
        written = record_event_sync_outcome(
            kind, session_id=session.id, project_id=session.project_id, provider=session.provider,
            occurred_at=first.timestamp, origin=origin or RequestOrigin('external' if user else 'agent'),
            dedupe_key=dedupe_key, data=data)
        if client is not None and written.outcome in ('created', 'found'):
            from twicc.core.services.async_questions import record_publication
            record_publication(session.id, client.native_id)
    if fulfill and not user:
        _fulfill_pending(session.id)


def _never_published(session, client):
    """A definitive early return of :func:`_capture` for the line of ``client``: no path will publish it."""
    if client is not None:
        from twicc.core.services.async_questions import record_publication
        record_publication(session.id, client.native_id)


def _canonical_decision(session, *, identity_key, observed_ref):
    """Select proven current scope before binding an older unknown-scope row."""
    from twicc.core.services.timeline_decisions import bind_decision_source
    scope = SourceScope(session.provider, session.storage_incarnation, session.history_epoch)
    rows = list(TimelineDecision.objects.filter(session_id=session.id, provider=session.provider,
        kind='message', identity_key=identity_key))
    compatible = [row for row in rows if _same_scope(row, session)]
    known = next((row for row in compatible if row.storage_incarnation == scope.storage_incarnation
                  and row.history_epoch == scope.history_epoch), None)
    unknown = [row for row in compatible if row.pk != getattr(known, 'pk', None)]
    if known is not None:
        for row in unknown:
            if row.payload.get('canonical_decision_id') == str(known.pk):
                continue
            if row.forced:
                _transfer_forced_message(session, duplicate=row, canonical=known)
            elif row.force_pending or row.published_event_id:
                raise ValueError('Decision source scope binding collision')
        known.refresh_from_db()
        return known
    for row in unknown:
        if bind_decision_source(decision_id=str(row.pk), scope=scope, observed_ref=observed_ref):
            row.storage_incarnation, row.history_epoch = scope.storage_incarnation, scope.history_epoch
            return row
    return None


def capture_message_context(session, *, before, occurred_at, input_origins=(), verified=(), history=None):
    """Read source pages only before the captured candidate, then freeze the window.

    ``history``, a :class:`TurnHistory`, replaces ``input_origins`` and ``verified``: it reads
    the saved turns back only as far as the examined messages need them.
    """
    from twicc.cli._drop_request.sender_header import SHELL_NOTICE_HEADER
    helpers = get_provider_helpers(session.provider)
    entries = []
    cursor = before
    seen = set()
    from twicc.core.services.timeline_source_reads import current_source_reads
    prepared = current_source_reads(session.id)

    def read(query):
        records = list(_read(session, query))
        if prepared is not None:
            prepared.observe([item for item, _, _ in records], floor=0, ceiling=before - 1)
        if history is not None and records:
            times = [item.timestamp for item, _, _ in records]
            history.cover(None if None in times else min(times))
        return records

    def evidence():
        return (history.origins, history.verified) if history is not None else (input_origins, verified)
    # Pages bound decompression and never include an item after the cutoff.
    while True:
        lines = list(SessionItem.objects.filter(session_id=session.id, line_num__lt=cursor,
                     kind__in=(ItemKind.USER_MESSAGE, ItemKind.ASSISTANT_MESSAGE, ItemKind.CONTENT_ITEMS))
                     .order_by('-line_num').values_list('line_num', flat=True)[:128])
        if not lines:
            break
        records = read(SessionItem.objects.filter(session_id=session.id, line_num__in=lines))
        for item, parsed, refs in reversed(records):
            if parsed.get('isSidechain') or parsed.get('isCompactSummary'):
                continue
            identity = _canonical(session, (item, parsed, refs))
            if identity in seen:
                continue
            if item.kind == ItemKind.ASSISTANT_MESSAGE:
                group = (_dedupe_claude_records(read(message_items(session.id, item.message_id, below=before)))
                    if session.provider == 'claude_code' else [(item, parsed, refs)])
                data = _eligible_group(session, group, evidence()[1])
                if data is None:
                    continue
                text = data['text']
                role = 'assistant'
                line = group[0][0].line_num if group else item.line_num
            elif item.kind == ItemKind.USER_MESSAGE:
                text = helpers.extract_timeline_text_from_parsed(parsed)
                if parse_compaction_request(text, session.provider) is not None:
                    continue
                origin = _input_origin(session, item, refs, evidence()[0]) or origin_from_payload(parsed.get('_origin'))
                notice = text and text.lstrip().startswith(SHELL_NOTICE_HEADER)
                if origin is not None and origin.actor not in ('user', 'system'):
                    continue
                role = 'system_notice' if notice or origin is not None and origin.actor == 'system' else 'user'
                line = item.line_num
            else:
                continue
            if text and text.strip():
                seen.add(identity)
                entries.append({'role': role, 'text': text, 'line': line,
                                '_refs': [ref._asdict() for ref in refs]})
        entries.sort(key=lambda entry: entry['line'])
        if len(entries) >= 4 and any(entry['role'] == 'user' for entry in entries):
            break
        cursor = min(lines)
    # Merge only actual ordinary inputs captured before this native candidate.
    snapshots = [entry['input_snapshot'] for entry in evidence()[0] if entry.get('input_snapshot')]
    for snapshot in snapshots:
        if (snapshot['origin']['actor'] != 'user' or snapshot['captured_at'] > occurred_at.isoformat()
                or snapshot['source_floor'] >= before
                or snapshot['storage_incarnation'] not in (None, session.storage_incarnation)
                or snapshot['history_epoch'] not in (None, session.history_epoch)):
            continue
        native_ref = snapshot.get('ref')
        if native_ref and any(native_ref in entry['_refs'] for entry in entries):
            continue
        entries.append({'role': 'user', 'text': snapshot['text'],
                        'line': snapshot['source_floor'] + 0.5, '_refs': []})
    entries.sort(key=lambda entry: entry['line'])
    selected = entries[-4:]
    latest_user = next((entry for entry in reversed(entries) if entry['role'] == 'user'), None)
    if latest_user is not None and latest_user not in selected:
        selected.insert(0, latest_user)
    return [{'role': entry['role'], 'text': entry['text'],
             **({'line': entry['line']} if isinstance(entry['line'], int) else {})} for entry in selected]


def capture_ending_context(session, *, refs, floor, occurred_at, input_origins=(), tool_refs=()):
    """Capture exact terminal evidence; None means native indexing is pending."""
    if not refs or refs[-1].kind not in ('claude_uuid', 'codex_item'):
        return {}
    terminal = refs[-1]
    groups = _resolve_groups(session, [terminal], floor=floor)
    if not groups:
        return None
    if not any(_eligible_group(session, group, refs) for group in groups):
        return {}
    lines = [item.line_num for group in groups for item, _, aliases in group if terminal in aliases]
    if not lines:
        return {}
    boundary = min(lines)
    tool_lines = set()
    for ref in tool_refs:
        matching = [item.line_num for group in _resolve_groups(session, [ref], floor=floor)
                    for item, _, aliases in group if ref in aliases]
        if not matching:
            return None
        tool_lines.add(min(matching))
    previous = capture_message_context(session, before=boundary + 1, occurred_at=occurred_at,
        input_origins=input_origins, verified=refs)
    source_boundary = max(boundary, *tool_lines) if tool_lines else boundary
    return {'previous_messages': previous,
            'tool_evidence': _capture_tool_observations(session, source_boundary,
                conversation_boundary=boundary, captured_lines=tool_lines, floor=floor),
            'source_boundary': source_boundary, 'source_ceiling': boundary}


def _observation_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return '\n'.join(part.get('text', '') for part in value
                         if isinstance(part, dict) and isinstance(part.get('text'), str))
    return orjson.dumps(value).decode() if value is not None else ''


def _capture_tool_observations(session, boundary, *, conversation_boundary, captured_lines, floor=0):
    """Read existing completed tools, excluding child conversations and later lines."""
    from twicc.agent.semantic_types import ToolObservation
    from twicc.core.content_storage.readers import iter_current_items
    from twicc.providers.codex.canonical import completed_item

    helpers = get_provider_helpers(session.provider)
    commands = {}
    observations = []
    from twicc.core.services.timeline_source_reads import current_source_reads
    prepared = current_source_reads(session.id)
    query = SessionItem.objects.filter(session_id=session.id, line_num__gt=floor,
                                      line_num__lte=boundary).order_by('line_num')
    for row in iter_current_items(query, 128, 8 * 1024 * 1024):
        if prepared is not None:
            prepared.observe([row], floor=floor, ceiling=boundary)
        parsed = helpers.parse_item_content(row)
        if not parsed or parsed.get('isSidechain') or parsed.get('parent_tool_use_id'):
            continue
        if session.provider == 'claude_code':
            blocks = (parsed.get('message') or {}).get('content')
            if not isinstance(blocks, list):
                continue
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                if block.get('type') == 'tool_use':
                    arguments = block.get('input') or {}
                    command = arguments.get('command') if isinstance(arguments, dict) else None
                    commands[block.get('id')] = command if isinstance(command, str) else (
                        f"{block.get('name', '')} {orjson.dumps(arguments).decode()}")
                elif block.get('type') == 'tool_result' and block.get('tool_use_id') in commands:
                    tool_id = block['tool_use_id']
                    observations.append(ToolObservation(tool_id, row.line_num, commands[tool_id],
                        _observation_text(block.get('content')))._asdict())
            continue
        payload = parsed.get('payload') or {}
        if payload.get('thread_id') not in (None, session.id):
            continue
        kind = payload.get('type')
        if parsed.get('type') == 'response_item':
            tool_id = payload.get('call_id')
            if kind in ('function_call', 'custom_tool_call'):
                arguments = payload.get('arguments', payload.get('input', ''))
                commands[tool_id] = f"{payload.get('name', '')} {_observation_text(arguments)}"
            elif kind in ('function_call_output', 'custom_tool_call_output') and tool_id in commands:
                observations.append(ToolObservation(tool_id, row.line_num, commands[tool_id],
                    _observation_text(payload.get('output')))._asdict())
        item = completed_item(parsed)
        if item and item.get('type') == 'CommandExecution' and item.get('status') not in ('in_progress', 'inProgress'):
            command = item.get('command')
            if isinstance(command, list):
                command = orjson.dumps(command).decode()
            if isinstance(command, str):
                output = item.get('aggregated_output', item.get('aggregatedOutput'))
                if output is None:
                    output = f"Process exited with code {item['exit_code']}" if item.get('exit_code') is not None else ''
                observations.append(ToolObservation(item.get('id'), row.line_num, command,
                    _observation_text(output))._asdict())
        elif item and item.get('type') in ('McpToolCall', 'DynamicToolCall', 'FileChange'):
            if item.get('status') in ('in_progress', 'inProgress'):
                continue
            if item['type'] == 'FileChange':
                command = f"apply_patch {orjson.dumps(item.get('changes', {})).decode()}"
                output = '\n'.join(text for text in (item.get('stdout'), item.get('stderr')) if isinstance(text, str))
            else:
                command = f"{item.get('tool', item.get('name', ''))} {_observation_text(item.get('arguments', {}))}"
                output = _observation_text(item.get('result', item.get('error')))
            observations.append(ToolObservation(item.get('id'), row.line_num, command, output)._asdict())
    return [entry for entry in observations
            if entry['line'] <= conversation_boundary or entry['line'] in captured_lines]


def _fulfill_pending(session_id):
    from twicc.core.services.timeline_decisions import fulfill_final_message_obligation
    from twicc.providers.db_writer import _holds_db_write_lease
    if _holds_db_write_lease():
        # The durable force_pending rows own retries. Never search old endings
        # while the watcher is trying to commit a new source slice. The runtime
        # wakes for these lines only when it waits on this session's sources.
        from twicc.core.services.timeline_decisions import _wake_for_source_after_commit
        _wake_for_source_after_commit(session_id)
        return
    for decision_id in TimelineDecision.objects.filter(session_id=session_id, kind='ending',
            status='accepted', force_pending=True).values_list('id', flat=True):
        fulfill_final_message_obligation(ending_id=str(decision_id))


def record_indexed_messages(session_id: str, *, new_line_nums: Sequence[int],
                            timeline_since: datetime | None,
                            verified_final_refs: Sequence[VerifiedMessageRef] | None = None,
                            get_input_origins: Callable[[], list] | None = None,
                            session: Session | None = None, records: Sequence | None = None) -> None:
    """Capture only new live candidates and their exact Claude message groups.

    A live slice passes its own ``session`` row and the ``(item, parsed)`` ``records`` of its new
    lines, parsed from their stored current content: nothing it just wrote is read back.
    """
    if not new_line_nums:
        return
    try:
        saved_groups, saved_origins, turn_ceiling = _recent_turn_sources(session_id)
        if timeline_since is None and not saved_groups:
            _fulfill_pending(session_id)
            return
        if session is None:
            session = Session.objects.get(pk=session_id)
        if records is None:
            new_records = _read(session, SessionItem.objects.filter(session_id=session_id, line_num__in=new_line_nums))
        else:
            wanted = set(new_line_nums)
            new_records = _read_parsed(session, [record for record in records if record[0].line_num in wanted])
        groups = list(_groups(session, new_records))
        live_origins = get_input_origins() if get_input_origins is not None else []
        origins = [*live_origins, *(entry for provider, entry in saved_origins if provider == session.provider)]
        helpers = get_provider_helpers(session.provider)
        needs_proof = (session.provider == 'claude_code' or verified_final_refs) and any(
            group[0][0].kind == ItemKind.ASSISTANT_MESSAGE
            and all(helpers.is_final_assistant_message(parsed) is None for _, parsed, _ in group)
            for group in groups)
        # The journal turns of the same recent window: they hold the final proof and the scope of
        # the recent boundaries, and a turn's refs only ever name its own messages.
        turns = (list(LogicalTurn.objects.filter(session_id=session.id).order_by('-position')[:RECENT_TURNS])
                 if saved_groups or needs_proof else [])
        saved = _current_saved_refs(session, saved_groups, turns=turns)
        runtime_proof = [proof for proof in verified_final_refs or () if _same_scope(proof, session)]
        runtime_refs = {proof.ref for proof in runtime_proof}
        proof = _journal_final_proof(session, turns, saved, runtime_refs)

        def runtime_for(group):
            return tuple(item.ref for item in runtime_proof if group[0][0].line_num > item.source_floor)

        for group in groups:
            # An admitted decision keeps only the live origins and runtime proofs: its worker reads
            # the saved turns of its classifier context itself, outside the writer (TurnHistory).
            _capture(session, group, timeline_since=timeline_since,
                     verified=(*saved, *proof, *runtime_for(group)),
                     eligible=any(ref in saved for _, _, aliases in group for ref in aliases), input_origins=origins,
                     context_origins=live_origins, context_refs=runtime_for(group), turn_ceiling=turn_ceiling)
        _fulfill_pending(session_id)
    except Exception:
        logger.exception('Timeline message capture failed for %s', session_id)


def _journal_final_proof(session, turns, saved, runtime_refs):
    """The journal's final refs that prove a terminal message of ``session``.

    Opening scope travels with runtime proof after journal cleanup. Open Codex
    journal refs include unverified replacement candidates. Saved event refs
    preserve verified proof after runtime cleanup.
    """
    return [NativeMessageRef(**ref) for turn in turns
            if _same_scope(turn, session) and turn.outcome in (None, 'normal') for ref in turn.final_refs
            if (session.provider != 'codex' or NativeMessageRef(**ref) in runtime_refs
                or turn.outcome == 'normal' and NativeMessageRef(**ref) in saved)]


def _record_refs(session, refs, *, timeline_since, floor=0, ceiling=None, eligible=False, verified=None, saved=(),
                 input_origins=(), window=None):
    """Capture the groups of ``refs`` that no decision owns yet, between source lines ``floor`` and ``ceiling``.

    ``window``, the turns ``refs`` belong to, bounds the reads: the decisions created since their
    opening, and their own saved input origins, read only for a user message group.
    """
    wanted = set(refs) - _captured_message_refs(session, since=window.since if window is not None else None)
    if not wanted:
        return
    origins = None
    proofs = refs if verified is None else verified
    for group in _resolve_groups(session, list(wanted), floor=floor, ceiling=ceiling):
        if group[0][0].line_num <= floor:
            continue
        if origins is None and any(item.kind == ItemKind.USER_MESSAGE for item, _, _ in group):
            # Only a user message's sender and a compaction request read the saved origins.
            origins = [*input_origins, *_saved_input_origins(session, window)]
        _capture(session, group, timeline_since=timeline_since, verified=proofs,
                 eligible=eligible or any(ref in saved for _, _, aliases in group for ref in aliases),
                 input_origins=input_origins if origins is None else origins,
                 context_origins=input_origins, context_refs=proofs)


def record_verified_messages(session_id: str, *, refs: Sequence[VerifiedMessageRef], timeline_since: datetime,
                             input_origins: Sequence[dict] = (), window: TurnWindow | None = None) -> None:
    """Resolve final proof on an already-admitted writer; never guess adjacent text.

    ``window`` is the turn whose final references ``refs`` are: only its journal row, boundaries,
    decisions and origins can hold them. Without it, the whole history is read.
    """
    try:
        session = Session.objects.filter(pk=session_id).first()
        if session is None:
            # Verified before the watcher creates the row: the watcher records these messages on indexing.
            return
        turns = _window_turns(session_id, window)
        saved = _current_saved_refs(session, _saved_ref_groups(session_id, window), turns=turns)
        invalid = {NativeMessageRef(**ref) for turn in turns if not _same_scope(turn, session)
                   for ref in ([turn.first_ref] if turn.first_ref else []) + turn.final_refs}
        by_floor = {}
        for proof in refs:
            if _same_scope(proof, session) and proof.ref not in invalid:
                by_floor.setdefault(proof.source_floor, []).append(proof.ref)
        for floor, aliases in by_floor.items():
            _record_refs(session, aliases, timeline_since=timeline_since, floor=floor, saved=saved,
                         input_origins=input_origins, window=window)
        _fulfill_pending(session_id)
    except Exception:
        logger.exception('Verified timeline message capture failed for %s', session_id)


def _saved_ref_groups(session_id, window=None):
    return [{NativeMessageRef(**ref) for ref in refs}
            for refs in _window_boundaries(session_id, window).values_list('data__message_refs', flat=True) if refs]


def _same_scope(turn, session):
    return (turn.provider == session.provider
            and (turn.storage_incarnation is None or turn.storage_incarnation == session.storage_incarnation)
            and (turn.history_epoch is None or turn.history_epoch == session.history_epoch))


def _current_saved_refs(session, groups, *, turns=None):
    if not groups:
        return set()
    turns = LogicalTurn.objects.filter(session_id=session.id) if turns is None else turns
    invalid = {NativeMessageRef(**ref) for turn in turns if not _same_scope(turn, session)
               for ref in ([turn.first_ref] if turn.first_ref else []) + turn.final_refs}
    # An end event also owns inputs absent from the journal's first/final refs.
    # A stale journal alias invalidates that event's complete reference group.
    return {ref for group in groups if not group.intersection(invalid) for ref in group}


def _captured_message_refs(session, *, since=None):
    """Existing current-source decisions already own their message text; created since ``since``."""
    if session.storage_incarnation is None or session.history_epoch is None:
        return set()
    rows = TimelineDecision.objects.filter(
        session_id=session.id, provider=session.provider, kind='message',
        storage_incarnation=session.storage_incarnation, history_epoch=session.history_epoch,
        status__in=('pending', 'running', 'accepted', 'rejected'),
    )
    if since is not None:
        rows = rows.filter(created_at__gte=since)
    rows = rows.values_list('payload__message_refs', flat=True)
    return {NativeMessageRef(**ref) for refs in rows for ref in refs or []}


# Source timestamps (the provider's clock) and turn boundaries (TwiCC's clock) can drift a little.
SOURCE_TIME_MARGIN = timedelta(minutes=10)


def _source_line_at(session_id, moment):
    """The last line before the session's first line timestamped at or after ``moment``, or None."""
    line = SessionItem.objects.filter(session_id=session_id, timestamp__gte=moment).order_by(
        'line_num').values_list('line_num', flat=True).first()
    return None if line is None else line - 1


def _closing_line(session_id, closed_at, floor):
    """The last source line a turn closed at ``closed_at`` can have written, with ``SOURCE_TIME_MARGIN``.

    None (an open ceiling) for a turn still open, or when no line is written past its closing yet.
    """
    if closed_at is None:
        return None
    ceiling = _source_line_at(session_id, closed_at + SOURCE_TIME_MARGIN)
    return None if ceiling is None or ceiling <= floor else ceiling


def _turn_source_bounds(session_id, turn_id, ended_at):
    """The source lines turn ``turn_id`` can have written, from its opening to its ending.

    ``ended_at`` is the ending that noted the reference; a reference noted by the opening takes the
    turn's own ending boundary once recorded. Each bound keeps ``SOURCE_TIME_MARGIN``. A turn
    without its opening boundary reads from the start; a turn not ended, or no line written past
    its ending yet, leaves the ceiling open.
    """
    if not turn_id:
        return 0, None
    boundaries = dict(TimelineEvent.objects.filter(
        session_id=session_id, dedupe_key__isnull=False, dedupe_key__in=_turn_keys({turn_id}),
    ).values_list('kind', 'occurred_at'))
    opened = boundaries.get(TimelineKind.TURN_STARTED)
    if opened is None:
        return 0, None
    floor = _source_line_at(session_id, opened - SOURCE_TIME_MARGIN)
    if floor is None:
        # Nothing written since the opening: any later line counts.
        floor = SessionItem.objects.filter(session_id=session_id).aggregate(value=Max('line_num'))['value'] or 0
    floor = max(floor, 0)
    ended = ended_at if ended_at is not None else boundaries.get(TimelineKind.TURN_ENDED)
    return floor, _closing_line(session_id, ended, floor)


class SourceRequest(NamedTuple):
    """One recovery search: ``refs`` between source lines ``floor`` and ``ceiling`` (None: open).

    ``verified`` holds the final references of the journal turn that names ``refs`` (None for a
    reference no turn names). Publication resolves each request with these same bounds: a group
    prepared within a turn's lines only serves that request. ``bind_only``: read for
    ``bind_indexed_turn_sources`` alone; its references to publish have their own request.
    """

    refs: list
    floor: int
    ceiling: int | None
    verified: list | None
    bind_only: bool = False


def pending_referenced_sources(session_id, groups, window=None, *, noted=None, bounds=None):
    """Select unresolved explicit references using metadata, never source text.

    ``window`` holds the turns whose boundaries saved ``groups``: their decisions and published
    messages, and their journal rows with every still unbound one. Without it, all are read.

    Every request is bounded to its turn: a journal turn's references from its source floor to its
    closing, and a reference no turn names around the turn that noted it. ``bounds`` maps a
    reference to the closed ``(floor, ceiling)`` an earlier search computed: a closed turn's lines
    never change (sources are append-only), so they are reused rather than computed again.
    """
    def known(refs):
        found = {(bounds or {}).get(ref) for ref in refs}
        return found.pop() if len(found) == 1 and None not in found else None

    session = Session.objects.get(pk=session_id)
    since = window.since if window is not None else None
    pending = ({ref for group in groups for ref in group} - _published_message_refs(session_id, since=since)
               - _captured_message_refs(session, since=since))
    turns = _window_turns(session_id, window, unbound=True)
    pending &= _current_saved_refs(session, groups, turns=turns)
    requests = []
    for turn in turns:
        turn_refs = {NativeMessageRef(**ref) for ref in
                     ([turn.first_ref] if turn.first_ref else []) + turn.final_refs}
        refs = pending & turn_refs
        pending -= refs
        if refs and _same_scope(turn, session):
            bound = known(refs)
            ceiling = bound[1] if bound is not None and bound[0] == turn.source_floor else _closing_line(
                session_id, turn.closed_at, turn.source_floor)
            requests.append(SourceRequest(list(refs), turn.source_floor, ceiling,
                                          [NativeMessageRef(**ref) for ref in turn.final_refs]))
        if (turn.storage_incarnation is None or turn.history_epoch is None) and _same_scope(turn, session):
            if turn_refs:
                # Read as ``bind_indexed_turn_sources`` resolves them, once per unbound turn.
                requests.append(SourceRequest(list(turn_refs), turn.source_floor, None, None, bind_only=True))
    if pending:
        # References no turn names as its first or final message (one sent mid-turn, a lost
        # steer) are searched only where the turn that noted them can have written them
        # (``noted``: reference -> (turn id, ending time)), else in the whole session.
        by_turn = {}
        for ref in pending:
            by_turn.setdefault((noted or {}).get(ref), []).append(ref)
        for where, refs in by_turn.items():
            bound = known(refs)
            floor, ceiling = (bound if bound is not None else _turn_source_bounds(session_id, *where)
                              if where is not None else (0, None))
            requests.append(SourceRequest(refs, floor, ceiling, None))
    return session, requests


def recover_referenced_messages(session_id: str, *, input_origins: Sequence[dict] = (), groups=None,
                                window=None, requests=None) -> None:
    """Resolve only saved live-turn aliases, including after journal retention ends.

    ``window`` bounds the reads as in :func:`pending_referenced_sources`; ``groups`` must then
    come from its turns' boundaries. ``requests``, the :class:`SourceRequest` list prepared for
    them, is published with its own bounds, without selecting the references again.
    """
    try:
        _fulfill_pending(session_id)
        if requests is not None:
            session = Session.objects.get(pk=session_id)
            for request in requests:
                if request.bind_only:
                    continue
                _record_refs(session, request.refs, timeline_since=None, floor=request.floor,
                             ceiling=request.ceiling, eligible=True, verified=request.verified,
                             input_origins=input_origins, window=window)
            return
        groups = _saved_ref_groups(session_id, window) if groups is None else groups
        pending = {ref for group in groups for ref in group}
        if not pending:
            return
        since = window.since if window is not None else None
        pending -= _published_message_refs(session_id, since=since)
        if not pending:
            return
        session = Session.objects.get(pk=session_id)
        pending -= _captured_message_refs(session, since=since)
        if not pending:
            return
        turns = _window_turns(session_id, window)
        pending &= _current_saved_refs(session, groups, turns=turns)
        for turn in turns:
            turn_refs = {NativeMessageRef(**ref) for ref in ([turn.first_ref] if turn.first_ref else []) + turn.final_refs}
            refs = pending & turn_refs
            if not refs:
                continue
            pending -= refs
            if not _same_scope(turn, session):
                continue
            _record_refs(session, refs, timeline_since=None, floor=turn.source_floor, eligible=True,
                         verified=[NativeMessageRef(**ref) for ref in turn.final_refs], input_origins=input_origins,
                         window=window)
        if pending:
            _record_refs(session, pending, timeline_since=None, eligible=True, input_origins=input_origins,
                         window=window)
    except Exception:
        logger.exception('Referenced timeline message recovery failed for %s', session_id)


def _eligible_group(session, group, verified=()):
    """Return complete assistant source facts using the existing terminal rules."""
    # Claude can store thinking before text in the same native message.
    if not any(item.kind == ItemKind.ASSISTANT_MESSAGE for item, _, _ in group):
        return None
    helpers = get_provider_helpers(session.provider)
    verdicts = [helpers.is_final_assistant_message(parsed) for _, parsed, _ in group]
    exact = any(ref in verified and ref.kind != 'claude_message' for _, _, aliases in group for ref in aliases)
    if False in verdicts or True not in verdicts and not exact:
        return None
    text = '\n'.join(part for item, parsed, _ in group if item.kind == ItemKind.ASSISTANT_MESSAGE
                     and (part := helpers.extract_timeline_text_from_parsed(parsed)))
    if not text.strip():
        return None
    return {'text': text, 'source_refs': [ref._asdict() for ref in dict.fromkeys(
        ref for _, _, aliases in group for ref in aliases)], 'source_line': group[0][0].line_num,
        'storage_incarnation': session.storage_incarnation, 'history_epoch': session.history_epoch}


def _resolve_groups(session, refs, *, floor=0, ceiling=None):
    from twicc.core.services.timeline_source_reads import current_source_reads, resolve_source_groups
    from twicc.providers.db_writer import _holds_db_write_lease

    prepared = current_source_reads(session.id)
    if prepared is not None:
        return prepared.resolve(refs, floor=floor, ceiling=ceiling)
    if _holds_db_write_lease():
        # Missing preparation is a retry, never permission to decompress the
        # transcript while preventing the watcher from indexing that transcript.
        return []
    return resolve_source_groups(session, refs, floor=floor, ceiling=ceiling)


def _matching_event(session, *, dedupe_key, data, occurred_at):
    event = TimelineEvent.objects.filter(session_id=session.id, dedupe_key=dedupe_key).first()
    if (event is not None and event.kind == TimelineKind.ASSISTANT_MESSAGE_SENT
            and event.provider == session.provider and event.occurred_at == occurred_at
            and event.data == data and event.actor == 'agent'):
        return event
    return None


def _publish_decided_message(row):
    session = Session.objects.get(pk=row.session_id)
    data = {**row.payload['event_data'], 'storage_incarnation': session.storage_incarnation,
            'history_epoch': session.history_epoch}
    refs = [NativeMessageRef(**ref) for ref in row.payload['message_refs']]
    groups = _resolve_groups(session, refs, floor=row.payload.get('source_floor', 0),
                             ceiling=row.payload.get('source_boundary'))
    if not any(_eligible_group(session, group, refs) == data and group[0][0].timestamp == row.occurred_at
               for group in groups):
        return None
    event = record_event_sync(TimelineKind.ASSISTANT_MESSAGE_SENT, session_id=session.id,
        project_id=session.project_id, provider=session.provider, actor='agent',
        occurred_at=row.occurred_at, dedupe_key=row.payload['dedupe_key'], data=data)
    if event is None:
        event = _matching_event(session, dedupe_key=row.payload['dedupe_key'], data=data, occurred_at=row.occurred_at)
    if event is None:
        return None
    TimelineDecision.objects.filter(pk=row.pk).update(published_event_id=event.pk, applied_at=timezone.now())
    return event.pk


def _fulfill_final_message(ending) -> FinalMessageResult:
    from twicc.core.services.timeline_decisions import force_message, publish_message_if_ready
    session = Session.objects.get(pk=ending.session_id)
    refs = [NativeMessageRef(**ref) for ref in ending.payload['snapshot']['final_refs']]
    if not refs:
        return FinalMessageResult(True, None)
    groups = _resolve_groups(session, refs, floor=ending.payload['source_floor'],
                             ceiling=ending.payload.get('source_ceiling'))
    helpers = get_provider_helpers(session.provider)
    selected = None
    # Frozen final-reference order owns selection, even when indexing arrives late.
    # Resolve backwards until eligibility is proven; a missing ref still matters.
    for final_ref in reversed(refs):
        group = next((group for group in groups
                      if any(final_ref in aliases for _, _, aliases in group)), None)
        if group is None:
            return FinalMessageResult(False, None)
        if (all(helpers.is_final_assistant_message(raw) is None for _, raw, _ in group)
                and not any(ref in refs and ref.kind != 'claude_message'
                            for _, _, aliases in group for ref in aliases)):
            return FinalMessageResult(False, None)
        data = _eligible_group(session, group, refs)
        if data is not None:
            selected = group, data
            break
    if selected is None:
        return FinalMessageResult(True, None)
    group, data = selected
    identity = _canonical(session, group[0])
    digest = hashlib.sha256(orjson.dumps([session.provider, TimelineKind.ASSISTANT_MESSAGE_SENT,
                                        identity.kind, identity.native_id])).hexdigest()
    key = 'msg:' + digest
    if session.provider == 'codex':
        _capture(session, group, timeline_since=None, eligible=True, verified=refs, fulfill=False, context_refs=refs)
        event = _matching_event(session, dedupe_key=key, data=data, occurred_at=group[0][0].timestamp)
        return FinalMessageResult(event is not None, event.pk if event is not None else None)
    row = _canonical_decision(session, identity_key=key, observed_ref=identity)
    if row is None:
        # A previously published message needs no new semantic candidate.
        if TimelineEvent.objects.filter(session_id=session.id, dedupe_key=key).exists():
            event = _matching_event(session, dedupe_key=key, data=data, occurred_at=group[0][0].timestamp)
            return FinalMessageResult(event is not None, event.pk if event is not None else None)
        _capture(session, group, timeline_since=None, eligible=True, verified=refs, fulfill=False, context_refs=refs)
        row = _canonical_decision(session, identity_key=key, observed_ref=identity)
    if row is None or row.occurred_at != group[0][0].timestamp or {
            **row.payload['event_data'], 'storage_incarnation': session.storage_incarnation,
            'history_epoch': session.history_epoch} != data:
        return FinalMessageResult(False, None)
    force_message(decision_id=str(row.pk), reason='final_message')
    event_id = publish_message_if_ready(decision_id=str(row.pk))
    return FinalMessageResult(event_id is not None, event_id)


def _ensure_decision_source(row):
    """Prove a captured alias before binding an unknown durable source scope."""
    from twicc.core.services.timeline_decisions import bind_decision_source, source_is_current
    scope = SourceScope(row.provider, row.storage_incarnation, row.history_epoch)
    if source_is_current(session_id=row.session_id, scope=scope):
        return True
    session = Session.objects.filter(pk=row.session_id, provider=row.provider).first()
    if session is None or not _same_scope(row, session):
        return False
    refs = [NativeMessageRef(**ref) for ref in row.payload.get('message_refs', [])]
    groups = _resolve_groups(session, refs, floor=row.payload.get('source_floor', 0),
                             ceiling=row.payload.get('source_boundary')) if refs else []
    observed = next((ref for group in groups for _, _, aliases in group for ref in aliases if ref in refs), None)
    if observed is None:
        return False
    current = SourceScope(session.provider, session.storage_incarnation, session.history_epoch)
    if not bind_decision_source(decision_id=str(row.pk), scope=current, observed_ref=observed):
        return False
    row.storage_incarnation, row.history_epoch = current.storage_incarnation, current.history_epoch
    return True


def _transfer_forced_message(session, *, duplicate, canonical):
    """Transfer only one proven identical message's final-forcing obligation."""
    from twicc.core.services.timeline_decisions import _redirect_forced_message
    expected = {**canonical.payload.get('event_data', {}), 'storage_incarnation': session.storage_incarnation,
                'history_epoch': session.history_epoch}
    original = {**duplicate.payload.get('event_data', {}), 'storage_incarnation': session.storage_incarnation,
                'history_epoch': session.history_epoch}
    refs = [NativeMessageRef(**ref) for ref in canonical.payload.get('message_refs', [])]
    if (canonical.status in ('canceled', 'invalidated') or duplicate.published_event_id is not None
            or canonical.occurred_at != duplicate.occurred_at or original != expected
            or duplicate.payload.get('message_refs') != canonical.payload.get('message_refs')
            or duplicate.payload.get('target') != canonical.payload.get('target')):
        raise ValueError('Decision source scope binding collision')
    groups = _resolve_groups(session, refs, floor=canonical.payload.get('source_floor', 0),
                             ceiling=canonical.payload.get('source_boundary')) if refs else []
    if not any(_eligible_group(session, group, refs) == expected
               and group[0][0].timestamp == canonical.occurred_at for group in groups):
        raise ValueError('Decision source scope binding collision')
    _redirect_forced_message(duplicate=duplicate, canonical=canonical)


def _message_application_candidate(row):
    """Follow a committed redirect or select current canonical source proof."""
    redirect = row.payload.get('canonical_decision_id')
    if redirect:
        row = TimelineDecision.objects.filter(pk=redirect, session_id=row.session_id, provider=row.provider,
            kind='message', identity_key=row.identity_key).first()
        if row is None:
            return None
    session = Session.objects.filter(pk=row.session_id, provider=row.provider).first()
    if session is None or not _same_scope(row, session):
        return None
    refs = [NativeMessageRef(**ref) for ref in row.payload.get('message_refs', [])]
    groups = _resolve_groups(session, refs, floor=row.payload.get('source_floor', 0),
                             ceiling=row.payload.get('source_boundary')) if refs else []
    expected = {**row.payload.get('event_data', {}), 'storage_incarnation': session.storage_incarnation,
                'history_epoch': session.history_epoch}
    proven = next((group for group in groups if _eligible_group(session, group, refs) == expected
                   and group[0][0].timestamp == row.occurred_at), None)
    if proven is None:
        return None
    return _canonical_decision(session, identity_key=row.identity_key, observed_ref=_canonical(session, proven[0]))
