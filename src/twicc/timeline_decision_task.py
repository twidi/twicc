"""Event-driven durable decisions with independent expiry and owned inference.

All database mutations use existing writer admission. Classifier calls own no
publication lock. The deadline path never queues behind inference capacity.
"""

import asyncio
import logging
from collections import OrderedDict
from contextlib import suppress
from datetime import timedelta
from typing import NamedTuple

from django.db import connections, transaction
from django.db.models import Max, Min, Q
from django.utils import timezone

from twicc.agent.semantic_types import DecisionRequest, SourceScope
from twicc.core.enums import Provider
from twicc.core.models import (
    LogicalTurn, Session, SessionItem, TimelineDecision, TimelineEvent, TimelineSourceMiss,
)
from twicc.core.services import timeline_decisions as decisions
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.timeline_classification import (
    ClassificationError, build_decision_context, classify, drain_classifier_calls,
)

logger = logging.getLogger(__name__)
WORKERS = 4
BATCH_SIZE = 100
RETRY_SECONDS = 5
RESULT_CACHE_LIMIT = 256
_AWAITING_INFERENCE = Q(kind='ending', payload__has_key='awaiting_inference', payload__awaiting_inference=True)
_SOURCE_CHANGED = object()


async def _admitted(function, *args, **kwargs):
    return await run_under_db_write_lock(lambda: asyncio.to_thread(function, *args, **kwargs))


async def _read(function, *args):
    """Run a scheduling read on a worker thread, without writer admission.

    A WAL read sees the last commit; only mutations need admission (spec: "Mutations require
    caller-owned writer admission"). Every write a read leads to (an expired deadline, an effect)
    re-checks the persisted state under admission, so a read one commit late costs one cycle at most.
    An in-memory database (the test database) is the exception: SQLite shares its cache between
    connections and locks its tables, so a read beside an open write fails with "table is locked"
    instead of reading the last commit. There the reads still wait for admission.
    """
    if _in_memory_database():
        return await _admitted(function, *args)
    return await asyncio.to_thread(function, *args)


def _in_memory_database() -> bool:
    return connections['default'].is_in_memory_db()


class PreparedDecisionReads(NamedTuple):
    sources: object
    original_payload: dict
    evidence: dict | None


def _prepare_decision_reads(row):
    """Resolve only this decision's identities, outside writer admission."""
    from twicc.agent.completion_types import NativeMessageRef
    from twicc.core.services.timeline_messages import _eligible_group, capture_ending_context, capture_message_context
    from twicc.core.services.timeline_source_reads import prepare_source_reads, prepared_source_reads

    payload = row.payload
    floor = payload.get('source_floor', 0)
    refs = [NativeMessageRef(**ref) for ref in payload.get('message_refs', [])]
    finals = [NativeMessageRef(**ref) for ref in payload.get('snapshot', {}).get('final_refs', [])]
    tools = [NativeMessageRef(**ref) for ref in payload.get('captured_tool_refs', [])]
    session = Session.objects.filter(pk=row.session_id).first()
    # An ending concerns the latest exact terminal. Earlier physical finals
    # matter only when final forcing proves that a later final has no text.
    selected = refs[-1:] if row.kind == 'ending' else refs
    requests = [(selected, floor, payload.get('source_boundary', payload.get('source_ceiling')))]
    if row.kind == 'ending' and row.status == 'accepted' and row.force_pending:
        for final in reversed(finals):
            request = ([final], floor, payload.get('source_ceiling'))
            requests.append(request)
            partial = prepare_source_reads(row.session_id, [request])
            groups = partial.resolve(request[0], floor=floor, ceiling=request[2])
            if groups and session is None:
                # The watcher created the row and indexed sources during this preparation.
                session = Session.objects.filter(pk=row.session_id).first()
            if not groups or session is None or any(_eligible_group(session, group, [final]) for group in groups):
                break
    if row.kind == 'ending' and not payload.get('evidence_captured'):
        requests.extend(([ref], floor, None) for ref in tools)
    sources = prepare_source_reads(row.session_id, requests)
    evidence = {}
    if session is not None:
        with prepared_source_reads(sources):
            if row.kind == 'ending' and payload.get('awaiting_inference') and not payload.get('evidence_captured'):
                from twicc.core.content_storage.codec import ContentIntegrityError
                try:
                    evidence = {} if payload.get('tool_context_incomplete') else capture_ending_context(
                        session, refs=refs, floor=floor, occurred_at=row.occurred_at,
                        input_origins=payload.get('input_context', []), tool_refs=tools)
                except ContentIntegrityError:
                    logger.warning('Completion context unavailable for session %s', row.session_id, exc_info=True)
                    evidence = {}
            elif row.kind == 'message' and payload.get('context_pending') and row.status == 'pending':
                # Only a claim reads the context: a settled row (forced, or accepted at its deadline)
                # still flagged pending replays effects, never a classification.
                from twicc.core.services.timeline_messages import TurnHistory
                if 'context_turn_ceiling' in payload:
                    context = {'history': TurnHistory.from_payload(session, payload)}
                else:
                    # Captured before TurnHistory: the payload holds a copy of the saved history.
                    context = {'input_origins': payload.get('input_context', []),
                               'verified': [NativeMessageRef(**ref) for ref in payload.get('verified_refs', [])]}
                evidence = {'previous_messages': capture_message_context(session,
                    before=payload['event_data']['source_line'], occurred_at=row.occurred_at, **context)}
    return PreparedDecisionReads(sources, payload, evidence)


