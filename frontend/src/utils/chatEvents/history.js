import { localUiError } from '../../i18n/uiMessages.js'

// Complete snapshots for one loaded chat. The Timeline page keeps its progressive feed.
import { compareNewestFirst, cursorOf } from '../timeline/eventTime.js'

/** The chat already shows its creation, turn flow, user/assistant messages, and compactions (its own divider). */
const HIDDEN_KINDS = new Set([
    'turn.started', 'turn.ended', 'session.created', 'user_message.sent', 'assistant_message.sent',
    'compaction.requested', 'compaction.completed',
])
/** The process start of a new session is part of its creation; a resume keeps its row. */
const isCreationStart = event => event.kind === 'process.started' && event.data?.cause === 'new'
/** The turn triggers whose message the chat already shows: a TwiCC notice, a message with attachments only. */
const TRIGGERS_SHOWN_AS_MESSAGES = new Set(['shell_notice', 'attachments_only'])
const isTriggerShownAsMessage = event => event.kind === 'turn_trigger.received' && TRIGGERS_SHOWN_AS_MESSAGES.has(event.data?.source)

export function createSessionEventHistoryState() {
    return { status: 'idle', snapshot: null, error: null }
}

export function createSessionEventHistory({ sessionId, fetchPage, state = createSessionEventHistoryState(), onSnapshot = () => {} }) {
    let started = false, disposed = false, hidden = false, active = true, generation = 0
    let full = true, force = false, latest = 0, cursor = 0
    let running = null, activeRequest = null
    // A refresh (socket reopened, chat shown again, Retry) asked while a run is in flight: if that run fails,
    // the failure predates the signal (typically a request sent while the network was down), so run again.
    let refreshedDuringRun = false
    const stopped = () => disposed || hidden || !active
    const selected = event => event.session_id === sessionId && !HIDDEN_KINDS.has(event.kind) && !isCreationStart(event)
        && !isTriggerShownAsMessage(event)

    async function request(before, afterId) {
        const requestedGeneration = generation
        activeRequest = new AbortController()
        try {
            const response = await fetchPage({ sessionId, before, afterId, signal: activeRequest.signal })
            if (stopped() || generation !== requestedGeneration) return null
            if (response.hidden_sessions?.includes(sessionId)) {
                hidden = true
                state.snapshot = null
                state.status = 'idle'
                state.error = null
                onSnapshot(null)
                return null
            }
            return response
        } catch (error) {
            if (stopped() || generation !== requestedGeneration) return null
            throw error
        } finally { activeRequest = null }
    }

    function merge(target, response) {
        for (const event of response.events) if (selected(event)) target.events.set(event.id, event)
        Object.assign(target.sessions, response.sessions)
    }

    function publish(target) {
        const previous = state.snapshot
        const known = new Map(previous?.events.map(event => [event.id, event]) ?? [])
        const events = [...target.events.values()].map(event => known.get(event.id) ?? event).sort((a, b) => compareNewestFirst(b, a))
        const sessions = {}
        for (const [id, value] of Object.entries(target.sessions)) {
            const old = previous?.sessions[id]
            sessions[id] = old && JSON.stringify(old) === JSON.stringify(value) ? old : value
        }
        const same = previous && events.length === previous.events.length
            && events.every((event, i) => event === previous.events[i])
            && Object.keys(sessions).length === Object.keys(previous.sessions).length
            && Object.entries(sessions).every(([id, session]) => previous.sessions[id] === session)
        if (!same) {
            state.snapshot = { events, sessions }
            onSnapshot(state.snapshot)
        }
        state.status = 'ready'
        state.error = null
    }

    async function loadComplete() {
        state.status = state.snapshot ? 'recovering' : 'loading'
        while (!stopped()) {
            const target = { events: new Map(), sessions: {} }
            let response = await request(null, null)
            if (!response) return
            const watermark = response.latest_id ?? 0
            merge(target, response)
            while (response.has_more) {
                const tail = response.events.at(-1)
                if (!tail) throw localUiError('session.events.errors.pagination')
                const before = cursorOf(tail)
                response = await request(before, null)
                if (!response) return
                const next = response.events.at(-1)
                if (response.has_more && (!next || cursorOf(next) === before || compareNewestFirst(next, tail) <= 0)) {
                    throw localUiError('session.events.errors.pagination')
                }
                merge(target, response)
            }
            response = await request(null, watermark)
            if (!response) return
            if (response.truncated || response.shown_sessions?.includes(sessionId)) continue
            merge(target, response)
            cursor = response.latest_id ?? watermark
            full = false
            publish(target)
            return
        }
    }

    async function loadLive() {
        force = false
        const response = await request(null, cursor)
        if (!response) return
        if (response.truncated || response.shown_sessions?.includes(sessionId)) {
            full = true
            return
        }
        const target = { events: new Map(state.snapshot?.events.map(event => [event.id, event]) ?? []), sessions: { ...state.snapshot?.sessions } }
        merge(target, response)
        cursor = response.latest_id ?? cursor
        publish(target)
    }

    function pump() {
        if (running || stopped() || !started || state.status === 'error') return
        running = Promise.resolve().then(async () => {
            try {
                for (;;) {
                    refreshedDuringRun = false
                    try {
                        while (!stopped() && (full || force || latest > cursor)) {
                            if (full) { force = false; await loadComplete() }
                            else await loadLive()
                        }
                        return
                    } catch (error) {
                        if (stopped()) return
                        // Each signal buys one more attempt: a second failure with no new signal is shown.
                        if (refreshedDuringRun) { force = true; continue }
                        state.status = 'error'
                        state.error = error
                        return
                    }
                }
            } finally { running = null }
        })
    }

    function refresh() {
        if (stopped()) return
        state.error = null
        if (state.status === 'error') state.status = state.snapshot ? 'recovering' : 'loading'
        force = true
        if (running) refreshedDuringRun = true
        pump()
    }
    return {
        state,
        start() { if (started || stopped()) return; started = true; state.status = 'loading'; pump() },
        notifyLatest(id) { latest = Math.max(latest, id); pump() },
        refresh,
        retry: refresh,
        setActive(value) {
            if (active === value || disposed || hidden) return
            active = value
            if (active) refresh()
            else { generation++; activeRequest?.abort() }
        },
        async idle() { while (running) await running },
        dispose() { disposed = true; activeRequest?.abort() },
    }
}
