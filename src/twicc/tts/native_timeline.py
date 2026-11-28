"""Selection policy for one native session's automatic timeline readings.

The native session owns playback and resources. This listener owns only its
activation, feed cursor, pending snapshots, and independent summary references.
"""

import asyncio
import logging
from collections.abc import Sequence
from datetime import timedelta

from asgiref.sync import sync_to_async
from channels.layers import get_channel_layer
from django.db.models import Max
from django.utils import timezone

from twicc.core.models import Project, TimelineEvent
from twicc.core.services.timeline_feed import (
    FeedRequest, _after_scope, _page_querysets, build_sessions_table, cited_session_ids, fetch_feed, format_occurred_at,
    latest_event_id, serialize_event, visible_sessions_q,
)
from twicc.core.services.timeline_final_messages import resolve_final_messages
from twicc.core.services.timeline_filters import TimelineFilter, match_q
from twicc.projects import expand_project_ids_with_worktrees, project_scope_ids
from twicc.summaries import service as summaries
from twicc.synced_settings import read_synced_settings
from twicc.thread_lanes import ThreadLane, spawn_in_thread_lane
from twicc.tts.config import SPEECH_FIELDS, openrouter_api_key, read_tts_config, script_config_validated
from twicc.tts.peer_speech import (
    DEFAULT_PEER_TEXTS, announcement_parts, context_session, fill_peer_text, is_peer_speech_row, peer_speech_sentence,
)
from twicc.tts.peer_speech_facts import PeerSpeechFacts, peer_speech_facts
from twicc.tts.stop_speech import DEFAULT_STOP_TEXTS, STOP_KEY_BY_WIRE, is_stop_speech_row, stop_speech_key
from twicc.tts.stop_speech_facts import unhandled_stops
from twicc.tts.wait_speech import DEFAULT_WAIT_TEXTS, is_wait_speech_row, wait_speech_key
from twicc.tts.wait_speech_facts import open_waits
from twicc.workspaces import read_workspaces
from twicc.core.ui_messages import ui_message_text

logger = logging.getLogger(__name__)
INVALIDATIONS = frozenset({
    'timeline_changed', 'project_added', 'project_updated', 'project_deleted',
    'workspaces_updated', 'session_updated', 'session_removed', 'synced_settings_updated',
    'tts_config_updated', 'summary_saved', 'resync_required',
})
#: Read when the activation carries no translated text (an Android app older than this text).
DEFAULT_COMPACTION_TEXT = 'Compaction completed.'


def _is_manual_compaction(event):
    """A compaction the user asked for: its turn has no assistant message, so a fixed notice is read instead.

    Automatic compactions happen inside a turn whose own reply is read: they stay silent.
    """
    return event['kind'] == 'compaction.completed' and (event.get('data') or {}).get('trigger') == 'manual'


def _spoken_project(project, projects):
    """The project the listener hears: a worktree is a work folder of its main project, so it gives
    way to that project (a missing parent leaves the worktree itself)."""
    return projects.get(project.worktree_of_id) or project


def _project_name(project):
    if project.name:
        return project.name
    if project.directory:
        return project.directory.split('/')[-1] or project.directory
    return project.id.split('-')[-1] or project.id


def _scope(scope):
    """Resolve named scopes at read time. Empty named scopes never mean global."""
    projects = {p.id: p for p in Project.objects.all()}
    kind, scope_id = scope['kind'], scope['id']
    if kind == 'global':
        return tuple(projects), 'All projects', projects
    if kind == 'workspace':
        workspace = next((w for w in read_workspaces().get('workspaces', []) if w.get('id') == scope_id), None)
        if workspace is None:
            return (), '', projects
        members = expand_project_ids_with_worktrees(workspace.get('projectIds', []))
        return tuple(p for p in members if p in projects), workspace.get('name', ''), projects
    project = projects.get(scope_id)
    if project is None:
        return (), '', projects
    return tuple(p for p in project_scope_ids(scope_id) if p in projects), _project_name(project), projects


def _read_policy():
    """Mirror the existing Web availability rule and keep server-only fields private."""
    config = read_tts_config()
    entry = next((c for c in config['configs'] if c['id'] == config['active_id']), None)
    if entry is not None:
        validated = (script_config_validated(entry) if entry['kind'] == 'script' else
                     entry.get('validated') == {field: entry.get(field) for field in SPEECH_FIELDS})
        if not validated or (entry['kind'] != 'script' and openrouter_api_key() is None):
            entry = None
    settings = read_synced_settings()
    return {'entry': entry, 'adapt': config['adapt'], 'summary': settings.get('timelineSummaryEnabled') is not False,
            'summary_model': settings.get('summaryModel'), 'final_only': settings.get('timelineSpeechFinalOnly') is not False}


def _read_range(request, boundary, after_id=0):
    """Capture one complete, scoped range using the feed's existing filtered querysets."""
    high_water = latest_event_id() or 0
    events = {}
    if high_water > after_id:
        occurred_after = timezone.datetime.fromisoformat(boundary)
        if after_id:
            # Only the primary key drives incremental traversal. Scoped page
            # indexes would revisit activation history on each invalidation.
            rows = TimelineEvent.objects.filter(id__gt=after_id, id__lte=high_water)
            scope = _after_scope(request)
            if scope is not None:
                rows = rows.filter(scope)
            match = match_q(request.filter)
            if match is not None:
                rows = rows.filter(match)
            queries = [rows.filter(visible_sessions_q(
                include_muted=request.include_muted, include_hidden_received=request.include_hidden_received,
            )).order_by('id')]
        else:
            # The activation date bounds bootstrap once, before a cursor exists.
            queries = [rows.filter(id__lte=high_water, occurred_at__gt=occurred_after)
                       for rows in _page_querysets(request._replace(before=None, after_id=None))]
        for rows in queries:
            for event in rows.iterator(chunk_size=100):
                if event.occurred_at > occurred_after:
                    events[event.id] = event
    ordered = sorted(events.values(), key=lambda event: (event.occurred_at, event.id))
    return {'events': [serialize_event(event, include_ui_messages=True) for event in ordered],
            'latest_id': high_water, 'sessions': build_sessions_table(cited_session_ids(ordered)),
            'truncated': False}


