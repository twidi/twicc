import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { createPinia, setActivePinia } from 'pinia'
import { reactive, ref, watch } from 'vue'
import { useSummariesStore } from './summaries.js'
import { useTimelineSpeechStore } from './timelineSpeech.js'
import { useTimelineFiltersStore } from './timelineFilters.js'
import { useTextToSpeechStore, _resetSpeechForTests } from './textToSpeech.js'
import { setSpeechPlayerFactory } from '../utils/speechPlayer.js'
import { setPcmStreamPlayerFactory } from '../utils/pcmStreamPlayer.js'
import { REFUSED } from '../utils/speechOutcome.js'
import { configureTelemetry, setTelemetryEpoch } from '../utils/telemetryClient.js'

const CLICK = Date.parse('2026-11-04T10:30:00.000000Z')
const fields = { model: 'tts', voice: 'voice', response_format: 'mp3', speed: null, instructions: '' }
const at = second => `2026-11-04T10:30:${String(second).padStart(2, '0')}.000000Z`
const message = (id, second = id, project = 'p', session = 's') => ({
    id, kind: 'assistant_message.sent', occurred_at: at(second), project_id: project,
    session_id: session, data: { text: `Message ${id}` },
})
const page = (events = [], extra = {}) => ({
    events, sessions: { s: { title: 'Session', project_id: 'p', hidden: false } },
    has_more: false, latest_id: Math.max(0, ...events.map(event => event.id)), ...extra,
})
const deferred = () => {
    let resolve, reject
    const promise = new Promise((yes, no) => { resolve = yes; reject = no })
    return { promise, resolve, reject }
}
class ListenerTarget extends EventTarget {
    listeners = new Set()
    addEventListener(type, listener, options) {
        this.listeners.add({ type, listener })
        super.addEventListener(type, listener, options)
    }
    removeEventListener(type, listener, options) {
        for (const entry of this.listeners) {
            if (entry.type === type && entry.listener === listener) this.listeners.delete(entry)
        }
        super.removeEventListener(type, listener, options)
    }
}
const json = body => new Response(JSON.stringify(body), { status: 200 })
async function settle() {
    for (let i = 0; i < 8; i++) await new Promise(resolve => setImmediate(resolve))
}
let cleanups = []
afterEach(async () => {
    for (const cleanup of cleanups.splice(0)) cleanup()
    await settle()
    _resetSpeechForTests()
})
function setup(finalOnly = false) {
    _resetSpeechForTests()
    setActivePinia(createPinia())
    let handlers, now = CLICK, primeCount = 0
    const player = {
        prime() { primeCount++ }, stop() {},
        playUrl(_url, callbacks) { handlers = callbacks },
        playBlob(_blob, callbacks) { handlers = callbacks },
    }
    setSpeechPlayerFactory(() => player)
    setPcmStreamPlayerFactory(() => ({ prime() {}, stop() {} }))
    const tts = useTextToSpeechStore()
    tts.applyConfig({ config: { active_id: 'voice', configs: [{ id: 'voice', ...fields, validated: fields }] }, key_present: true })
    const opens = [], requests = [], replies = [], errors = []
    tts._openSpeech = async body => { opens.push(body); return json({ audio_id: `audio-${opens.length}`, content_type: 'audio/mpeg' }) }
    tts._sendConfig = () => {}
    tts._fetchEnding = async () => json({ state: 'complete' })
    tts._releaseAudio = async () => {}
    const data = reactive({
        projectsLoaded: true, projects: { p: { name: 'Project' }, q: { name: 'Other' }, wt: { name: 'Worktree', worktree_of: 'p' } }, sessions: {},
        getProject(id) { return this.projects[id] },
        getSession(id) { return this.sessions[id] },
        getProjectScopeIds(id) { return this.projects[id] ? [id] : [] },
        getProjectDisplayName(id) { return this.projects[id]?.name ?? id },
        getProjectGroupName(id) { return this.getProjectDisplayName(id) },
        getMainRepoProjectId(id) { return this.projects[id]?.worktree_of || id },
    })
    const workspaces = reactive({
        workspaces: { w: { name: 'Workspace', ids: ['p'] } },
        getWorkspaceById(id) { return this.workspaces[id] },
        getAllProjectIds(id) { return this.workspaces[id]?.ids ?? [] },
    })
    const status = ref('OPEN'), target = new ListenerTarget(), store = useTimelineSpeechStore()
    target.document = new ListenerTarget()
    target.document.visibilityState = 'visible'
    const filters = useTimelineFiltersStore()
    const settings = reactive({ timelineSummaryEnabled: true, timelineSpeechFinalOnly: finalOnly, summaryModel: 'auto' })
    const finals = new Map(), finalRequests = [], finalReplies = []
    store._fetchFinalMessages = async params => {
        finalRequests.push(params)
        if (finalReplies.length) return finalReplies.shift()(params)
        return { items: params.endingIds.map(id => finals.get(id) ?? {
            ending_id: id, state: 'pending', occurred_at: at(10), message: null,
        }), sessions: page().sessions }
    }
    const peerFacts = new Map(), peerRequests = []
    store._fetchPeerSpeech = async ({ eventIds }) => {
        peerRequests.push(eventIds)
        return { items: eventIds.map(id => ({ event_id: id, peer_name: 'Alice', settled: false, request_event_id: null,
            session_hidden: false, ...peerFacts.get(id) })) }
    }
    const waitFacts = new Map(), waitRequests = []
    store._fetchWaitSpeech = async ({ eventIds }) => {
        waitRequests.push(eventIds)
        return { items: eventIds.map(id => ({ event_id: id, open: true, ...waitFacts.get(id) })) }
    }
    const stopFacts = new Map(), stopRequests = []
    store._fetchStopSpeech = async ({ eventIds }) => {
        stopRequests.push(eventIds)
        return { items: eventIds.map(id => ({ event_id: id, unhandled: true, ...stopFacts.get(id) })) }
    }
    const summaries = useSummariesStore(), summaryCalls = [], summaryStreams = new Map(), summaryDeletes = []
    let eligible = false
    const descriptor = id => ({ source_key: `event-${id}`, source_hash: `hash-${id}`, policy_key: settings.summaryModel,
        session_id: 's', eligible, saved: null })
    const acquisitions = new Map()
    summaries._fetch = async (url, options = {}) => {
        const body = options.body && JSON.parse(options.body)
        if (options.method === 'DELETE') { summaryDeletes.push(url); return new Response(null, { status: 204 }) }
        if (url.endsWith('resolve/')) return json({ sources: body.sources.map(source => descriptor(source.event_id)) })
        if (url === '/api/summaries/') {
            const id = body.source.event_id
            summaryCalls.push(id)
            if (acquisitions.has(id)) await acquisitions.get(id).promise
            return json({ id: `summary-${id}`, descriptor: descriptor(id), state: 'running' })
        }
        const id = Number(url.match(/summary-(\d+)/)[1])
        return new Response(new ReadableStream({ start(controller) { summaryStreams.set(id, controller) } }))
    }
    store._now = () => now
    store._fetchPage = params => {
        requests.push(params)
        const reply = replies.shift() ?? page()
        return typeof reply === 'function' ? reply(params) : Promise.resolve(reply)
    }
    const infos = []
    store._showInfo = message => infos.push(message)
    store._showError = error => errors.push(error)
    store.initialize({ dataStore: data, workspacesStore: workspaces, connectionStatus: status, eventTarget: target, settingsStore: settings })
    const emit = (name, latestId, finalizedEndingIds) => {
        const event = new Event(name)
        event.detail = { latestId, finalizedEndingIds }
        target.dispatchEvent(event)
    }
    cleanups.push(() => { store.dispose(); tts.stop(); store.$dispose(); tts.$dispose() })
    return {
        store, filters, tts, data, workspaces, status, target, opens, requests, replies, errors, emit,
        settings, summaries, summaryCalls, summaryDeletes, acquisitions, infos, finals, finalRequests, finalReplies,
        peerFacts, peerRequests, waitFacts, waitRequests, stopFacts, stopRequests,
        visibility(value) { target.document.visibilityState = value; target.document.dispatchEvent(new Event('visibilitychange')) },
        summariesEnabled() { eligible = true },
        async summary(id, state = 'complete', error = null) {
            summaryStreams.get(id).enqueue(new TextEncoder().encode(JSON.stringify({ revision: 1, state,
                text: `Summary ${id}`, error, saved_id: state === 'complete' ? id : null }) + '\n'))
            if (state !== 'running') summaryStreams.get(id).close()
            await settle()
        },
        now(value) { now = value }, get primes() { return primeCount },
        async enable(events = [], pageId = 'p', extra = {}) { replies.push(page(events, extra)); store.enable(pageId); await settle() },
        async live(events, extra = {}) { replies.push(page(events, extra)); emit('twicc:timeline-changed', Math.max(1, ...events.map(event => event.id), extra.latest_id ?? 0)); await settle() },
        async start() { handlers.onPlaying(); await settle() },
        async end() { handlers.onEnded(); await settle() },
        async refuse() { handlers.onError('refused'); await settle() },
    }
}

test('activation spans multiple pages without losing arrivals', async () => {
    const h = setup(), held = deferred()
    h.replies.push(page([message(6), message(5)], { has_more: true }), () => held.promise)
    h.store.enable('p')
    assert.equal(h.primes, 1)
    await settle()
    assert.equal(h.opens.length, 0)
    h.emit('twicc:timeline-changed', 8)
    h.replies.push(page([message(8)]), page([message(2), message(1)], { has_more: true }),
        page([message(0), { ...message(-1), occurred_at: '2026-11-04T10:29:59.999999Z' }], { has_more: true }))
    held.resolve(page([message(4), message(3)], { has_more: true }))
    await settle()
    assert.equal(h.opens[0].text, 'Message 1')
    assert.equal(h.store.pendingCount, 6)
    assert.equal(h.requests.length, 5)
    await h.live([message(9)])
    assert.equal(h.store.pendingCount, 7)
})

test('activation telemetry ignores reconnect, suspension, and resume', async () => {
    const sent = []
    configureTelemetry({ send: value => sent.push(value), enabled: () => true })
    setTelemetryEpoch('epoch')
    try {
        const h = setup()
        await h.enable([])
        h.status.value = 'CLOSED'; await settle()
        h.replies.push(page([]))
        h.status.value = 'OPEN'; await settle()
        h.visibility('hidden'); await settle()
        h.replies.push(page([]))
        h.visibility('visible'); await settle()
        h.store.resume(); await settle()
        assert.equal(sent.filter(item => item.metric === 'timeline_tts_activations').length, 1)
    } finally { configureTelemetry({}) }
})

test('one second late is accepted but more than five seconds late is rejected', async () => {
    const h = setup()
    await h.enable([message(40)])
    await h.start()
    await h.live([message(41, 39), message(42, 35), message(43, 34)])
    assert.equal(h.store.pendingCount, 2)
    await h.end()
    assert.equal(h.opens.at(-1).text, 'Message 42')
    await h.start()
    await h.end()
    assert.equal(h.opens.at(-1).text, 'Message 41')
    await h.start()
    await h.live([message(44, 34)])
    assert.equal(h.store.pendingCount, 0)
})

test('tolerance is applied at admission not at dequeue', async () => {
    const h = setup()
    await h.enable([message(40)])
    await h.start()
    await h.live([message(41, 39)])
    const manual = h.tts.play('Manual')
    await settle(); await h.start(); await manual
    h.now(CLICK + 3_600_000)
    await h.end()
    assert.equal(h.opens.at(-1).text, 'Message 41')
})

test('selected preparation is never reordered', async () => {
    const h = setup(), held = deferred()
    h.tts._openSpeech = body => { h.opens.push(body); return held.promise }
    await h.enable([message(40)])
    await h.live([message(41, 39)])
    assert.equal(h.opens.length, 1)
    assert.equal(h.opens[0].text, 'Message 40')
    assert.equal(h.store.pendingCount, 1)
    held.resolve(json({ audio_id: 'held', content_type: 'audio/mpeg' }))
    await settle()
    assert.equal(h.tts.status, 'loading')
})

test('display filters and navigation do not affect listening', async () => {
    const h = setup()
    await h.enable([], 'ws:w')
    assert.equal(h.store.activeLabel, 'Workspace')
    assert.deepEqual(h.requests[0], { projectIds: ['p'], query: { include_muted: '1', include_hidden_received: '1' },
        before: null, afterId: null })
    h.data.currentProjectId = 'q'
    h.data.filters = { session: 'other', kind: 'user_message.sent' }
    await h.live([message(1)])
    assert.equal(h.opens[0].text, 'Message 1')
    assert.equal(h.store.activePageId, 'ws:w')
})

