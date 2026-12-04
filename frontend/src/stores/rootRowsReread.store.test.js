// frontend/src/stores/rootRowsReread.store.test.js
//
// The real store actions, cut out of data.js. Cover reconnect rereads,
// HTTP responses that race session removal, and confirmed placement changes.

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createPinia, defineStore } from 'pinia'
import { getSessionCutoffMs } from '../utils/sessions.js'
import { jsonValuesEqual } from '../utils/jsonValuesEqual.js'
import { noteUnavailableReasonUpdate } from '../utils/sessionAvailability.js'
import { recordedCostsFor, resetStatisticsCosts, rowCosts } from '../utils/statisticsCosts.js'
import { noteRowFrame, noteRowRead, noteRowRemoval, rereadRootRows, resetRowReads, rowReadPredatesRemoval } from '../utils/rootRowsReread.js'
import { mergeSidebarPlacement } from '../utils/sidebarPlacement.js'
import { buildSessionTree } from '../utils/sessionTree.js'
import { isLaunchedEphemeral } from '../utils/ephemeralSessions.js'
import { localUiError } from '../i18n/uiMessages.js'
import { remoteUiError } from '../i18n/remoteMessages.js'

const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
const ws = readFileSync(new URL('../composables/useWebSocket.js', import.meta.url), 'utf8')
const action = name => {
    const start = source.indexOf(`        ${name}(`)
    assert.notEqual(start, -1, `action ${name} not found`)
    return source.slice(start, source.indexOf('        /**', start))
}
const row = (id, extra = {}) => ({ id, project_id: 'p', parent_session_id: null, title: id, last_started_at: null,
    last_stopped_at: null, compute_version_up_to_date: true, layout: {}, ...extra })

// Run the real frame case without loading the browser-only WebSocket wiring.
const updateStart = ws.indexOf("case 'session_updated':")
const updateCase = ws.slice(updateStart, ws.indexOf("            case '", updateStart + 1))
const dispatchUpdate = new Function('store', 'msg', 'noteRowFrame', 'isLaunchedEphemeral', 'isProjectInFetchedWorkspace',
    `switch (msg.type) { ${updateCase} }`)
const receiveUpdate = (store, session) =>
    dispatchUpdate(store, { type: 'session_updated', session }, noteRowFrame, isLaunchedEphemeral, () => false)

