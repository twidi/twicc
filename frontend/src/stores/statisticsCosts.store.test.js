// frontend/src/stores/statisticsCosts.store.test.js
//
// The real store actions, cut out of data.js: the costs of `statistics_updated`
// patch the rows already in the store, and an HTTP response whose request
// started before the payload takes the payload's costs (design §4.2, §4.3).

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createPinia, defineStore } from 'pinia'
import { getSessionCutoffMs } from '../utils/sessions.js'
import { jsonValuesEqual } from '../utils/jsonValuesEqual.js'
import { noteRowRead, rowReadPredatesRemoval } from '../utils/rootRowsReread.js'
import { mergeSidebarPlacement } from '../utils/sidebarPlacement.js'
import { remoteUiError } from '../i18n/remoteMessages.js'
import { noteUnavailableReasonUpdate } from '../utils/sessionAvailability.js'
import * as statisticsCosts from '../utils/statisticsCosts.js'
import { agentLinkState, patchAgentCosts, setAgentLink } from '../utils/agentLinkIndex.js'

const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
const action = name => {
    const start = source.indexOf(`        ${name}(`)
    assert.notEqual(start, -1, `action ${name} not found`)
    return source.slice(start, source.indexOf('        /**', start))
}
const copy = value => JSON.parse(JSON.stringify(value))
const base = { id: 's', project_id: 'p', mtime: 10, title: 'Session', parent_session_id: null,
    last_started_at: null, last_stopped_at: null, archived: false, pinned: null, layout: {},
    self_cost: 1, subagents_cost: 2, total_cost: 3 }

function deferred() {
    let resolve
    const promise = new Promise(done => { resolve = done })
    return { promise, resolve }
}

let storeCount = 0
function fixture({ sessions = { s: copy(base) }, apiFetch = async () => { throw new Error('unexpected fetch') } } = {}) {
    statisticsCosts.resetStatisticsCosts()
    const deps = { getSessionCutoffMs, markAgentIdle: () => {}, noteRowRead, rowReadPredatesRemoval, mergeSidebarPlacement,
        jsonValuesEqual, noteUnavailableReasonUpdate, remoteUiError,
        recordStatisticsCosts: statisticsCosts.recordStatisticsCosts, recordedCostsFor: statisticsCosts.recordedCostsFor,
        rowCosts: statisticsCosts.rowCosts, metricsCosts: statisticsCosts.metricsCosts, patchAgentCosts,
        apiFetch: (...args) => apiFetch(...args), i18n: { global: { t: key => key } }, useSettingsStore: () => ({ isAutoUnpinOnArchive: false }) }
    const names = ['addSession', 'applyStatisticsCosts', 'async setSessionArchived']
    const actions = new Function(...Object.keys(deps), `return { ${names.map(action).join('')} }`)(...Object.values(deps))
    const updateCalls = []
    const useFixture = defineStore(`statistics-costs-${storeCount++}`, {
        state: () => ({ sessions, localState: { ...agentLinkState(), sessions: {} } }),
        actions: { ...actions, _cleanStaleChildSynthetics() {}, _hydrateSessionLayoutFromPersisted() {},
            tryFinalizePendingBinding() {}, _tryLinkPeerDelivery() {}, _noteSessionEntered() {},
        },
    })
    const store = useFixture(createPinia())
    const updateSession = store.updateSession
    store.updateSession = session => { updateCalls.push(session); return updateSession.call(store, session) }
    return { store, updateCalls }
}

test('applyStatisticsCosts patches only the rows in the store, with the row rule, and creates none', () => {
    const { store, updateCalls } = fixture()
    const before = store.sessions.s
    store.applyStatisticsCosts([
        { id: 's', self_cost: 0, subagents_cost: 4, total_cost: 4 },
        { id: 'absent', self_cost: 5, subagents_cost: 0, total_cost: 5 },
    ])
    assert.deepEqual(Object.keys(store.sessions), ['s'])
    assert.strictEqual(store.sessions.s, before)
    assert.deepEqual(copy(store.sessions.s), { ...base, self_cost: null, subagents_cost: 4, total_cost: 4 })
    assert.deepEqual(updateCalls, [], 'no partial row goes through updateSession')
})

