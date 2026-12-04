// frontend/src/stores/subagentRefresh.store.test.js
//
// The real store actions, cut out of data.js: `subagents_changed` re-reads the
// changed subagent rows, and a reconnect re-reads (or marks) the subagent rows
// without loaded items (design 2026-11-28-statistics-refresh-traffic §4.5).

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createPinia, defineStore } from 'pinia'
import { getSessionCutoffMs } from '../utils/sessions.js'
import { jsonValuesEqual } from '../utils/jsonValuesEqual.js'
import { noteRowRead, rowReadPredatesRemoval } from '../utils/rootRowsReread.js'
import { mergeSidebarPlacement } from '../utils/sidebarPlacement.js'
import { noteUnavailableReasonUpdate } from '../utils/sessionAvailability.js'
import { recordedCostsFor, resetStatisticsCosts, rowCosts } from '../utils/statisticsCosts.js'
import { createStatisticsRefresh } from '../composables/statisticsRefresh.js'

const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
const action = name => {
    const start = source.indexOf(`        ${name}(`)
    assert.notEqual(start, -1, `action ${name} not found`)
    return source.slice(start, source.indexOf('        /**', start))
}
// A module-level initializer of data.js, evaluated fresh for each fixture.
const moduleValue = name => {
    const match = source.match(new RegExp(`\\nconst ${name} = ([^\\n]+)`))
    assert.ok(match, `module-level ${name} not found`)
    return new Function(`return ${match[1].replace(/\s*\/\/.*$/, '')}`)()
}
const copy = value => JSON.parse(JSON.stringify(value))
const flush = () => new Promise(resolve => setImmediate(resolve))
const MEMORY_MS = moduleValue('SUBAGENT_CHANGE_MEMORY_MS')
const READS_MAX = moduleValue('SUBAGENT_ROW_READS_MAX')

const root = id => ({ id, project_id: 'p', parent_session_id: null, last_started_at: null, last_stopped_at: null,
    compute_version_up_to_date: true, layout: {} })
const subagent = (id, parent = 'r1', extra = {}) => ({ id, project_id: 'p', parent_session_id: parent,
    last_started_at: null, last_stopped_at: null, compute_version_up_to_date: true, layout: {}, ...extra })

let storeCount = 0
function fixture({ sessions = {}, localSessions = {}, agentLoaded = {}, staleSubagentRows = {} } = {}) {
    resetStatisticsCosts()
    // Each GET waits until the test answers it: `requests` holds the pending ones.
    const requests = [], log = []
    const apiFetch = url => new Promise(resolve => {
        const id = url.split('/').filter(Boolean).pop()
        log.push(id)
        requests.push({ url, id, resolve })
    })
    const subagentChangeTimes = moduleValue('subagentChangeTimes')
    const subagentRowReads = moduleValue('subagentRowReads')
    const deps = { getSessionCutoffMs, markAgentIdle: () => {}, noteRowRead, rowReadPredatesRemoval, mergeSidebarPlacement,
        jsonValuesEqual, noteUnavailableReasonUpdate,
        recordedCostsFor, rowCosts, apiFetch, createStatisticsRefresh,
        SUBAGENT_CHANGE_MEMORY_MS: MEMORY_MS, SUBAGENT_ROW_READS_MAX: READS_MAX, subagentChangeTimes, subagentRowReads }
    const names = ['updateSession', 'async refreshSessionRecord', 'refreshSubagentRows', '_noteSessionEntered',
        '_readSubagentRow', 'async _limitSubagentRowRead', 'markSubagentRowsAfterReconnect',
        'readStaleSubagentRowsOfRoot', 'readStaleSubagentRow']
    const actions = new Function(...Object.keys(deps), `return { ${names.map(action).join('')} }`)(...Object.values(deps))
    const toolStateCalls = []
    const useFixture = defineStore(`subagent-refresh-${storeCount++}`, {
        state: () => ({ sessions: copy(sessions), localState: { sessions: copy(localSessions), agentRunStates: {},
            agentLoaded: copy(agentLoaded), staleSubagentRows: copy(staleSubagentRows) } }),
        actions: { ...actions, _cleanStaleChildSynthetics() {}, _hydrateSessionLayoutFromPersisted() {},
            tryFinalizePendingBinding() {}, _tryLinkPeerDelivery() {},
            refreshSessionToolStates: async (projectId, sessionId) => { toolStateCalls.push([projectId, sessionId]) },
        },
    })
    const store = useFixture(createPinia())
    // Answer the pending GET of `id` with the store row merged with `changes`.
    const respond = async (id, changes = {}) => {
        const index = requests.findIndex(request => request.id === id)
        assert.notEqual(index, -1, `no pending read of ${id}`)
        const [request] = requests.splice(index, 1)
        request.resolve({ ok: true, json: async () => ({ ...copy(store.sessions[id] ?? subagent(id)), ...changes }) })
        await flush()
    }
    return { store, requests, log, respond, toolStateCalls, subagentChangeTimes, subagentRowReads }
}

