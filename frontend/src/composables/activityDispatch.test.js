// frontend/src/composables/activityDispatch.test.js
//
// useWebSocket.js cannot be imported under Node (browser-only wiring at module
// scope): cut the `activity_updated` case out of its source, as
// subagentsChangedDispatch.test.js does (design 2026-11-28-statistics-refresh-traffic §7).

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./useWebSocket.js', import.meta.url), 'utf8')
function wsCase(type) {
    const start = source.indexOf(`case '${type}':`)
    assert.notEqual(start, -1, `case ${type} not found`)
    return source.slice(start, source.indexOf("            case '", start + 1))
}

test('activity_updated only hands the project ids to store.onActivityUpdated', () => {
    const code = wsCase('activity_updated')
    const calls = []
    const store = new Proxy({}, {
        get: (_target, name) => (...args) => { calls.push([name, args]); return Promise.resolve() },
    })
    const window = { dispatchEvent: event => calls.push(['dispatchEvent', [event]]) }
    const run = new Function('store', 'window', 'console', 'msg', `switch (msg.type) { ${code} }`)
    run(store, window, console, { type: 'activity_updated', project_ids: ['p1', 'p2'] })
    assert.deepEqual(calls, [['onActivityUpdated', [['p1', 'p2']]]])

    calls.length = 0
    run(store, window, console, { type: 'activity_updated', project_ids: [] })
    assert.deepEqual(calls, [['onActivityUpdated', [[]]]])

    // An older backend sends no `project_ids`: null (unknown projects), not an
    // empty list, so every graph treats the signal as concerned.
    calls.length = 0
    run(store, window, console, { type: 'activity_updated' })
    assert.deepEqual(calls, [['onActivityUpdated', [null]]])
})