def _apply_prepared(function, prepared, *args):
    from twicc.core.services.timeline_source_reads import prepared_source_reads

    if not prepared.sources.is_current():
        return _SOURCE_CHANGED
    with prepared_source_reads(prepared.sources):
        return function(*args)


async def _prepared_admitted(function, row, *args):
    while True:
        prepared = await asyncio.to_thread(_prepare_decision_reads, row)
        result = await _admitted(_apply_prepared, function, prepared, row, *args)
        if result is not _SOURCE_CHANGED:
            return result


def _live_ending(row):
    from twicc.agent.registry import get_agent_manager_registry

    manager = get_agent_manager_registry().get(Provider(row.provider))
    agent = manager._agents.get(row.session_id)
    context = agent._completion_pending_ending if agent is not None else None
    return (manager, agent) if context is not None and context.id == str(row.pk) else None


def _source_ready(row, prepared=None) -> bool:
    """Check exact frozen references; never build context from a current tail."""
    from twicc.core.services.timeline_messages import _message_application_candidate, _ensure_decision_source, _resolve_groups
    from twicc.agent.completion_types import NativeMessageRef

    decisions.invalidate_semantic_decisions(session_id=row.session_id)
    row.refresh_from_db()
    if row.status not in ('pending', 'running', 'accepted') or row.forced:
        return False
    if row.kind == 'message':
        if row.payload.get('context_pending'):
            from twicc.core.services.timeline_messages import MESSAGE_CONTEXT_KEYS
            if prepared is None:
                prepared = _prepare_decision_reads(row)
            # The captured context replaces the evidence it was read from.
            row.payload = {**{key: value for key, value in row.payload.items() if key not in MESSAGE_CONTEXT_KEYS},
                           **(prepared.evidence or {}), 'context_pending': False}
        return _message_application_candidate(row) is not None
    if not _ensure_decision_source(row):
        return False
    if row.payload.get('awaiting_inference'):
        from twicc.core.content_storage.codec import ContentIntegrityError
        from twicc.core.services.timeline_messages import capture_ending_context

        payload = row.payload
        if not payload.get('evidence_captured'):
            if prepared is not None:
                evidence = prepared.evidence
            else:
                session = Session.objects.get(pk=row.session_id)
                try:
                    evidence = {} if payload.get('tool_context_incomplete') else capture_ending_context(
                        session, refs=[NativeMessageRef(**ref) for ref in payload.get('message_refs', [])],
                        floor=payload.get('source_floor', 0), occurred_at=row.occurred_at,
                        input_origins=payload.get('input_context', []),
                        tool_refs=[NativeMessageRef(**ref) for ref in payload.get('captured_tool_refs', [])])
                except ContentIntegrityError:
                    logger.warning('Completion context unavailable for session %s', row.session_id, exc_info=True)
                    evidence = {}
            if evidence is None:
                return False
            payload.update(evidence)
            payload['evidence_captured'] = True
        return True
    session = Session.objects.filter(pk=row.session_id).first()
    refs = [NativeMessageRef(**ref) for ref in row.payload.get('message_refs', [])]
    groups = _resolve_groups(session, refs, floor=row.payload.get('source_floor', 0),
        ceiling=row.payload.get('source_ceiling')) if session is not None and refs else []
    return any(ref in refs for group in groups for _, _, aliases in group for ref in aliases)


def _candidates(now, occupied, active, deferred=()):
    query = TimelineDecision.objects.filter(status='pending', forced=False, not_before__lte=now).filter(
        Q(expires_at__gt=now) | _AWAITING_INFERENCE
    ).exclude(pk__in=(*active, *deferred)).order_by('not_before', 'created_at', 'pk')
    for session_id, kind in occupied:
        query = query.exclude(session_id=session_id, kind=kind)
    return list(query[:BATCH_SIZE])


def _claim_prepared(row, prepared):
    with transaction.atomic():
        current = TimelineDecision.objects.filter(pk=row.pk, status='pending', forced=False).first()
        if (current is None or current.payload != prepared.original_payload
                or not prepared.sources.is_current()):
            return None
        from twicc.core.services.timeline_source_reads import prepared_source_reads
        with prepared_source_reads(prepared.sources):
            if not _source_ready(current, prepared):
                return None
        if current.kind == 'ending' and current.payload.get('awaiting_inference'):
            current.payload['awaiting_inference'] = False
            current.expires_at = timezone.now() + timedelta(seconds=45)
        elif current.expires_at <= timezone.now():
            return None
        current.status = 'running'
        current.save(update_fields=['payload', 'expires_at', 'status'])
        return current


async def _claim_ready(now, occupied, active, deferred=(), rows=None):
    """``rows``: the candidates this cycle already read for the same arguments, else None."""
    if rows is None:
        rows = await asyncio.to_thread(_candidates, now, occupied, active, deferred)
    skipped = []
    for row in rows:
        prepared = await asyncio.to_thread(_prepare_decision_reads, row)
        claimed = await _admitted(_claim_prepared, row, prepared)
        if claimed is not None:
            return claimed, skipped
        skipped.append(str(row.pk))
    return None, skipped


