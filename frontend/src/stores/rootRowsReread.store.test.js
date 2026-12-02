// frontend/src/stores/rootRowsReread.store.test.js
//
// The real store actions, cut out of data.js: every merged REST read of a row
// is noted (`updateSessionFromServer`), and after a reconnect the root rows not
// read since are read again in one request (`rereadRootRowsReadBefore`).

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createPinia, defineStore } from 'pinia'
import { getSessionCutoffMs } from '../utils/sessions.js'
import { jsonValuesEqual } from '../utils/jsonValuesEqual.js'
import { noteUnavailableReasonUpdate } from '../utils/sessionAvailability.js'
import { recordedCostsFor, resetStatisticsCosts, rowCosts } from '../utils/statisticsCosts.js'
import { noteRowRead, rereadRootRows, resetRowReads } from '../utils/rootRowsReread.js'

const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
const action = name => {
    const start = source.indexOf(`        ${name}(`)
    assert.notEqual(start, -1, `action ${name} not found`)
    return source.slice(start, source.indexOf('        /**', start))
}
const row = (id, extra = {}) => ({ id, project_id: 'p', parent_session_id: null, title: id, last_started_at: null,
    last_stopped_at: null, compute_version_up_to_date: true, layout: {}, ...extra })

let storeCount = 0
function fixture(sessions) {
    resetStatisticsCosts()
    resetRowReads()
    const requests = []
    // POST /api/sessions/rows/: each id comes back with a fresh title.
    const apiFetch = async (url, options) => {
        const ids = JSON.parse(options.body).ids
        requests.push({ url, ids: [...ids].sort() })
        return { ok: true, json: async () => ({ sessions: ids.map(id => ({ ...sessions[id], title: `fresh ${id}` })) }) }
    }
    const deps = { getSessionCutoffMs, markAgentIdle: () => {}, jsonValuesEqual, noteUnavailableReasonUpdate,
        recordedCostsFor, rowCosts, noteRowRead, rereadRootRows, apiFetch }
    // The `addSession` slice runs to the next JSDoc: it holds `updateSession` and `updateSessionFromServer`.
    const names = ['addSession', 'rereadRootRowsReadBefore']
    const actions = new Function(...Object.keys(deps), `return { ${names.map(action).join('')} }`)(...Object.values(deps))
    const useFixture = defineStore(`root-rows-reread-${storeCount++}`, {
        state: () => ({ sessions: JSON.parse(JSON.stringify(sessions)), localState: { sessions: {}, agentRunStates: {} } }),
        actions: { ...actions, _cleanStaleChildSynthetics() {}, _hydrateSessionLayoutFromPersisted() {},
            tryFinalizePendingBinding() {}, _tryLinkPeerDelivery() {}, _noteSessionEntered() {},
        },
    })
    return { store: useFixture(createPinia()), requests }
}

test('a reconnect reads again, in one request, only the root rows not read since', async () => {
    const { store, requests } = fixture({
        before: row('before'), never: row('never'), after: row('after'),
        child: row('child', { parent_session_id: 'before' }),
    })
    store.updateSessionFromServer(row('before'), { requestStartedAt: performance.now() })
    const since = performance.now()
    // A read of the reconciliation pass, after the reconnect.
    store.updateSessionFromServer(row('after', { title: 'read by the pass' }), { requestStartedAt: performance.now() })

    assert.deepEqual(await store.rereadRootRowsReadBefore(since), [])

    assert.deepEqual(requests.map(request => [request.url, request.ids]), [['/api/sessions/rows/', ['before', 'never']]])
    assert.equal(store.sessions.before.title, 'fresh before')
    assert.equal(store.sessions.never.title, 'fresh never')
    assert.equal(store.sessions.after.title, 'read by the pass')
    assert.equal(store.sessions.child.title, 'child')

    // The rows just read count as read: the same reconnect reads nothing more.
    assert.deepEqual(await store.rereadRootRowsReadBefore(since), [])
    assert.equal(requests.length, 1)
})

test('a merge without a request start (no HTTP read) does not count as read', async () => {
    const { store, requests } = fixture({ a: row('a') })
    const since = performance.now()
    store.updateSessionFromServer(row('a', { title: 'no request' }))

    await store.rereadRootRowsReadBefore(since)

    assert.deepEqual(requests.map(request => request.ids), [['a']])
})