test('subagents_changed re-reads only the rows in the store, at most 4 in flight', async () => {
    const ids = ['a1', 'a2', 'a3', 'a4', 'a5', 'a6']
    const { store, requests, respond } = fixture({
        sessions: { r1: root('r1'), ...Object.fromEntries(ids.map(id => [id, subagent(id)])) } })
    const done = store.refreshSubagentRows([...ids, 'absent'])
    await flush()
    assert.equal(READS_MAX, 4)
    assert.deepEqual(requests.map(request => request.id), ['a1', 'a2', 'a3', 'a4'])
    assert.equal(requests[0].url, '/api/projects/p/sessions/r1/subagent/a1/')
    await respond('a2')
    assert.deepEqual(requests.map(request => request.id), ['a1', 'a3', 'a4', 'a5'])
    await respond('a1')
    assert.deepEqual(requests.map(request => request.id), ['a3', 'a4', 'a5', 'a6'])
    for (const id of ['a3', 'a4', 'a5', 'a6']) await respond(id)
    await done
    assert.deepEqual(requests, [], 'the row absent from the store is never read')
})

test('a change during a read schedules one trailing read per id, then the id is forgotten', async () => {
    const { store, requests, respond, subagentRowReads } = fixture({ sessions: { r1: root('r1'), a: subagent('a') } })
    const done = store.refreshSubagentRows(['a'])
    await flush()
    assert.equal(requests.length, 1)
    store.refreshSubagentRows(['a'])
    store.refreshSubagentRows(['a', 'a'])
    await flush()
    assert.equal(requests.length, 1, 'one read in flight per id')
    await respond('a')
    assert.equal(requests.length, 1, 'one trailing read for the changes during the read')
    await respond('a')
    await done
    assert.equal(requests.length, 0)
    assert.equal(subagentRowReads.coalescers.size, 0)
    assert.equal(subagentRowReads.active, 0)
    store.refreshSubagentRows(['a'])
    await flush()
    assert.equal(requests.length, 1, 'a later change reads again')
    await respond('a')
})

test('a re-announce while the read waits for a slot arms no trailing read; after its GET started, it does', async () => {
    const ids = ['a1', 'a2', 'a3', 'a4', 'a5', 'a6']
    const { store, requests, log, respond } = fixture({
        sessions: { r1: root('r1'), ...Object.fromEntries(ids.map(id => [id, subagent(id)])) } })
    const done = store.refreshSubagentRows(ids)
    await flush()
    assert.deepEqual(requests.map(request => request.id), ['a1', 'a2', 'a3', 'a4'], 'a5 and a6 wait for a slot')
    // Before its GET starts: the queued GET will read the change.
    store.refreshSubagentRows(['a5'])
    await flush()
    await respond('a1')
    await respond('a2')
    assert.deepEqual(requests.map(request => request.id), ['a3', 'a4', 'a5', 'a6'])
    // After its GET started: one trailing read.
    store.refreshSubagentRows(['a6'])
    await respond('a5')
    await respond('a6')
    assert.deepEqual(requests.map(request => request.id), ['a3', 'a4', 'a6'])
    for (const id of ['a3', 'a4', 'a6']) await respond(id)
    await done
    assert.equal(log.filter(id => id === 'a5').length, 1, 'exactly one GET for the id re-announced while queued')
    assert.equal(log.filter(id => id === 'a6').length, 2, 'one trailing GET for the id re-announced after its start')
    assert.deepEqual(requests, [])
})

test('a remembered id whose row enters the store within 60 s is read once more; after 60 s it is not', async () => {
    const { store, requests, respond, subagentChangeTimes } = fixture({ sessions: { r1: root('r1') } })
    assert.equal(MEMORY_MS, 60 * 1000)
    await store.refreshSubagentRows(['n'])
    assert.equal(requests.length, 0, 'no row, no read')
    // An in-flight read built before the change lands now.
    store.updateSession(subagent('n', 'r1', { title: 'old' }))
    await flush()
    assert.deepEqual(requests.map(request => request.id), ['n'])
    await respond('n', { title: 'new' })
    assert.equal(store.sessions.n.title, 'new')
    // Read once more, not twice: the row leaving and entering again reads nothing.
    delete store.sessions.n
    store.updateSession(subagent('n'))
    await flush()
    assert.equal(requests.length, 0)

    subagentChangeTimes.set('old', performance.now() - MEMORY_MS - 1)
    store.updateSession(subagent('old'))
    store.updateSession(subagent('never'))
    await flush()
    assert.equal(requests.length, 0, 'an id older than 60 s, or never announced, is not read')
})