def _due(now, exclude=()):
    return list(TimelineDecision.objects.filter(status__in=('pending', 'running'), expires_at__lte=now)
        .exclude(_AWAITING_INFERENCE).exclude(pk__in=exclude)
        .order_by('expires_at', 'pk')[:BATCH_SIZE])


def _next_deadline(exclude=()):
    return TimelineDecision.objects.filter(status__in=('pending', 'running')).exclude(
        _AWAITING_INFERENCE).exclude(pk__in=exclude).aggregate(value=Min('expires_at'))['value']


def _next_ready(occupied, deferred=()):
    query = TimelineDecision.objects.filter(status='pending').exclude(pk__in=deferred)
    for session_id, kind in occupied:
        query = query.exclude(session_id=session_id, kind=kind)
    return query.aggregate(value=Min('not_before'))['value']


def _deadline_reads(now, exclude=()):
    """The due rows and, when none is due, the next deadline: an idle check is one executor job."""
    rows = _due(now, exclude)
    return rows, (None if rows else _next_deadline(exclude))


def _unresolved_calls(ids):
    return {str(pk) for pk in TimelineDecision.objects.filter(pk__in=ids,
        status__in=('pending', 'running'), forced=False).values_list('pk', flat=True)}


def _effect_rows(after=None):
    query = TimelineDecision.objects.filter(status='accepted').filter(
        Q(applied_at__isnull=True) | Q(force_pending=True))
    if after is not None:
        query = query.filter(pk__gt=after)
    return list(query.order_by('pk')[:BATCH_SIZE])


def _retry_effect(row, now):
    with transaction.atomic():
        decisions.invalidate_semantic_decisions(session_id=row.session_id)
        if row.kind == 'message':
            return decisions.publish_message_if_ready(decision_id=str(row.pk))
        return decisions.apply_accepted_ending(decision_id=str(row.pk), now=now)


def _message_result(row, classification, route, fallback, received_at=None):
    with transaction.atomic():
        decisions.invalidate_semantic_decisions(session_id=row.session_id)
        if fallback is not None:
            now = timezone.now()
            expires = TimelineDecision.objects.values_list('expires_at', flat=True).filter(pk=row.pk).first()
            changed = expires is not None and decisions.accept_fallback(decision_id=str(row.pk),
                reason='timeout' if now >= expires else fallback, now=now)
        else:
            changed = decisions.resolve_decision(decision_id=str(row.pk), classification=classification,
                effective_route=route, now=received_at or timezone.now())
        decisions.publish_message_if_ready(decision_id=str(row.pk))
        return changed


def _ignored(row, verdict, route):
    # Reuse captured safe diagnostics; no source reads for logging.
    row.reason = 'late_result'
    row.status = None  # A guarded result has no newly applied durable outcome.
    row.effective_route = route
    decisions._record_after_commit(row, event='ignored', verdict=verdict)


def _source_events(after):
    query = TimelineEvent.objects.filter(pk__gt=after, kind__in=('turn.started', 'turn.ended'))
    # Settled decisions expire after 48h. Their old event references must not
    # resurrect deliberately hidden messages on any page of the recovery scan.
    query = query.filter(occurred_at__gte=timezone.now() - timedelta(hours=48))
    return list(query.order_by('pk').values('pk', 'session_id', 'data', 'dedupe_key', 'kind', 'occurred_at')[:BATCH_SIZE])


def _unbound_sessions(cursor=None):
    """One page of the sessions holding a turn without a source scope, after ``cursor``."""
    query = LogicalTurn.objects.filter(Q(storage_incarnation__isnull=True) | Q(history_epoch__isnull=True))
    if cursor is not None:
        query = query.filter(session_id__gt=cursor)
    return list(query.order_by('session_id').values_list('session_id', flat=True).distinct()[:BATCH_SIZE])


class SourceReads(NamedTuple):
    """Every turn boundary after the event cursor, and one page of sessions with an unbound turn."""

    events: list
    unbound: list


def _source_reads(event_cursor, unbound_cursor):
    # Every new boundary is read before any session is prepared: a session whose boundaries span
    # several pages (all of them at startup) is prepared once, with all its groups.
    events, cursor = [], event_cursor
    while True:
        page = _source_events(cursor)
        events += page
        if len(page) < BATCH_SIZE:
            break
        cursor = page[-1]['pk']
    return SourceReads(events, _unbound_sessions(unbound_cursor))


class ClaimQuery(NamedTuple):
    """The arguments of a cycle's first candidate read (see :func:`_candidates`)."""

    now: object
    occupied: tuple
    active: tuple
    deferred: tuple


class CycleReads(NamedTuple):
    """Every read of a scheduling cycle, made in its order before its first write.

    ``unresolved`` is None without open inference calls. ``candidates`` is None when the workers are
    saturated. ``next_ready`` is read only when no candidate is ready (nothing to claim).
    """

    sources: SourceReads
    unresolved: set | None
    effects: list
    candidates: list | None
    next_ready: object


