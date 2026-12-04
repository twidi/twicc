import assert from 'node:assert/strict'
import test from 'node:test'

import { readFileSync } from 'node:fs'

import {
    ROOT_ROWS_PER_READ,
    noteRowFrame,
    noteRowRead,
    rereadRootRows,
    resetRowReads,
    rootRowsReadBefore,
} from './rootRowsReread.js'

const root = (id, extra = {}) => ({ id, project_id: 'p', parent_session_id: null, ...extra })

/** A fake POST /api/sessions/rows/: answers with `rows(ids)`, records the ids of each request. */
function fakeApi({ rows = ids => ids.map(id => root(id, { title: `fresh ${id}` })), fail = () => false } = {}) {
    const requests = []
    const apiFetch = async (url, options) => {
        const ids = JSON.parse(options.body).ids
        requests.push({ url, method: options.method, ids })
        if (fail(requests.length)) return { ok: false, status: 503, json: async () => ({}) }
        return { ok: true, json: async () => ({ sessions: rows(ids) }) }
    }
    return { apiFetch, requests }
}

test.beforeEach(() => resetRowReads())

test('selects the root rows whose last read started before the reconnect', () => {
    const sessions = {
        old: root('old'),
        never: root('never'),
        fresh: root('fresh'),
        child: { id: 'child', parent_session_id: 'old' },
        draft: root('draft', { draft: true }),
        ephemeral: root('ephemeral', { ephemeral: true }),
    }
    noteRowRead('old', 10)
    noteRowRead('fresh', 10)
    noteRowRead('fresh', 30)
    // An older read noted late does not hide a newer one.
    noteRowRead('fresh', 5)

    assert.deepEqual(rootRowsReadBefore(sessions, 20).sort(), ['never', 'old'])
    assert.deepEqual(rootRowsReadBefore(sessions, 30).sort(), ['never', 'old'])
    assert.deepEqual(rootRowsReadBefore(sessions, 31).sort(), ['fresh', 'never', 'old'])
})

test('reads the skipped root rows in one request and merges them', async () => {
    const sessions = { a: root('a'), b: root('b'), c: root('c') }
    noteRowRead('c', 50)
    const { apiFetch, requests } = fakeApi()
    const merged = []

    const failed = await rereadRootRows({
        sessions, since: 40, apiFetch, merge: (row, at) => merged.push([row.id, row.title, typeof at]),
    })

    assert.deepEqual(failed, [])
    assert.equal(requests.length, 1)
    assert.equal(requests[0].url, '/api/sessions/rows/')
    assert.equal(requests[0].method, 'POST')
    assert.deepEqual(requests[0].ids.sort(), ['a', 'b'])
    assert.deepEqual(merged.sort(), [['a', 'fresh a', 'number'], ['b', 'fresh b', 'number']])
})

test('sends no request when every root row was read since', async () => {
    const sessions = { a: root('a') }
    noteRowRead('a', 50)
    const { apiFetch, requests } = fakeApi()

    assert.deepEqual(await rereadRootRows({ sessions, since: 40, apiFetch, merge: () => {} }), [])
    assert.equal(requests.length, 0)
})

test('splits a large set into requests of at most ROOT_ROWS_PER_READ ids', async () => {
    const count = ROOT_ROWS_PER_READ * 2 + 5
    const sessions = Object.fromEntries(Array.from({ length: count }, (_, index) => [`s${index}`, root(`s${index}`)]))
    const { apiFetch, requests } = fakeApi()
    let merged = 0

    await rereadRootRows({ sessions, since: 1, apiFetch, merge: () => { merged++ } })

    assert.deepEqual(requests.map(request => request.ids.length), [ROOT_ROWS_PER_READ, ROOT_ROWS_PER_READ, 5])
    assert.equal(new Set(requests.flatMap(request => request.ids)).size, count)
    assert.equal(merged, count)
})

test('a failed request reports its ids and the other requests still run', async () => {
    const count = ROOT_ROWS_PER_READ + 2
    const sessions = Object.fromEntries(Array.from({ length: count }, (_, index) => [`s${index}`, root(`s${index}`)]))
    const { apiFetch, requests } = fakeApi({ fail: number => number === 1 })
    let merged = 0
    const warn = console.warn
    console.warn = () => {}
    try {
        const failed = await rereadRootRows({ sessions, since: 1, apiFetch, merge: () => { merged++ } })
        assert.equal(failed.length, ROOT_ROWS_PER_READ)
        assert.deepEqual(failed, requests[0].ids)
    } finally {
        console.warn = warn
    }
    assert.equal(requests.length, 2)
    assert.equal(merged, 2)
})

test('does not merge a row that left the store during the read', async () => {
    const sessions = { a: root('a'), b: root('b') }
    const { apiFetch } = fakeApi({
        rows: ids => {
            delete sessions.b // removed (hidden, deleted) while the request runs
            return ids.map(id => root(id))
        },
    })
    const merged = []

    await rereadRootRows({ sessions, since: 1, apiFetch, merge: row => merged.push(row.id) })

    assert.deepEqual(merged, ['a'])
})

test('a session_updated frame that arrives during the read keeps its row: the reread skips it', async () => {
    const sessions = { a: root('a'), b: root('b'), c: root('c') }
    // A frame of 'c' before the reread: older than the server read, the read row applies.
    noteRowFrame('c', performance.now() - 1000)
    const { apiFetch } = fakeApi({
        rows: ids => {
            noteRowFrame('b') // a rename of 'b' lands while the request runs
            return ids.map(id => root(id))
        },
    })
    const merged = []

    const failed = await rereadRootRows({ sessions, since: performance.now(), apiFetch, merge: row => merged.push(row.id) })

    assert.deepEqual(failed, [])
    assert.deepEqual(merged.sort(), ['a', 'c'])
})

test('the notes of a row that left the store are dropped: it is read again if it comes back', async () => {
    const sessions = { a: root('a') }
    noteRowRead('a', 50)
    noteRowFrame('a', 1e12)
    delete sessions.a
    const { apiFetch, requests } = fakeApi()
    await rereadRootRows({ sessions, since: 40, apiFetch, merge: () => {} })
    assert.equal(requests.length, 0)

    sessions.a = root('a')
    const merged = []
    await rereadRootRows({ sessions, since: 40, apiFetch, merge: row => merged.push(row.id) })
    assert.deepEqual(requests.map(request => request.ids), [['a']])
    assert.deepEqual(merged, ['a'], 'the old frame note no longer blocks the merge')
})

test('the session_updated handler notes the frame of its row', () => {
    // useWebSocket.js cannot be imported under Node: run its `session_updated` case cut out of the source.
    const source = readFileSync(new URL('../composables/useWebSocket.js', import.meta.url), 'utf8')
    const start = source.indexOf("case 'session_updated':")
    const code = source.slice(start, source.indexOf("            case '", start + 1))
    const noted = []
    const store = { getSession: () => null, areProjectSessionsFetched: () => false, areAllProjectsSessionsFetched: false,
        noteIgnoredSessionDetailPlacement() {} }
    new Function('store', 'console', 'msg', 'noteRowFrame', 'isLaunchedEphemeral', 'isProjectInFetchedWorkspace',
        `switch (msg.type) { ${code} }`)(store, console, { type: 'session_updated', session: { id: 's', project_id: 'p' } },
        id => noted.push(id), () => false, () => false)
    assert.deepEqual(noted, ['s'])
})