test('several statistics_updated frames: the rows of every frame are patched and recorded', () => {
    const { store } = fixture({ sessions: { a: { ...copy(base), id: 'a' }, b: { ...copy(base), id: 'b' } } })
    const requestStartedAt = performance.now()
    store.applyStatisticsCosts([{ id: 'a', self_cost: 4, subagents_cost: 0, total_cost: 4 }])
    store.applyStatisticsCosts([{ id: 'b', self_cost: 5, subagents_cost: 1, total_cost: 6 }])
    assert.deepEqual([store.sessions.a.self_cost, store.sessions.a.subagents_cost, store.sessions.a.total_cost], [4, null, 4])
    assert.deepEqual([store.sessions.b.self_cost, store.sessions.b.subagents_cost, store.sessions.b.total_cost], [5, 1, 6])
    assert.deepEqual(statisticsCosts.recordedCostsFor('a', requestStartedAt), { self_cost: 4, subagents_cost: 0, total_cost: 4 })
    assert.deepEqual(statisticsCosts.recordedCostsFor('b', requestStartedAt), { self_cost: 5, subagents_cost: 1, total_cost: 6 })
})

test('a payload for an absent session, then an older response: the row gets the payload costs and the other fields', () => {
    const { store } = fixture({ sessions: {} })
    const requestStartedAt = performance.now()
    store.applyStatisticsCosts([{ id: 'n', self_cost: 7, subagents_cost: 0, total_cost: 7 }])
    assert.equal(store.sessions.n, undefined)
    store.updateSessionFromServer({ ...copy(base), id: 'n', title: 'From server' }, { requestStartedAt })
    assert.deepEqual(copy(store.sessions.n),
        { ...base, id: 'n', title: 'From server', self_cost: 7, subagents_cost: null, total_cost: 7, draft: false })
})

test('a payload also wins over an older response for a row already in the store', () => {
    const { store } = fixture()
    const requestStartedAt = performance.now()
    store.applyStatisticsCosts([{ id: 's', self_cost: 7, subagents_cost: 1, total_cost: 8 }])
    store.updateSessionFromServer({ ...copy(base), title: 'From server' }, { requestStartedAt })
    assert.deepEqual(copy(store.sessions.s),
        { ...base, title: 'From server', self_cost: 7, subagents_cost: 1, total_cost: 8, draft: false })
})

test('a request started after the payload applies its own costs', () => {
    const { store } = fixture()
    store.applyStatisticsCosts([{ id: 's', self_cost: 7, subagents_cost: 1, total_cost: 8 }])
    const requestStartedAt = performance.now() + 1
    store.updateSessionFromServer({ ...copy(base), self_cost: 9, subagents_cost: 0, total_cost: 9 }, { requestStartedAt })
    assert.deepEqual(copy(store.sessions.s), { ...base, self_cost: 9, subagents_cost: 0, total_cost: 9, draft: false })
})

test('a response with no request start applies its own costs', () => {
    const { store } = fixture()
    store.applyStatisticsCosts([{ id: 's', self_cost: 7, subagents_cost: 1, total_cost: 8 }])
    store.updateSessionFromServer({ ...copy(base), self_cost: 9, subagents_cost: 0, total_cost: 9 })
    assert.deepEqual(copy(store.sessions.s), { ...base, self_cost: 9, subagents_cost: 0, total_cost: 9, draft: false })
})

test('setSessionArchived passes its request start: its older response keeps the payload costs', async () => {
    const gate = deferred()
    const { store } = fixture({ apiFetch: async () => {
        await gate.promise
        return { ok: true, json: async () => ({ ...copy(base), archived: true }) }
    } })
    const pending = store.setSessionArchived('p', 's', true)
    store.applyStatisticsCosts([{ id: 's', self_cost: 7, subagents_cost: 1, total_cost: 8 }])
    gate.resolve()
    await pending
    assert.deepEqual(copy(store.sessions.s),
        { ...base, archived: true, self_cost: 7, subagents_cost: 1, total_cost: 8, draft: false })
})