def _cycle_reads(event_cursor, unbound_cursor, calls, effect_cursor, claim, sources_only=False):
    """A scheduling cycle's reads in one executor job: a cycle with nothing to do needs no other.

    Nothing is written between these reads. The cycle keeps a read only while it has read or
    written nothing since, and repeats the reads that follow its own work. ``sources_only``: the
    cycle already knows it has source work (pending sessions), which makes every later read stale.
    """
    sources = _source_reads(event_cursor, unbound_cursor)
    if sources_only:
        return CycleReads(sources, None, [], None, None)
    unresolved = _unresolved_calls(calls) if calls else None
    effects = _effect_rows(effect_cursor)
    candidates = next_ready = None
    if claim is not None:
        candidates = _candidates(claim.now, claim.occupied, claim.active, claim.deferred)
        if not candidates:
            next_ready = _next_ready(claim.occupied, claim.deferred)
    return CycleReads(sources, unresolved, effects, candidates, next_ready)


def _source_watermark(session_id):
    """The session's newest item: a reference still missing can only appear in a newer one."""
    return SessionItem.objects.filter(session_id=session_id).aggregate(value=Max('pk'))['value'] or 0


def _source_fully_read(session_id):
    """Whether the watcher has read the session's source file to its end.

    A file that is gone (or compressed away) can never receive another line: read too.
    """
    from twicc import provider_homes

    row = Session.objects.filter(pk=session_id).values_list('provider', 'file_path', 'last_offset').first()
    if row is None or not row[1]:
        return True
    provider, file_path, last_offset = row
    root = provider_homes.claude_projects_dir() if provider == Provider.CLAUDE_CODE else provider_homes.codex_sessions_dir()
    try:
        size = (root / file_path).stat().st_size
    except OSError:
        return True
    return (last_offset or 0) >= size


# A miss older than this belongs to a turn already out of the 48 h recovery window.
SOURCE_MISS_RETENTION = timedelta(hours=72)


class SourceMisses(NamedTuple):
    """The persisted misses a read started from, the ones it leaves (``ref key -> (floor, ceiling)``),
    the persisted ones it resolved, and the ones it settled (``ref key -> (floor, ceiling, line)``).

    ``known`` holds every persisted miss of the session, also those of references this read was not
    asked for (another batch of turn boundaries): only ``resolved`` may be forgotten. A reference is
    resolved when its group was asked and it is no longer missing: found by this read, or published
    since (then no longer requested at all). A settled reference was found in a group the timeline
    can never publish (:func:`_never_published`): it is kept with its line and not searched again.
    """

    scope: tuple
    known: dict
    missing: dict
    watermark: int
    resolved: frozenset
    settled: dict


def _ref_key(ref):
    return f'{ref.kind}:{ref.native_id}:{ref.turn_id or ""}'


def _never_published(group):
    """A source group no recovery can ever publish: neither a user nor an assistant message.

    Sources are append-only: only a group sharing an API message id can gain lines later, so a
    group holding one stays open.
    """
    from twicc.core.enums import ItemKind

    return not any(item.kind in (ItemKind.USER_MESSAGE, ItemKind.ASSISTANT_MESSAGE) or item.message_id
                   for item, _, _ in group)


def _prepare_referenced_sources(session_id, groups, turn_ids=(), noted=None):
    """``turn_ids``: the journal turns whose boundaries saved ``groups`` (None for a boundary without one).

    Persisted misses seed the read: a reference already searched in vain is only searched in newer items.
    A persisted settled reference is not searched at all.
    """
    from twicc.core.services.timeline_messages import pending_referenced_sources, turn_window
    from twicc.core.services.timeline_source_reads import prepare_source_reads

    window = turn_window(session_id, turn_ids)
    scope = Session.objects.filter(pk=session_id).values_list('storage_incarnation', 'history_epoch').first()
    if scope is None:
        raise Session.DoesNotExist(session_id)
    known, settled_known = {}, set()
    for ref, floor, ceiling, watermark, found_line in TimelineSourceMiss.objects.filter(
            session_id=session_id, storage_incarnation=scope[0], history_epoch=scope[1],
    ).values_list('ref', 'floor', 'ceiling', 'watermark', 'found_line'):
        if found_line is None:
            known[ref] = (floor, ceiling, watermark)
        else:
            settled_known.add(ref)
    asked_groups = groups
    if settled_known:
        # Removed before selecting the requests: no bound is computed for a reference never searched.
        groups = [{ref for ref in group if _ref_key(ref) not in settled_known} for group in groups]
    # A closed bound of an earlier search is reused (see ``pending_referenced_sources``).
    bounds = {key: (floor, ceiling) for key, (floor, ceiling, _) in known.items() if ceiling is not None}
    session, requests = pending_referenced_sources(
        session_id, groups, window, noted=noted,
        bounds={ref: bounds[_ref_key(ref)] for group in groups for ref in group if _ref_key(ref) in bounds})
    if (session.storage_incarnation, session.history_epoch) != scope:
        # The history was rewritten in between: no persisted proof applies, start again.
        return _prepare_referenced_sources(session_id, asked_groups, turn_ids, noted)
    if settled_known:
        # A binding request names every reference of its turn, also the settled ones.
        requests = [request._replace(refs=kept) for request in requests
                    if (kept := [ref for ref in request.refs if _ref_key(ref) not in settled_known])]
    misses = {ref: known[_ref_key(ref)] for request in requests for ref in request.refs if _ref_key(ref) in known}
    prepared = prepare_source_reads(session_id, [request[:3] for request in requests], misses=misses)
    wanted = {ref for request in requests for ref in request.refs}
    found, settled, publishable = set(), {}, False
    for refs, floor, ceiling, *_ in requests:
        resolved_groups = prepared.resolve(refs, floor=floor, ceiling=ceiling)
        for group in resolved_groups:
            found.update(ref for _, _, aliases in group for ref in aliases)
            publishable = publishable or not _never_published(group)
        for ref in refs:
            holding = [group for group in resolved_groups if any(ref in aliases for _, _, aliases in group)]
            if holding and all(_never_published(group) for group in holding):
                settled[_ref_key(ref)] = (floor, ceiling, holding[0][0][0].line_num)
    remaining = [group & (wanted - found) for group in groups]
    missing = {_ref_key(ref): (floor, ceiling) for refs, floor, ceiling, *_ in requests for ref in refs
               if ref in wanted - found}
    asked = {_ref_key(ref) for group in groups for ref in group}
    resolved = frozenset(key for key in known if key in asked and key not in missing and key not in settled)
    return (prepared, [group for group in remaining if group], publishable, window, requests,
            SourceMisses(scope, known, missing, prepared.watermark, resolved, settled))