test('muted session messages are skipped by default using feed metadata', async () => {
    const h = setup()
    await h.enable([message(1)], 'p', { sessions: { s: { title: 'Muted', mute_on_user_turn: true } } })
    assert.equal(h.opens.length, 0)
    assert.equal(h.store.pendingCount, 0)
})

test('muted inclusion follows the listening timeline and does not replay skipped messages', async () => {
    const h = setup()
    h.filters.setIncludeMuted('other', true)
    await h.enable([message(1)], 'p', { sessions: { s: { title: 'Muted', mute_on_user_turn: true } } })
    assert.equal(h.opens.length, 0)
    h.filters.setIncludeMuted('p', true)
    await settle()
    assert.equal(h.opens.length, 0, 'enabling inclusion does not replay skipped messages')
    h.data.currentProjectId = 'other'
    await h.live([message(2)], { sessions: { s: { title: 'Muted', mute_on_user_turn: true } } })
    assert.equal(h.opens[0].text, 'Message 2')
})

test('disabling muted inclusion purges its queue while keeping manual audio and other messages', async () => {
    const h = setup()
    h.filters.setIncludeMuted('p', true)
    const manual = h.tts.play('Manual')
    await settle(); await h.start(); await manual
    await h.enable([message(1), message(2, 2, 'p', 'other')], 'p', {
        sessions: { s: { title: 'Muted', mute_on_user_turn: true }, other: { title: 'Other', mute_on_user_turn: false } },
    })
    assert.equal(h.store.pendingCount, 2)
    h.filters.setIncludeMuted('p', false)
    assert.equal(h.store.pendingCount, 1)
    assert.equal(h.tts.status, 'playing')
    await h.end()
    assert.equal(h.opens.at(-1).text, 'Message 2')
})

test('muting a session removes queued messages without interrupting the current reading', async () => {
    const h = setup()
    await h.enable([message(1), message(2)])
    await h.start()
    h.data.sessions.s = { hidden: false, mute_on_user_turn: true }
    assert.equal(h.store.pendingCount, 0)
    assert.equal(h.tts.status, 'playing')
    await h.end()
    assert.equal(h.opens.length, 1)
    assert.equal(h.store.activePageId, 'p')
})

test('live mute metadata purges queued speech for sessions absent from the data store', async () => {
    const h = setup()
    const manual = h.tts.play('Manual')
    await settle(); await h.start(); await manual
    await h.enable([message(1)])
    await h.live([{ ...message(2), kind: 'muted.started', data: {} }], {
        sessions: { s: { title: 'Session', mute_on_user_turn: true } },
    })
    assert.equal(h.store.pendingCount, 0)
    await h.end()
    assert.equal(h.opens.length, 1)
})

test('muted inclusion does not block subsequent messages after unmute', async () => {
    const h = setup()
    await h.enable([message(1)], 'p', { sessions: { s: { title: 'Muted', mute_on_user_turn: true } } })
    await h.live([message(2)], { sessions: { s: { title: 'Session', mute_on_user_turn: false } } })
    assert.equal(h.opens.length, 1)
    assert.equal(h.opens[0].text, 'Message 2')
})

test('manual playback preempts only the current automatic message', async () => {
    const h = setup()
    await h.enable([message(3), message(2), message(1)])
    await h.start()
    const manual = h.tts.play('Manual')
    await settle()
    await h.start()
    await manual
    assert.equal(h.store.pendingCount, 2)
    assert.equal(h.opens.length, 2)
    await h.end()
    assert.equal(h.opens.at(-1).text, 'Message 2')
    await h.start()
    await h.end()
    assert.equal(h.opens.at(-1).text, 'Message 3')
})

test('a worktree is announced as its main project', async () => {
    const h = setup()
    const events = [message(1, 1, 'wt', 's'), message(2, 2, 'p', 't')]
    const sessions = { s: { title: 'Session' }, t: { title: 'Second' } }
    await h.enable(events, '__all__', { sessions })
    for (let i = 0; i < 2; i++) { await h.start(); await h.end() }
    assert.deepEqual(h.opens.map(body => body.announcement ?? ''), ['Project. Session.', 'Second.'])
})


test('context follows project and session identity', async () => {
    const h = setup()
    const events = [message(1), message(2), message(3, 3, 'p', 't'), message(4, 4, 'q', 't'), message(5, 5, 'p', 'u')]
    const sessions = { s: { title: 'Session' }, t: { title: 'Second' }, u: { title: 'Third' } }
    await h.enable(events, '__all__', { sessions })
    for (let i = 0; i < 4; i++) { await h.start(); await h.end() }
    assert.deepEqual(h.opens.map(body => body.announcement ?? ''), ['Project. Session.', '', 'Second.', 'Other.', 'Project. Third.'])
})

test('context is announced again after three minutes of silence', async t => {
    const h = setup()
    let now = CLICK
    t.mock.method(Date, 'now', () => now)
    await h.enable([message(1)])
    await h.start(); await h.end()
    now += 3 * 60 * 1000
    await h.live([message(2)])
    assert.equal(h.opens.at(-1).announcement ?? '', '')
    await h.start(); await h.end()
    now += 3 * 60 * 1000 + 1
    await h.live([message(3)])
    assert.equal(h.opens.at(-1).announcement, 'Project. Session.')
})

test('manual audio and failed automatic speech reset context', async () => {
    const h = setup()
    await h.enable([message(1)])
    await h.start(); await h.end()
    h.tts._openSpeech = async () => new Response('failed', { status: 500 })
    await h.tts.play('Failed manual')
    h.tts._openSpeech = async body => { h.opens.push(body); return json({ audio_id: 'next', content_type: 'audio/mpeg' }) }
    await h.live([message(2)])
    assert.equal(h.opens.at(-1).announcement ?? '', '')
    await h.start()
    const manual = h.tts.play('Manual')
    await settle(); await h.start(); await manual; await h.end()
    await h.live([message(3)])
    assert.equal(h.opens.at(-1).announcement, 'Project. Session.')
    await h.start(); await h.end()
    h.tts._openSpeech = async () => new Response('failed', { status: 500 })
    await h.live([message(4)])
    assert.equal(h.errors.length, 1)
    h.tts._openSpeech = async body => { h.opens.push(body); return json({ audio_id: 'next', content_type: 'audio/mpeg' }) }
    await h.live([message(5)])
    assert.equal(h.opens.at(-1).announcement, 'Project. Session.')
})

test('scope replacement and disable invalidate old continuations', async () => {
    const h = setup(), held = deferred()
    h.replies.push(() => held.promise)
    h.store.enable('p'); await settle()
    await h.enable([message(2, 2, 'q')], 'q')
    held.resolve(page([message(1)])); await settle()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 2'])
    const manual = h.tts.play('Manual'); await settle(); await h.start(); await manual
    h.store.disable()
    assert.equal(h.tts.status, 'playing')
    assert.equal(h.store.activePageId, null)
    assert.equal(h.store.pendingCount, 0)
    await h.end()
    assert.equal(h.opens.length, 2)
})

test('visibility backfill and joining projects do not replay history', async () => {
    const h = setup()
    await h.enable([], 'ws:w')
    h.now(CLICK + 20_000)
    h.replies.push(page([message(1, 1), message(2, 2, 'q'), message(3, 21, 'q', 'q-session')], { latest_id: 5 }))
    h.workspaces.workspaces.w.ids = ['p', 'q']; await settle()
    assert.equal(h.requests.at(-1).afterId, 0)
    assert.equal(h.opens[0].text, 'Message 1')
    assert.equal(h.store.pendingCount, 1)
    h.replies.push(page([], { latest_id: 7, shown_sessions: ['t'] }), page([message(6, 22, 'p', 't')]))
    h.emit('twicc:timeline-changed', 7); await settle()
    assert.equal(h.store.pendingCount, 1)
    h.data.sessions.s = { hidden: true }; await settle()
    await h.live([message(8, 23)], { hidden_sessions: ['s'] })
    assert.equal(h.store.pendingCount, 1)
})

test('membership changes during bootstrap retain the click boundary', async () => {
    const h = setup(), held = deferred()
    h.replies.push(page([message(6, 6)], { has_more: true }), () => held.promise)
    h.store.enable('ws:w'); await settle()
    h.now(CLICK + 20_000)
    h.replies.push(page([message(6, 6), message(5, 5)], { has_more: true }), page([message(1), message(2, 2, 'q'), message(7, 21, 'q'), message(0)]))
    h.workspaces.workspaces.w.ids = ['p', 'q']; await settle()
    assert.equal(h.requests[2].afterId, null)
    assert.equal(h.opens[0].text, 'Message 1')
    assert.equal(h.store.pendingCount, 3)
    held.resolve(page([message(4)])); await settle()
    assert.equal(h.store.pendingCount, 3)
})

test('shown-session barrier filters ordinary catch-up and bootstrap pages', async () => {
    const h = setup()
    const shown = { ...message(5, 5), kind: 'hidden.ended', data: {} }
    await h.enable([message(6), shown, message(4)])
    assert.equal(h.opens[0].text, 'Message 6')
    await h.live([message(7), message(3)], { latest_id: 8 })
    assert.equal(h.store.pendingCount, 1)
    h.store.disable()
    await h.enable([])
    await h.live([message(12, 12), { ...shown, id: 11 }, message(10, 10)], { latest_id: 12 })
    assert.equal(h.opens.at(-1).text, 'Message 12')
    assert.equal(h.store.pendingCount, 0)
})

test('first live message uses newly received session metadata', async () => {
    const h = setup()
    await h.enable([])
    await h.live([message(1, 1, 'p', 'new-session')], { sessions: { 'new-session': { title: 'Received title', hidden: false } } })
    assert.equal(h.opens[0].announcement, 'Project. Received title.')
})

test('scope replacement retains session titles for pending messages', async () => {
    const h = setup()
    const manual = h.tts.play('Manual')
    await settle(); await h.start(); await manual
    await h.enable([message(1)], 'ws:w')
    h.replies.push(page([], { sessions: {}, latest_id: 1 }))
    h.workspaces.workspaces.w.ids = ['p', 'q']; await settle()
    assert.equal(h.requests.at(-1).afterId, 1)
    assert.equal(h.store.pendingCount, 1)
    assert.equal(h.opens.length, 1)
    await h.end()
    assert.equal(h.opens.at(-1).text, 'Message 1')
    assert.equal(h.opens.at(-1).announcement, 'Project. Session.')
})

test('scope replacement uses the latest session title for pending messages', async () => {
    const h = setup()
    const manual = h.tts.play('Manual')
    await settle(); await h.start(); await manual
    await h.enable([message(1)], 'ws:w')
    h.replies.push(page([], { sessions: { s: { title: 'Updated title', project_id: 'p', hidden: false } }, latest_id: 1 }))
    h.workspaces.workspaces.w.ids = ['p', 'q']; await settle()
    assert.equal(h.store.pendingCount, 1)
    assert.equal(h.opens.length, 1)
    await h.end()
    assert.equal(h.opens.at(-1).text, 'Message 1')
    assert.equal(h.opens.at(-1).announcement, 'Project. Updated title.')
})

test('disconnect retains pending readings until successful catch-up', async () => {
    const h = setup(), held = deferred()
    await h.enable([message(2), message(1)])
    await h.start()
    h.status.value = 'CLOSED'; await h.end()
    assert.equal(h.opens.length, 1)
    h.replies.push(() => held.promise)
    h.status.value = 'OPEN'; h.emit('twicc:ws-reconnected'); await settle()
    assert.equal(h.opens.length, 1)
    held.reject(new Error('offline')); await settle()
    assert.equal(h.opens.length, 1)
    await h.live([message(3)])
    assert.equal(h.opens.at(-1).text, 'Message 2')
    assert.equal(h.store.pendingCount, 1)
})

test('bootstrap load failure retries on next invalidation', async () => {
    const h = setup()
    h.replies.push(() => Promise.reject(new Error('first failed')))
    h.store.enable('p'); await settle()
    h.replies.push(page([message(2)], { has_more: true }), () => Promise.reject(new Error('before failed')))
    h.emit('twicc:timeline-changed', 2); await settle()
    assert.equal(h.opens.length, 0)
    h.replies.push(page([message(1), message(0)]), page([], { latest_id: 3 }))
    h.emit('twicc:timeline-changed', 3); await settle()
    assert.equal(h.opens[0].text, 'Message 1')
    assert.equal(h.store.pendingCount, 1)
})

test('scope invalidation and availability loss disable listening', async () => {
    const h = setup()
    await h.enable([message(2), message(1)], 'ws:w')
    h.workspaces.workspaces.w.ids = []; await settle()
    assert.equal(h.store.activePageId, null)
    assert.equal(h.store.pendingCount, 0)
    assert.equal(h.requests.some(params => params.projectIds.length === 0), false)
    await h.enable([message(3)])
    h.tts.deactivateConfig(); await settle()
    assert.equal(h.store.activePageId, null)
})