test('addSession (the WebSocket path) applies its costs with no rule', () => {
    const { store } = fixture()
    store.applyStatisticsCosts([{ id: 's', self_cost: 7, subagents_cost: 1, total_cost: 8 }])
    store.addSession({ ...copy(base), self_cost: 9, subagents_cost: 0, total_cost: 9 })
    assert.deepEqual(copy(store.sessions.s), { ...base, self_cost: 9, subagents_cost: 0, total_cost: 9 })
})

test('setSessionMuteOnUserTurn passes an applyRow that forwards the request start', async () => {
    const received = []
    const fakeMute = async (sessions, fetcher, projectId, sessionId, value, applyRow) => {
        received.push({ sessions, fetcher, projectId, sessionId, value })
        applyRow({ id: sessionId, mute_on_user_turn: value }, 42)
        return 'persisted'
    }
    const apiFetch = async () => { throw new Error('unexpected fetch') }
    const actions = new Function('applySessionMuteOnUserTurn', 'apiFetch',
        `return { ${action('async setSessionMuteOnUserTurn')} }`)(fakeMute, apiFetch)
    const calls = []
    const store = { ...actions, sessions: {}, updateSessionFromServer(row, options) { calls.push([row, options]) } }
    assert.equal(await store.setSessionMuteOnUserTurn('p', 's', true), 'persisted')
    assert.equal(received.length, 1)
    assert.strictEqual(received[0].sessions, store.sessions)
    assert.strictEqual(received[0].fetcher, apiFetch)
    assert.deepEqual([received[0].projectId, received[0].sessionId, received[0].value], ['p', 's', true])
    assert.deepEqual(calls, [[{ id: 's', mute_on_user_turn: true }, { requestStartedAt: 42 }]])
})