def _read_events(request: FeedRequest, event_ids: Sequence[int]) -> dict:
    """Read rows back by id (the pending rows a non-fresh recovery restores), with the range's scope and visibility.

    The body has the shape of :func:`_read_range`. It is no range: ``latest_id`` is ``None`` and never moves a cursor.
    """
    ids = sorted(set(event_ids))
    scope = _after_scope(request)
    visible = visible_sessions_q(include_muted=request.include_muted,
                                 include_hidden_received=request.include_hidden_received)
    events = []
    # Bounded batches keep each query under SQLite's variable limit, whatever the replayed list holds.
    for offset in range(0, len(ids), 500):
        rows = TimelineEvent.objects.filter(id__in=ids[offset:offset + 500])
        if scope is not None:
            rows = rows.filter(scope)
        events.extend(rows.filter(visible))
    ordered = sorted(events, key=lambda event: (event.occurred_at, event.id))
    return {'events': [serialize_event(event, include_ui_messages=True) for event in ordered],
            'latest_id': None, 'sessions': build_sessions_table(cited_session_ids(ordered)),
            'truncated': False}


def _peer_facts(event_ids: Sequence[int]) -> dict[int, PeerSpeechFacts]:
    """:func:`peer_speech_facts` of the pending peer rows, in batches that keep each query under SQLite's limit."""
    facts = {}
    for offset in range(0, len(event_ids), 500):
        facts.update(peer_speech_facts(event_ids[offset:offset + 500]))
    return facts


def _is_received_message(event):
    """A received message waits for the listener's decision: it is read even when its session is hidden, muted, or
    hidden then shown again (timeline speech peer events spec, section 7)."""
    return event['kind'] == 'peer_message.received'


def _shown_boundaries(session_ids):
    return {row['session_id']: row['last_id'] for row in TimelineEvent.objects.filter(
        session_id__in=session_ids, kind='hidden.ended').values('session_id').annotate(last_id=Max('id'))}


