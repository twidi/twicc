import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./useWebSocket.js', import.meta.url), 'utf8')
function wsCase(type) {
    const start = source.indexOf(`case '${type}':`)
    assert.notEqual(start, -1, `case ${type} not found`)
    return source.slice(start, source.indexOf("            case '", start + 1))
}

test('session_rehomed patches the store before announcing the move', () => {
    const calls = []
    const store = { applySessionRehomed: msg => calls.push(msg) }
    const window = { dispatchEvent: event => calls.push([event.type, event.detail]) }
    const msg = { type: 'session_rehomed', session_id: 's', old_project_id: 'a', new_project_id: 'b' }
    const run = new Function('store', 'window', 'msg', `switch (msg.type) { ${wsCase(msg.type)} }`)
    run(store, window, msg)
    assert.deepEqual(calls, [msg, ['twicc:session-rehomed', msg]])
})

const dataSource = readFileSync(new URL('../stores/data.js', import.meta.url), 'utf8')
const dataAction = (name) => {
    const start = dataSource.indexOf(`        ${name}(`)
    assert.notEqual(start, -1, `action ${name} not found`)
    return dataSource.slice(start, dataSource.indexOf('        /**', start))
}

test('applySessionRehomed patches the process state and re-keys the comments', () => {
    const rekeys = []
    const useCodeCommentsStore = () => ({ rekeySessionComments: (...args) => rekeys.push(args) })
    const self = { sessions: {}, localState: { sessionProjectMoves: {} }, processStates: { s: { project_id: 'a' } } }
    const apply = new Function('useCodeCommentsStore', `return { ${dataAction('applySessionRehomed')} }`)(useCodeCommentsStore).applySessionRehomed
    apply.call(self, { session_id: 's', old_project_id: 'a', new_project_id: 'b' })
    assert.equal(self.processStates.s.project_id, 'b')
    assert.deepEqual(rekeys, [['s', 'b']])
})

test('rows are read in requests of ROOT_ROWS_PER_READ ids', async () => {
    const bodies = []
    const apiFetch = async (url, options) => {
        const ids = JSON.parse(options.body).ids
        bodies.push({ url, ids })
        return { ok: true, json: async () => ({ sessions: ids.map((id) => ({ id, project_id: 'b' })) }) }
    }
    const read = new Function('apiFetch', 'ROOT_ROWS_PER_READ',
        `return { ${dataAction('async readSessionRowsById')} }`)(apiFetch, 2).readSessionRowsById
    const rows = await read.call({}, ['x', 'y', 'z'])
    assert.deepEqual(bodies, [{ url: '/api/sessions/rows/', ids: ['x', 'y'] }, { url: '/api/sessions/rows/', ids: ['z'] }])
    assert.deepEqual(rows.map((row) => row.id), ['x', 'y', 'z'])
})

test('a response that is not OK makes the read throw', async () => {
    const read = new Function('apiFetch', 'ROOT_ROWS_PER_READ',
        `return { ${dataAction('async readSessionRowsById')} }`)(async () => ({ ok: false, status: 500 }), 2).readSessionRowsById
    await assert.rejects(read.call({}, ['x']))
})
