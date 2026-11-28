// frontend/src/composables/resyncDispatch.test.js
//
// useWebSocket.js cannot be imported under Node (browser-only wiring at module
// scope): cut the `resync_required` case out of its source, as
// wsAgentDispatch.test.js does. A frame that keeps the page open (`ask`) runs
// the reconnect repairs (`onResyncKept`, design §4.5.2); a reload does not.

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./useWebSocket.js', import.meta.url), 'utf8')
const start = source.indexOf("case 'resync_required':")
const end = source.indexOf("case 'hidden_sessions':", start)
const code = source.slice(start, end)
const flush = () => new Promise(resolve => setImmediate(resolve))

function run(action, onResyncKept) {
    const reasons = [], errors = []
    const handleResyncRequired = reason => { reasons.push(reason); return action }
    const dispatch = new Function('handleResyncRequired', 'onResyncKept', 'console', 'msg', `switch (msg.type) { ${code} }`)
    dispatch(handleResyncRequired, onResyncKept, { error: (...args) => errors.push(args) },
        { type: 'resync_required', reason: 'queue_full' })
    return { reasons, errors }
}

test('the useWebSocket source holds the resync_required case', () => {
    assert.notEqual(start, -1)
    assert.notEqual(end, -1)
})

test('ask: the page stays open, so the case runs onResyncKept', () => {
    let calls = 0
    const { reasons } = run('ask', async () => { calls++ })
    assert.deepEqual(reasons, ['queue_full'])
    assert.equal(calls, 1)
})

for (const action of ['reload', 'defer', null]) {
    test(`${action}: the case does not run onResyncKept`, () => {
        let calls = 0
        const { reasons } = run(action, async () => { calls++ })
        assert.deepEqual(reasons, ['queue_full'])
        assert.equal(calls, 0)
    })
}

test('a failed onResyncKept is caught and logged', async () => {
    const { errors } = run('ask', async () => { throw new Error('boom') })
    await flush()
    assert.equal(errors.length, 1)
    assert.equal(errors[0][1].message, 'boom')
})
