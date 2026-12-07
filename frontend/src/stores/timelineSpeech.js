import { i18n } from '../i18n/index.js'
import { localUiMessage, resolveUiMessage } from '../i18n/uiMessages.js'
import { defineStore } from 'pinia'
import { ref, watch } from 'vue'
import { ALL_PROJECTS_ID } from '../constants.js'
import { createTimelineFeed, positionOfCursor } from '../utils/timeline/feed.js'
import { shiftEventTime } from '../utils/timeline/eventTime.js'
import { bindTimelineEvents } from '../utils/timeline/liveEvents.js'
import {
    PEER_SPEECH_KEYS, announcementParts, contextSession, isPeerSpeechRow, peerSpeechSentence,
} from '../utils/timeline/peerSpeech.js'
import { resolveTimelineScope } from '../utils/timeline/scope.js'
import { STOP_SPEECH_KEYS, isStopSpeechRow, stopSpeechKey, stopWireKey } from '../utils/timeline/stopSpeech.js'
import { WAIT_SPEECH_KEYS, isWaitSpeechRow, waitSpeechKey } from '../utils/timeline/waitSpeech.js'
import { sessionMention } from '../utils/timeline/sessions.js'
import { extractWorkspaceId } from '../utils/workspaceIds.js'
import { REFUSED } from '../utils/speechOutcome.js'
import { captureTelemetry, reportActivity } from '../utils/telemetryClient.js'
import { useTextToSpeechStore } from './textToSpeech.js'
import { useTimelineFiltersStore } from './timelineFilters.js'
import { useSummariesStore } from './summaries.js'

// Each Pinia instance owns one coordinator. Requests, tokens and listeners stay outside reactive state.
function showError(store, message) {
    return store._showError(resolveUiMessage(message), message?.type === 'local-ui-message' ? message : null)
}

const coordinators = new WeakMap()
// Returned by a row facts read when the drain must stop there, or stop and run again.
const STOP_DRAIN = Symbol('stop-drain'), RETRY_DRAIN = Symbol('retry-drain')
const RECOVERY_CUTOFF_MS = 120_000
// After this much silence the listener may have lost track of where they are: announce the full context again.
const CONTEXT_SILENCE_MS = 3 * 60 * 1000
const wireTime = milliseconds => new Date(milliseconds).toISOString().replace('Z', '000Z')
// A compaction the user asked for ends with no assistant message: the listener hears a fixed notice instead.
// Automatic compactions happen inside a turn whose own reply is read, so they stay silent.
const isManualCompaction = event => event.kind === 'compaction.completed' && event.data?.trigger === 'manual'
const compactionText = () => i18n.global.t('session.timelineSpeech.compactionCompleted')
// A received message waits for the listener's decision: it is read even when its session is hidden, muted, or
// hidden then shown again (timeline speech peer events spec, section 7).
const isReceivedMessage = event => event.kind === 'peer_message.received'
const peerText = (key, slots) => i18n.global.t(`session.timelineSpeech.peer.${key}`, slots)
// The native reader has no catalog: it fills these templates, whose slots stay as written.
const peerSpeechTexts = () => Object.fromEntries(PEER_SPEECH_KEYS.map(key =>
    [key, peerText(key, { peer: '{peer}', title: '{title}' })]))
// A started wait is read with a fixed sentence of its kind, without slot (timeline speech waits spec, section 5.2).
const waitText = key => i18n.global.t(`session.timelineSpeech.wait.${key}`)
// A stop on an error is read with a fixed sentence of its category, without slot (timeline speech error stops spec,
// sections 6 and 9).
const stopText = key => i18n.global.t(`session.timelineSpeech.stop.${key}`)
// The native reader gets the stop sentences in the same map as the wait sentences, under their wire keys.
const waitSpeechTexts = () => Object.fromEntries([...WAIT_SPEECH_KEYS.map(key => [key, waitText(key)]),
    ...STOP_SPEECH_KEYS.map(key => [stopWireKey(key), stopText(key)])])

