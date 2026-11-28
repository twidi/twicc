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
import { remoteUiError } from '../i18n/remoteMessages.js'
import { noteUnavailableReasonUpdate } from '../utils/sessionAvailability.js'
import * as statisticsCosts from '../utils/statisticsCosts.js'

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
    const deps = { getSessionCutoffMs, markAgentIdle: () => {}, jsonValuesEqual, noteUnavailableReasonUpdate, remoteUiError,
        recordStatisticsCosts: statisticsCosts.recordStatisticsCosts, recordedCostsFor: statisticsCosts.recordedCostsFor,
        rowCosts: statisticsCosts.rowCosts, apiFetch: (...args) => apiFetch(...args),
        i18n: { global: { t: key => key } }, useSettingsStore: () => ({ isAutoUnpinOnArchive: false }) }
    const names = ['addSession', 'applyStatisticsCosts', 'async setSessionArchived']
    const actions = new Function(...Object.keys(deps), `return { ${names.map(action).join('')} }`)(...Object.values(deps))
    const updateCalls = []
    const useFixture = defineStore(`statistics-costs-${storeCount++}`, {
        state: () => ({ sessions, localState: { agentRunStates: {}, sessions: {} } }),
        actions: { ...actions, _cleanStaleChildSynthetics() {}, _hydrateSessionLayoutFromPersisted() {},
            tryFinalizePendingBinding() {}, _tryLinkPeerDelivery() {},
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