def _record_source_misses(session_id, misses):
    """Persist the references this read left missing or settled, and forget the ones it resolved."""
    now = timezone.now()
    scope = {'storage_incarnation': misses.scope[0], 'history_epoch': misses.scope[1], 'recorded_at': now}
    with transaction.atomic():
        if misses.resolved:
            TimelineSourceMiss.objects.filter(session_id=session_id, ref__in=sorted(misses.resolved)).delete()
        for key, (floor, ceiling) in misses.missing.items():
            if misses.known.get(key) == (floor, ceiling, misses.watermark):
                continue
            TimelineSourceMiss.objects.update_or_create(session_id=session_id, ref=key, defaults={
                'floor': floor, 'ceiling': ceiling, 'watermark': misses.watermark, 'found_line': None, **scope})
        for key, (floor, ceiling, line) in misses.settled.items():
            TimelineSourceMiss.objects.update_or_create(session_id=session_id, ref=key, defaults={
                'floor': floor, 'ceiling': ceiling, 'watermark': misses.watermark, 'found_line': line, **scope})


def _source_misses_changed(misses):
    return bool(misses.resolved or misses.settled) or any(
        misses.known.get(key) != (floor, ceiling, misses.watermark) for key, (floor, ceiling) in misses.missing.items())


def _drop_old_source_misses():
    with transaction.atomic():
        TimelineSourceMiss.objects.filter(recorded_at__lt=timezone.now() - SOURCE_MISS_RETENTION).delete()


def _apply_referenced_sources(session_id, groups, prepared, window=None, requests=None):
    """Publish what ``prepared`` found, resolving each of its ``requests`` with its own bounds."""
    from twicc.core.services.logical_turn_answers import bind_indexed_turn_sources
    from twicc.core.services.timeline_messages import recover_referenced_messages
    from twicc.core.services.timeline_source_reads import prepared_source_reads

    if not prepared.is_current():
        return False
    with transaction.atomic(), prepared_source_reads(prepared):
        bind_indexed_turn_sources(session_id)
        recover_referenced_messages(session_id, groups=groups, window=window, requests=requests)
    return True