/** Native mode has no Web feed, summary preparation, or playback coordinator. */
function createNativeCoordinator(store, { dataStore, workspacesStore, eventTarget }) {
    const tts = useTextToSpeechStore(), filters = useTimelineFiltersStore(), client = tts.nativeClient()
    const pageDocument = eventTarget?.document
    let activationId = null, unwatchMuted = null, latest = null, consuming = false, disposed = false
    // Only pending notices live here. The consumed native snapshot removes them from this page.
    const notices = new Map()
    const readingKey = (readingId, generation) => `${readingId}:${generation}`
    const messageKey = message => typeof message === 'object' ? JSON.stringify(message) : message
    function present() {
        if (disposed || consuming || pageDocument?.visibilityState === 'hidden') return
        const snapshot = latest, results = snapshot?.results ?? [], error = snapshot?.error
        if (!results.length && !error) { notices.clear(); return }
        const messages = new Map()
        for (const result of results) {
            if (result.automatic && result.readingId && result.ended?.ok === false && !result.ended.aborted)
                messages.set(readingKey(result.readingId, result.generation), result.ended.uiMessage || result.ended.error)
        }
        const terminal = error?.reading_id ? results.find(result => result.readingId === error.reading_id
            && result.generation === error.generation) : null
        const operationId = error?.operation_id ?? terminal?.operationId
        const handledByControl = operationId && client.handlesOperation?.(operationId)
        if (error && !handledByControl && !terminal?.ended?.aborted && ![...messages.values()].some(message => messageKey(message) === messageKey(error.uiMessage || error.message)))
            messages.set(error.reading_id ? readingKey(error.reading_id, error.generation) : JSON.stringify(error), error.uiMessage || error.message)
        const previous = [...notices.values()], byMessage = new Map()
        const unownedKey = error && !error.reading_id ? JSON.stringify(error) : null
        const displayed = [...messages].map(([key, message]) => {
            if (!notices.has(key)) {
                // Session and reading outcomes can describe the same pending failure.
                // Distinct readings still own distinct failures, even when their text matches.
                const pending = previous.find(notice => messageKey(notice.message) === messageKey(message) && (key === unownedKey || notice.unowned))
                notices.set(key, { message, unowned: key === unownedKey,
                    displayed: byMessage.get(messageKey(message)) ?? pending?.displayed ?? Promise.resolve(showError(store, message)) })
            }
            const notice = notices.get(key)
            byMessage.set(messageKey(message), notice.displayed)
            return notice.displayed
        })
        for (const key of notices.keys()) if (!messages.has(key)) notices.delete(key)
        consuming = true
        void Promise.all(displayed).then(async () => {
            if (!disposed && pageDocument?.visibilityState !== 'hidden') {
                // A newer snapshot can still carry this failure under different reading/session ownership.
                // Let that snapshot, rather than this acknowledgement, end its presentation lifetime.
                await client.acknowledge?.(snapshot.revision)
            }
        }).catch(() => {
            // Keep native outcomes pending if presentation fails. A later poll can retry.
            notices.clear()
        }).finally(() => {
            consuming = false
            if (latest !== snapshot) present()
        })
    }
    function mirror(snapshot) {
        latest = snapshot
        const listening = snapshot?.listening
        if (listening?.activationId !== activationId) {
            unwatchMuted?.(); unwatchMuted = null
            activationId = listening?.activationId ?? null
            if (listening) {
                // Restore this scope, even when the reloaded page opens another route.
                filters.setIncludeMuted(listening.pageId, listening.includeMuted)
                unwatchMuted = watch(() => filters.filtersFor(listening.pageId).includeMuted,
                    value => { void client.setMuted(value) }, { flush: 'sync' })
            }
        }
        store.activePageId = listening?.pageId ?? null
        store.activeLabel = listening?.scope?.kind === 'global' ? i18n.global.t('session.timelineSpeech.allProjects') : listening?.scope?.label ?? ''
        store.paused = listening?.paused === true
        store.pendingCount = snapshot?.pendingCount ?? 0
        present()
    }
    mirror(tts.nativeSnapshot)
    const unwatch = watch(() => tts.nativeSnapshot, mirror, { flush: 'sync' })
    const unwatchLocale = watch(i18n.global.locale, () => mirror(tts.nativeSnapshot), { flush: 'sync' })
    return {
        async enable(pageId) {
            if (!tts.available) return
            const scope = resolveTimelineScope({ pageId, allProjectsId: ALL_PROJECTS_ID,
                projectsLoaded: dataStore.projectsLoaded,
                workspaceOf: id => workspacesStore.getWorkspaceById(id) ? { allProjectIds: workspacesStore.getAllProjectIds(id) } : null,
                projectOf: id => dataStore.getProject(id), projectScopeIds: id => dataStore.getProjectScopeIds(id) })
            if (scope.state !== 'ready') return
            const id = scope.kind === 'global' ? null : scope.kind === 'workspace' ? extractWorkspaceId(pageId) : scope.projectId
            const label = scope.kind === 'global' ? i18n.global.t('session.timelineSpeech.allProjects') : scope.kind === 'workspace'
                ? workspacesStore.getWorkspaceById(id)?.name ?? '' : dataStore.getProjectDisplayName(pageId)
            // The backend has no translations: the native app keeps this text with the activation.
            const accepted = await client.listen({ pageId, scope: { kind: scope.kind, id, label },
                includeMuted: filters.filtersFor(pageId).includeMuted, boundary: wireTime(store._now()),
                compactionText: compactionText(), peerTexts: peerSpeechTexts(), waitTexts: waitSpeechTexts(),
                telemetryEpoch: captureTelemetry() })
            // Native displays the advice. Its next state poll adopts listening only after confirmation.
            if (!accepted?.accepted && accepted?.error?.code !== 'confirmation_required')
                showError(store, accepted?.error?.uiMessage || accepted?.error?.message || localUiMessage('session.timelineSpeech.startFailed'))
        },
        disable() { void client.disable() },
        dispose() { disposed = true; notices.clear(); unwatchMuted?.(); unwatch(); unwatchLocale() },
    }
}