test('stopping the current reading keeps listening and reads the next message', async () => {
    const h = setup()
    await h.enable([message(2), message(1)])
    await h.start()
    assert.equal(h.opens.at(-1).text, 'Message 1')
    h.tts.stop(); await settle()
    assert.equal(h.store.activePageId, 'p')
    assert.equal(h.opens.at(-1).text, 'Message 2')
    assert.equal(h.errors.length, 0)
})

for (const finalOnly of [false, true]) {
    test(`a turn trigger is never read automatically (final only ${finalOnly})`, async () => {
        const h = setup(finalOnly)
        await h.enable([])
        const trigger = (id, source) => ({ ...message(id), kind: 'turn_trigger.received', actor: 'system', data: { source, text: `Trigger ${id}` } })
        await h.live([trigger(3, 'cron'), trigger(2, 'background_task'), trigger(1, 'shell_notice')])
        assert.equal(h.store.pendingCount, 0)
        assert.equal(h.opens.length, 0)
        if (finalOnly) return
        // The listening still works: a message after the triggers is read.
        await h.live([message(4)])
        assert.equal(h.opens.at(-1).text, 'Message 4')
    })
}

test('stopping a manual reading keeps listening', async () => {
    const h = setup()
    await h.enable([message(4), message(3)])
    const manual = h.tts.play('Manual'); await settle(); await h.start(); await manual
    h.tts.stop(); await settle()
    assert.equal(h.store.activePageId, 'p')
    assert.equal(h.opens.at(-1).text, 'Message 4')
})

test('disabling or enabling another page stops the current reading and the listening', async () => {
    const h = setup()
    await h.enable([message(2), message(1)])
    await h.start()
    h.store.disable(); await settle()
    assert.equal(h.store.activePageId, null)
    assert.equal(h.tts.status, 'idle')
    assert.equal(h.opens.length, 1)
})

test('reload pagehide logout and disposal cannot restart speech', async () => {
    for (const operation of ['pagehide', 'disable', 'dispose']) {
        const h = setup(), held = deferred()
        h.replies.push(() => held.promise)
        h.store.enable('p'); await settle()
        if (operation === 'pagehide') h.target.dispatchEvent(new Event('pagehide'))
        else h.store[operation]()
        held.resolve(page([message(1)])); await settle()
        h.emit('twicc:timeline-changed', 20); h.emit('twicc:ws-reconnected'); await settle()
        assert.equal(h.store.activePageId, operation === 'pagehide' ? 'p' : null)
        if (operation === 'pagehide') assert.equal(h.store.suspended, true)
        assert.equal(h.opens.length, 0)
        assert.equal(h.requests.length, 1)
    }
})

test('browser playback refusal disables instead of draining the queue', async () => {
    const h = setup()
    h.tts._openSpeech = async () => new Response(JSON.stringify({ error: REFUSED }), { status: 500 })
    await h.enable([message(2), message(1)])
    assert.equal(h.store.activePageId, null)
    assert.equal(h.errors.length, 1)
})


test('a live request begun before reconnection cannot reopen the drain gate', async () => {
    const h = setup(), oldLive = deferred(), catchUp = deferred()
    await h.enable([message(2), message(1)])
    await h.start()
    h.replies.push(() => oldLive.promise)
    h.emit('twicc:timeline-changed', 3); await settle()
    h.status.value = 'CLOSED'; await h.end()
    h.replies.push(() => catchUp.promise)
    h.status.value = 'OPEN'; await settle()
    oldLive.resolve(page([message(3)])); await settle()
    assert.equal(h.opens.length, 1)
    catchUp.resolve(page([], { latest_id: 3 })); await settle()
    assert.equal(h.opens.at(-1).text, 'Message 2')
})

test('owned admission preserves a message when manual playback wins the final busy guard', async () => {
    const h = setup()
    let intercepted = false
    const unsubscribe = h.tts.$onAction(({ name, args }) => {
        if (name !== 'play' || !args[1]?.owner || intercepted) return
        intercepted = true
        void h.tts.play('Manual wins')
    })
    cleanups.push(unsubscribe)
    await h.enable([message(1)])
    assert.equal(h.opens.length, 1)
    assert.equal(h.opens[0].text, 'Manual wins')
    assert.equal(h.store.pendingCount, 1)
    await h.start(); await h.end()
    assert.equal(h.opens.at(-1).text, 'Message 1')
})

test('automatic ending holds selection while the player briefly reports idle', async () => {
    const h = setup(), ending = deferred()
    h.tts._fetchEnding = () => ending.promise
    await h.enable([message(2), message(1)])
    await h.start(); await h.end()
    assert.equal(h.tts.status, 'playing')
    assert.equal(h.opens.length, 1)
    const idleCounts = []
    cleanups.push(watch(() => h.tts.status, status => {
        if (status === 'idle') idleCounts.push(h.opens.length)
    }, { flush: 'sync' }))
    await h.live([message(3)])
    assert.equal(h.opens.length, 1)
    ending.resolve(json({ state: 'complete' })); await settle()
    assert.deepEqual(idleCounts, [1])
    assert.equal(h.opens.at(-1).text, 'Message 2')
})


test('initialization is idempotent and disposal removes all owned listeners', async () => {
    const h = setup()
    await h.enable([])
    assert.equal(h.target.listeners.size, 5)
    h.store.initialize({ dataStore: h.data, workspacesStore: h.workspaces, connectionStatus: h.status, eventTarget: h.target })
    assert.equal(h.target.listeners.size, 5)
    h.store.dispose()
    assert.equal(h.target.listeners.size, 0)
    h.status.value = 'CLOSED'; h.status.value = 'OPEN'
    h.store.enable('p'); await settle()
    assert.equal(h.store.activePageId, null)
    assert.equal(h.requests.length, 1)
})

test('completed empty bootstrap seeds replacement catch-up from zero', async () => {
    const h = setup()
    await h.enable([], 'ws:w', { latest_id: null })
    h.now(CLICK + 20_000)
    h.replies.push(params => Promise.resolve(params.afterId === 0
        ? page([message(3), message(2), message(1)])
        : page([message(3), message(2)], { has_more: true })))
    h.workspaces.workspaces.w.ids = ['p', 'q']; await settle()
    assert.equal(h.requests[1].afterId, 0)
    assert.equal(h.opens[0].text, 'Message 1')
    assert.equal(h.store.pendingCount, 2)
    assert.equal(h.requests.length, 2)
})

test('unfinished bootstrap replacement retains the reconnect catch-up obligation', async () => {
    const h = setup(), original = deferred(), catchUp = deferred(), before = deferred()
    cleanups.push(() => { original.resolve(page()); catchUp.resolve(page()); before.resolve(page()) })
    h.replies.push(() => original.promise)
    h.store.enable('ws:w'); await settle()
    h.status.value = 'CLOSED'; h.status.value = 'OPEN'
    const followUp = params => params.afterId === null ? before.promise : catchUp.promise
    h.replies.push(page([message(3)], { has_more: true }), followUp, followUp)
    h.workspaces.workspaces.w.ids = ['p', 'q']; await settle()
    assert.equal(h.store.activePageId, 'ws:w')
    assert.equal(h.opens.length, 0)
    assert.equal(h.requests.some(params => params.afterId === 3), true)
    original.resolve(page([message(2)]))
    before.resolve(page([message(1), message(0)])); await settle()
    assert.equal(h.opens.length, 0)
    catchUp.resolve(page([message(4)])); await settle()
    assert.equal(h.opens[0].text, 'Message 1')
    assert.equal(h.store.pendingCount, 2)
})


test('two speculative summaries prepare during playback without audio or order changes', async () => {
    const h = setup(); h.summariesEnabled()
    await h.enable([message(1)])
    assert.equal(h.tts.status, 'loading')
    assert.equal(h.opens[0].summary_id, 'summary-1')
    await h.start()
    await h.live([message(4), message(3), message(2)])
    assert.deepEqual(h.summaryCalls, [1, 2, 3])
    assert.equal(h.opens.length, 1)
    await h.summary(3)
    assert.deepEqual(h.summaryCalls, [1, 2, 3, 4])
    await h.summary(2)
    await h.end()
    assert.equal(h.opens[1].summary_id, 'summary-2')
    assert.equal(h.opens[1].announcement, undefined)
    await h.start(); await h.end()
    assert.equal(h.opens[2].summary_id, 'summary-3')
})

test('delayed summary acquisition reserves selected audio and manual speech keeps priority', async () => {
    const h = setup(), held = deferred(); h.summariesEnabled(); h.acquisitions.set(1, held)
    await h.enable([message(1), message(2)])
    assert.equal(h.tts.status, 'loading')
    assert.equal(h.tts.playback.source, 'summary')
    assert.equal(h.opens.length, 0)
    const manual = h.tts.play('Manual')
    await settle(); await h.start(); await manual
    held.resolve(); await settle()
    assert.deepEqual(h.opens.map(body => body.text), ['Manual'])
    await h.end()
    assert.equal(h.opens[1].summary_id, 'summary-2')
})

test('switch off releases speculative owners and keeps selected summary through completion', async () => {
    const h = setup(); h.summariesEnabled()
    await h.enable([message(1), message(2)])
    const selected = h.tts.playback.identity
    h.settings.timelineSummaryEnabled = false
    await settle()
    assert.deepEqual(h.tts.playback.identity, selected)
    assert.ok(h.summaryDeletes.includes('/api/summaries/summary-2/'))
    assert.ok(!h.summaryDeletes.includes('/api/summaries/summary-1/'))
    await h.start(); await h.end()
    assert.equal(h.opens[1].text, 'Message 2')
})

test('switch on and policy invalidation refresh pending descriptors at selection', async () => {
    const h = setup(); h.summariesEnabled(); h.settings.timelineSummaryEnabled = false
    await h.enable([message(1), message(2)])
    await h.start()
    h.settings.timelineSummaryEnabled = true
    await settle()
    assert.deepEqual(h.summaryCalls, [2])
    h.settings.summaryModel = 'luna'
    h.summaries.invalidate({ type: 'synced_settings_updated', settings: { summaryModel: 'luna' } })
    await settle()
    assert.equal(h.summaries.descriptorFor({ event_id: 2 }).policy_key, 'luna')
    await h.end()
    assert.equal(h.opens[1].summary_id, 'summary-2')
})

test('failed summary skips and reports without disabling a working voice or reading original', async () => {
    const h = setup(); h.summariesEnabled()
    await h.enable([message(1), message(2), message(3)])
    await h.start(); await h.summary(2, 'failed', 'Summary failed')
    await h.end()
    assert.equal(h.opens[1].summary_id, 'summary-3')
    assert.deepEqual(h.errors, ['Summary failed'])
    assert.equal(h.store.activePageId, 'p')
    assert.equal(h.tts.available, true)
    assert.ok(h.opens.every(body => body.text === undefined))
})

test('included mute keeps preparation and hide releases only the timeline owner', async () => {
    const h = setup(); h.summariesEnabled(); h.filters.setIncludeMuted('p', true)
    await h.enable([message(1), message(2)])
    await h.start()
    const joined = h.summaries.request({ event_id: 2 })
    await joined.ready
    h.data.sessions.s = { hidden: false, mute_on_user_turn: true }
    await settle()
    assert.equal(h.store.pendingCount, 1)
    assert.equal(h.summaryDeletes.length, 0)
    h.data.sessions.s.hidden = true
    await settle()
    assert.equal(h.store.pendingCount, 0)
    assert.equal(h.summaryDeletes.length, 0)
    h.store.disable()
    await h.summary(2)
    assert.equal(joined.entry.state, 'complete')
    joined.release()
})

test('stop or switch invalidates delayed handles before they can start obsolete audio', async () => {
    for (const switchScope of [false, true]) {
        const h = setup(), held = deferred(); h.summariesEnabled(); h.acquisitions.set(1, held)
        await h.enable([message(1), message(2)])
        if (switchScope) await h.enable([], 'q')
        else h.store.disable()
        held.resolve(); await settle()
        assert.equal(h.opens.length, 0)
        assert.ok(h.summaryDeletes.includes('/api/summaries/summary-1/'))
    }
})


test('manual summary reserves before acquisition independently of automatic switch', async () => {
    const h = setup(), held = deferred(); h.settings.timelineSummaryEnabled = false
    await h.enable([message(1), message(2)])
    await h.start()
    const manual = h.tts.playSummary(held.promise, { identity: { selectionId: 1, variant: 'summary' } })
    await settle()
    assert.equal(h.tts.status, 'loading')
    assert.equal(h.tts.playback.owner, null)
    await h.live([message(3)])
    assert.equal(h.opens.length, 1)
    held.resolve({ id: 'manual-summary' }); await settle()
    assert.equal(h.opens[1].summary_id, 'manual-summary')
    await h.start(); await manual; await h.end()
    assert.equal(h.opens[2].text, 'Message 2')
})