test('each request of a split first page uses its own start: a payload between them protects only the first page', async () => {
    statisticsCosts.resetStatisticsCosts()
    const firstPage = deferred()
    const urls = []
    const apiFetch = async url => {
        urls.push(url)
        if (urls.length === 1) return firstPage.promise
        return { ok: true, json: async () => ({ sessions: [
            { ...copy(base), id: 'b', mtime: 10, self_cost: 9, subagents_cost: null, total_cost: 9 },
        ], has_more: false }) }
    }
    const deps = { getSessionCutoffMs, markAgentIdle: () => {}, noteRowRead, rowReadPredatesRemoval, mergeSidebarPlacement,
        jsonValuesEqual, noteUnavailableReasonUpdate,
        recordStatisticsCosts: statisticsCosts.recordStatisticsCosts, recordedCostsFor: statisticsCosts.recordedCostsFor,
        rowCosts: statisticsCosts.rowCosts, metricsCosts: statisticsCosts.metricsCosts, patchAgentCosts, apiFetch, localUiError: key => new Error(key),
        ALL_PROJECTS_ID: '__all__', isWorkspaceProjectId: () => false, extractWorkspaceId: () => null,
        sessionsLoadInFlight: new Map(), syncBaseline: { sessionMtime: (_, local) => local }, FIRST_SESSIONS_PAGE_SIZE: 30 }
    // `loadSessions` runs to the next JSDoc: its slice holds `_doLoadSessions` (and `mergePage`).
    const names = ['addSession', 'applyStatisticsCosts', 'async _fetchSessionsPage', 'async loadSessions']
    const actions = new Function(...Object.keys(deps), `return { ${names.map(action).join('')} }`)(...Object.values(deps))
    const useFixture = defineStore(`statistics-costs-${storeCount++}`, {
        state: () => ({ sessions: {}, localState: { ...agentLinkState(), sessions: {}, projects: { p: {
            sessionsFetched: false, sessionsLoading: false, sessionsLoadingError: false,
            hasMoreSessions: true, oldestSessionMtime: null } } } }),
        actions: { ...actions, _cleanStaleChildSynthetics() {}, _hydrateSessionLayoutFromPersisted() {},
            tryFinalizePendingBinding() {}, _tryLinkPeerDelivery() {}, _noteSessionEntered() {},
            _ensureProjectLocalState(id) { return this.localState.projects[id] },
        },
    })
    const store = useFixture(createPinia())
    const starts = []
    const updateSessionFromServer = store.updateSessionFromServer
    store.updateSessionFromServer = (row, options) => {
        starts.push([row.id, options?.requestStartedAt])
        return updateSessionFromServer.call(store, row, options)
    }

    const loading = store.loadSessions('p')
    await new Promise(resolve => setTimeout(resolve, 0))
    assert.deepEqual(urls, ['/api/projects/p/sessions/?limit=30'])
    // The payload lands while the first request is in flight, before the second starts.
    store.applyStatisticsCosts([
        { id: 'a', self_cost: 5, subagents_cost: 0, total_cost: 5 },
        { id: 'b', self_cost: 6, subagents_cost: 6, total_cost: 12 },
    ])
    await new Promise(resolve => setTimeout(resolve, 2))
    firstPage.resolve({ ok: true, json: async () => ({ sessions: [
        { ...copy(base), id: 'a', mtime: 20, self_cost: 1, subagents_cost: 1, total_cost: 2 },
    ], has_more: true }) })
    await loading

    assert.deepEqual(urls, ['/api/projects/p/sessions/?limit=30', '/api/projects/p/sessions/?before_mtime=20'])
    assert.deepEqual(starts.map(([id]) => id), ['a', 'b'])
    assert.ok(starts.every(([, at]) => typeof at === 'number'))
    assert.ok(starts[0][1] < starts[1][1], 'the second page has its own, later start')
    // First page: older than the payload, it keeps the payload costs (row rule).
    assert.deepEqual(
        [store.sessions.a.self_cost, store.sessions.a.subagents_cost, store.sessions.a.total_cost], [5, null, 5])
    // Second page: started after the payload, it applies its own costs.
    assert.deepEqual(
        [store.sessions.b.self_cost, store.sessions.b.subagents_cost, store.sessions.b.total_cost], [9, null, 9])
})

test('applyStatisticsCosts patches the agent metrics with the snapshot rule, creates missing metrics, writes no stamp', () => {
    const { store } = fixture()
    const state = store.localState
    setAgentLink(state, 'root', 'ta', { agentId: 'a', rootSessionId: 'root', startedAt: null })
    setAgentLink(state, 'root', 'tb', { agentId: 'b', rootSessionId: 'root', startedAt: null,
        metrics: { selfCost: 1, subagentsCost: 0, totalCost: 1, userMessageCount: 2, contextUsage: 3 } }, false)
    const revisions = copy(state.agentRevisions), revision = state.agentRevision
    store.applyStatisticsCosts([
        { id: 'a', self_cost: 0, subagents_cost: 0, total_cost: 0 },
        { id: 'b', self_cost: 2, subagents_cost: 0, total_cost: 2 },
        { id: 'absent', self_cost: 5, subagents_cost: 0, total_cost: 5 },
    ])
    assert.deepEqual(copy(state.agentLinkIndex.a.metrics), { selfCost: 0, subagentsCost: 0, totalCost: 0 })
    assert.deepEqual(copy(state.agentLinkIndex.b.metrics),
        { selfCost: 2, subagentsCost: 0, totalCost: 2, userMessageCount: 2, contextUsage: 3 })
    assert.strictEqual(state.agentLinks.root.tb, state.agentLinkIndex.b)
    assert.equal(state.agentLinkIndex.absent, undefined)
    assert.deepEqual(copy(state.agentRevisions), revisions)
    assert.equal(state.agentRevision, revision)
})