class DecisionRuntime:
    """One scheduler and one deadline task share four per-session-limited workers."""

    def __init__(self):
        self.loop = asyncio.get_running_loop()
        self.wake = asyncio.Event()
        self.deadline_wake = asyncio.Event()
        self.workers = {}
        self.calls = {}
        self.occupied = set()
        self.callbacks = {}
        self.seen_results = OrderedDict()
        self.effect_cursor = None
        self.effects_pending = False
        self.deadline_retries = {}
        self.source_retries = {}
        self.source_event_cursor = 0
        self.pending_sources = {}
        # The journal turns of each session's pending groups: they bound its recovery reads.
        self.pending_source_turns = {}
        # Per session, each pending reference's turn and the ending that noted it: its search bounds.
        self.pending_source_refs = {}
        # Per session, the items watermark and the groups of its last read that left groups missing.
        # Some references never resolve (a message absorbed mid-turn, a client id): the session is
        # read again only once it has newer items or more pending groups, not at every wake.
        self.source_misses = {}
        # Persisted misses older than the recovery window are dropped once per process.
        self.source_misses_pruned = False
        self.source_events_pending = False
        self.unbound_source_cursor = None
        # The sessions of the current unbound-turn sweep: a new source slice can bind their turns.
        self.unbound_sessions = frozenset()

    async def recover_sources(self, reads=None):
        """Read each boundary once; retry only exact identities still missing.

        ``reads``: this cycle's :class:`SourceReads`, already read; None reads them here. Returns
        whether recovery read or wrote anything after them: the cycle's next reads are then stale.
        """
        from twicc.agent.completion_types import NativeMessageRef

        if reads is None:
            reads = await asyncio.to_thread(_source_reads, self.source_event_cursor, self.unbound_source_cursor)
        events = reads.events
        self.source_events_pending = False
        from twicc.core.services.timeline_messages import turn_key_id

        for event in events:
            self.source_event_cursor = event['pk']
            # ``message_refs`` is ``list | None``: a lost turn closed at boot stores None.
            refs = {NativeMessageRef(**ref) for ref in (event['data'] or {}).get('message_refs') or ()}
            if refs:
                turn_id = turn_key_id(event['dedupe_key'])
                self.pending_sources.setdefault(event['session_id'], []).append(refs)
                self.pending_source_turns.setdefault(event['session_id'], set()).add(turn_id)
                # Where each reference was noted: its turn, and the ending that cited it (None for a start).
                ended = event['occurred_at'] if event['kind'] == 'turn.ended' else None
                noted = self.pending_source_refs.setdefault(event['session_id'], {})
                for ref in refs:
                    noted[ref] = (turn_id, ended)
        unbound = reads.unbound
        sweep_started = self.unbound_source_cursor is None
        self.unbound_source_cursor = unbound[-1] if len(unbound) == BATCH_SIZE else None
        self.source_events_pending |= self.unbound_source_cursor is not None
        # Set before the session's source read below: see ``signal_source``.
        self.unbound_sessions = frozenset(unbound) if sweep_started else self.unbound_sessions | frozenset(unbound)
        for session_id in unbound:
            self.pending_sources.setdefault(session_id, [])
        # Only TwiCC's own agents produce these references: once a session has no live agent and
        # its file is read to the end, a reference still missing never comes (a message the CLI
        # absorbed, a steer resent under another id). Its search is then abandoned.
        from twicc.agent.registry import get_agent_manager_registry

        touched = False
        if not self.source_misses_pruned:
            # ``schedule_cycle`` prunes before its reads; a direct call prunes here.
            touched = True
            await self._prune_source_misses()
        live = {info.session_id for info in get_agent_manager_registry().get_active_agents()}
        for session_id, groups in tuple(self.pending_sources.items()):
            touched = True
            try:
                miss = self.source_misses.get(session_id)
                if miss is not None and miss[1] == tuple(groups) and miss[0] == await asyncio.to_thread(
                        _source_watermark, session_id):
                    if session_id not in live and await asyncio.to_thread(_source_fully_read, session_id):
                        self._abandon_sources(session_id)
                    continue
                turn_ids = frozenset(self.pending_source_turns.get(session_id, ()))
                prepared, remaining, ready, window, requests, misses = await asyncio.to_thread(
                    _prepare_referenced_sources, session_id, groups, turn_ids,
                    self.pending_source_refs.get(session_id))
                # The absence proof does not depend on publishing the references found: persist it
                # even when that publication must wait for a fresh read.
                if _source_misses_changed(misses):
                    await _admitted(_record_source_misses, session_id, misses)
                if ready and not await _admitted(
                        _apply_referenced_sources, session_id, groups, prepared, window, requests):
                    continue
                if remaining and (session_id in live or not await asyncio.to_thread(_source_fully_read, session_id)):
                    # The remaining groups keep their turns: a superset of them stays exact.
                    self.pending_sources[session_id] = remaining
                    self.source_misses[session_id] = (prepared.watermark, tuple(remaining))
                else:
                    self._abandon_sources(session_id)
            except Session.DoesNotExist:
                self._abandon_sources(session_id)
        return touched

    async def _prune_source_misses(self):
        """Drop persisted misses older than the recovery window, once per process."""
        self.source_misses_pruned = True
        await _admitted(_drop_old_source_misses)

    def _abandon_sources(self, session_id):
        """Forget a session's pending references: all resolved, or never to come."""
        self.pending_sources.pop(session_id, None)
        self.pending_source_turns.pop(session_id, None)
        self.pending_source_refs.pop(session_id, None)
        self.source_misses.pop(session_id, None)

    def signal(self):
        self.loop.call_soon_threadsafe(self.wake.set)
        self.loop.call_soon_threadsafe(self.deadline_wake.set)

    def signal_source(self, session_id):
        """New source lines of ``session_id`` committed (any thread, after the commit).

        Only the scheduler reads sources, and only for: the pending references of a session, the
        unbound turns of a session, and the effects to retry (any session's lines may fulfill one).
        Any other slice wakes nothing: every write that creates such work wakes the runtime itself
        (admission, resolution, a turn boundary of the journal or of the legacy process hooks).
        Deadlines never depend on sources.

        Read from the committing thread, without a loop hop: each flag is set before the source read
        it guards. A check that misses a flag being set therefore precedes that read, which then
        sees the committed lines.
        """
        if (self.effects_pending or self.effect_cursor is not None or session_id in self.pending_sources
                or session_id in self.unbound_sessions):
            self.loop.call_soon_threadsafe(self.wake.set)

    def cancel_call(self, decision_id):
        call = self.calls.get(decision_id)
        if call is not None and not call.done() and not call.cancelling():
            call.cancel()
            self.signal()

    def _bind(self, agent):
        # The callback targets inference children only. An accepted ending also
        # invokes it while its worker is applying the admitted publication.
        if agent not in self.callbacks:
            self.callbacks[agent] = (agent._completion_cancel_inference, 1)
            agent._completion_cancel_inference = self.cancel_call
        else:
            previous, owners = self.callbacks[agent]
            self.callbacks[agent] = (previous, owners + 1)

    def _release(self, agent):
        previous, owners = self.callbacks[agent]
        if owners > 1:
            self.callbacks[agent] = (previous, owners - 1)
            return
        self.callbacks.pop(agent)
        if agent._completion_cancel_inference == self.cancel_call:
            agent._completion_cancel_inference = previous

    async def apply(self, row, *, classification=None, route=None, fallback=None):
        ignored = False
        if row.kind == 'ending':
            live = _live_ending(row)
            if live is not None:
                manager, agent = live
                self._bind(agent)
                context = agent._completion_pending_ending
                try:
                    changed = await manager.apply_ending_decision(agent, str(row.pk), classification=classification,
                        effective_route=route, fallback_reason=fallback)
                finally:
                    self._release(agent)
                # A normal NO defers the same open controller without a local
                # cancellation/claim. All guard winners retain their local
                # resolution or change that snapshot. No lookup is for logging.
                ignored = not changed and (str(row.pk) in agent._completion_ending_results
                    or agent.completion_controller.snapshot() != context.snapshot)
            else:
                # A detached unresolved ending cannot claim an obsolete live
                # candidate. Boot recovery alone reconstructs exact old turns.
                await _admitted(decisions.cancel_decision, decision_id=str(row.pk), reason='stale_candidate')
                changed = False
                ignored = True
        else:
            received_at = timezone.now() if classification is not None else None
            if classification is not None and classification.verdict == 'NO':
                # Rejection writes no message. Source-scope guards suffice;
                # there is no text publication to prepare or hydrate.
                changed = await _admitted(_message_result, row, classification, route, fallback, received_at)
            else:
                changed = await _prepared_admitted(_message_result, row, classification, route, fallback, received_at)
            ignored = not changed
        if classification is not None and str(row.pk) not in self.seen_results:
            self.seen_results[str(row.pk)] = None
            while len(self.seen_results) > RESULT_CACHE_LIMIT:
                self.seen_results.popitem(last=False)
            if ignored:
                await asyncio.to_thread(_ignored, row, classification.verdict, route)
        return changed

    async def infer(self, row):
        request = DecisionRequest(str(row.pk), row.kind, row.session_id,
            SourceScope(row.provider, row.storage_incarnation, row.history_epoch), row.payload,
            row.expires_at, row.requested_route)
        deadline = self.loop.time() + max(0, (row.expires_at - timezone.now()).total_seconds())
        request = await build_decision_context(request)
        return await classify(request, session_provider=Provider(row.provider), deadline=deadline)

    async def worker(self, row):
        key = str(row.pk)
        agent = None
        try:
            if row.kind == 'ending':
                live = _live_ending(row)
                if live is None:
                    await self.apply(row, fallback='stale_candidate')
                    return
                agent = live[1]
                self._bind(agent)
                # Local activity can win before callback registration or insert.
                if _live_ending(row) is None:
                    return
            # Claims already freeze and validate source before starting a budget.
            if row.kind == 'ending' and _live_ending(row) is None:
                return
            if timezone.now() >= row.expires_at:
                await self.apply(row, fallback='timeout')
                return
            call = asyncio.create_task(self.infer(row))
            self.calls[key] = call
            try:
                result, route = await call
            except ClassificationError as exc:
                await self.apply(row, fallback=exc.reason)
            else:
                await self.apply(row, classification=result, route=route)
        except asyncio.CancelledError:
            # A local winner or independent expiry cancels only inference.
            # Durable status/effects remain owned by that winning path.
            pass
        except Exception:
            logger.exception('Semantic decision worker failed for %s', key)
            with suppress(Exception):
                await self.apply(row, fallback='generation_failed')
        finally:
            if agent is not None:
                self._release(agent)
            self.calls.pop(key, None)
            self.workers.pop(key, None)
            self.occupied.discard((row.session_id, row.kind))
            self.signal()

    async def deadlines(self):
        while True:
            try:
                await self.deadline_cycle()
            except Exception:
                logger.exception('Semantic decision deadline cycle failed')
                await _wait(self.deadline_wake, RETRY_SECONDS)

    async def deadline_cycle(self):
        self.deadline_wake.clear()
        self.deadline_retries = {key: due for key, due in self.deadline_retries.items() if due > self.loop.time()}
        rows, next_due = await _read(_deadline_reads, timezone.now(), tuple(self.deadline_retries))
        for row in rows:
            self.cancel_call(str(row.pk))
            try:
                await self.apply(row, fallback='timeout')
            except Exception:
                logger.exception('Semantic decision deadline application failed for %s', row.pk)
        if rows:
            unresolved = await _read(_unresolved_calls, tuple(row.pk for row in rows))
            self.deadline_retries.update((key, self.loop.time() + RETRY_SECONDS) for key in unresolved)
            next_due = await _read(_next_deadline, tuple(self.deadline_retries))
        delay = max(0, (next_due - timezone.now()).total_seconds()) if next_due else None
        if self.deadline_retries:
            retry = max(0, min(self.deadline_retries.values()) - self.loop.time())
            delay = retry if delay is None else min(delay, retry)
        await _wait(self.deadline_wake, delay)

    async def schedule(self):
        while True:
            try:
                await self.schedule_cycle()
            except Exception:
                logger.exception('Semantic decision scheduling failed')
                await _wait(self.wake, RETRY_SECONDS)

    def _claim_query(self):
        if len(self.workers) >= WORKERS:
            return None
        return ClaimQuery(timezone.now(), tuple(self.occupied), tuple(self.workers), tuple(self.source_retries))

    async def schedule_cycle(self):
        self.wake.clear()
        self.source_retries = {key: due for key, due in self.source_retries.items() if due > self.loop.time()}
        if not self.source_misses_pruned:
            # Before the reads: the prune waits for writer admission (busiest at boot), and
            # candidates read before that wait could miss a row that became ready meanwhile.
            await self._prune_source_misses()
        calls, claim = tuple(self.calls), self._claim_query()
        # One executor job reads the whole cycle. Each step below keeps its read only while the
        # cycle has read or written nothing since; otherwise it reads again, as it always did.
        # Pending sessions always read their sources: the later reads would be stale, skip them.
        sources_only = bool(self.pending_sources)
        reads = await _read(_cycle_reads, self.source_event_cursor, self.unbound_source_cursor,
                            calls, self.effect_cursor, claim, sources_only)
        stale = await self.recover_sources(reads.sources) or sources_only
        if self.calls:
            if stale or reads.unresolved is None:
                calls = tuple(self.calls)
                unresolved = await _read(_unresolved_calls, calls)
            else:
                unresolved = reads.unresolved
            # Only the calls this read asked about: a call opened since is not resolved yet.
            for key in calls:
                if key not in unresolved:
                    self.cancel_call(key)
        continuing_sweep = self.effect_cursor is not None
        effects = await _read(_effect_rows, self.effect_cursor) if stale else reads.effects
        self.effects_pending = bool(effects) or continuing_sweep
        self.effect_cursor = effects[-1].pk if len(effects) == BATCH_SIZE else None
        for row in effects:
            stale = True
            try:
                await _prepared_admitted(_retry_effect, row, timezone.now())
            except Exception:
                logger.exception('Semantic decision effect retry failed for %s', row.pk)
        self.source_retries = {key: due for key, due in self.source_retries.items() if due > self.loop.time()}
        # The candidates read with the cycle hold while nothing they depend on moved since. With
        # none ready, nothing is claimed below: the next ready time read with them holds too.
        current = self._claim_query()
        rows = (reads.candidates if not stale and claim is not None and current is not None
                and claim[1:] == current[1:] else None)
        read_ready = rows != []
        while len(self.workers) < WORKERS:
            row, skipped = await _claim_ready(timezone.now(), self.occupied,
                tuple(self.workers), tuple(self.source_retries), rows=rows)
            rows = None
            self.source_retries.update((key, self.loop.time() + RETRY_SECONDS) for key in skipped)
            if row is None:
                if len(skipped) == BATCH_SIZE:
                    continue
                break
            self.deadline_wake.set()
            key = str(row.pk)
            self.occupied.add((row.session_id, row.kind))
            self.workers[key] = asyncio.create_task(self.worker(row))
        if read_ready:
            next_ready = await _read(_next_ready, self.occupied, tuple(self.source_retries)) if len(self.workers) < WORKERS else None
        else:
            next_ready = reads.next_ready
        delay = max(0, (next_ready - timezone.now()).total_seconds()) if next_ready else None
        if self.effects_pending or self.pending_sources or delay == 0:
            delay = RETRY_SECONDS if delay is None else min(RETRY_SECONDS, delay or RETRY_SECONDS)
        if self.source_retries and len(self.workers) < WORKERS:
            retry = max(0, min(self.source_retries.values()) - self.loop.time())
            delay = retry if delay is None else min(delay, retry)
        if self.effect_cursor is not None or self.source_events_pending:
            delay = 0  # Continue to the next bounded page, once per sweep.
        await _wait(self.wake, delay)

    async def stop(self):
        decisions.register_decision_wakeup(None)
        for worker in tuple(self.workers.values()):
            worker.cancel()
        await _join_cleanup(asyncio.gather(*tuple(self.workers.values()), return_exceptions=True))
        # Every active callback owner releases in its own finally block.
        # No completed agent or saved bound callback remains in this runtime.
        # Owned SDK cleanup can exceed response deadlines. A canceled drain
        # retains ownership and must finish before the inference loop closes.
        await _join_cleanup(asyncio.create_task(drain_classifier_calls()))


async def _join_cleanup(task):
    """Finish owned shutdown work even if the caller receives another cancel."""
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    return await task


async def _wait(event, seconds):
    if seconds is None:
        await event.wait()
    else:
        with suppress(TimeoutError):
            await asyncio.wait_for(event.wait(), timeout=seconds)


async def start_timeline_decision_task(stop_event: asyncio.Event) -> None:
    runtime = DecisionRuntime()
    decisions.register_decision_wakeup(runtime.signal, runtime.signal_source)
    scheduler = asyncio.create_task(runtime.schedule())
    expiry = asyncio.create_task(runtime.deadlines())
    stopped = asyncio.create_task(stop_event.wait())
    try:
        done, _ = await asyncio.wait((scheduler, expiry, stopped), return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task is not stopped:
                task.result()
    finally:
        for task in (scheduler, expiry, stopped):
            task.cancel()
        await _join_cleanup(asyncio.gather(scheduler, expiry, stopped, return_exceptions=True))
        await runtime.stop()
