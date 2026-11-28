// frontend/src/components/session/detail/SessionItemsList.subagentLoad.test.js
//
// `loadSubagentSession` applies an HTTP row: it goes through
// `updateSessionFromServer` with the time taken just before its request, so a
// statistics payload applied during the request keeps its costs (design
// 2026-11-28-statistics-refresh-traffic, §4.3). The function is cut out of the
// component source and run with fakes.

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./SessionItemsList.vue', import.meta.url), 'utf8')
const start = source.indexOf('async function loadSubagentSession() {')
const code = source.slice(start, source.indexOf('\n}\n', start) + 3)

function run({ response }) {
    const calls = []
    let fetchedAt = null
    const apiFetch = async url => {
        fetchedAt = performance.now()
        calls.push(['apiFetch', url])
        return response
    }
    const store = {
        updateSessionFromServer: (...args) => calls.push(['updateSessionFromServer', ...args]),
        addSession: (...args) => calls.push(['addSession', ...args]),
    }
    const quiet = { error() {} }
    const loadSubagentSession = new Function('apiBaseUrl', 'apiFetch', 'store', 'console',
        `${code}; return loadSubagentSession`)({ value: '/api/projects/p/sessions/root/subagent/agent' }, apiFetch, store, quiet)
    return { loadSubagentSession, calls, fetchedAt: () => fetchedAt }
}

test('loadSubagentSession applies its row through updateSessionFromServer with its request start', async () => {
    assert.notEqual(start, -1, 'loadSubagentSession not found')
    const row = { id: 'agent', parent_session_id: 'root', total_cost: 2 }
    const { loadSubagentSession, calls, fetchedAt } = run({ response: { ok: true, json: async () => row } })
    const calledAt = performance.now()
    assert.strictEqual(await loadSubagentSession(), row)
    assert.deepEqual(calls.map(([name]) => name), ['apiFetch', 'updateSessionFromServer'])
    assert.equal(calls[0][1], '/api/projects/p/sessions/root/subagent/agent/')
    const [, applied, options] = calls[1]
    assert.strictEqual(applied, row)
    assert.deepEqual(Object.keys(options), ['requestStartedAt'])
    assert.equal(typeof options.requestStartedAt, 'number')
    assert.ok(options.requestStartedAt >= calledAt && options.requestStartedAt <= fetchedAt())
})

test('a failed subagent read applies nothing', async () => {
    const { loadSubagentSession, calls } = run({ response: { ok: false, status: 500 } })
    assert.equal(await loadSubagentSession(), null)
    assert.deepEqual(calls.map(([name]) => name), ['apiFetch'])
})