test('preparation does not lock the next date or advance the audible watermark', async () => {
    const h = setup(); h.summariesEnabled()
    const manual = h.tts.play('Manual'); await settle(); await h.start(); await manual
    await h.enable([message(40), message(41)])
    assert.deepEqual(h.summaryCalls, [40, 41])
    await h.live([message(2), message(3)], { latest_id: 42 })
    assert.equal(h.store.pendingCount, 4, 'speculation cannot reject earlier arrivals through a watermark')
    await h.end()
    assert.equal(h.opens[1].summary_id, 'summary-2', 'selected acquisition bypasses both speculative slots')
    assert.equal(h.opens[1].announcement, 'Project. Session.')
})

test('summary open failure skips and actual browser refusal still disables listening', async () => {
    const h = setup(); h.summariesEnabled()
    h.tts._openSpeech = async body => {
        h.opens.push(body)
        return body.summary_id === 'summary-1' ? new Response(JSON.stringify({ error: 'Summary unavailable' }), { status: 424 })
            : json({ audio_id: 'good', content_type: 'audio/mpeg' })
    }
    await h.enable([message(1), message(2)])
    assert.equal(h.opens[1].summary_id, 'summary-2')
    assert.equal(h.store.activePageId, 'p')
    assert.deepEqual(h.errors, ['Summary unavailable'])
    h.tts._fetchEnding = async () => json({ state: 'complete' })
    await h.refuse()
    assert.equal(h.store.activePageId, null)
    assert.equal(h.errors.at(-1), REFUSED)
})


test('failed handle acquisition reports its summary error and continues without an original', async () => {
    const h = setup(), held = deferred(); h.summariesEnabled(); h.acquisitions.set(1, held)
    await h.enable([message(1), message(2)])
    held.reject(new Error('Summary producer unavailable'))
    await settle()
    assert.deepEqual(h.errors, ['Summary producer unavailable'])
    assert.equal(h.opens.length, 1)
    assert.equal(h.opens[0].summary_id, 'summary-2')
    assert.equal(h.store.activePageId, 'p')
})

test('scope removal releases otherwise unowned preparation and never stops selected speech', async () => {
    const h = setup(); h.summariesEnabled()
    await h.enable([message(1), message(2, 2, 'q')], 'ws:w', {})
    // Add q to the current workspace, then admit a fresh q message.
    h.workspaces.workspaces.w.ids.push('q')
    await settle()
    await h.live([message(3, 3, 'q')])
    assert.ok(h.summaryCalls.includes(3))
    h.workspaces.workspaces.w.ids = ['p']
    await settle()
    assert.ok(h.summaryDeletes.includes('/api/summaries/summary-3/'))
    assert.equal(h.tts.playback.identity.sourceKey, 'event-1')
})

test('shared native policy fixtures preserve Web boundary and deterministic ordering', async () => {
    const { readFileSync } = await import('node:fs')
    const cases = JSON.parse(readFileSync(new URL('../../../tests/fixtures/native_tts_timeline_cases.json', import.meta.url)))
    for (const fixture of cases) {
        const h = setup()
        const events = fixture.events.map(item => ({ ...message(item.id), occurred_at:
            new Date(CLICK + item.second * 1000).toISOString().replace('Z', '000Z') }))
        await h.enable(events)
        const played = []
        for (let i = 0; i < fixture.expected.length; i++) {
            played.push(Number(h.opens.at(-1).text.replace('Message ', '')))
            await h.start(); await h.end()
        }
        assert.deepEqual(played, fixture.expected, fixture.name)
        h.store.disable()
    }
})


test('hidden page suspends owned audio and feed until explicit foreground resume', async () => {
    const h = setup()
    await h.enable([message(2), message(1)], 'ws:w')
    await h.start()
    h.visibility('hidden'); await settle()
    assert.equal(h.store.activePageId, 'ws:w')
    assert.equal(h.store.suspended, true)
    assert.equal(h.tts.status, 'idle')
    const requests = h.requests.length
    h.status.value = 'CLOSED'; h.status.value = 'OPEN'
    h.emit('twicc:timeline-changed', 4)
    h.store.resume(); await settle()
    assert.equal(h.requests.length, requests)
    h.visibility('visible'); await settle()
    assert.equal(h.opens.length, 1)
    h.replies.push(page([message(3), message(1)]))
    const primes = h.primes
    h.store.resume()
    assert.equal(h.primes, primes + 1)
    await settle()
    assert.equal(h.store.suspended, false)
    assert.equal(h.store.activePageId, 'ws:w')
    assert.equal(h.opens.at(-1).text, 'Message 2')
    await h.start(); await h.end()
    assert.equal(h.opens.at(-1).text, 'Message 3')
})

test('120-second network outage drops old pending and catch-up backlog at successful recovery', async () => {
    const h = setup(), reconnect = deferred()
    await h.enable([message(2), message(1)])
    await h.start()
    h.status.value = 'CLOSED'; await h.end()
    h.now(CLICK + 119_000)
    h.replies.push(() => reconnect.promise)
    h.status.value = 'OPEN'; await settle()
    h.now(CLICK + 120_000)
    reconnect.resolve(page([message(3)])); await settle()
    assert.equal(h.opens.length, 1)
    assert.equal(h.store.pendingCount, 0)
    assert.equal(h.infos.length, 1)
    await h.live([{ ...message(4), occurred_at: new Date(CLICK + 121_000).toISOString().replace('Z', '000Z') }])
    assert.equal(h.opens.at(-1).text, 'Message 4')
})

test('long visibility suspension skips backlog without needing a socket event', async () => {
    const h = setup()
    await h.enable([message(1)])
    await h.start()
    h.visibility('hidden')
    h.now(CLICK + 120_000)
    h.visibility('visible'); await settle()
    assert.equal(h.opens.length, 1)
    h.replies.push(page([message(2)]))
    h.store.resume(); await settle()
    assert.equal(h.store.pendingCount, 0)
    assert.equal(h.opens.length, 1)
    assert.equal(h.infos.length, 1)
})

test('suspension cancels delayed summary audio without stopping manual speech', async () => {
    const h = setup(), held = deferred(); h.summariesEnabled(); h.acquisitions.set(1, held)
    await h.enable([message(1)])
    h.visibility('hidden')
    held.resolve(); await settle()
    assert.equal(h.opens.length, 0)
    const manual = h.tts.play('Manual')
    await settle(); await h.start(); await manual
    h.target.dispatchEvent(new Event('pagehide')); await settle()
    assert.equal(h.tts.playback.owner, null)
    assert.equal(h.tts.status, 'playing')
    h.store.disable()
    h.visibility('visible'); h.store.resume(); await settle()
    assert.equal(h.store.activePageId, null)
    assert.equal(h.opens.length, 1)
})

test('long resume waits for successful recovery before dropping backlog and reporting it', async () => {
    const h = setup()
    await h.enable([message(2), message(1)])
    await h.start()
    h.visibility('hidden')
    h.now(CLICK + 120_000)
    h.visibility('visible')
    h.replies.push(() => Promise.reject(new Error('still offline')))
    h.store.resume(); await settle()
    assert.equal(h.infos.length, 0)
    assert.equal(h.opens.length, 1)
    h.now(CLICK + 150_000)
    await h.live([message(3)])
    assert.equal(h.infos.length, 1)
    assert.equal(h.store.pendingCount, 0)
    assert.equal(h.opens.length, 1)
})

test('new workspace members during suspension start at their admission time', async () => {
    const h = setup()
    await h.enable([], 'ws:w')
    h.visibility('hidden')
    h.now(CLICK + 10_000)
    h.workspaces.workspaces.w.ids = ['p', 'q']; await settle()
    h.visibility('visible')
    h.replies.push(page([message(2, 2, 'q'), message(3, 3, 'p')]))
    h.store.resume(); await settle()
    assert.equal(h.opens.length, 1)
    assert.equal(h.opens[0].text, 'Message 3')
    assert.equal(h.store.pendingCount, 0)
})

test('119999-millisecond outage catches up once in order without replaying started audio', async () => {
    const h = setup()
    await h.enable([message(2), message(1)])
    await h.start()
    h.status.value = 'CLOSED'; await h.end()
    h.now(CLICK + 119_999)
    h.replies.push(page([message(3), message(1)]))
    h.status.value = 'OPEN'; await settle()
    assert.equal(h.opens.at(-1).text, 'Message 2')
    await h.start(); await h.end()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1', 'Message 2', 'Message 3'])
    assert.equal(h.infos.length, 0)
})

test('failed reconnect and overlapping suspension retain the first interruption time', async () => {
    const h = setup()
    await h.enable([message(2), message(1)])
    await h.start()
    h.status.value = 'CLOSED'; await h.end()
    h.now(CLICK + 90_000)
    h.replies.push(() => Promise.reject(new Error('offline')))
    h.status.value = 'OPEN'; await settle()
    h.visibility('hidden')
    h.now(CLICK + 100_000)
    h.status.value = 'CLOSED'; h.status.value = 'OPEN'
    h.now(CLICK + 120_000)
    h.visibility('visible')
    h.replies.push(page([message(3)]))
    h.store.resume(); await settle()
    assert.equal(h.opens.length, 1)
    assert.equal(h.infos.length, 1)
    assert.equal(h.store.pendingCount, 0)
})

test('initially disconnected activation skips backlog after 120 seconds and keeps manual audio', async () => {
    const h = setup()
    h.status.value = 'CLOSED'
    await h.enable([message(1)])
    const manual = h.tts.play('Manual')
    await settle(); await h.start(); await manual
    h.now(CLICK + 120_000)
    h.replies.push(page([message(2)]))
    h.status.value = 'OPEN'; await settle()
    assert.equal(h.store.activePageId, 'p')
    assert.equal(h.infos.length, 1)
    assert.equal(h.tts.status, 'playing')
    assert.equal(h.tts.playback.owner, null)
    await h.end()
    assert.deepEqual(h.opens.map(body => body.text), ['Manual'])
})

test('suspension ignores stale feed responses and Stop prevents recovery feedback', async () => {
    const h = setup(), stale = deferred(), resumed = deferred()
    await h.enable([])
    h.replies.push(() => stale.promise)
    h.emit('twicc:timeline-changed', 2); await settle()
    h.visibility('hidden')
    h.now(CLICK + 120_000)
    h.visibility('visible')
    h.replies.push(() => resumed.promise)
    h.store.resume(); await settle()
    stale.resolve(page([message(1)])); await settle()
    assert.equal(h.opens.length, 0)
    h.store.disable()
    resumed.resolve(page([message(2)])); await settle()
    assert.equal(h.opens.length, 0)
    assert.equal(h.infos.length, 0)
    assert.equal(h.store.activePageId, null)
})


test('short truncated catch-up paginates missed messages and preserves listening without duplicates', async () => {
    const h = setup()
    await h.enable([message(2), message(1)])
    await h.start()
    h.status.value = 'CLOSED'; await h.end()
    h.now(CLICK + 30_000)
    h.replies.push(page([message(5)], { truncated: true, latest_id: 1000 }),
        page([message(5), message(4)], { has_more: true, latest_id: 1000 }),
        page([message(3), message(2), message(1), message(0)]))
    h.status.value = 'OPEN'; await settle()
    assert.equal(h.store.activePageId, 'p')
    assert.equal(h.opens.at(-1).text, 'Message 2')
    assert.ok(h.requests.some(request => request.before !== null))
    for (let i = 0; i < 3; i++) { await h.start(); await h.end() }
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1', 'Message 2', 'Message 3', 'Message 4', 'Message 5'])
    assert.equal(h.errors.length, 0)
    assert.equal(h.infos.length, 0)
})

const ending = (id, second = 10, project = 'p', session = 's') => ({
    id, kind: 'turn.ended', occurred_at: at(second), project_id: project, session_id: session,
    data: { final_message: { state: 'pending', storage_incarnation: 'source', history_epoch: 0 } },
})
const finalResult = (id, selected = message(1), second = 10, state = 'ready') => ({
    ending_id: id, state, occurred_at: state === 'unavailable' ? null : at(second),
    message: state === 'ready' ? selected : null,
})

for (const order of ['message first', 'ending first', 'already published YES', 'NO then forced final', 'Codex shell accepted']) {
    test(`final-only reads the exact saved selection once: ${order}`, async () => {
        const h = setup(true), selected = message(1)
        if (order === 'ending first' || order === 'Codex shell accepted') {
            await h.enable([ending(10)])
            assert.equal(h.opens.length, 0)
            h.finals.set(10, finalResult(10, selected))
            await h.live([selected])
            h.emit('twicc:timeline-changed', 10, [10]); await settle()
        } else {
            await h.enable([selected, message(2)])
            assert.equal(h.opens.length, 0)
            h.finals.set(10, finalResult(10, selected))
            await h.live([ending(10)])
        }
        assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
        h.emit('twicc:timeline-changed', 10, [10]); await settle()
        await h.start(); await h.end()
        assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
    })
}