test('an update of a row already in the store is not an entry: no second read', async () => {
    const { store, requests, respond } = fixture({ sessions: { r1: root('r1'), a: subagent('a') } })
    store.refreshSubagentRows(['a'])
    await flush()
    await respond('a')
    store.updateSession({ id: 'a', title: 'live frame' })
    await flush()
    assert.equal(requests.length, 0)
})

test('the memory forgets the ids older than 60 s', async () => {
    const { store, subagentChangeTimes } = fixture()
    subagentChangeTimes.set('stale', performance.now() - MEMORY_MS - 1)
    await store.refreshSubagentRows(['fresh'])
    assert.deepEqual([...subagentChangeTimes.keys()], ['fresh'])
})

test('the re-read row flips compute_version_up_to_date and the updateSession edge re-pulls tool states when items are loaded', async () => {
    const { store, respond, toolStateCalls } = fixture({
        sessions: { r1: root('r1'), a: subagent('a', 'r1', { compute_version_up_to_date: false }),
            b: subagent('b', 'r1', { compute_version_up_to_date: false }) },
        localSessions: { a: { itemsFetched: true }, b: { itemsFetched: false } },
    })
    const done = store.refreshSubagentRows(['a', 'b'])
    await flush()
    await respond('a', { compute_version_up_to_date: true })
    await respond('b', { compute_version_up_to_date: true })
    await done
    assert.equal(store.sessions.a.compute_version_up_to_date, true)
    assert.equal(store.sessions.b.compute_version_up_to_date, true)
    assert.deepEqual(toolStateCalls, [['p', 'a']])
})

function reconnectFixture() {
    return fixture({
        sessions: { r1: root('r1'), r2: root('r2'), a: subagent('a', 'r1'), c: subagent('c', 'r1'),
            b: subagent('b', 'r2'), d: subagent('d', 'r2'), e: subagent('e', 'r1') },
        localSessions: { r1: { itemsFetched: true }, c: { itemsFetched: true } },
        agentLoaded: { r1: true },
        staleSubagentRows: { e: true },
    })
}

test('after a reconnect, rows without loaded items of loaded roots are re-read once, the others are marked', async () => {
    const { store, requests, respond } = reconnectFixture()
    const done = store.markSubagentRowsAfterReconnect()
    await flush()
    assert.deepEqual(requests.map(request => request.id).sort(), ['a', 'e'])
    assert.deepEqual(copy(store.localState.staleSubagentRows), { b: true, d: true },
        'a read row loses an older mark; rows of a root not in agentLoaded are marked')
    await respond('a')
    await respond('e')
    await done
    assert.equal(requests.length, 0)
})

test('the marked rows of a root are read once when the root enters agentLoaded, then their marks clear', async () => {
    const { store, requests, respond } = reconnectFixture()
    const reconnect = store.markSubagentRowsAfterReconnect()
    await flush()
    for (const id of ['a', 'e']) await respond(id)
    await reconnect
    const done = store.readStaleSubagentRowsOfRoot('r2')
    await flush()
    assert.deepEqual(requests.map(request => request.id).sort(), ['b', 'd'])
    assert.deepEqual(copy(store.localState.staleSubagentRows), {})
    await respond('b')
    await respond('d')
    await done
    await store.readStaleSubagentRowsOfRoot('r2')
    await store.readStaleSubagentRowsOfRoot('r1')
    assert.equal(requests.length, 0, 'nothing is marked any more')
})

test('a marked row is read once when its subagent tab opens, then its mark clears', async () => {
    const { store, requests, respond } = fixture({
        sessions: { r2: root('r2'), b: subagent('b', 'r2'), d: subagent('d', 'r2') },
        staleSubagentRows: { b: true, d: true },
    })
    const done = store.readStaleSubagentRow('b')
    await flush()
    assert.deepEqual(requests.map(request => request.id), ['b'])
    assert.deepEqual(copy(store.localState.staleSubagentRows), { d: true })
    await respond('b')
    await done
    await store.readStaleSubagentRow('b')
    assert.equal(requests.length, 0, 'an unmarked row is not read')
})

test('a subagent row uses the current project of its parent', async () => {
    const { store, requests, respond } = fixture({
        sessions: { r1: { ...root('r1'), project_id: 'b' }, x: subagent('x') },
    })
    const done = store.refreshSessionRecord('x')
    assert.equal(requests[0].url, '/api/projects/b/sessions/r1/subagent/x/')
    await respond('x')
    await done
})

test('a failed cached subagent read leaves a mark for the next attempt', async () => {
    const { store, requests, respond } = fixture({
        sessions: { root: root('root'), child: subagent('child', 'root') },
        agentLoaded: { root: true },
    })
    const done = store.markSubagentRowsAfterReconnect()
    await flush()
    requests.shift().resolve({ ok: false, status: 503 })
    await done
    assert.equal(store.localState.staleSubagentRows.child, true)
    const retry = store.readStaleSubagentRow('child')
    await flush()
    await respond('child')
    await retry
    assert.equal(store.localState.staleSubagentRows.child, undefined)
})