let storeCount = 0
function fixture(sessions, request = null) {
    resetStatisticsCosts()
    resetRowReads()
    const requests = []
    // POST /api/sessions/rows/: each id comes back with a fresh title.
    const apiFetch = request ?? (async (url, options) => {
        const ids = JSON.parse(options.body).ids
        requests.push({ url, ids: [...ids].sort() })
        return { ok: true, json: async () => ({ sessions: ids.map(id => ({ ...sessions[id], title: `fresh ${id}` })) }) }
    })
    const deps = { getSessionCutoffMs, markAgentIdle: () => {}, jsonValuesEqual, noteUnavailableReasonUpdate,
        recordedCostsFor, rowCosts, noteRowRead, noteRowRemoval, rereadRootRows, rowReadPredatesRemoval, mergeSidebarPlacement,
        apiFetch, fetch: apiFetch, localUiError, remoteUiError, sessionDetailReadsInFlight: new Map(),
        dropsProcessStateOnRemoval: () => false }
    // The `addSession` slice runs to the next JSDoc: it holds `updateSession` and `updateSessionFromServer`.
    const names = ['addSession', 'rereadRootRowsReadBefore', 'removeSession', 'unloadProject', 'async loadStickySessions',
        'async loadSessionById', 'noteIgnoredSessionDetailPlacement',
        'async refreshSessionRecord', 'setSessionTreeDetached', 'setSessionSidebarParent', 'async _patchSessionPlacement']
    const actions = new Function(...Object.keys(deps), `return { ${names.map(action).join('')} }`)(...Object.values(deps))
    const useFixture = defineStore(`root-rows-reread-${storeCount++}`, {
        state: () => ({ sessions: JSON.parse(JSON.stringify(sessions)),
            localState: { sessions: {}, agentRunStates: {}, projects: {} } }),
        getters: {
            areProjectSessionsFetched: state => id => !!state.localState.projects[id]?.sessionsFetched,
            areAllProjectsSessionsFetched: () => false,
        },
        actions: { ...actions, _cleanStaleChildSynthetics() {}, _hydrateSessionLayoutFromPersisted() {},
            tryFinalizePendingBinding() {}, _tryLinkPeerDelivery() {}, _noteSessionEntered() {},
            getSession(id) { return this.sessions[id] },
            reconcileAsyncQuestionExistence: async () => {}, unloadSession() {}, removeMruSession() {},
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

test('a session removal blocks older HTTP detail and list rows and allows fresh rows', async () => {
    const requests = []
    const { store } = fixture({ a: row('a'), b: row('b') },
        url => new Promise(resolve => requests.push({ url, resolve })))
    const detail = store.refreshSessionRecord('a')
    const list = store.loadStickySessions()
    assert.deepEqual(requests.map(request => request.url), [
        '/api/sessions/a/', '/api/sessions/?pinned=1&unread=1&has_process=1',
    ])
    store.removeSession('a')
    store.removeSession('b')
    // A reconnect can prune notes while both reads are still in flight.
    await store.rereadRootRowsReadBefore(performance.now())
    requests[0].resolve({ ok: true, json: async () => row('a', { title: 'Old detail' }) })
    await detail
    assert.equal(store.sessions.a, undefined)

    // An unhide frame can bring the row back immediately.
    store.addSession(row('a', { title: 'WebSocket row' }))
    requests[1].resolve({ ok: true, json: async () => ({ sessions: [
        row('a', { title: 'Old list' }), row('b'), row('c'),
    ] }) })
    await list
    assert.equal(store.sessions.a.title, 'WebSocket row')
    assert.equal(store.sessions.b, undefined)
    assert.equal(store.sessions.c.title, 'c')

    const freshList = store.loadStickySessions()
    requests[2].resolve({ ok: true, json: async () => ({ sessions: [row('b', { title: 'Fresh row' })] }) })
    await freshList
    assert.equal(store.sessions.b.title, 'Fresh row')
})

const nextTurn = () => new Promise(resolve => setImmediate(resolve))

for (const status of [200, 404]) {
    test(`an obsolete ancestor HTTP ${status} triggers a fresh read`, async () => {
        const requests = []
        const { store } = fixture({}, url => new Promise(resolve => requests.push({ url, resolve })))
        const pending = store.loadSessionById('a')
        store.removeSession('a')
        requests[0].resolve({ status, ok: status === 200, json: async () => row('a', { title: 'Old row' }) })
        await nextTurn()
        assert.deepEqual(requests.map(request => request.url), ['/api/sessions/a/', '/api/sessions/a/'])
        assert.equal(store.sessions.a, undefined)

        requests[1].resolve({ status: 200, ok: true, json: async () => row('a', { title: 'Fresh row' }) })
        assert.strictEqual(await pending, store.sessions.a)
        assert.equal(store.sessions.a.title, 'Fresh row')
    })
}

test('a second obsolete ancestor response stays retryable while a current 404 reports absence', async t => {
    t.mock.method(console, 'error', () => {})
    const requests = []
    const { store } = fixture({}, url => new Promise(resolve => requests.push({ url, resolve })))
    const pending = store.loadSessionById('a')
    store.removeSession('a')
    requests[0].resolve({ status: 404, ok: false })
    await nextTurn()
    assert.equal(requests.length, 2)

    store.removeSession('a')
    requests[1].resolve({ status: 404, ok: false })
    await assert.rejects(pending)
    assert.equal(requests.length, 2)

    const later = store.loadSessionById('a')
    assert.equal(requests.length, 3)
    requests[2].resolve({ status: 404, ok: false })
    assert.equal(await later, null)
    assert.equal(requests.length, 3)
})

test('hidden_sessions blocks pending reads of unloaded IDs and unloads only loaded rows', async () => {
    // Run the real frame handler. The WebSocket module has browser-only wiring.
    const start = ws.indexOf("case 'hidden_sessions':")
    const code = ws.slice(start, ws.indexOf("            case '", start + 1))
    const dispatch = new Function('store', 'msg', 'noteRowRemoval', `switch (msg.type) { ${code} }`)
    const requests = []
    const { store } = fixture({ a: row('a') }, url => new Promise(resolve => requests.push({ url, resolve })))
    const unloaded = []
    store.unloadSession = id => unloaded.push(id)
    const pending = store.loadSessionById('b')

    dispatch(store, { type: 'hidden_sessions', session_ids: ['a', 'b'] }, noteRowRemoval)
    assert.equal(store.sessions.a, undefined)
    assert.deepEqual(unloaded, ['a'])

    requests[0].resolve({ status: 200, ok: true, json: async () => row('b') })
    await nextTurn()
    assert.equal(store.sessions.b, undefined)
    assert.deepEqual(requests.map(request => request.url), ['/api/sessions/b/', '/api/sessions/b/'])
    requests[1].resolve({ status: 404, ok: false })
    assert.equal(await pending, null)
})

test('a pending cross-project ancestor read preserves the newer WebSocket placement', async () => {
    const requests = []
    const { store } = fixture({
        child: row('child', { project_id: 'x', sidebar_parent_id: 'parent', mtime: 10 }),
        root: row('root', { project_id: 'x', mtime: 20 }),
    }, url => new Promise(resolve => requests.push({ url, resolve })))
    store.localState.projects.x = { sessionsFetched: true }
    const old = row('parent', { project_id: 'y', sidebar_parent_id: null, tree_placement_revision: 0 })
    const moved = { ...old, sidebar_parent_id: 'root', tree_placement_revision: 1 }

    const pending = store.loadSessionById('parent')
    receiveUpdate(store, row('unrelated', { project_id: 'y', tree_placement_revision: 2 }))
    assert.equal(store.sessions.unrelated, undefined)
    receiveUpdate(store, moved)
    receiveUpdate(store, old)
    assert.equal(store.sessions.parent, undefined)
    requests[0].resolve({ status: 200, ok: true, json: async () => old })
    await nextTurn()
    assert.equal(store.sessions.parent, undefined)
    assert.deepEqual(requests.map(request => request.url), ['/api/sessions/parent/', '/api/sessions/parent/'])
    requests[1].resolve({ status: 200, ok: true, json: async () => moved })

    const loaded = await pending
    assert.strictEqual(loaded, store.sessions.parent)
    assert.equal(loaded.tree_placement_revision, 1)
    const tree = buildSessionTree([store.sessions.child, store.sessions.root], { lookup: id => store.sessions[id] })
    assert.equal(tree.nodes.get('child').parentId, 'root')
    assert.deepEqual(tree.rootIds, ['root'])

    store.removeSession('parent')
    receiveUpdate(store, { ...moved, tree_placement_revision: 2 })
    assert.equal(store.sessions.parent, undefined)

    const later = store.loadSessionById('parent')
    requests[2].resolve({ status: 200, ok: true, json: async () => moved })
    assert.equal((await later).tree_placement_revision, 1)
    assert.equal(requests.length, 3)
})

test('an ignored placement revision still prompts a retry when another detail read settles first', async () => {
    const requests = []
    const { store } = fixture({}, () => new Promise(resolve => requests.push(resolve)))
    const first = store.loadSessionById('parent')
    const second = store.loadSessionById('parent')
    requests[0]({ status: 404, ok: false })
    assert.equal(await first, null)

    receiveUpdate(store, row('parent', { tree_placement_revision: 1 }))
    requests[1]({ status: 200, ok: true, json: async () => row('parent', { tree_placement_revision: 0 }) })
    await nextTurn()
    assert.equal(requests.length, 3)
    requests[2]({ status: 200, ok: true, json: async () => row('parent', { tree_placement_revision: 1 }) })
    assert.equal((await second).tree_placement_revision, 1)
})

test('a late visible update cannot restore a removed off-scope row during a pending detail read', async () => {
    const requests = []
    const { store } = fixture({}, () => new Promise(resolve => requests.push(resolve)))
    const old = row('parent', { tree_placement_revision: 1 })
    const pending = store.loadSessionById('parent')
    const start = ws.indexOf("case 'session_removed':")
    const code = ws.slice(start, ws.indexOf("            case '", start + 1))
    const dispatch = new Function('store', 'msg', `switch (msg.type) { ${code} }`)

    dispatch(store, { type: 'session_removed', session_id: 'parent' })
    receiveUpdate(store, old)
    assert.equal(store.sessions.parent, undefined)
    requests[0]({ status: 200, ok: true, json: async () => old })
    await nextTurn()
    assert.equal(store.sessions.parent, undefined)
    assert.equal(requests.length, 2)

    requests[1]({ status: 404, ok: false })
    assert.equal(await pending, null)
    assert.equal(store.sessions.parent, undefined)
})

test('a current 404 wins over an ignored visible row, hidden row, or subagent update', async () => {
    const requests = []
    const { store } = fixture({}, () => new Promise(resolve => requests.push(resolve)))
    const visible = store.loadSessionById('parent')
    const hidden = store.loadSessionById('hidden')
    const subagent = store.loadSessionById('subagent')
    receiveUpdate(store, row('parent', { tree_placement_revision: 1 }))
    receiveUpdate(store, row('hidden', { hidden: true, tree_placement_revision: 1 }))
    receiveUpdate(store, row('subagent', { parent_session_id: 'parent', tree_placement_revision: 1 }))
    assert.deepEqual(Object.keys(store.sessions), [])
    for (const resolve of requests) resolve({ status: 404, ok: false })
    assert.deepEqual(await Promise.all([visible, hidden, subagent]), [null, null, null])
    assert.equal(requests.length, 3)
    assert.deepEqual(Object.keys(store.sessions), [])
})

test('placement patches wait for confirmation and send one placement field', async () => {
    const requests = []
    const { store } = fixture({ s: row('s', { tree_detached: false, tree_placement_revision: 0 }) },
        (url, options) => new Promise(resolve => requests.push({ url, options, resolve })))
    const detach = store.setSessionTreeDetached('p', 's', true)
    assert.equal(store.sessions.s.tree_detached, false)
    assert.deepEqual(requests[0].options, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: '{"tree_detached":true}',
    })
    assert.equal(requests[0].url, '/api/projects/p/sessions/s/')
    const detached = row('s', { tree_detached: true, sidebar_parent_id: null, sidebar_tree_root: false,
        tree_placement_revision: 1 })
    requests[0].resolve({ ok: true, json: async () => detached })
    assert.deepEqual(await detach, detached)
    assert.equal(store.sessions.s.tree_detached, true)

    const group = store.setSessionSidebarParent('p', 's', 'a')
    assert.equal(store.sessions.s.sidebar_parent_id, null)
    assert.equal(requests[1].options.body, '{"sidebar_parent_id":"a"}')
    const grouped = { ...detached, sidebar_parent_id: 'a', tree_placement_revision: 2 }
    requests[1].resolve({ ok: true, json: async () => grouped })
    assert.deepEqual(await group, grouped)
    assert.equal(store.sessions.s.sidebar_parent_id, 'a')
})

test('a late successful placement patch does not restore an unloaded source', async () => {
    let respond
    const { store } = fixture({ s: row('s') }, () => new Promise(resolve => { respond = resolve }))
    const pending = store.setSessionTreeDetached('p', 's', true)
    store.unloadProject('p')
    respond({ ok: true, json: async () => row('s', { tree_detached: true, tree_placement_revision: 1 }) })
    await pending
    assert.equal(store.sessions.s, undefined)
})

test('an older placement response applies its title without replacing a newer placement', async () => {
    let respond
    const { store } = fixture({ s: row('s', { tree_detached: false, tree_placement_revision: 0 }) },
        () => new Promise(resolve => { respond = resolve }))
    const pending = store.setSessionSidebarParent('p', 's', 'a')
    store.updateSession(row('s', { sidebar_parent_id: 'b', sidebar_tree_root: false,
        tree_detached: true, tree_placement_revision: 2 }))
    respond({ ok: true, json: async () => row('s', { title: 'Updated title', sidebar_parent_id: 'a',
        sidebar_tree_root: false, tree_detached: false, tree_placement_revision: 1 }) })
    await pending
    assert.equal(store.sessions.s.title, 'Updated title')
    assert.equal(store.sessions.s.sidebar_parent_id, 'b')
    assert.equal(store.sessions.s.tree_detached, true)
    assert.equal(store.sessions.s.tree_placement_revision, 2)
})

test('a refused placement preserves a newer WebSocket placement and surfaces its semantic error', async () => {
    let respond
    const base = row('s', { tree_detached: false, tree_placement_revision: 0 })
    const { store } = fixture({ s: base }, () => new Promise(resolve => { respond = resolve }))
    const pending = store.setSessionTreeDetached('p', 's', true)
    store.updateSession({ ...base, tree_detached: true, tree_placement_revision: 1 })
    respond({ ok: false, json: async () => ({
        error: 'This sidebar placement would create a cycle.',
        ui_message: { key: 'backend.sessions.sidebar_placement_cycle', params: {} },
    }) })
    await assert.rejects(pending, error => error.uiMessage?.key === 'backend.sessions.sidebar_placement_cycle')
    assert.equal(store.sessions.s.tree_detached, true)
    assert.equal(store.sessions.s.tree_placement_revision, 1)
})

test('placement failures without a semantic error use the localized fallback', async () => {
    for (const request of [
        async () => { throw new Error('offline') },
        async () => ({ ok: false, json: async () => { throw new SyntaxError('HTML response') } }),
    ]) {
        const { store } = fixture({ s: row('s') }, request)
        await assert.rejects(store.setSessionTreeDetached('p', 's', true),
            error => error.uiMessage?.key === 'session.data.errors.updateSession')
    }
})