test('final-only holds shell work and settles empty, legacy and unavailable endings without summaries', async () => {
    const h = setup(true); h.summariesEnabled()
    h.finals.set(11, finalResult(11, null, 11, 'none'))
    h.finals.set(12, finalResult(12, null, 12, 'unavailable'))
    h.finals.set(13, finalResult(13, { ...message(3), data: { text: '   ' } }, 13))
    await h.enable([message(1), ending(10), ending(11), ending(12), ending(13),
        { ...ending(14), data: {} }])
    assert.deepEqual(h.opens, [])
    assert.deepEqual(h.summaryCalls, [])
    const reads = h.finalRequests.length
    h.emit('twicc:timeline-changed', 14, [11, 12, 13, 14, 999]); await settle()
    assert.equal(h.finalRequests.length, reads)
})

test('final admission uses ending time, bypasses ordinary watermark and keeps summary message identity', async () => {
    const h = setup(true); h.summariesEnabled()
    h.finals.set(20, finalResult(20, message(2, 40, 'p', 'other'), 40))
    await h.enable([ending(10), ending(20, 40, 'p', 'other')])
    assert.deepEqual(h.summaryCalls, [2])
    await h.summary(2); await h.start()
    const old = { ...message(1), occurred_at: '2026-11-04T10:20:00.000000Z' }
    h.finals.set(10, finalResult(10, old, 10))
    h.settings.timelineSpeechFinalOnly = false
    h.emit('twicc:timeline-changed', 20, [10]); await settle()
    assert.deepEqual(h.summaryCalls, [2, 1])
    await h.end()
    assert.deepEqual(h.opens.map(body => body.summary_id), ['summary-2', 'summary-1'])
    await h.summary(1); await h.start(); await h.end()
    await h.live([message(3, 1)], { latest_id: 21 })
    assert.equal(h.opens.at(-1).summary_id, 'summary-3', 'final speech never advances the ordinary watermark')
})

test('final queue orders by ending time and ending ID without changing old message snapshots', async () => {
    const h = setup(true)
    const manual = h.tts.play('Manual'); await settle(); await h.start(); await manual
    h.finals.set(30, finalResult(30, message(1, 50), 20))
    h.finals.set(20, finalResult(20, message(2, 40), 10))
    h.finals.set(21, finalResult(21, message(3, 30), 10))
    await h.enable([ending(30, 20), ending(21), ending(20)])
    await h.end()
    for (let i = 0; i < 3; i++) { await h.start(); await h.end() }
    assert.deepEqual(h.opens.map(body => body.text), ['Manual', 'Message 2', 'Message 3', 'Message 1'])
})

for (const notify of [false, true]) {
    test(`queued final is discarded and its summary released after source replacement behind manual speech (signal ${notify})`, async () => {
        const h = setup(true); h.summariesEnabled()
        const manual = h.tts.play('Manual'); await settle(); await h.start(); await manual
        h.finals.set(10, finalResult(10))
        await h.enable([ending(10)])
        assert.equal(h.store.pendingCount, 1)
        h.finals.set(10, finalResult(10, null, 10, 'unavailable'))
        h.data.sessions.s = { hidden: false, storage_incarnation: 'replacement', history_epoch: 1 }
        await h.live([], { latest_id: 11 })
        if (notify) { h.emit('twicc:timeline-changed', 11, [10]); await settle() }
        await h.end()
        assert.deepEqual(h.opens.map(body => body.text), ['Manual'])
        assert.equal(h.store.pendingCount, 0)
        assert.ok(h.summaryDeletes.includes('/api/summaries/summary-1/'))
    })
}

for (const change of ['stop', 'manual', 'OFF', 'ON', 'summary OFF', 'hidden', 'scope']) {
    test(`final selection await preserves ownership and admission after ${change}`, async () => {
        const h = setup(true), held = deferred()
        if (change === 'summary OFF') h.summariesEnabled()
        const manual = h.tts.play('Manual'); await settle(); await h.start(); await manual
        h.finals.set(10, finalResult(10))
        await h.enable([ending(10)], 'ws:w')
        h.finalReplies.push(() => held.promise)
        await h.end()
        assert.deepEqual(h.opens.map(body => body.text), ['Manual'], 'exact proof must resolve before selection')
        if (change === 'stop') h.store.disable()
        if (change === 'manual') {
            const priority = h.tts.play('Priority'); await settle(); await h.start(); await priority
        }
        if (change === 'OFF') h.settings.timelineSpeechFinalOnly = false
        if (change === 'summary OFF') h.settings.timelineSummaryEnabled = false
        if (change === 'ON') {
            h.settings.timelineSpeechFinalOnly = false
            h.settings.timelineSpeechFinalOnly = true
        }
        if (change === 'hidden') h.data.sessions.s = { hidden: true }
        if (change === 'scope') h.workspaces.workspaces.w.ids = ['q']
        await settle()
        held.resolve({ items: [finalResult(10)], sessions: page().sessions }); await settle()
        if (change === 'manual') {
            assert.deepEqual(h.opens.map(body => body.text), ['Manual', 'Priority'])
            assert.equal(h.store.pendingCount, 1)
            await h.end()
            assert.deepEqual(h.opens.map(body => body.text), ['Manual', 'Priority', 'Message 1'])
        } else assert.deepEqual(h.opens.map(body => body.text),
            ['OFF', 'ON', 'summary OFF'].includes(change) ? ['Manual', 'Message 1'] : ['Manual'])
    })
}

test('switch on releases only unselected progress preparations and retains final obligations through switch off', async () => {
    const h = setup(); h.summariesEnabled()
    await h.enable([message(1), message(2)])
    const selected = h.tts.playback.identity
    h.settings.timelineSpeechFinalOnly = true; await settle()
    await h.live([ending(10)])
    assert.deepEqual(h.tts.playback.identity, selected)
    assert.ok(h.summaryDeletes.includes('/api/summaries/summary-2/'))
    assert.ok(!h.summaryDeletes.includes('/api/summaries/summary-1/'))
    h.settings.timelineSpeechFinalOnly = false
    h.finals.set(10, finalResult(10, { ...message(3), occurred_at: '2026-11-04T10:20:00.000000Z' }))
    h.emit('twicc:timeline-changed', 10, [10]); await settle()
    await h.summary(1); await h.start(); await h.end()
    assert.deepEqual(h.opens.map(body => body.summary_id), ['summary-1', 'summary-3'])
})

test('message selected in ordinary mode is not repeated when its final association arrives', async () => {
    const h = setup()
    await h.enable([message(1)])
    h.settings.timelineSpeechFinalOnly = true
    h.finals.set(10, finalResult(10))
    await h.live([ending(10)])
    await h.start(); await h.end()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
})

test('resolution signal during an in-flight pending read triggers one coalesced exact follow-up', async () => {
    const h = setup(true), held = deferred()
    h.finalReplies.push(() => held.promise)
    await h.enable([ending(10)])
    h.finals.set(10, finalResult(10))
    h.emit('twicc:timeline-changed', 10, [10])
    h.emit('twicc:timeline-changed', 10, [10, 999])
    held.resolve({ items: [finalResult(10, null, 10, 'pending')], sessions: {} }); await settle()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
    assert.deepEqual(h.finalRequests.map(request => request.endingIds), [[10], [10], [10]],
        'one coalesced resolution follow-up, then one exact selection validation')
})

test('read failure reports load error and reconnect retries the retained final obligation', async () => {
    const h = setup(true)
    h.finalReplies.push(() => Promise.reject(new Error('offline')))
    await h.enable([ending(10)])
    assert.equal(h.errors.length, 1)
    assert.deepEqual(h.opens, [])
    h.finals.set(10, finalResult(10))
    h.status.value = 'CLOSED'; h.replies.push(page()); h.status.value = 'OPEN'; await settle()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
})

test('reconnect refreshes pending finals without replay and unrelated signals do not resolve them', async () => {
    const h = setup(true)
    await h.enable([ending(10)])
    await h.live([message(2)])
    assert.equal(h.finalRequests.length, 1)
    h.finals.set(10, finalResult(10))
    h.replies.push(page())
    h.emit('twicc:ws-reconnected'); await settle()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
    await h.start(); await h.end()
    h.replies.push(page([ending(10)])); h.emit('twicc:ws-reconnected'); await settle()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
})

for (const invalidation of ['stop', 'scope departure', 'hidden', 'muted', 'source unavailable', 'long outage']) {
    test(`obsolete final cannot start after ${invalidation}`, async () => {
        const h = setup(true), held = deferred()
        h.finalReplies.push(() => held.promise)
        await h.enable([ending(10)], 'ws:w')
        if (invalidation === 'stop') h.store.disable()
        if (invalidation === 'scope departure') { h.workspaces.workspaces.w.ids = ['q']; await settle() }
        if (invalidation === 'hidden') { h.data.sessions.s = { hidden: true }; await settle() }
        if (invalidation === 'muted') { h.data.sessions.s = { mute_on_user_turn: true }; await settle() }
        if (invalidation === 'long outage') {
            h.status.value = 'CLOSED'; h.now(CLICK + 120_000)
            h.replies.push(page()); h.status.value = 'OPEN'; await settle()
        }
        held.resolve({ items: [finalResult(10, message(1), 10,
            invalidation === 'source unavailable' ? 'unavailable' : 'ready')], sessions: {} }); await settle()
        assert.deepEqual(h.opens, [])
        assert.deepEqual(h.summaryCalls, [])
    })
}

test('scope replacement invalidates stale reads and resume retries pending finals', async () => {
    const h = setup(true), held = deferred()
    h.finalReplies.push(() => held.promise)
    await h.enable([ending(10)], 'ws:w')
    h.workspaces.workspaces.w.ids = ['p', 'q']; await settle()
    held.resolve({ items: [finalResult(10, message(99))], sessions: {} }); await settle()
    assert.deepEqual(h.opens, [])
    h.visibility('hidden'); h.finals.set(10, finalResult(10))
    h.visibility('visible'); h.replies.push(page()); h.store.resume(); await settle()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
    assert.ok(h.finalRequests.every(request => request.includeMuted === false))
    assert.deepEqual(h.finalRequests.at(-1).projectIds, ['p', 'q'])
})

test('new eligible endings resolve in batches of at most 100', async () => {
    const h = setup(true)
    const endings = Array.from({ length: 205 }, (_, index) => ending(index + 1))
    h.finals.set(205, finalResult(205, message(500)))
    await h.enable(endings)
    assert.deepEqual(h.finalRequests.map(request => request.endingIds.length), [100, 100, 5, 1],
        'bounded admission batches, then one exact selection validation')
    assert.deepEqual(h.opens.map(body => body.text), ['Message 500'])
})

test('pending final survives OFF and a newer ordinary playback watermark', async () => {
    const h = setup(true)
    await h.enable([ending(10)])
    h.settings.timelineSpeechFinalOnly = false
    await h.live([message(20, 50)])
    await h.start()
    h.finals.set(10, finalResult(10, { ...message(1), occurred_at: '2026-11-04T10:20:00.000000Z' }))
    h.emit('twicc:timeline-changed', 20, [10]); await settle()
    await h.end()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 20', 'Message 1'])
})

test('final proof upgrades an unselected ordinary entry and survives a later ON toggle', async () => {
    const h = setup(true)
    const manual = h.tts.play('Manual'); await settle(); await h.start(); await manual
    await h.enable([ending(10)])
    h.settings.timelineSpeechFinalOnly = false
    await h.live([message(20, 50)])
    h.finals.set(10, finalResult(10, message(20, 50)))
    h.emit('twicc:timeline-changed', 20, [10]); await settle()
    h.settings.timelineSpeechFinalOnly = true; await settle()
    await h.end()
    assert.deepEqual(h.opens.map(body => body.text), ['Manual', 'Message 20'])
})

test('matching signal during a failed read still triggers its coalesced follow-up', async () => {
    const h = setup(true), held = deferred()
    h.finalReplies.push(() => held.promise)
    await h.enable([ending(10)])
    h.finals.set(10, finalResult(10))
    h.emit('twicc:timeline-changed', 10, [10]); await settle()
    held.reject(new Error('obsolete failure')); await settle()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
    assert.equal(h.errors.length, 1)
})

for (const flag of ['hidden', 'mute_on_user_turn']) {
    test(`pending final discarded on ${flag} cannot return after the flag clears`, async () => {
        const h = setup(true)
        await h.enable([ending(10)])
        h.data.sessions.s = { [flag]: true }; await settle()
        h.data.sessions.s[flag] = false; await settle()
        h.finals.set(10, finalResult(10))
        h.emit('twicc:timeline-changed', 10, [10]); await settle()
        assert.deepEqual(h.opens, [])
    })
}