function createCoordinator(store, { dataStore, workspacesStore, connectionStatus, eventTarget, settingsStore }) {
    const tts = useTextToSpeechStore()
    const filters = useTimelineFiltersStore()
    const summaries = useSummariesStore()
    const summaryEnabled = () => settingsStore?.timelineSummaryEnabled !== false
    const finalOnly = () => settingsStore?.timelineSpeechFinalOnly !== false
    // Obligations are deliberately non-reactive. Track their membership for session flag watches.
    const finalEligibilityVersion = ref(0)
    let active = null
    const pageDocument = eventTarget.document
    const pageHidden = () => pageDocument?.visibilityState === 'hidden'
    const current = activation => active === activation
    const count = activation => { store.pendingCount = activation.pending.length }
    const sortPending = activation => activation.pending.sort((a, b) =>
        a.speechTime < b.speechTime ? -1 : a.speechTime > b.speechTime ? 1
            : (a.endingId ?? a.message.id) - (b.endingId ?? b.message.id))

    function scopeOf() {
        if (!store.activePageId) return null
        const scope = resolveTimelineScope({
            pageId: store.activePageId, allProjectsId: ALL_PROJECTS_ID,
            projectsLoaded: dataStore.projectsLoaded,
            workspaceOf: id => workspacesStore.getWorkspaceById(id)
                ? { allProjectIds: workspacesStore.getAllProjectIds(id) } : null,
            projectOf: id => dataStore.getProject(id),
            projectScopeIds: id => dataStore.getProjectScopeIds(id),
        })
        const members = scope.kind === 'global' ? Object.keys(dataStore.projects) : scope.projectIds
        const label = scope.kind === 'global' ? i18n.global.t('session.timelineSpeech.allProjects')
            : scope.kind === 'workspace' ? workspacesStore.getWorkspaceById(extractWorkspaceId(store.activePageId))?.name ?? ''
                : dataStore.getProjectDisplayName(store.activePageId)
        return { ...scope, members, label }
    }

    function hidden(activation, event, eligibilityId = event.id) {
        return activation.hidden.has(event.session_id)
            || dataStore.getSession(event.session_id)?.hidden === true
            || activation.feed?.state.sessions[event.session_id]?.hidden === true
            || eligibilityId <= (activation.shown.get(event.session_id) ?? -1)
    }

    function includeMuted() {
        return filters.filtersFor(store.activePageId).includeMuted
    }

    function muted(activation, event) {
        return dataStore.getSession(event.session_id)?.mute_on_user_turn === true
            || activation.feed?.state.sessions[event.session_id]?.mute_on_user_turn === true
    }

    function releasePreparation(activation, id) {
        const preparation = activation.preparations.get(id)
        if (!preparation) return
        activation.preparations.delete(id)
        preparation.unwatch?.()
        preparation.unwatchEntry?.()
        preparation.subscription?.release()
    }

    function acquirePreparation(activation, preparation) {
        if (!preparation.subscription) {
            preparation.subscription = summaries.request({ event_id: preparation.event.id }, { manual: false })
            preparation.unwatchEntry = watch(() => preparation.subscription.entry.state, () => {
                if (current(activation)) prepare(activation)
            })
        }
        return preparation.subscription
    }

    function prepare(activation) {
        if (!current(activation) || store.suspended) return
        // Reconcile policy before summaries can acquire speculative ownership.
        activation.pending = activation.pending.filter(entry => entry.endingId || entry.compaction || entry.peer || entry.wait
            || entry.stop || !finalOnly())
        count(activation)
        const pendingIds = new Set(activation.pending.map(entry => entry.message.id))
        for (const id of activation.preparations.keys()) {
            if (activation.reading?.id !== id && (!summaryEnabled() || !pendingIds.has(id))) releasePreparation(activation, id)
        }
        if (!summaryEnabled()) { queueMicrotask(() => drain(activation)); return }
        // A compaction notice, a peer sentence, a wait sentence and a stop sentence are fixed texts: they never have a
        // summary.
        for (const { message: event, compaction, peer, wait, stop } of activation.pending) {
            if (compaction || peer || wait || stop || activation.preparations.has(event.id)) continue
            const preparation = { event, descriptor: null, subscription: null }
            activation.preparations.set(event.id, preparation)
            preparation.unwatch = watch(() => summaries.versionFor({ event_id: event.id }), async () => {
                preparation.descriptor = null
                // Selected readings retain their frozen policy and owner until playback settles.
                if (activation.reading?.id === event.id) return
                preparation.unwatchEntry?.()
                preparation.subscription?.release()
                preparation.subscription = null
                const version = summaries.versionFor({ event_id: event.id })
                const [descriptor] = await summaries.resolve([{ event_id: event.id }])
                if (!current(activation) || activation.preparations.get(event.id) !== preparation
                    || summaries.versionFor({ event_id: event.id }) !== version) return
                preparation.descriptor = descriptor
                prepare(activation)
            }, { immediate: true })
        }
        let running = [...activation.preparations.values()].filter(preparation =>
            preparation.event.id !== activation.reading?.id && preparation.subscription
            && preparation.subscription.entry.state === 'running' && !preparation.descriptor?.saved).length
        for (const { message: event } of activation.pending) {
            const preparation = activation.preparations.get(event.id)
            if (!preparation || preparation.subscription || !preparation.descriptor?.eligible) continue
            if (running >= 2 && !preparation.descriptor.saved) continue
            acquirePreparation(activation, preparation)
            if (!preparation.descriptor.saved) running++
        }
        queueMicrotask(() => drain(activation))
    }

    // A row without a project (an instance row) is in every scope.
    const inScope = (activation, event) => event.project_id == null || activation.boundaries.has(event.project_id)

    function purge(activation) {
        const eligible = (event, eligibilityId) => inScope(activation, event) && (isReceivedMessage(event)
            || (!hidden(activation, event, eligibilityId) && (includeMuted() || !muted(activation, event))))
        activation.pending = activation.pending.filter(entry => eligible(entry.message, entry.endingId))
        for (const [id, obligation] of activation.finals) {
            if (!eligible(obligation)) {
                activation.finals.delete(id)
                activation.finalDirty.delete(id)
            }
        }
        count(activation)
        prepare(activation)
    }

    function disable() {
        const previous = active
        active = null
        // Invalidate every continuation before notifying the player or publishing idle UI state.
        if (previous) for (const id of previous.preparations.keys()) releasePreparation(previous, id)
        previous?.unbind?.()
        previous?.feed?.dispose()
        store.activePageId = null
        store.activeLabel = ''
        store.pendingCount = 0
        store.suspended = false
        store.paused = false
        if (previous) tts.stop({ owner: previous.token })
    }

    // A worktree is a work folder of its main project: the listener hears the main project's name.
    // A row without a project has no spoken project.
    function spokenProjectId(projectId) {
        return projectId == null ? null : dataStore.getMainRepoProjectId(projectId)
    }

    function rememberStart(activation) {
        const event = activation.reading
        if (!event) return
        activation.readingStarted = true
        // A wait or stop reading moves no watermark: a wait or a stop is no message of a turn (timeline speech waits
        // spec, section 9; error stops spec, section 11).
        if (!activation.readingEntry.endingId && !activation.readingEntry.wait && !activation.readingEntry.stop
            && (!activation.watermark || event.occurred_at > activation.watermark))
            activation.watermark = event.occurred_at
        activation.context = { ...activation.readingEntry.context, endedAt: null }
    }

    // The context is the pair (spoken project, session or introduction): a change of either part announces it.
    function announcement(activation, entry) {
        let context = activation.context
        if (context?.endedAt && Date.now() - context.endedAt > CONTEXT_SILENCE_MS) context = null
        return announcementParts(context, entry.context).map(part => part === 'project'
            ? `${dataStore.getProjectDisplayName(entry.context.project)}.`
            : part === 'session' ? `${sessionMention(entry.context.session, activation.feed.state.sessions).title}.`
                : peerText('intro')).join(' ')
    }

    // Reads the current facts of the fixed-text row at the queue head (a peer row, a wait or a stop): the item of its
    // event, `undefined` when the response has none, STOP_DRAIN when this drain must stop (failed read, stale
    // activation, lost connection), or RETRY_DRAIN when an epoch changed during the read. The caller owns `processing`:
    // the drain stays busy until it acts on what this returns.
    async function readRowFacts(activation, next) {
        const epoch = activation.finalEpoch, connectionEpoch = activation.connectionEpoch, event = next.message
        let facts
        try {
            const body = await (next.peer ? store._fetchPeerSpeech({ eventIds: [event.id] })
                : next.stop ? store._fetchStopSpeech({ eventIds: [event.id] })
                    : store._fetchWaitSpeech({ eventIds: [event.id] }))
            facts = body.items.find(item => item.event_id === event.id)
            next.factsFailed = false
        } catch {
            // Every drain trigger retries the read: report its failure once per entry, not once per retry.
            if (current(activation) && !next.factsFailed) {
                next.factsFailed = true
                showError(store, localUiMessage('session.timelineSpeech.loadFailed'))
            }
            return STOP_DRAIN
        }
        if (!current(activation) || store.suspended) return STOP_DRAIN
        if (epoch !== activation.finalEpoch || connectionEpoch !== activation.connectionEpoch) return RETRY_DRAIN
        if (!activation.caughtUp || connectionStatus.value !== 'OPEN') return STOP_DRAIN
        return facts
    }

    async function drain(activation) {
        if (!current(activation) || store.suspended || pageHidden() || activation.processing || activation.bootstrap || !activation.caughtUp
            || connectionStatus.value !== 'OPEN' || !tts.available || tts.status !== 'idle') return
        const next = activation.pending[0]
        if (!next) return
        const summarized = summaryEnabled() && !next.compaction && !next.peer && !next.wait && !next.stop
        let preparation = summarized ? activation.preparations.get(next.message.id) : null
        if (summarized && !preparation?.descriptor) return
        if (next.endingId) {
            // The saved association remains unselected while another reader owns playback.
            const epoch = activation.finalEpoch, connectionEpoch = activation.connectionEpoch
            activation.processing = true
            let body
            try {
                body = await store._fetchFinalMessages({ endingIds: [next.endingId], projectIds: scopeOf().projectIds,
                    includeMuted: includeMuted() })
            } catch {
                if (current(activation)) showError(store, localUiMessage('session.timelineSpeech.loadFailed'))
                return
            } finally {
                activation.processing = false
            }
            if (!current(activation) || store.suspended) return
            if (epoch !== activation.finalEpoch || connectionEpoch !== activation.connectionEpoch) {
                queueMicrotask(() => drain(activation))
                return
            }
            if (!activation.caughtUp || connectionStatus.value !== 'OPEN') return
            Object.assign(activation.feed.state.sessions, body.sessions)
            const result = body.items.find(item => item.ending_id === next.endingId)
            if (result?.state !== 'ready' || result.message?.id !== next.message.id) {
                activation.pending = activation.pending.filter(entry => entry !== next)
                if (result?.state !== 'pending') {
                    activation.finals.delete(next.endingId)
                    activation.finalDirty.delete(next.endingId)
                }
                purge(activation)
                return
            }
            purge(activation)
            preparation = summaryEnabled() ? activation.preparations.get(next.message.id) : null
            // Stop, scope, visibility, preference and manual playback can change during validation.
            if (activation.pending[0] !== next || pageHidden() || tts.status !== 'idle'
                || !tts.available || (summaryEnabled() && !preparation?.descriptor)) return
        }
        let facts
        if (next.peer || next.wait || next.stop) {
            // Reset only once this drain resumes: from there to the selection below, nothing yields.
            activation.processing = true
            try {
                facts = await readRowFacts(activation, next)
            } finally {
                activation.processing = false
            }
            if (facts === RETRY_DRAIN) queueMicrotask(() => drain(activation))
            if (facts === STOP_DRAIN || facts === RETRY_DRAIN) return
        }
        if (next.peer) {
            // The sentence is built now, from the peer's current local name and state.
            const event = next.message
            const sentence = facts ? peerSpeechSentence(event,
                { ...facts, request_heard: activation.consumed.has(facts.request_event_id) }) : null
            if (!sentence) {
                // No longer read (settled, a withdrawal of a request never heard, or gone): it leaves the queue
                // without being consumed.
                activation.pending = activation.pending.filter(entry => entry !== next)
                purge(activation)
                return
            }
            next.text = peerText(sentence.key, sentence.slots)
            // A row without a session, or of a session hidden now, is announced with the introduction.
            next.context = { project: spokenProjectId(event.project_id),
                session: contextSession(event, { sessionHidden: facts.session_hidden }) }
            purge(activation)
            if (activation.pending[0] !== next || pageHidden() || tts.status !== 'idle' || !tts.available) return
        }
        if (next.wait) {
            // The wait is read only while it is still open: its state is read at selection.
            const event = next.message
            if (facts?.open !== true) {
                // Answered, ended, or gone: it leaves the queue without being consumed.
                activation.pending = activation.pending.filter(entry => entry !== next)
                purge(activation)
                return
            }
            next.text = waitText(waitSpeechKey(event))
            purge(activation)
            if (activation.pending[0] !== next || pageHidden() || tts.status !== 'idle' || !tts.available) return
        }
        if (next.stop) {
            // The stop is read only while no later turn of its session started: its state is read at selection
            // (timeline speech error stops spec, section 7).
            const event = next.message
            if (facts?.unhandled !== true) {
                // Retried, or gone: it leaves the queue without being consumed.
                activation.pending = activation.pending.filter(entry => entry !== next)
                purge(activation)
                return
            }
            next.text = stopText(stopSpeechKey(event))
            purge(activation)
            if (activation.pending[0] !== next || pageHidden() || tts.status !== 'idle' || !tts.available) return
        }
        const entry = activation.pending.shift(), event = entry.message
        if (!entry.peer) entry.context = { project: spokenProjectId(event.project_id), session: event.session_id }
        activation.processing = true
        activation.reading = event
        activation.readingEntry = entry
        activation.consumed.add(event.id)
        activation.readingStarted = false
        count(activation)
        try {
            let result
            const descriptor = preparation?.descriptor
            if (descriptor?.error) result = { ok: false, error: descriptor.errorMessage || descriptor.error }
            else if (descriptor?.eligible) {
                const subscription = acquirePreparation(activation, preparation)
                if (['failed', 'cancelled'].includes(subscription.entry.state)) {
                    result = { ok: false, error: subscription.entry.errorMessage || subscription.entry.error || localUiMessage('session.timelineSpeech.summaryUnavailable') }
                } else {
                    // Reserve the existing player before handle acquisition. Settings freeze here.
                    let acquisitionError = null
                    const reference = subscription.ready.then(() => ({ id: subscription.id }), error => {
                        acquisitionError = error.uiMessage || error.message || localUiMessage('session.timelineSpeech.summaryUnavailable')
                        throw error
                    })
                    result = await tts.playSummary(reference, {
                        identity: { sourceKey: descriptor.source_key, sourceHash: descriptor.source_hash, variant: 'summary' },
                        owner: activation.token, announcement: announcement(activation, entry),
                    })
                    if (acquisitionError && !result.aborted) result = { ...result, error: acquisitionError }
                }
            } else result = await tts.play(entry.peer || entry.wait || entry.stop ? entry.text
                : entry.compaction ? compactionText() : event.data.text,
                { owner: activation.token, announcement: announcement(activation, entry) })
            if (!current(activation)) return
            if (result.busy) {
                activation.consumed.delete(event.id)
                activation.pending.push(entry)
                sortPending(activation)
                purge(activation)
                return
            }
            if (entry.endingId) {
                activation.finals.delete(entry.endingId)
                activation.finalDirty.delete(entry.endingId)
            }
            if (result.ok) {
                result = await result.ended
                if (!current(activation)) return
            }
            if (!result.ok) {
                activation.context = null
                if (result.error) showError(store, result.error)
                if (!tts.available || (result.reason === 'refused' || result.error === REFUSED)) disable()
            }
        } finally {
            activation.processing = false
            activation.reading = null
            activation.readingEntry = null
            if (!activation.pending.some(pending => pending.message.id === event.id)) releasePreparation(activation, event.id)
            if (current(activation)) prepare(activation)
        }
    }

    // Pending obligations contain only ending identity, scope and time. Message snapshots enter the
    // queue only after the server confirms the saved exact association.
    function invalidateFinals(activation, ids = activation.finals.keys()) {
        for (const id of ids) if (activation.finals.has(id)) activation.finalDirty.add(id)
        void resolveFinals(activation)
    }

    async function resolveFinals(activation) {
        if (!current(activation) || store.suspended || activation.resolvingFinals || !activation.caughtUp
            || connectionStatus.value !== 'OPEN') return
        const epoch = activation.finalEpoch
        activation.resolvingFinals = true
        try {
            while (activation.finalDirty.size && current(activation) && activation.finalEpoch === epoch
                && !store.suspended && activation.caughtUp && connectionStatus.value === 'OPEN') {
                const endingIds = [...activation.finalDirty].filter(id => activation.finals.has(id)).slice(0, 100)
                for (const id of endingIds) activation.finalDirty.delete(id)
                if (!endingIds.length) break
                const connectionEpoch = activation.connectionEpoch
                let body
                try {
                    body = await store._fetchFinalMessages({ endingIds, projectIds: scopeOf().projectIds,
                        includeMuted: includeMuted() })
                } catch {
                    if (current(activation) && activation.finalEpoch === epoch)
                        showError(store, localUiMessage('session.timelineSpeech.loadFailed'))
                    // Retain obligations. Reconnect/resume retries them without a timer.
                    // A signal received during this failed read still owns a coalesced follow-up.
                    continue
                }
                if (!current(activation) || store.suspended || activation.finalEpoch !== epoch) return
                if (activation.connectionEpoch !== connectionEpoch || !activation.caughtUp
                    || connectionStatus.value !== 'OPEN') {
                    // Catch-up decides whether these obligations survive before summaries can start.
                    for (const id of endingIds) if (activation.finals.has(id)) activation.finalDirty.add(id)
                    continue
                }
                Object.assign(activation.feed.state.sessions, body.sessions)
                for (const result of body.items) {
                    const obligation = activation.finals.get(result.ending_id)
                    if (!obligation || !endingIds.includes(result.ending_id) || result.state === 'pending') continue
                    activation.finalDirty.delete(result.ending_id)
                    const event = result.message
                    if (result.state !== 'ready' || !event || typeof event.data?.text !== 'string'
                        || !event.data.text.trim() || activation.consumed.has(event.id)
                        || hidden(activation, event, result.ending_id) || (!includeMuted() && muted(activation, event))
                        || !activation.boundaries.has(event.project_id)) {
                        activation.finals.delete(result.ending_id)
                        activation.pending = activation.pending.filter(entry => entry.endingId !== result.ending_id)
                        continue
                    }
                    const pending = activation.pending.find(entry => entry.message.id === event.id)
                    if (pending?.endingId) continue
                    if (pending) {
                        pending.endingId = result.ending_id
                        pending.speechTime = result.occurred_at
                    } else activation.pending.push({ message: event, endingId: result.ending_id, speechTime: result.occurred_at })
                }
                sortPending(activation)
                purge(activation)
            }
        } finally {
            if (activation.finalEpoch === epoch) activation.resolvingFinals = false
        }
    }

    function consume(activation, feed, responseEpoch, { phase, body }) {
        if (!current(activation) || store.suspended || activation.feed !== feed || phase === 'backfill') return
        if (activation.outageSince !== null && responseEpoch === activation.connectionEpoch
            && connectionStatus.value === 'OPEN' && (phase === 'live' || phase === 'first')) {
            if (store._now() - activation.outageSince >= RECOVERY_CUTOFF_MS) {
                restartFresh(activation)
                return
            }
            activation.outageSince = null
        }
        if (phase === 'live' && body.truncated) {
            // A busy feed can exceed the live cap during a short outage. Reload history through the
            // listening boundary, retaining pending/seen messages and any reading already in progress.
            activation.bootstrap = true
            activation.replaceFeed = true
            activation.caughtUp = responseEpoch === activation.connectionEpoch && connectionStatus.value === 'OPEN'
            // Replacement disposes this feed before its generic display-history reset can run.
            replaceScope(scopeOf())
            return
        }
        if (phase === 'before' && !activation.bootstrap) return
        for (const id of body.hidden_sessions ?? []) activation.hidden.add(id)
        for (const id of body.shown_sessions ?? []) activation.hidden.delete(id)
        // Inspect the whole raw page before any admission: a show event can follow older messages in the body.
        for (const event of body.events) {
            if (event.kind !== 'hidden.ended') continue
            activation.shown.set(event.session_id, Math.max(event.id, activation.shown.get(event.session_id) ?? -1))
            activation.hidden.delete(event.session_id)
        }
        purge(activation)
        let addedFinal = false
        for (const event of body.events) {
            if (activation.seen.has(event.id)) continue
            activation.seen.add(event.id)
            // A row without a project is in every scope, from the activation boundary.
            const boundary = event.project_id == null ? activation.boundary : activation.boundaries.get(event.project_id)
            if (!boundary || event.occurred_at <= boundary || (!isReceivedMessage(event) && (hidden(activation, event)
                || (!includeMuted() && muted(activation, event))))) continue
            if (finalOnly() && event.kind === 'turn.ended'
                && ['pending', 'ready'].includes(event.data?.final_message?.state)) {
                activation.finals.set(event.id, { id: event.id, project_id: event.project_id, session_id: event.session_id })
                activation.finalDirty.add(event.id)
                addedFinal = true
            }
            // Read in both reading modes: the turn of a manual compaction has no final message, a peer row, a wait and
            // a stop are no message of a turn.
            const compaction = isManualCompaction(event), peer = isPeerSpeechRow(event), stop = isStopSpeechRow(event)
            if (compaction || peer || stop || isWaitSpeechRow(event)) {
                if (!activation.consumed.has(event.id) && !activation.pending.some(entry => entry.message.id === event.id)
                    && !(activation.watermark && event.occurred_at < shiftEventTime(activation.watermark, -5000)))
                    activation.pending.push(compaction ? { message: event, speechTime: event.occurred_at, compaction: true }
                        : peer ? { message: event, speechTime: event.occurred_at, peer: true }
                            : stop ? { message: event, speechTime: event.occurred_at, stop: true }
                                : { message: event, speechTime: event.occurred_at, wait: true })
                continue
            }
            if (finalOnly() || event.kind !== 'assistant_message.sent' || typeof event.data?.text !== 'string'
                || !event.data.text.trim() || activation.consumed.has(event.id)
                || activation.pending.some(entry => entry.message.id === event.id)
                || (activation.watermark && event.occurred_at < shiftEventTime(activation.watermark, -5000))) continue
            activation.pending.push({ message: event, speechTime: event.occurred_at })
        }
        sortPending(activation)
        if (addedFinal) finalEligibilityVersion.value++
        count(activation)
        if (phase === 'live' && responseEpoch === activation.connectionEpoch && connectionStatus.value === 'OPEN') activation.caughtUp = true
        if (activation.bootstrap && (phase === 'first' || phase === 'before')) {
            const cursor = positionOfCursor(feed.state.pageCursor)
            if (feed.state.hasMore && cursor?.occurred_at > activation.boundary) feed.loadMore()
            else activation.bootstrap = false
        }
        prepare(activation)
        if (activation.retryFinals) {
            activation.retryFinals = false
            invalidateFinals(activation)
        } else void resolveFinals(activation)
    }

    function replaceScope(scope) {
        const activation = active
        if (!activation) return
        if (scope?.state !== 'ready' || !scope.members?.length) {
            disable()
            return
        }
        store.activeLabel = scope.label
        if (store.suspended) return
        const key = [...scope.members].sort().join('\u0000')
        if (key === activation.scopeKey && !activation.replaceFeed) return
        activation.replaceFeed = false
        const joinedAt = activation.scopeKey === null ? activation.boundary : wireTime(store._now())
        const boundaries = new Map()
        for (const id of scope.members) boundaries.set(id, activation.boundaries.get(id) ?? joinedAt)
        activation.boundaries = boundaries
        activation.scopeKey = key
        activation.finalEpoch++
        activation.resolvingFinals = false
        activation.retryFinals = true
        purge(activation)
        const previous = activation.feed
        const afterId = activation.bootstrap ? null : previous?.state.liveCursor ?? 0
        activation.unbind?.()
        previous?.dispose()
        let responseEpoch = null
        const feed = createTimelineFeed({
            async fetchPage(params) {
                const epoch = activation.connectionEpoch
                const body = await store._fetchPage(params)
                responseEpoch = epoch
                return body
            },
            onPage: response => consume(activation, feed, responseEpoch, response),
        })
        activation.feed = feed
        if (afterId !== null) activation.caughtUp = false
        const unbindFeed = bindTimelineEvents(eventTarget, {
            notifyLatest(id) {
                if (!current(activation) || store.suspended || activation.feed !== feed) return
                if (activation.bootstrap && feed.state.loadError) feed.retry()
                // A failed reconnection refresh must retry even if this invalidation names the same cursor.
                if (!activation.caughtUp) feed.refresh()
                else feed.notifyLatest(id)
            },
            refresh() {
                if (!current(activation) || store.suspended || activation.feed !== feed) return
                activation.retryFinals = true
                if (activation.bootstrap && feed.state.loadError) feed.retry()
                feed.refresh()
            },
        })
        const onFinalized = event => {
            if (current(activation) && !store.suspended && activation.feed === feed)
                invalidateFinals(activation, event.detail?.finalizedEndingIds ?? [])
        }
        eventTarget.addEventListener('twicc:timeline-changed', onFinalized)
        activation.unbind = () => {
            unbindFeed()
            eventTarget.removeEventListener('twicc:timeline-changed', onFinalized)
        }
        // Observe mute changes even while excluded, without replaying messages when inclusion changes. The speech-only
        // mode also carries the received messages of hidden sessions.
        feed.setScope(scope.projectIds, { include_muted: '1', include_hidden_received: '1' }, { afterId })
        // Scope reset clears metadata; retain known titles before fresh responses merge over them.
        feed.state.sessions = { ...previous?.state.sessions }
        // A replacement bootstrap must inherit the reconnect refresh discarded with its previous feed.
        if (!activation.caughtUp && connectionStatus.value === 'OPEN') feed.refresh()
    }

    const subscriptions = [
        watch(summaryEnabled, () => { if (active) prepare(active) }, { flush: 'sync' }),
        watch(finalOnly, () => { if (active) prepare(active) }, { flush: 'sync' }),
        watch(scopeOf, replaceScope, { deep: true, flush: 'sync' }),
        watch(() => tts.available, available => { if (!available) disable() }, { flush: 'sync' }),
        watch(() => tts.playback, playback => {
            const activation = active
            if (!activation) return
            if (playback.status === 'playing') {
                if (playback.owner === activation.token) rememberStart(activation)
                else activation.context = null
            }
            if (playback.status === 'idle') {
                if (activation.context) activation.context.endedAt = Date.now()
                void drain(activation)
            }
        }, { flush: 'sync' }),
        watch(connectionStatus, status => {
            if (!active) return
            active.caughtUp = false
            active.connectionEpoch += 1
            if (status !== 'OPEN' && active.outageSince === null) active.outageSince = store._now()
            if (store.suspended) return
            if (status === 'OPEN') {
                active.retryFinals = true
                if (active.bootstrap && active.feed.state.loadError) active.feed.retry()
                active.feed.refresh()
            }
        }, { flush: 'sync' }),
        watch(() => {
            // Reading the count tracks queue replacement; session flags remain independent of view ownership.
            void store.pendingCount
            void finalEligibilityVersion.value
            return [includeMuted(), [...(active?.pending.map(entry => entry.message) ?? []), ...(active?.finals.values() ?? [])].map(event => {
                const session = dataStore.getSession(event.session_id)
                return [session?.hidden, session?.mute_on_user_turn]
            })]
        }, () => { if (active) purge(active) }, { flush: 'sync' }),
    ]
    // Replace the activation before cancelling work. Old audio, summary and feed promises lose ownership together.
    function renew(activation, { fresh = false } = {}) {
        const boundary = fresh ? wireTime(store._now()) : activation.boundary
        const pending = fresh ? [] : [...activation.pending]
        if (!fresh && activation.reading && !activation.readingStarted) pending.push(activation.readingEntry)
        const next = { ...activation, token: Symbol('timeline-speech'), boundary,
            boundaries: fresh ? new Map([...activation.boundaries.keys()].map(id => [id, boundary])) : activation.boundaries,
            pending, preparations: new Map(), processing: false, reading: null, readingStarted: false,
            readingEntry: null, consumed: new Set(activation.consumed),
            finals: fresh ? new Map() : new Map(activation.finals), finalDirty: new Set(),
            finalEpoch: 0, resolvingFinals: false, retryFinals: true,
            context: null, watermark: fresh ? null : activation.watermark,
            bootstrap: fresh || activation.bootstrap, caughtUp: false, replaceFeed: true,
            outageSince: fresh ? null : activation.outageSince,
        }
        // A selected reading cancelled before playback can resume from its frozen queue entry.
        if (!fresh && activation.reading && !activation.readingStarted) next.consumed.delete(activation.reading.id)
        sortPending(next)
        active = next
        activation.unbind?.()
        activation.feed?.dispose()
        next.unbind = null
        for (const id of activation.preparations.keys()) releasePreparation(activation, id)
        tts.stop({ owner: activation.token })
        count(next)
        return next
    }

    function restartFresh(activation) {
        const next = renew(activation, { fresh: true })
        next.caughtUp = connectionStatus.value === 'OPEN'
        replaceScope(scopeOf())
        void store._showInfo(localUiMessage('session.timelineSpeech.backlogSkipped'))
    }

    function suspend() {
        if (!active || store.suspended) return
        store.suspended = true
        store.paused = true
        if (active.outageSince === null) active.outageSince = store._now()
        renew(active)
    }

    function resume() {
        if (!active || !store.suspended || pageHidden() || !tts.available) return
        tts.prime()
        store.suspended = false
        store.paused = false
        replaceScope(scopeOf())
    }

    const onPageHide = () => suspend()
    const onVisibilityChange = () => { if (pageHidden()) suspend() }
    eventTarget.addEventListener('pagehide', onPageHide)
    pageDocument?.addEventListener('visibilitychange', onVisibilityChange)
    return {
        enable(pageId) {
            const boundary = wireTime(store._now())
            tts.prime()
            disable()
            if (!tts.available) return
            active = {
                token: Symbol('timeline-speech'), boundary, boundaries: new Map(), scopeKey: null,
                seen: new Set(), shown: new Map(), hidden: new Set(), pending: [], preparations: new Map(), reading: null,
                readingEntry: null, consumed: new Set(), finals: new Map(), finalDirty: new Set(),
                finalEpoch: 0, resolvingFinals: false, retryFinals: false,
                bootstrap: true, caughtUp: connectionStatus.value === 'OPEN', processing: false, context: null, watermark: null,
                feed: null, unbind: null, connectionEpoch: 0, readingStarted: false,
                outageSince: connectionStatus.value === 'OPEN' ? null : store._now(),
            }
            store.activePageId = pageId
            reportActivity('timeline_tts_activations')
            if (pageHidden()) suspend()
        },
        resume,
        disable,
        dispose() {
            disable()
            for (const unsubscribe of subscriptions) unsubscribe()
            eventTarget.removeEventListener('pagehide', onPageHide)
            pageDocument?.removeEventListener('visibilitychange', onVisibilityChange)
        },
    }
}

