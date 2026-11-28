// frontend/src/composables/subagentsChangedDispatch.test.js
//
// useWebSocket.js cannot be imported under Node (browser-only wiring at module
// scope): cut the `subagents_changed` case out of its source, as
// wsAgentDispatch.test.js does (design §4.5.1).

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./useWebSocket.js', import.meta.url), 'utf8')
function wsCase(type) {
    const start = source.indexOf(`case '${type}':`)
    assert.notEqual(start, -1, `case ${type} not found`)
    return source.slice(start, source.indexOf("            case '", start + 1))
}

test('subagents_changed re-reads the announced rows through refreshSubagentRows', () => {
    const code = wsCase('subagents_changed')
    const calls = []
    const store = {
        refreshSubagentRows: (...args) => { calls.push(['refreshSubagentRows', args]); return Promise.resolve() },
        refreshSessionRecord: (...args) => { calls.push(['refreshSessionRecord', args]); return Promise.resolve(true) },
    }
    const run = new Function('store', 'console', 'msg', `switch (msg.type) { ${code} }`)
    run(store, console, { type: 'subagents_changed', session_ids: ['a', 'b'] })
    assert.deepEqual(calls, [['refreshSubagentRows', [['a', 'b']]]])

    calls.length = 0
    run(store, console, { type: 'subagents_changed' })
    assert.deepEqual(calls, [['refreshSubagentRows', [[]]]])
})