for (const endingId of [10, 20]) {
    test(`session show cutoff uses ending ${endingId} instead of its older selected message`, async () => {
        const h = setup(true)
        const manual = h.tts.play('Manual'); await settle(); await h.start(); await manual
        h.finals.set(endingId, finalResult(endingId, message(1), endingId))
        await h.enable([{ ...ending(15, 15), kind: 'hidden.ended', data: {} }, ending(endingId, endingId)])
        await h.live([message(21)])
        await h.end()
        assert.deepEqual(h.opens.map(body => body.text), endingId === 20 ? ['Manual', 'Message 1'] : ['Manual'])
    })
}

test('missing preference defaults to final-only and OFF endings never replay on ON', async () => {
    const h = setup()
    delete h.settings.timelineSpeechFinalOnly
    await h.enable([message(1)])
    assert.deepEqual(h.opens, [])
    h.settings.timelineSpeechFinalOnly = false
    await h.live([ending(10)])
    h.settings.timelineSpeechFinalOnly = true
    h.finals.set(10, finalResult(10))
    h.emit('twicc:timeline-changed', 10, [10]); await settle()
    assert.deepEqual(h.opens, [])
    assert.deepEqual(h.finalRequests, [])
})

test('old ending cannot authorize speech even when its selected message has a new date', async () => {
    const h = setup(true)
    h.finals.set(10, finalResult(10, message(20), 0))
    await h.enable([ending(10, 0), message(20)])
    assert.deepEqual(h.opens, [])
    assert.deepEqual(h.finalRequests, [])
})

test('coalesced final read waits for successful reconnect when the socket closes during its pending response', async () => {
    const h = setup(true), held = deferred()
    h.finalReplies.push(() => held.promise)
    await h.enable([ending(10)])
    h.emit('twicc:timeline-changed', 10, [10]); await settle()
    h.status.value = 'CLOSED'
    held.resolve({ items: [finalResult(10, null, 10, 'pending')], sessions: {} }); await settle()
    assert.equal(h.finalRequests.length, 1)
    assert.deepEqual(h.opens, [])
    h.finals.set(10, finalResult(10))
    h.replies.push(page()); h.status.value = 'OPEN'; await settle()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
})

for (const outageMs of [119_999, 120_000]) {
    test(`late final response waits for ${outageMs}ms outage recovery before preparing summaries`, async () => {
        const h = setup(true), held = deferred(), refresh = deferred()
        h.summariesEnabled()
        h.finalReplies.push(() => held.promise)
        cleanups.push(() => { held.resolve({ items: [], sessions: {} }); refresh.resolve(page()) })
        await h.enable([ending(10)])
        h.status.value = 'CLOSED'
        h.now(CLICK + outageMs)
        h.replies.push(() => refresh.promise)
        h.status.value = 'OPEN'; await settle()
        h.finals.set(10, finalResult(10))
        held.resolve({ items: [finalResult(10)], sessions: {} }); await settle()
        assert.deepEqual(h.summaryCalls, [], 'catch-up must decide eligibility before summary preparation')
        assert.deepEqual(h.opens, [])
        refresh.resolve(page()); await settle()
        if (outageMs === 120_000) {
            assert.deepEqual(h.summaryCalls, [])
            assert.deepEqual(h.opens, [])
            assert.equal(h.infos.length, 1)
            assert.equal(h.finalRequests.length, 1)
        } else {
            assert.deepEqual(h.summaryCalls, [1])
            assert.deepEqual(h.opens.map(body => body.summary_id), ['summary-1'])
            assert.deepEqual(h.finalRequests.map(request => request.endingIds), [[10], [10], [10]])
            assert.equal(h.infos.length, 0)
        }
    })
}

test('final response from an old connection is revalidated when short catch-up finishes first', async () => {
    const h = setup(true), held = deferred()
    h.summariesEnabled()
    h.finalReplies.push(() => held.promise)
    await h.enable([ending(10)])
    h.status.value = 'CLOSED'; h.now(CLICK + 1_000)
    h.finals.set(10, finalResult(10, null, 10, 'unavailable'))
    h.replies.push(page()); h.status.value = 'OPEN'; await settle()
    held.resolve({ items: [finalResult(10)], sessions: {} }); await settle()
    assert.deepEqual(h.summaryCalls, [])
    assert.deepEqual(h.opens, [])
    assert.deepEqual(h.finalRequests.map(request => request.endingIds), [[10], [10]])
})

const compaction = (id, second = id, trigger = 'manual', project = 'p', session = 's') => ({
    id, kind: 'compaction.completed', occurred_at: at(second), project_id: project, session_id: session,
    data: { trigger, text: `Summary of compaction ${id}` },
})

test('a manual compaction reads a fixed notice without a summary; an automatic one stays silent', async () => {
    const h = setup(); h.summariesEnabled()
    await h.enable([compaction(1, 1, 'auto'), compaction(2)])
    assert.equal(h.opens.length, 1)
    assert.equal(h.opens[0].text, 'Compaction completed.')
    assert.equal(h.opens[0].announcement, 'Project. Session.')
    assert.deepEqual(h.summaryCalls, [])
})

test('a manual compaction is read in the final-message mode, in time order with final messages', async () => {
    const h = setup(true)
    h.finals.set(10, finalResult(10, message(1), 10))
    await h.enable([message(1), ending(10)])
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
    await h.start()
    await h.live([compaction(20, 20), { ...ending(21, 21), data: { final_message: { state: 'none' } } }])
    assert.equal(h.store.pendingCount, 1)
    await h.end()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1', 'Compaction completed.'])
    await h.start(); await h.end()
    assert.equal(h.store.pendingCount, 0)
})

test('a manual compaction notice is read once, even when the feed returns it again', async () => {
    const h = setup()
    await h.enable([compaction(3)])
    await h.start(); await h.end()
    await h.live([compaction(3)])
    assert.deepEqual(h.opens.map(body => body.text), ['Compaction completed.'])
})

// A peer row: a row without a project or session (an instance row) unless the options give them.
const peer = (id, kind, { second = id, actor = 'external', via = 'peer', reason = '', project = null, session = null,
    ...data } = {}) => ({
    id, kind, occurred_at: at(second), project_id: project, session_id: session, actor, via, reason, data,
})
const spoken = h => h.opens.map(body => [body.text, body.announcement ?? ''])
async function readAll(h, count) {
    for (let i = 0; i < count; i++) { await h.start(); await h.end() }
}

test('peer rows are read with their sentences in the ordinary mode', async () => {
    const h = setup()
    h.peerFacts.set(2, { peer_name: 'Bob' })
    await h.enable([
        peer(5, 'peer_request.received', { reconnect: true }),
        peer(4, 'peer_message.resolved', { status: 'done', direction: 'out', title: 'Status' }),
        peer(3, 'peer_message.sent', { actor: 'agent', via: 'mcp', direction: 'out', title: 'Report' }),
        peer(2, 'peer.accepted'),
        peer(1, 'peer_message.received'),
    ])
    assert.equal(h.store.pendingCount, 4)
    await readAll(h, 5)
    assert.deepEqual(h.opens.map(body => body.text), [
        'Alice sent you a message.', 'Bob accepted your pairing request.', 'The agent sent a message to Alice: Report.',
        'Alice handled your message: Status.', 'A reconnection request has arrived.',
    ])
    assert.equal(h.store.pendingCount, 0)
    assert.deepEqual(h.peerRequests, [[1], [2], [3], [4], [5]])
})

test('peer rows are read in the final-message mode, in time order with final messages', async () => {
    const h = setup(true)
    h.finals.set(10, finalResult(10, message(1), 10))
    await h.enable([message(1), ending(10)])
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
    await h.start()
    h.finals.set(22, finalResult(22, message(15, 15), 22))
    await h.live([peer(23, 'peer.broken', { reason: 'remote_credential_rejected' }), ending(22, 22),
        message(15, 15), peer(20, 'peer_message.received')])
    assert.equal(h.store.pendingCount, 3)
    await h.end()
    await readAll(h, 3)
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1', 'Alice sent you a message.', 'Message 15',
        'Alice no longer accepts your messages: the relationship is broken.'])
    assert.equal(h.store.pendingCount, 0)
})

test('peer rows the user authored are not read', async () => {
    const h = setup()
    const user = { actor: 'user', via: 'web' }
    await h.enable([
        peer(5, 'peer_message.received'),
        peer(4, 'peer_request.cancelled', { ...user, reason: 'withdrawn' }),
        peer(3, 'peer.accepted', user),
        peer(2, 'peer_message.failed', { ...user, direction: 'out', title: 'Mine' }),
        peer(1, 'peer_message.sent', { ...user, direction: 'out', title: 'Mine' }),
    ])
    await readAll(h, 1)
    assert.deepEqual(h.opens.map(body => body.text), ['Alice sent you a message.'])
    assert.equal(h.store.pendingCount, 0)
    assert.deepEqual(h.peerRequests, [[5]])
})

test('a settled pairing request is dropped when its sentence is built', async () => {
    const h = setup()
    h.peerFacts.set(1, { settled: true })
    await h.enable([peer(2, 'peer_request.verified'), peer(1, 'peer_request.received')])
    assert.deepEqual(h.peerRequests, [[1], [2]])
    assert.deepEqual(h.opens.map(body => body.text), ['The verification code was entered: you can accept the request.'])
    await readAll(h, 1)
    assert.equal(h.opens.length, 1)
    assert.equal(h.store.pendingCount, 0)
    h.peerFacts.set(3, { settled: true })
    await h.live([peer(3, 'peer_message.received')])
    assert.equal(h.opens.length, 1)
    assert.equal(h.store.pendingCount, 0)
})

test('a withdrawal is read only after its request', async () => {
    const h = setup()
    const withdrawal = id => peer(id, 'peer_request.cancelled', { reason: 'withdrawn' })
    h.peerFacts.set(2, { request_event_id: 1 })
    h.peerFacts.set(3, { request_event_id: 99 })
    h.peerFacts.set(4, { request_event_id: null })
    await h.enable([withdrawal(4), withdrawal(3), withdrawal(2), peer(1, 'peer_request.received', { reconnect: true })])
    await readAll(h, 2)
    assert.deepEqual(h.opens.map(body => body.text), ['A reconnection request has arrived.',
        'The reconnection request was withdrawn.'])
    assert.equal(h.store.pendingCount, 0)
    assert.deepEqual(h.peerRequests, [[1], [2], [3], [4]])
})

test('rows without a session start with the introduction once per context', async t => {
    const h = setup()
    let now = CLICK
    t.mock.method(Date, 'now', () => now)
    await h.enable([
        message(7, 7, 'p', 's'),
        peer(6, 'peer_message.received', { project: 'q' }),
        peer(5, 'peer.broken', { reason: 'remote_credential_rejected' }),
        peer(4, 'peer_message.received', { project: 'p' }),
        message(3, 3, 'p', 's'),
        peer(2, 'peer_request.verified'),
        peer(1, 'peer_request.received'),
    ], '__all__')
    await readAll(h, 7)
    assert.deepEqual(h.opens.map(body => body.announcement ?? ''), ['Peer messaging.', '', 'Project. Session.',
        'Peer messaging.', 'Peer messaging.', 'Other. Peer messaging.', 'Project. Session.'])
    await h.live([peer(8, 'peer_request.received')])
    await readAll(h, 1)
    await h.live([peer(9, 'peer_request.received')])
    await readAll(h, 1)
    now += 3 * 60 * 1000 + 1
    await h.live([peer(10, 'peer_request.received')])
    assert.deepEqual(h.opens.slice(7).map(body => body.announcement ?? ''), ['Peer messaging.', '', 'Peer messaging.'])
})

test('a received message of a hidden session is read and the session is not named', async () => {
    const h = setup()
    h.peerFacts.set(3, { session_hidden: true })
    const sessions = { s: { title: 'Session' }, t: { title: 'Other session' } }
    await h.enable([message(1, 1, 'p', 't')], 'p', { sessions })
    await h.start()
    await h.live([peer(3, 'peer_message.received', { project: 'p', session: 's' }), message(2, 2, 'p', 's')], { sessions })
    assert.equal(h.store.pendingCount, 2)
    // The session is hidden: the range names it, and its received message stays pending.
    await h.live([], { latest_id: 4, hidden_sessions: ['s'], sessions: { s: { title: 'Session', hidden: true } } })
    assert.equal(h.store.pendingCount, 1)
    h.data.sessions.s = { hidden: true }
    await settle()
    assert.equal(h.store.pendingCount, 1)
    await h.end()
    // The speech feed carries it later too: a row of a hidden session in a body is read.
    h.peerFacts.set(5, { session_hidden: true })
    await h.start()
    await h.live([peer(5, 'peer_message.received', { project: 'p', session: 's' }), message(6, 6, 'p', 's')],
        { sessions: { s: { title: 'Session', hidden: true } } })
    assert.equal(h.store.pendingCount, 1)
    await h.end()
    await readAll(h, 1)
    assert.deepEqual(spoken(h), [['Message 1', 'Project. Other session.'], ['Alice sent you a message.', 'Peer messaging.'],
        ['Alice sent you a message.', '']])
    assert.equal(h.store.pendingCount, 0)
})