// Reads a per-event TTS endpoint in batches: each endpoint takes at most 100 ids per call. Throws on a non-OK response.
async function fetchEventBatches(path, eventIds) {
    const { apiFetch } = await import('../utils/api.js')
    const items = []
    for (let offset = 0; offset < eventIds.length; offset += 100) {
        const query = new URLSearchParams({ event_ids: eventIds.slice(offset, offset + 100).join(',') })
        const response = await apiFetch(`${path}?${query}`)
        if (!response.ok) throw new Error(String(response.status))
        items.push(...(await response.json()).items)
    }
    return { items }
}

export const useTimelineSpeechStore = defineStore('timelineSpeech', {
    state: () => ({ activePageId: null, activeLabel: '', pendingCount: 0, paused: false, suspended: false }),
    actions: {
        initialize({ dataStore, workspacesStore, connectionStatus, eventTarget = window, settingsStore = null }) {
            if (coordinators.has(this)) return
            const create = useTextToSpeechStore().nativeMode ? createNativeCoordinator : createCoordinator
            coordinators.set(this, create(this, { dataStore, workspacesStore, connectionStatus, eventTarget, settingsStore }))
        },
        enable(pageId) { coordinators.get(this)?.enable(pageId) },
        disable() { coordinators.get(this)?.disable() },
        resume() { coordinators.get(this)?.resume?.() },
        dispose() {
            coordinators.get(this)?.dispose()
            coordinators.delete(this)
        },
        _now() { return Date.now() },
        async _fetchPage(params) {
            const { fetchTimelinePage } = await import('../composables/useTimelineFeed.js')
            return fetchTimelinePage(params)
        },
        async _fetchFinalMessages({ endingIds, projectIds, includeMuted }) {
            const { apiFetch } = await import('../utils/api.js')
            const query = new URLSearchParams({ ending_ids: endingIds.join(',') })
            if (projectIds.length) query.set('projects', projectIds.join(','))
            if (includeMuted) query.set('include_muted', '1')
            const response = await apiFetch(`/api/timeline/final-messages/?${query}`)
            if (!response.ok) throw new Error(String(response.status))
            return response.json()
        },
        // The current facts behind peer speech rows.
        _fetchPeerSpeech({ eventIds }) { return fetchEventBatches('/api/tts/peer-speech/', eventIds) },
        // Whether wait rows are still open.
        _fetchWaitSpeech({ eventIds }) { return fetchEventBatches('/api/tts/wait-speech/', eventIds) },
        // Whether stop rows are still unhandled (no later turn of their session started).
        _fetchStopSpeech({ eventIds }) { return fetchEventBatches('/api/tts/stop-speech/', eventIds) },
        async _showInfo(messageDescriptor) {
            const { toast } = await import('../composables/useToast.js')
            toast.info(messageDescriptor)
        },
        async _showError(message, messageDescriptor = null) {
            const { toast } = await import('../composables/useToast.js')
            toast.error(messageDescriptor || message)
        },
    },
})
