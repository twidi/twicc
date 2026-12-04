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