test('a received message of a muted session is read with the usual announcement', async () => {
    const h = setup()
    const sessions = { s: { title: 'Muted', mute_on_user_turn: true } }
    await h.enable([message(2, 2, 'p', 's'), peer(1, 'peer_message.received', { project: 'p', session: 's' })], 'p',
        { sessions })
    assert.equal(h.store.pendingCount, 0)
    await h.start()
    await h.live([message(4, 4, 'p', 's'), peer(3, 'peer_message.received', { project: 'p', session: 's' })], { sessions })
    assert.equal(h.store.pendingCount, 1)
    h.data.sessions.s = { mute_on_user_turn: true }
    await settle()
    assert.equal(h.store.pendingCount, 1)
    await h.end()
    await readAll(h, 1)
    assert.deepEqual(spoken(h), [['Alice sent you a message.', 'Project. Muted.'], ['Alice sent you a message.', '']])
})

test('a received message of a session hidden then shown is read', async () => {
    const h = setup()
    const shown = id => ({ id, kind: 'hidden.ended', occurred_at: at(id), project_id: 'p', session_id: 's', data: {} })
    const sessions = { s: { title: 'Session' }, t: { title: 'Other session' } }
    // The received row, then a hidden.ended row of its session with a larger id, in the same body.
    await h.enable([shown(5), message(4, 4, 'p', 's'), peer(3, 'peer_message.received', { project: 'p', session: 's' }),
        message(1, 1, 'p', 't')], 'p', { sessions })
    await readAll(h, 2)
    assert.equal(h.store.pendingCount, 0)
    // The received row, pending, then a hidden.ended row of its session in a later live body.
    await h.live([message(6, 6, 'p', 't')], { sessions })
    await h.start()
    await h.live([message(8, 8, 'p', 's'), peer(7, 'peer_message.received', { project: 'p', session: 's' })], { sessions })
    assert.equal(h.store.pendingCount, 2)
    await h.live([shown(9)], { sessions })
    assert.equal(h.store.pendingCount, 1)
    await h.end()
    await readAll(h, 1)
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1', 'Alice sent you a message.', 'Message 6',
        'Alice sent you a message.'])
    assert.equal(h.store.pendingCount, 0)
})

test('peer rows never request a summary', async () => {
    for (const finalOnly of [false, true]) {
        const h = setup(finalOnly); h.summariesEnabled()
        await h.enable([peer(2, 'peer_message.received', { project: 'p', session: 's' }), peer(1, 'peer_request.received')])
        await readAll(h, 2)
        assert.deepEqual(h.opens.map(body => [body.text, body.summary_id]), [
            ['A new pairing request has arrived.', undefined], ['Alice sent you a message.', undefined]])
        assert.deepEqual(h.summaryCalls, [])
        h.store.dispose()
    }
})

test('a peer row in a worktree announces the main project, then the introduction', async () => {
    const h = setup()
    await h.enable([message(2, 2, 'wt', 's'), peer(1, 'peer_message.received', { project: 'wt' })], 'wt')
    await readAll(h, 2)
    assert.deepEqual(spoken(h), [['Alice sent you a message.', 'Project. Peer messaging.'], ['Message 2', 'Session.']])
})

test('the current local name and our title are read; a received title never is', async () => {
    const h = setup()
    h.peerFacts.set(4, { peer_name: '' })
    await h.enable([
        peer(4, 'peer_message.received', { title: 'Their title' }),
        peer(3, 'peer_message.resolved', { status: 'refused', direction: 'out', title: 'Sent title' }),
        peer(2, 'peer_message.failed', { actor: 'agent', via: 'mcp', direction: 'out', title: 'Out title' }),
        peer(1, 'peer_message.received', { title: 'Re: Our title', reply_to_ours: true, reply_to_title: 'Our title',
            remote_display_name: 'Claimed' }),
    ])
    await h.start()
    // The name is read when the sentence is built: a rename before the row's turn is heard.
    h.peerFacts.set(2, { peer_name: 'Renamed' })
    await h.end()
    await readAll(h, 3)
    assert.deepEqual(h.opens.map(body => body.text), [
        'Alice replied to your message: Our title.', 'A message to Renamed could not be sent: Out title.',
        'Alice refused your message: Sent title.', 'A peer sent you a message.',
    ])
})

test('a name that looks like catalog syntax is spoken literally', async () => {
    const h = setup()
    h.peerFacts.set(1, { peer_name: '{title}' })
    h.peerFacts.set(2, { peer_name: '@:x | {peer}' })
    await h.enable([peer(2, 'peer_message.received'), peer(1, 'peer_message.received')])
    await readAll(h, 2)
    assert.deepEqual(h.opens.map(body => body.text), ['{title} sent you a message.', '@:x | {peer} sent you a message.'])
})

test('a failed peer fact read reports the error and keeps the row', async () => {
    const h = setup()
    const fetchFacts = h.store._fetchPeerSpeech
    h.store._fetchPeerSpeech = async () => { throw new Error('500') }
    await h.enable([peer(1, 'peer_message.received')])
    assert.deepEqual(h.errors, ['Some messages could not be loaded. Turn timeline reading on again.'])
    assert.equal(h.opens.length, 0)
    assert.equal(h.store.pendingCount, 1)
    h.store._fetchPeerSpeech = fetchFacts
    await h.live([message(2)])
    await readAll(h, 2)
    assert.deepEqual(h.opens.map(body => body.text), ['Alice sent you a message.', 'Message 2'])
})

test('a persistent peer fact read failure reports the error once and reads the row once the read succeeds', async () => {
    const h = setup()
    const fetchFacts = h.store._fetchPeerSpeech
    let failures = 0
    h.store._fetchPeerSpeech = async () => { failures++; throw new Error('500') }
    await h.enable([peer(1, 'peer_message.received')])
    // Each live body retries the read while it fails.
    await h.live([message(2)])
    await h.live([message(3)])
    assert.ok(failures >= 3, `${failures} reads`)
    assert.equal(h.errors.length, 1)
    assert.equal(h.opens.length, 0)
    assert.equal(h.store.pendingCount, 3)
    h.store._fetchPeerSpeech = fetchFacts
    await h.live([message(4)])
    await readAll(h, 4)
    assert.deepEqual(h.opens.map(body => body.text), ['Alice sent you a message.', 'Message 2', 'Message 3', 'Message 4'])
    assert.equal(h.errors.length, 1)
})

// A started wait: a question of the session `s` of the project `p` unless the options say otherwise.
const wait = (id, { second = id, session = 's', project = 'p', ...data } = {}) => ({
    id, kind: 'awaiting_input.started', occurred_at: at(second), project_id: project, session_id: session,
    actor: 'agent', data: { request_type: 'ask_user_question', tool_name: 'AskUserQuestion', ...data },
})
const QUESTION = 'A question is waiting for you.'
// A stop: a `turn.ended` row of the session `s` of the project `p` with a `stop_error`, `limit` unless the options say
// otherwise.
const stop = (id, { second = id, session = 's', project = 'p', stopError = 'limit' } = {}) => ({
    id, kind: 'turn.ended', occurred_at: at(second), project_id: project, session_id: session,
    actor: 'agent', data: { stop_error: stopError },
})
const turnStart = (id, { second = id, session = 's', project = 'p' } = {}) => ({
    id, kind: 'turn.started', occurred_at: at(second), project_id: project, session_id: session, actor: 'agent', data: {},
})
const LIMIT = 'The session stopped: a usage limit is reached.'

test('waits are read with their sentences in the ordinary mode', async () => {
    const h = setup()
    await h.enable([
        wait(3, { request_type: 'tool_approval', tool_name: 'mcp__x__y' }),
        wait(2, { request_type: 'tool_approval', tool_name: 'Bash' }),
        wait(1),
    ])
    await readAll(h, 3)
    assert.deepEqual(h.opens.map(body => body.text), [QUESTION, 'A shell command is waiting for your approval.',
        'An MCP tool is waiting for your approval.'])
    assert.equal(h.opens[0].announcement, 'Project. Session.')
    assert.equal(h.store.pendingCount, 0)
    assert.deepEqual(h.waitRequests, [[1], [2], [3]])
})

test('waits are read in the final-message mode, in time order with final messages', async () => {
    const h = setup(true)
    h.finals.set(10, finalResult(10, message(1), 10))
    await h.enable([message(1), ending(10)])
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
    await h.start()
    h.finals.set(22, finalResult(22, message(15, 15), 22))
    await h.live([wait(23), ending(22, 22), message(15, 15),
        wait(20, { request_type: 'tool_approval', tool_name: 'Edit' })])
    assert.equal(h.store.pendingCount, 3)
    await h.end()
    await readAll(h, 3)
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1', 'A file change is waiting for your approval.',
        'Message 15', QUESTION])
    assert.equal(h.store.pendingCount, 0)
})

test('an armed wait and a hybrid terminal wait are not read', async () => {
    const h = setup()
    await h.enable([wait(2, { request_type: 'hybrid_terminal' }), wait(1, { auto_deny_armed: true })])
    assert.equal(h.store.pendingCount, 0)
    assert.equal(h.opens.length, 0)
    assert.deepEqual(h.waitRequests, [])
})

test('a wait answered before its selection is dropped without being consumed', async () => {
    const h = setup()
    h.waitFacts.set(2, { open: false })
    await h.enable([wait(2), message(1)])
    await readAll(h, 1)
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
    assert.equal(h.store.pendingCount, 0)
    assert.deepEqual(h.waitRequests, [[2]])
    // The feed returns the row again: it is not admitted again.
    const fetched = h.requests.length
    await h.live([wait(2)], { latest_id: 3 })
    assert.equal(h.requests.length, fetched + 1)
    assert.deepEqual(h.waitRequests, [[2]])
    assert.equal(h.opens.length, 1)
    assert.equal(h.store.pendingCount, 0)
    await h.live([wait(3)], { latest_id: 4 })
    await readAll(h, 1)
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1', QUESTION])
    assert.deepEqual(h.waitRequests, [[2], [3]])
})

test('a wait of a muted session is read only when muted sessions are included; a hidden one never', async () => {
    const h = setup()
    const sessions = { s: { title: 'Muted', mute_on_user_turn: true }, t: { title: 'Hidden', hidden: true } }
    h.data.sessions.t = { hidden: true }
    await h.enable([wait(2, { session: 't' }), wait(1)], 'p', { sessions })
    assert.equal(h.store.pendingCount, 0)
    assert.equal(h.opens.length, 0)
    h.filters.setIncludeMuted('p', true)
    await settle()
    assert.equal(h.opens.length, 0, 'enabling inclusion does not replay skipped waits')
    await h.live([wait(4, { session: 't' }), wait(3)], { sessions })
    await readAll(h, 1)
    assert.deepEqual(spoken(h), [[QUESTION, 'Project. Muted.']])
    assert.equal(h.store.pendingCount, 0)
    assert.deepEqual(h.waitRequests, [[3]])
})

test('a wait at or before the shown cutoff is not read', async () => {
    const h = setup()
    const shown = id => ({ id, kind: 'hidden.ended', occurred_at: at(id), project_id: 'p', session_id: 's', data: {} })
    const sessions = { s: { title: 'Session' }, t: { title: 'Other session' } }
    // The wait, then a hidden.ended row of its session with a larger id, in the same body.
    await h.enable([shown(5), wait(4), message(1, 1, 'p', 't')], 'p', { sessions })
    await readAll(h, 1)
    assert.equal(h.store.pendingCount, 0)
    // The wait, pending, then a hidden.ended row of its session in a later live body.
    await h.live([message(6, 6, 'p', 't')], { sessions })
    await h.start()
    await h.live([message(8, 8, 'p', 's'), wait(7)], { sessions })
    assert.equal(h.store.pendingCount, 2)
    await h.live([shown(9)], { sessions })
    assert.equal(h.store.pendingCount, 0)
    await h.end()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1', 'Message 6'])
    assert.deepEqual(h.waitRequests, [])
})

test('a wait already open when listening starts is not read', async () => {
    const h = setup()
    await h.enable([{ ...wait(1), occurred_at: '2026-11-04T10:29:55.000000Z' }])
    assert.equal(h.opens.length, 0)
    assert.equal(h.store.pendingCount, 0)
    assert.deepEqual(h.waitRequests, [])
})