class TimelineListener:
    """One activation and one offer. It opens no pending audio."""

    def __init__(self, session, *, clock=timezone.now, thread_lane: ThreadLane | None = None):
        self.session, self.clock = session, clock
        #: The native session's lane: every listener task runs there (``None``: lanes off).
        self._thread_lane = thread_lane
        self.active = None
        self.pending, self.seen = [], set()
        self.boundaries, self.final_boundaries, self.shown = {}, {}, {}
        self.cursor, self.watermark, self.context = 0, None, None
        self.selected = None
        self.finals, self.final_entries, self.consumed = {}, {}, set()
        self._final_dirty = set()
        self._final_only = True
        self._compaction_text = DEFAULT_COMPACTION_TEXT
        #: The page's peer speech templates, known keys only; a missing key reads ``DEFAULT_PEER_TEXTS``.
        self._peer_texts = {}
        #: The page's wait sentences, known keys only; a missing key reads ``DEFAULT_WAIT_TEXTS``.
        self._wait_texts = {}
        #: The page's stop sentences by category key, from the stop wire keys of ``wait_texts``; a missing key reads
        #: ``DEFAULT_STOP_TEXTS``.
        self._stop_texts = {}
        #: The candidate text of each pending peer row: built by the refresh that admits it, rebuilt from the current
        #: facts for the queue head by every refresh and by the selection.
        self._peer_sentences = {}
        #: Pending fixed-text rows a non-fresh recovery hands back, read by id at the first refresh.
        self._restore = set()
        self.preparations = {}
        self._summary_policy = None
        self._selections = {}
        self._invalidated_summaries = set()
        self._subscription_lock = asyncio.Lock()
        self._lock = asyncio.Lock()
        self._tasks = set()
        self._channel = self._watcher = None
        self._refresh_task = None
        self._dirty = False
        self._caught_up, self._epoch = False, 0

    def _spawn(self, coroutine):
        task = spawn_in_thread_lane(self._thread_lane, coroutine, name='native-timeline')
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task):
        if not task.cancelled() and task.exception() is not None:
            error = task.exception()
            logger.error('Native timeline task failed', exc_info=(type(error), error, error.__traceback__))

    async def command(self, command):
        """Reserve intent immediately; storage/preparation never blocks command auth."""
        kind = command['type']
        if kind == 'listen':
            await self.disable()
            if command.get('fresh'):
                command = {**command, 'boundary': format_occurred_at(self.clock())}
                for key in ('final_boundary', 'ending_cursor', 'ordinary_after_id', 'pending_final_ending_ids',
                            'excluded_event_ids', 'pending_event_ids'):
                    command.pop(key, None)
            self._activate(command)
            # Only explicit user activations carry an epoch. Android recovery
            # and notification resume issue listen too, without this field.
            from twicc.telemetry.activity import record_report
            await sync_to_async(record_report)({'metric': 'timeline_tts_activations',
                                                'epoch': command.get('telemetry_epoch')})
            active = self.active
            # Reserve the notice before initialization can offer fresh messages.
            notice = command.get('notice')
            if notice:
                accepted = False
                try:
                    policy = await sync_to_async(_read_policy)()
                    if self.active is active and policy['entry'] is not None:
                        entry = policy['entry']
                        speech = {'text': notice['text'], 'cache': True}
                        if entry['kind'] == 'script':
                            speech.update(kind='script', script_id=entry['id'])
                        else:
                            speech.update({field: entry.get(field) for field in SPEECH_FIELDS})
                        accepted = await self.session.select_reading(notice, {'kind': 'text', 'speech': speech},
                            {'identity': None, 'text': notice['text'], 'source': 'recovery', 'config_id': entry['id']},
                            policy={**policy, 'adapt': 'off'})
                except Exception:
                    logger.exception('Native recovery notice could not start')
                if not accepted and self.active is active:
                    await self.session.fail('speech_failed', ui_message_text('Text-to-speech failed', 'backend.tts.failed'),
                        reading_id=notice['reading_id'], generation=notice['generation'])
            if self.active is active:
                self._spawn(self._initialize(active))
        elif kind == 'set_muted':
            if self.active and self.active['activation_id'] == command['activation_id']:
                self.active['include_muted'] = command['include_muted']
                self._publish()
                await self.invalidate({'type': 'session_updated'})
        elif kind == 'disable':
            if self.active and self.active['activation_id'] == command['activation_id']:
                await self.disable()
        elif kind == 'stop_all':
            await self.disable()
        elif kind == 'select':
            key = (command['reading_id'], command['generation'])
            task = self._spawn(self.select(command['event_id'], *key, silence_reset=command.get('silence_reset', False)))
            self._selections[key] = (command['event_id'], task)
            task.add_done_callback(lambda completed: self._selections.pop(key, None))
        elif kind == 'ping':
            if self.active and self._channel:
                # Channel groups have their own expiry. Existing native
                # heartbeats renew membership during silent listening.
                await get_channel_layer().group_add('updates', self._channel)
        elif kind == 'skip':
            selection = self._selections.pop((command['reading_id'], command['generation']), None)
            if selection:
                event_id, task = selection
                task.cancel()
                self.pending = [event for event in self.pending if event['id'] != event_id]
                self.consumed.add(event_id)
                if event_id in self.final_entries:
                    self._drop_final(self.final_entries[event_id]['ending_id'])
                await self._release_preparation(event_id)
                await self._offer()

    async def reconnect(self):
        """Fence stale offers before the native session publishes resumed state."""
        if self.active:
            self._caught_up = False
            self._epoch += 1
            self.session._candidate = None
            self._final_dirty.update(self.finals)
            await self.invalidate({'type': 'timeline_changed'})

    def _activate(self, activation):
        self.active = {key: activation[key] for key in ('activation_id', 'page_id', 'scope', 'boundary', 'include_muted')}
        self.active.update(final_boundary=activation.get('final_boundary', activation['boundary']),
                           ending_cursor=activation.get('ending_cursor', 0),
                           ordinary_after_id=activation.get('ordinary_after_id', 0))
        # The backend has no translations: the page gives this text in the listener's language.
        self._compaction_text = activation.get('compaction_text') or DEFAULT_COMPACTION_TEXT
        self._peer_texts = {key: text for key, text in (activation.get('peer_texts') or {}).items()
                            if key in DEFAULT_PEER_TEXTS}
        self._wait_texts = {key: text for key, text in (activation.get('wait_texts') or {}).items()
                            if key in DEFAULT_WAIT_TEXTS}
        # The stop sentences travel in ``wait_texts`` under their wire keys (stops spec, section 11).
        self._stop_texts = {STOP_KEY_BY_WIRE[key]: text for key, text in (activation.get('wait_texts') or {}).items()
                            if key in STOP_KEY_BY_WIRE}
        self._peer_sentences = {}
        self.finals = dict.fromkeys(activation.get('pending_final_ending_ids', []))
        self.final_entries = {}
        self._final_dirty = set(self.finals)
        self.consumed = set(activation.get('excluded_event_ids', []))
        # The cursor has passed these rows: they come back by id, not through the range.
        self._restore = set(activation.get('pending_event_ids', []))
        self.active.update(pending_final_ending_ids=sorted(self.finals), excluded_event_ids=sorted(self.consumed),
                           pending_event_ids=sorted(self._restore))
        self.session.listening = self.active.copy()
        self.session.error = None
        self.pending, self.seen, self.boundaries, self.shown = [], set(activation.get('excluded_event_ids', [])), {}, {}
        self.final_boundaries = {}
        self.cursor, self.watermark, self.context = 0, None, None
        self._caught_up = False
        self._epoch += 1
        self.session.publish_state()

    async def enable(self, activation):
        await self.disable()
        self._activate(activation)
        await self._initialize(self.active)

    async def _initialize(self, active):
        await self._subscribe()
        async with self._lock:
            if self.active is not active:
                return
            members, label, _ = await sync_to_async(_scope)(active['scope'])
            if self.active is not active:
                return
            if not members:
                await self._stop('scope_unavailable', ui_message_text('Timeline reading stopped. Choose another timeline.', 'backend.tts.scopeUnavailable'))
                return
            self.boundaries = {member: active['boundary'] for member in members}
            self.final_boundaries = {member: active['final_boundary'] for member in members}
            active['label'] = label
            # Refresh owns the first captured range. No preparation precedes catch-up.
            self.cursor = 0
        # Include arrivals committed during bootstrap, before any offer.
        if self.active is active:
            await self.refresh()

    def _request(self):
        projects = () if self.active['scope']['kind'] == 'global' else tuple(self.boundaries)
        # Always observe mute transitions; admission retains the activation choice. Speech reads the received
        # messages of hidden sessions too: the source carries them, admission decides.
        return FeedRequest(projects, 100, None, self.cursor, include_muted=True, include_hidden_received=True)

    async def _subscribe(self, *, replace=False):
        async with self._subscription_lock:
            if self._watcher is not None and not replace:
                return
            layer = get_channel_layer()
            previous_channel, previous_watcher = self._channel, self._watcher
            channel = await layer.new_channel('native.tts.')
            await layer.group_add('updates', channel)
            self._channel = channel
            self._watcher = spawn_in_thread_lane(
                self._thread_lane, self._watch(layer, channel), name='native-timeline-updates',
            )
            if previous_watcher and previous_watcher is not asyncio.current_task():
                previous_watcher.cancel()
                await asyncio.gather(previous_watcher, return_exceptions=True)
            if previous_channel:
                await layer.group_discard('updates', previous_channel)

    async def _watch(self, layer, channel):
        while self._channel == channel:
            message = await layer.receive(channel)
            await self.invalidate(message.get('data', {}))

    async def invalidate(self, payload):
        """The updates group is an invalidation source, never trusted event content."""
        if not isinstance(payload, dict) or payload.get('type') not in INVALIDATIONS:
            return
        if payload['type'] == 'resync_required':
            # A production updates channel stays broken permanently. Replace
            # it before catch-up, retaining the live cursor and accepted work.
            if self.active:
                self._caught_up = False
                self._epoch += 1
                self.session._candidate = None
                self._invalidated_summaries.update(self.preparations)
            await self._subscribe(replace=True)
        if not self.active:
            return
        if payload['type'] == 'summary_saved':
            for event_id, preparation in self.preparations.items():
                descriptor = preparation['descriptor']
                if (descriptor.get('source_key') == payload.get('source_key')
                        and descriptor.get('source_hash') == payload.get('source_hash')):
                    self._invalidated_summaries.add(event_id)
        if payload['type'] in ('resync_required', 'session_updated', 'project_updated', 'workspaces_updated'):
            self._final_dirty.update(self.finals)
        self._final_dirty.update(set(payload.get('finalized_ending_ids', [])) & self.finals.keys())
        self._dirty = True
        if self._refresh_task is None or self._refresh_task.done():
            self._refresh_task = self._spawn(self._refresh_loop())

    async def _refresh_loop(self):
        while self._dirty and self.active:
            self._dirty = False
            await self.refresh()

    def _speech_key(self, event):
        final = self.final_entries.get(event['id'])
        return (final['speech_time'], final['ending_id']) if final else (event['occurred_at'], event['id'])

    def _is_fixed_text(self, event: dict) -> bool:
        """A row read as a fixed text, never summarized, in both reading modes: a manual compaction, or a peer row, a
        wait row or a stop row timeline speech reads."""
        return (_is_manual_compaction(event) or is_peer_speech_row(event) or is_wait_speech_row(event)
                or is_stop_speech_row(event))

    @staticmethod
    def _is_written_at_once(event: dict) -> bool:
        """A wait or stop row: the agent writes it at once, while the last messages of its turn can arrive later
        through the file watcher. Its reading carries the ``wait`` mark and moves no watermark (waits spec,
        section 9; stops spec, section 11)."""
        return is_wait_speech_row(event) or is_stop_speech_row(event)

    def _kept_in_final_only(self, event):
        """In the final-message mode, only final messages and fixed-text rows stay pending."""
        return event['id'] in self.final_entries or self._is_fixed_text(event)

    def _peer_text(self, key: str) -> str:
        """The page's template of ``key``, else the English one (an older app, or a key the page lacks)."""
        return self._peer_texts.get(key) or DEFAULT_PEER_TEXTS[key]

    def _wait_text(self, key: str) -> str:
        """The page's sentence of ``key``, else the English one (an older app, or a key the page lacks)."""
        return self._wait_texts.get(key) or DEFAULT_WAIT_TEXTS[key]

    def _stop_text(self, key: str) -> str:
        """The page's stop sentence of ``key``, else the English one (an older app, or a key the page lacks)."""
        return self._stop_texts.get(key) or DEFAULT_STOP_TEXTS[key]

    def _peer_sentence(self, event: dict, fact: PeerSpeechFacts | None) -> str | None:
        """The text of a peer row from its current facts, ``None`` when it is no longer read (or has no facts)."""
        if fact is None:
            return None
        sentence = peer_speech_sentence(event, {
            'peer_name': fact.peer_name, 'settled': fact.settled,
            'request_heard': fact.request_event_id in self.consumed,
        })
        return None if sentence is None else fill_peer_text(self._peer_text(sentence.key), sentence.slots)

    def _spoken_text(self, event):
        if _is_manual_compaction(event):
            return self._compaction_text
        if is_peer_speech_row(event):
            return self._peer_sentences[event['id']]
        if is_wait_speech_row(event):
            return self._wait_text(wait_speech_key(event))
        if is_stop_speech_row(event):
            return self._stop_text(stop_speech_key(event))
        return event['data']['text']

    def _drop_final(self, ending_id):
        event = self.finals.pop(ending_id, None)
        self._final_dirty.discard(ending_id)
        if event is not None:
            self.final_entries.pop(event['id'], None)
            self.pending = [item for item in self.pending if item['id'] != event['id']]

    def _consume(self, body, *, restored=False):
        """Admit the rows of one body. ``restored``: rows read back by id after a non-fresh recovery.

        A restored row was pending before the recovery, so the cursors and the watermark have passed it: it skips
        them, and its date is checked against the activation's kept ``final_boundary``. Every other rule stays. A
        restored body is always followed by the range of the same refresh, whose call sorts the pending rows.
        """
        for event in body['events']:
            if event['kind'] == 'hidden.ended':
                self.shown[event['session_id']] = max(event['id'], self.shown.get(event['session_id'], 0))
        for event in body['events']:
            # Only a fixed-text row is restored: any other id keeps its ordinary reading through the range.
            if event['id'] in self.seen or (restored and not self._is_fixed_text(event)):
                continue
            self.seen.add(event['id'])
            session = body['sessions'].get(event['session_id'], {})
            fixed = self._is_fixed_text(event)
            # A peer row without a project is in every scope, from the activation boundary.
            boundary = (self.active['boundary'] if fixed and event['project_id'] is None
                        else self.boundaries.get(event['project_id']))
            visible = boundary is not None and (_is_received_message(event) or (
                not session.get('hidden')
                and (self.active['include_muted'] or not session.get('mute_on_user_turn'))
                and event['id'] > self.shown.get(event['session_id'], 0)))
            if (self._final_only and event['kind'] == 'turn.ended' and event.get('actor') == 'agent'
                    and isinstance(event['data'].get('final_message'), dict) and visible
                    and event['occurred_at'] > self.active['final_boundary']
                    and event['occurred_at'] > self.final_boundaries.get(event['project_id'], self.active['final_boundary'])):
                self.finals.setdefault(event['id'], None)
                self._final_dirty.add(event['id'])
            # Read in both reading modes: the turn of a manual compaction has no final message, a peer row is no
            # message of a turn.
            if fixed:
                if restored:
                    in_range = event['occurred_at'] > self.active['final_boundary']
                else:
                    after_id = self.active['ending_cursor'] if self._final_only else self.active['ordinary_after_id']
                    in_range = (event['id'] > after_id and event['occurred_at'] > boundary
                                and not self._before_watermark(event))
                if (visible and in_range and event['id'] not in self.consumed
                        and event['id'] not in {item['id'] for item in self.pending}):
                    self.pending.append(event)
                continue
            if (self._final_only or event['id'] in self.consumed
                    or event['id'] <= self.active['ordinary_after_id'] or not visible
                    or event['kind'] != 'assistant_message.sent' or not isinstance(event['data'].get('text'), str)
                    or not event['data']['text'].strip() or event['occurred_at'] <= boundary):
                continue
            if self._before_watermark(event):
                continue
            if event['id'] not in {item['id'] for item in self.pending}:
                self.pending.append(event)
        if not restored:
            self.pending.sort(key=self._speech_key)

    def _before_watermark(self, event):
        occurred = timezone.datetime.fromisoformat(event['occurred_at'])
        return self.watermark is not None and occurred < self.watermark - timedelta(seconds=5)

    async def _resolve_finals(self, active, epoch):
        # Remove the captured dirty IDs before awaiting. A concurrent signal stays dirty.
        ids = sorted(self._final_dirty & self.finals.keys())
        self._final_dirty.difference_update(ids)
        try:
            for offset in range(0, len(ids), 100):
                batch = ids[offset:offset + 100]
                result = await sync_to_async(resolve_final_messages)(batch,
                    project_ids=tuple(self.boundaries), include_muted=active['include_muted'])
                shown = await sync_to_async(_shown_boundaries)({item['message']['session_id']
                    for item in result['items'] if item['state'] == 'ready'})
                if self.active is not active or epoch != self._epoch:
                    self._final_dirty.update(ids)
                    return
                for session_id, last_id in shown.items():
                    self.shown[session_id] = max(last_id, self.shown.get(session_id, 0))
                for item in result['items']:
                    ending_id = item['ending_id']
                    if ending_id not in self.finals:
                        continue
                    if item['state'] in ('none', 'unavailable'):
                        self._drop_final(ending_id)
                    elif item['state'] == 'ready':
                        event = item['message']
                        if (event['id'] in self.consumed or ending_id <= self.shown.get(event['session_id'], 0)):
                            self._drop_final(ending_id)
                            continue
                        self.finals[ending_id] = event
                        self.final_entries[event['id']] = {'ending_id': ending_id, 'speech_time': item['occurred_at']}
                        if event['id'] not in {entry['id'] for entry in self.pending}:
                            self.pending.append(event)
        except Exception:
            self._final_dirty.update(ids)
            raise
        self.pending.sort(key=self._speech_key)

    async def refresh(self):
        async with self._lock:
            active = self.active
            epoch = self._epoch
            if active is None or not self.boundaries:
                return
            members, label, _ = await sync_to_async(_scope)(active['scope'])
            if self.active is not active:
                return
            if not members:
                await self._stop('scope_unavailable', ui_message_text('Timeline reading stopped. Choose another timeline.', 'backend.tts.scopeUnavailable'))
                return
            now = format_occurred_at(self.clock())
            self.boundaries = {member: self.boundaries.get(member, now) for member in members}
            self.final_boundaries = {member: self.final_boundaries.get(member, now) for member in members}
            active['label'] = label
            policy = await sync_to_async(_read_policy)()
            if self.active is not active or epoch != self._epoch:
                return
            self._final_only = policy.get('final_only', True)
            # Read before the range of this pass: the two share one seen set, so a row they both carry is read once.
            restore = sorted(self._restore)
            restored = await sync_to_async(_read_events)(self._request(), restore) if restore else None
            if self.active is not active or epoch != self._epoch:
                return
            if self._final_only:
                for event in list(self.pending):
                    if not self._kept_in_final_only(event):
                        self.pending.remove(event)
                request = self._request()._replace(
                    filter=TimelineFilter(families=('turns', 'organization', 'compactions', 'peers', 'waits')))
                body = await sync_to_async(_read_range)(request, active['final_boundary'], active['ending_cursor'])
            else:
                request = self._request()._replace(after_id=max(self.cursor, active['ordinary_after_id']))
                # With no cursor yet the range read below replaces the feed body anyway: skip the fetch, which would
                # read and serialize up to 500 rows for nothing.
                body = await sync_to_async(fetch_feed)(request) if self.cursor else None
                if body is None or body['truncated']:
                    body = await sync_to_async(_read_range)(request, min(self.boundaries.values()),
                                                           max(self.cursor, active['ordinary_after_id']))
            if self.active is not active or epoch != self._epoch:
                return
            if restored is not None:
                # Only a refresh whose epoch still holds consumes them: a fenced one keeps them for the next.
                self._restore.difference_update(restore)
                self._consume(restored, restored=True)
            self._consume(body)
            self.cursor = max(self.cursor, body['latest_id'] or 0)
            # Cursor and obligations publish together, after the whole captured range.
            active['ending_cursor'] = max(active['ending_cursor'], self.cursor)
            if self._final_only:
                active['ordinary_after_id'] = max(active['ordinary_after_id'], self.cursor)
            await self._resolve_finals(active, epoch)
            if self.active is not active or epoch != self._epoch:
                return
            # A sessionless peer row has no entry: ``build_sessions_table`` sorts its ids, and None would not sort.
            table = await sync_to_async(build_sessions_table)({e['session_id'] for e in self.pending
                                                               if e['session_id']})
            if self.active is not active or epoch != self._epoch:
                return
            for event in list(self.pending):
                final = self.final_entries.get(event['id'])
                cutoff_id = final['ending_id'] if final else event['id']
                visibility = table.get(event['session_id'], {})
                in_scope = event['project_id'] is None or event['project_id'] in self.boundaries
                if not in_scope or (not _is_received_message(event) and (
                        visibility.get('hidden') or cutoff_id <= self.shown.get(event['session_id'], 0)
                        or (not active['include_muted'] and visibility.get('mute_on_user_turn')))):
                    self.consumed.add(event['id'])
                    if final:
                        self._drop_final(final['ending_id'])
                    else:
                        self.pending.remove(event)
            # Facts are read for the peer rows this refresh admits (no sentence yet) and for the queue head, the row
            # offered next. A checked row behind the head keeps its sentence: ``_select`` re-reads the facts of the
            # head before it speaks, so waiting peer rows cost no query per refresh.
            head = self.pending[0] if self.pending and is_peer_speech_row(self.pending[0]) else None
            candidates = [event for event in self.pending if is_peer_speech_row(event)
                          and (event is head or event['id'] not in self._peer_sentences)]
            facts = await sync_to_async(_peer_facts)([event['id'] for event in candidates]) if candidates else {}
            if self.active is not active or epoch != self._epoch:
                return
            pending_ids = {event['id'] for event in self.pending}
            self._peer_sentences = {event_id: text for event_id, text in self._peer_sentences.items()
                                    if event_id in pending_ids}
            # A peer row no longer read (settled, a withdrawal never preceded by its request, or gone) leaves the
            # queue without being consumed, like on the web reader.
            for event in candidates:
                text = self._peer_sentence(event, facts.get(event['id']))
                if text is None:
                    if event in self.pending:
                        self.pending.remove(event)
                    self._peer_sentences.pop(event['id'], None)
                else:
                    self._peer_sentences[event['id']] = text
            self._caught_up = True
            await self._reconcile_policy(policy)
            if self.active is active and epoch == self._epoch:
                await self._offer()

    async def _reconcile_policy(self, policy=None):
        active = self.active
        if policy is None:
            policy = await sync_to_async(_read_policy)()
        if self.active is not active or not self._caught_up:
            return
        self.session.configuration_available = policy['entry'] is not None
        if policy['entry'] is None:
            await self._stop('tts_unavailable', ui_message_text('Text-to-speech is unavailable. Check the active configuration.', 'backend.tts.configurationUnavailable'))
            return
        if policy.get('final_only', True):
            active['ordinary_after_id'] = max(active['ordinary_after_id'], self.cursor)
            self.pending = [event for event in self.pending if self._kept_in_final_only(event)]
        summary_policy = (policy['summary'], policy.get('summary_model'))
        pending_ids = {e['id'] for e in self.pending}
        for event_id in list(self.preparations):
            if self.selected and self.selected['event']['id'] == event_id:
                continue
            if (event_id not in pending_ids or summary_policy != self._summary_policy
                    or event_id in self._invalidated_summaries):
                await self._release_preparation(event_id)
        self._invalidated_summaries.clear()
        self._summary_policy = summary_policy
        if policy['summary']:
            await self._prepare_summaries(active)
        self._publish()

    async def _prepare_summaries(self, active):
        epoch = self._epoch
        if self.active is not active or not self._caught_up:
            return
        current = await sync_to_async(_read_policy)()
        if self.active is not active or epoch != self._epoch or not self._caught_up or not current['summary']:
            return
        summary_policy = (current['summary'], current.get('summary_model'))

        async def admitted(policy=None):
            # Descriptor and handle resolution yield while settings invalidations wait for this lock.
            if policy is None:
                policy = await sync_to_async(_read_policy)()
            if self.active is not active or epoch != self._epoch or not self._caught_up:
                return False
            if policy.get('final_only', True):
                active['ordinary_after_id'] = max(active['ordinary_after_id'], self.cursor)
                self.pending = [event for event in self.pending if self._kept_in_final_only(event)]
            same_policy = summary_policy == (policy['summary'], policy.get('summary_model'))
            pending_ids = {event['id'] for event in self.pending}
            for event_id in list(self.preparations):
                if self.selected and self.selected['event']['id'] == event_id:
                    continue
                if event_id not in pending_ids or not same_policy:
                    await self._release_preparation(event_id)
            return same_policy and self.active is active and epoch == self._epoch and self._caught_up

        if not await admitted(current):
            return
        # A fixed text never has a summary.
        missing = [e for e in self.pending if e['id'] not in self.preparations and not self._is_fixed_text(e)]
        for event in missing:
            if event not in self.pending:
                continue
            source = None
            try:
                source, descriptor = await summaries.resolve_timeline_summary(event['id'])
            except ValueError as error:
                descriptor = {'error': str(error), **({'ui_message': error.ui_message} if getattr(error, 'ui_message', None) else {})}
            if not await admitted():
                return
            if event not in self.pending:
                continue
            self.preparations[event['id']] = {
                'descriptor': descriptor, 'source': source, 'handle': None, 'watcher': None,
            }
        running = sum(1 for p in self.preparations.values() if p['handle'] is not None
                      and p['handle'].state == 'running' and not p['descriptor'].get('saved'))
        for event in list(self.pending):
            preparation = self.preparations.get(event['id'])
            if preparation is None:
                continue
            descriptor = preparation['descriptor']
            if preparation['handle'] is not None or not descriptor.get('eligible') or descriptor.get('error'):
                continue
            if running >= 2 and not descriptor.get('saved'):
                continue
            if not await admitted():
                return
            if event not in self.pending:
                continue
            try:
                handle = await summaries.acquire_summary(
                    {'event_id': event['id']}, _temporary_source=preparation['source'],
                    usage_origin='timeline',
                )
                handle.claim()
                if not await admitted() or event not in self.pending:
                    await summaries.release_summary(handle.id)
                    return
                preparation['handle'] = handle
                preparation['watcher'] = self._spawn(self._observe_summary(handle.id))
                if handle.state == 'running' and not descriptor.get('saved'):
                    running += 1
            except (ValueError, summaries.SummaryUnavailable) as error:
                descriptor['error'] = str(error)
                if getattr(error, 'ui_message', None):
                    descriptor['ui_message'] = error.ui_message

    async def _observe_summary(self, handle_id):
        async for snapshot in summaries.summary_snapshots(handle_id):
            if snapshot['state'] != 'running':
                await self.invalidate({'type': 'timeline_changed'})
                return

    async def _release_preparation(self, event_id):
        preparation = self.preparations.pop(event_id, None)
        if preparation:
            task = preparation['watcher']
            if task and task is not asyncio.current_task():
                task.cancel()
            if preparation['handle']:
                await summaries.release_summary(preparation['handle'].id)

    def _publish(self):
        self.session.pending_count = len(self.pending)
        if self.active:
            # A recovery replays the fixed-text rows still pending: the cursor has passed them.
            fixed = {e['id'] for e in self.pending if e['id'] not in self.final_entries and self._is_fixed_text(e)}
            self.active.update(pending_final_ending_ids=sorted(self.finals), excluded_event_ids=sorted(self.consumed),
                               pending_event_ids=sorted(fixed | self._restore))
        self.session.listening = self.active.copy() if self.active else None
        self.session.publish_state()

    async def _offer(self):
        if self.active is None:
            return
        self._publish()
        self.session._candidate = None
        if not self._caught_up or self.session.playback is not None or not self.pending:
            return
        event = self.pending[0]
        preparation = self.preparations.get(event['id'])
        if self._summary_policy and self._summary_policy[0] and preparation is None and not self._is_fixed_text(event):
            return
        if is_peer_speech_row(event) and event['id'] not in self._peer_sentences:
            # Admitted by a refresh still in progress: that refresh builds its sentence, then offers.
            return
        descriptor = preparation['descriptor'] if preparation else {}
        identity = ({'sourceKey': descriptor['source_key'], 'sourceHash': descriptor['source_hash'], 'variant': 'summary'}
                    if descriptor.get('eligible') and not descriptor.get('error') else None)
        await self.session.offer_candidate({'activation_id': self.active['activation_id'], 'event_id': event['id'],
                                            'identity': identity, 'text': self._spoken_text(event),
                                            'occurred_at': event['occurred_at'],
                                            **({'wait': True} if self._is_written_at_once(event) else {}),
                                            **({'final_ending_id': self.final_entries[event['id']]['ending_id'],
                                                'final_occurred_at': self.final_entries[event['id']]['speech_time']}
                                               if event['id'] in self.final_entries else {})})

    async def select(self, event_id: int, reading_id: str, generation: int, *, silence_reset=False):
        completed = False
        try:
            await self._select(event_id, reading_id, generation, silence_reset=silence_reset)
            completed = True
        finally:
            # A candidate reserves native playback before storage revalidation.
            # Every unowned selection must release that exact reservation.
            if not self.session._matches({'reading_id': reading_id, 'generation': generation}):
                self.session.reject_selection(reading_id, generation)
                if completed and self._caught_up:
                    await self._offer()

    async def _select(self, event_id: int, reading_id: str, generation: int, *, silence_reset=False):
        async with self._lock:
            if (not self.active or not self._caught_up or not self.pending or self.pending[0]['id'] != event_id
                    or self.session.playback is not None or generation <= self.session.generation):
                return
            active = self.active
            epoch = self._epoch
            policy = await sync_to_async(_read_policy)()
            if self.active is not active:
                return
            entry = policy['entry']
            if entry is None:
                await self._stop('tts_unavailable', ui_message_text('Text-to-speech is unavailable. Check the active configuration.', 'backend.tts.configurationUnavailable'))
                return
            final = self.final_entries.get(event_id)
            if final:
                self._final_dirty.add(final['ending_id'])
                await self._resolve_finals(active, epoch)
            if self.active is not active or epoch != self._epoch:
                return
            if not self.pending or self.pending[0]['id'] != event_id:
                await self._offer()
                return
            event = self.pending[0]
            table = await sync_to_async(build_sessions_table)({event['session_id']} - {None})
            members, _, projects = await sync_to_async(_scope)(active['scope'])
            if self.active is not active or not self._caught_up or epoch != self._epoch:
                return
            if not members:
                await self._stop('scope_unavailable', ui_message_text('Timeline reading stopped. Choose another timeline.', 'backend.tts.scopeUnavailable'))
                return
            visibility = table.get(event['session_id'], {})
            in_scope = event['project_id'] is None or event['project_id'] in members
            if not in_scope or (not _is_received_message(event) and (
                    visibility.get('hidden') or (not active['include_muted'] and visibility.get('mute_on_user_turn')))):
                self.pending.pop(0)
                self.consumed.add(event_id)
                if event_id in self.final_entries:
                    self._drop_final(self.final_entries[event_id]['ending_id'])
                await self._release_preparation(event_id)
                # Reconcile the remaining queue before offering its next event.
                await self.reconnect()
                return
            await self._reconcile_policy(policy)
            if (self.active is not active or epoch != self._epoch or not self._caught_up
                    or not self.pending or self.pending[0]['id'] != event_id):
                return
            session_hidden = False
            if is_peer_speech_row(event):
                # The sentence is built now, from the current local name and state.
                facts = await sync_to_async(_peer_facts)([event_id])
                if (self.active is not active or epoch != self._epoch or not self._caught_up
                        or not self.pending or self.pending[0]['id'] != event_id):
                    return
                fact = facts.get(event_id)
                text = self._peer_sentence(event, fact)
                if text is None:
                    # No longer read: it leaves the queue without being consumed.
                    self.pending.pop(0)
                    self._peer_sentences.pop(event_id, None)
                    await self._offer()
                    return
                self._peer_sentences[event_id] = text
                session_hidden = fact.session_hidden
            else:
                if is_wait_speech_row(event):
                    # Still open now, just before its sentence is spoken. A wait found over leaves the queue without
                    # being consumed. A failed read raises: the wait stays at the head.
                    waits = await sync_to_async(open_waits)([event_id])
                    if (self.active is not active or epoch != self._epoch or not self._caught_up
                            or not self.pending or self.pending[0]['id'] != event_id):
                        return
                    if waits.get(event_id) is not True:
                        self.pending.pop(0)
                        await self._offer()
                        return
                elif is_stop_speech_row(event):
                    # Still unhandled now (no later turn of the session), just before its sentence is spoken. A stop
                    # found handled leaves the queue without being consumed. A failed read raises: the stop stays at
                    # the head. Separate from the open-wait check (stops spec, section 7).
                    stops = await sync_to_async(unhandled_stops)([event_id])
                    if (self.active is not active or epoch != self._epoch or not self._caught_up
                            or not self.pending or self.pending[0]['id'] != event_id):
                        return
                    if stops.get(event_id) is not True:
                        self.pending.pop(0)
                        await self._offer()
                        return
                text = self._spoken_text(event)
            project = projects.get(event['project_id']) if event['project_id'] else None
            spoken = _spoken_project(project, projects) if project else None
            spoken_id = spoken.id if spoken else event['project_id']
            # A row without a session, or of a session hidden now, is announced with the introduction.
            context = (spoken_id, context_session(event, session_hidden=session_hidden))
            announcement = []
            for part in announcement_parts(self.context, *context, silence_reset=silence_reset):
                if part == 'project':
                    announcement.append(f'{_project_name(spoken) if spoken else event["project_id"]}.')
                elif part == 'session':
                    title = table.get(event['session_id'], {}).get('title') or str(event['session_id'])[:8]
                    announcement.append(f'{title}.')
                else:
                    announcement.append(self._peer_text('intro'))
            speech = {'announcement': ' '.join(announcement), 'cache': True}
            if entry['kind'] == 'script':
                speech.update(kind='script', script_id=entry['id'])
            else:
                speech.update({field: entry.get(field) for field in SPEECH_FIELDS})
            request = {'kind': 'text', 'speech': {**speech, 'text': text}}
            metadata = {'identity': None, 'text': text, 'source': 'message', 'config_id': entry['id']}
            preparation = self.preparations.get(event_id) if policy['summary'] else None
            descriptor = preparation['descriptor'] if preparation else {}
            if descriptor.get('error'):
                self.pending.pop(0)
                self.consumed.add(event_id)
                if event_id in self.final_entries:
                    self._drop_final(self.final_entries[event_id]['ending_id'])
                await self._release_preparation(event_id)
                self.context = None
                await self.session.fail('summary_unavailable', descriptor['error'], reading_id=reading_id, generation=generation,
                                        **({'ui_message': descriptor['ui_message']} if descriptor.get('ui_message') else {}))
                await self._offer()
                return
            if descriptor.get('eligible'):
                saved = descriptor.get('saved')
                handle = preparation['handle']
                if saved:
                    reference = {'saved_id': saved['id'], 'result_hash': saved['result_hash']}
                elif handle:
                    reference = {key: descriptor[key] for key in ('source_key', 'source_hash', 'policy_key')}
                    reference.update(source={'event_id': event_id}, handle_id=handle.id)
                else:
                    return
                request = {'kind': 'summary', 'speech': speech, 'summary': reference}
                metadata.update(source='summary', identity={'sourceKey': descriptor['source_key'],
                                'sourceHash': descriptor['source_hash'], 'variant': 'summary'})
            command = {'reading_id': reading_id, 'generation': generation}
            if await self.session.select_reading(command, request, metadata, policy=policy):
                self.pending.pop(0)
                self.consumed.add(event_id)
                final = self.final_entries.get(event_id)
                if final:
                    self._drop_final(final['ending_id'])
                self.selected = {'event': event, 'reading_id': reading_id, 'generation': generation,
                                 'context': context, 'final': bool(final), 'wait': self._is_written_at_once(event)}
                self._publish()

    async def started(self, reading: dict | str):
        if isinstance(reading, str):
            reading = {'reading_id': reading, 'automatic': bool(
                self.selected and reading == self.selected['reading_id'],
            )}
        if not reading.get('automatic'):
            self.context = None
            return
        if self.selected and reading['reading_id'] == self.selected['reading_id']:
            event = self.selected['event']
            occurred = timezone.datetime.fromisoformat(event['occurred_at'])
            # Neither a final message nor a wait or stop reading moves the watermark (waits spec, section 9; stops
            # spec, section 11).
            if not self.selected.get('final') and not self.selected.get('wait'):
                self.watermark = max(self.watermark, occurred) if self.watermark else occurred
            self.context = self.selected['context']

    async def finished(self, reading: dict | str, outcome: str):
        if isinstance(reading, str):
            reading = {'reading_id': reading}
        if self.selected and reading['reading_id'] == self.selected['reading_id']:
            event_id = self.selected['event']['id']
            self.selected = None
            await self._release_preparation(event_id)
            if outcome != 'complete':
                self.context = None
        if self.active:
            await self.invalidate({'type': 'timeline_changed'})

    async def set_muted(self, value: bool):
        if self.active:
            self.active['include_muted'] = value
            self._publish()
            await self.invalidate({'type': 'session_updated'})
            # Direct API is awaitable for callers requiring reconciled pending state.
            await self.refresh()

    async def _stop(self, code, message):
        epoch = self._epoch
        activation_id = self.active['activation_id'] if self.active else None
        await self.disable()
        # Reader cleanup can yield to a newly reserved listening activation.
        if self._epoch == epoch and self.active is None:
            await self.session.fail(code, message, activation_id=activation_id)

    async def disable(self):
        self.active = None
        for _, task in self._selections.values():
            if task is not asyncio.current_task():
                task.cancel()
        self._selections.clear()
        self.pending = []
        self.session._candidate = None
        if self.session.playback and self.session.playback.get('automatic'):
            async with self.session._lock:
                self.session._cancel_reading()
        self.selected = None
        for event_id in list(self.preparations):
            await self._release_preparation(event_id)
        self._publish()

    async def close(self):
        await self.disable()
        if self._watcher:
            self._watcher.cancel()
            await asyncio.gather(self._watcher, return_exceptions=True)
            self._watcher = None
        if self._channel:
            await get_channel_layer().group_discard('updates', self._channel)
            self._channel = None
        tasks = [t for t in self._tasks if t is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