test('a wait opened during a 120-second outage is not read', async () => {
    const h = setup(), reconnect = deferred()
    await h.enable([message(2), message(1)])
    await h.start()
    h.status.value = 'CLOSED'; await h.end()
    h.now(CLICK + 119_000)
    h.replies.push(() => reconnect.promise)
    h.status.value = 'OPEN'; await settle()
    h.now(CLICK + 120_000)
    reconnect.resolve(page([wait(3)])); await settle()
    assert.equal(h.opens.length, 1)
    assert.equal(h.store.pendingCount, 0)
    assert.equal(h.infos.length, 1)
    assert.deepEqual(h.waitRequests, [])
    await h.live([{ ...wait(4), occurred_at: new Date(CLICK + 121_000).toISOString().replace('Z', '000Z') }])
    assert.equal(h.opens.at(-1).text, QUESTION)
})

test('a started wait reading is not interrupted when its wait ends', async () => {
    const h = setup()
    await h.enable([wait(5)])
    await h.start()
    await h.live([{ ...wait(5), id: 6, kind: 'awaiting_input.ended' }])
    assert.equal(h.tts.status, 'playing')
    await h.end()
    assert.equal(h.opens.length, 1)
    assert.deepEqual(h.errors, [])
    assert.equal(h.store.pendingCount, 0)
})

test('waits never request a summary', async () => {
    for (const finalOnly of [false, true]) {
        const h = setup(finalOnly); h.summariesEnabled()
        await h.enable([wait(2, { request_type: 'tool_approval', tool_name: 'WebFetch' }), wait(1)])
        await readAll(h, 2)
        assert.deepEqual(h.opens.map(body => [body.text, body.summary_id]), [
            [QUESTION, undefined], ['Web access is waiting for your approval.', undefined]])
        assert.deepEqual(h.summaryCalls, [])
        h.store.dispose()
    }
})

test('a wait reading does not move the watermark', async () => {
    const h = setup()
    await h.enable([wait(40)])
    await readAll(h, 1)
    await h.live([message(30, 30)], { latest_id: 41 })
    assert.deepEqual(h.opens.map(body => body.text), [QUESTION, 'Message 30'])
})

test('a failed wait state read reports the error once and keeps the row', async () => {
    const h = setup()
    const fetchWaits = h.store._fetchWaitSpeech
    let failures = 0
    h.store._fetchWaitSpeech = async () => { failures++; throw new Error('500') }
    await h.enable([wait(1)])
    assert.deepEqual(h.errors, ['Some messages could not be loaded. Turn timeline reading on again.'])
    assert.equal(h.opens.length, 0)
    assert.equal(h.store.pendingCount, 1)
    // Each live body retries the read while it fails.
    await h.live([message(2)])
    await h.live([message(3)])
    // Each drain trigger retries the read, one read at a time: one at the bootstrap page, two per live body here.
    assert.equal(failures, 5)
    assert.equal(h.errors.length, 1)
    assert.equal(h.opens.length, 0)
    assert.equal(h.store.pendingCount, 3)
    h.store._fetchWaitSpeech = fetchWaits
    await h.live([message(4)])
    await readAll(h, 4)
    assert.deepEqual(h.opens.map(body => body.text), [QUESTION, 'Message 2', 'Message 3', 'Message 4'])
    assert.equal(h.errors.length, 1)
})

test('stops are read with their sentences in the ordinary mode', async () => {
    const h = setup()
    await h.enable([stop(3, { stopError: 'future' }), stop(2, { stopError: 'auth' }), stop(1)])
    await readAll(h, 3)
    assert.deepEqual(h.opens.map(body => body.text), [LIMIT, 'The session stopped: you need to log in again.',
        'The session stopped on a provider error.'])
    assert.equal(h.opens[0].announcement, 'Project. Session.')
    assert.equal(h.store.pendingCount, 0)
    assert.deepEqual(h.stopRequests, [[1], [2], [3]])
    assert.deepEqual(h.waitRequests, [])
})

test('stops are read in the final-message mode, in time order with final messages', async () => {
    const h = setup(true)
    h.finals.set(10, finalResult(10, message(1), 10))
    await h.enable([message(1), ending(10)])
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
    await h.start()
    h.finals.set(22, finalResult(22, message(15, 15), 22))
    await h.live([stop(23), ending(22, 22), message(15, 15), stop(20, { stopError: 'context' })])
    assert.equal(h.store.pendingCount, 3)
    await h.end()
    await readAll(h, 3)
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1', 'The session stopped: the conversation is too long.',
        'Message 15', LIMIT])
    assert.equal(h.store.pendingCount, 0)
})

test('a turn end without a stop error and a process end are not read', async () => {
    const h = setup()
    await h.enable([
        { id: 3, kind: 'process.ended', occurred_at: at(3), project_id: 'p', session_id: 's', actor: 'agent',
            data: { reason: 'error', error: 'boom' } },
        { ...stop(2), data: { stop_error: '' } },
        { ...stop(1), data: {} },
    ])
    assert.equal(h.opens.length, 0)
    assert.equal(h.store.pendingCount, 0)
    assert.deepEqual(h.stopRequests, [])
})

test('a stop retried before its selection is dropped without being consumed', async () => {
    const h = setup()
    h.stopFacts.set(2, { unhandled: false })
    await h.enable([stop(2), message(1)])
    await readAll(h, 1)
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1'])
    assert.equal(h.store.pendingCount, 0)
    assert.deepEqual(h.stopRequests, [[2]])
    // The feed returns the row again: it is not admitted again.
    const fetched = h.requests.length
    await h.live([stop(2)], { latest_id: 3 })
    assert.equal(h.requests.length, fetched + 1)
    assert.deepEqual(h.stopRequests, [[2]])
    assert.equal(h.opens.length, 1)
    assert.equal(h.store.pendingCount, 0)
    await h.live([stop(3)], { latest_id: 4 })
    await readAll(h, 1)
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1', LIMIT])
    assert.deepEqual(h.stopRequests, [[2], [3]])
})

test('a stop of a muted session is read only when muted sessions are included; a hidden one never', async () => {
    const h = setup()
    const sessions = { s: { title: 'Muted', mute_on_user_turn: true }, t: { title: 'Hidden', hidden: true } }
    h.data.sessions.t = { hidden: true }
    await h.enable([stop(2, { session: 't' }), stop(1)], 'p', { sessions })
    assert.equal(h.store.pendingCount, 0)
    assert.equal(h.opens.length, 0)
    h.filters.setIncludeMuted('p', true)
    await settle()
    assert.equal(h.opens.length, 0, 'enabling inclusion does not replay skipped stops')
    await h.live([stop(4, { session: 't' }), stop(3)], { sessions })
    await readAll(h, 1)
    assert.deepEqual(spoken(h), [[LIMIT, 'Project. Muted.']])
    assert.equal(h.store.pendingCount, 0)
    assert.deepEqual(h.stopRequests, [[3]])
})

test('a stop at or before the shown cutoff is not read', async () => {
    const h = setup()
    const shown = id => ({ id, kind: 'hidden.ended', occurred_at: at(id), project_id: 'p', session_id: 's', data: {} })
    const sessions = { s: { title: 'Session' }, t: { title: 'Other session' } }
    // The stop, then a hidden.ended row of its session with a larger id, in the same body.
    await h.enable([shown(5), stop(4), message(1, 1, 'p', 't')], 'p', { sessions })
    await readAll(h, 1)
    assert.equal(h.store.pendingCount, 0)
    // The stop, pending, then a hidden.ended row of its session in a later live body.
    await h.live([message(6, 6, 'p', 't')], { sessions })
    await h.start()
    await h.live([message(8, 8, 'p', 's'), stop(7)], { sessions })
    assert.equal(h.store.pendingCount, 2)
    await h.live([shown(9)], { sessions })
    assert.equal(h.store.pendingCount, 0)
    await h.end()
    assert.deepEqual(h.opens.map(body => body.text), ['Message 1', 'Message 6'])
    assert.deepEqual(h.stopRequests, [])
})

test('a stop before listening starts is not read', async () => {
    const h = setup()
    await h.enable([{ ...stop(1), occurred_at: '2026-11-04T10:29:55.000000Z' }])
    assert.equal(h.opens.length, 0)
    assert.equal(h.store.pendingCount, 0)
    assert.deepEqual(h.stopRequests, [])
})

test('a stop during a 120-second outage is not read', async () => {
    const h = setup(), reconnect = deferred()
    await h.enable([message(2), message(1)])
    await h.start()
    h.status.value = 'CLOSED'; await h.end()
    h.now(CLICK + 119_000)
    h.replies.push(() => reconnect.promise)
    h.status.value = 'OPEN'; await settle()
    h.now(CLICK + 120_000)
    reconnect.resolve(page([stop(3)])); await settle()
    assert.equal(h.opens.length, 1)
    assert.equal(h.store.pendingCount, 0)
    assert.equal(h.infos.length, 1)
    assert.deepEqual(h.stopRequests, [])
    await h.live([{ ...stop(4), occurred_at: new Date(CLICK + 121_000).toISOString().replace('Z', '000Z') }])
    assert.equal(h.opens.at(-1).text, LIMIT)
})

test('a started stop reading is not interrupted when a new turn starts', async () => {
    const h = setup()
    await h.enable([stop(5)])
    await h.start()
    await h.live([turnStart(6)])
    assert.equal(h.tts.status, 'playing')
    await h.end()
    assert.equal(h.opens.length, 1)
    assert.deepEqual(h.errors, [])
    assert.equal(h.store.pendingCount, 0)
})

test('stops never request a summary', async () => {
    for (const finalOnly of [false, true]) {
        const h = setup(finalOnly); h.summariesEnabled()
        await h.enable([stop(2, { stopError: 'crash' }), stop(1)])
        await readAll(h, 2)
        assert.deepEqual(h.opens.map(body => [body.text, body.summary_id]), [
            [LIMIT, undefined], ['The session stopped on an error.', undefined]])
        assert.deepEqual(h.summaryCalls, [])
        h.store.dispose()
    }
})

test('a stop reading does not move the watermark', async () => {
    const h = setup()
    await h.enable([stop(40)])
    await readAll(h, 1)
    await h.live([message(30, 30)], { latest_id: 41 })
    assert.deepEqual(h.opens.map(body => body.text), [LIMIT, 'Message 30'])
})

test('a failed stop state read reports the error once and keeps the row', async () => {
    const h = setup()
    const fetchStops = h.store._fetchStopSpeech
    let failures = 0
    h.store._fetchStopSpeech = async () => { failures++; throw new Error('500') }
    await h.enable([stop(1)])
    assert.deepEqual(h.errors, ['Some messages could not be loaded. Turn timeline reading on again.'])
    assert.equal(h.opens.length, 0)
    assert.equal(h.store.pendingCount, 1)
    // Each live body retries the read while it fails.
    await h.live([message(2)])
    await h.live([message(3)])
    // Each drain trigger retries the read, one read at a time: one at the bootstrap page, two per live body here.
    assert.equal(failures, 5)
    assert.equal(h.errors.length, 1)
    assert.equal(h.opens.length, 0)
    assert.equal(h.store.pendingCount, 3)
    h.store._fetchStopSpeech = fetchStops
    await h.live([message(4)])
    await readAll(h, 4)
    assert.deepEqual(h.opens.map(body => body.text), [LIMIT, 'Message 2', 'Message 3', 'Message 4'])
    assert.equal(h.errors.length, 1)
})

for (const kind of ['wait', 'peer', 'stop']) {
    test(`a drain triggered while a ${kind} facts read resolves does not read them twice`, async () => {
        const h = setup(), held = deferred()
        const action = { wait: '_fetchWaitSpeech', peer: '_fetchPeerSpeech', stop: '_fetchStopSpeech' }[kind]
        const fetchFacts = h.store[action]
        const requests = { wait: h.waitRequests, peer: h.peerRequests, stop: h.stopRequests }[kind]
        h.store[action] = async params => { await held.promise; return fetchFacts(params) }
        await h.enable([{ wait: wait(1), peer: peer(1, 'peer_message.received'), stop: stop(1) }[kind]])
        assert.equal(h.opens.length, 0)
        // A drain trigger on each of the next microtasks: one lands between the read and the selection of its row.
        let steps = 0
        const trigger = () => {
            h.settings.timelineSummaryEnabled = !h.settings.timelineSummaryEnabled
            if (++steps < 20) queueMicrotask(trigger)
        }
        held.resolve()
        queueMicrotask(trigger)
        await settle()
        assert.equal(h.settings.timelineSummaryEnabled, true)
        assert.deepEqual(requests, [[1]])
        assert.deepEqual(h.opens.map(body => body.text), [{ wait: QUESTION, peer: 'Alice sent you a message.', stop: LIMIT }[kind]])
        await h.start(); await h.end()
        assert.equal(h.opens.length, 1)
        assert.equal(h.store.pendingCount, 0)
    })
}
