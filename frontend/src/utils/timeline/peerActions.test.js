import assert from 'node:assert/strict'
import test from 'node:test'

import { openTimelineAction } from './peerActions.js'

test('dispatches the manager and inbox events', () => {
    const calls = []
    const dispatch = (name, detail) => calls.push([name, detail])
    openTimelineAction({ type: 'peers-manager', peerId: 'pe1' }, dispatch)
    openTimelineAction({ type: 'peers-manager', peerId: null }, dispatch)
    openTimelineAction({ type: 'peer-message', messageId: 42 }, dispatch)
    assert.deepEqual(calls, [
        ['twicc:open-peers-manager', { peerId: 'pe1' }],
        ['twicc:open-peers-manager', { peerId: null }],
        ['twicc:open-peer-inbox', { messageId: 42 }],
    ])
})

test('ignores a missing or unknown action', () => {
    const calls = []
    const dispatch = (name, detail) => calls.push([name, detail])
    openTimelineAction(null, dispatch)
    openTimelineAction(undefined, dispatch)
    openTimelineAction({ type: 'future' }, dispatch)
    assert.deepEqual(calls, [])
})

test('dispatches a window CustomEvent by default', (t) => {
    const events = []
    const previousWindow = globalThis.window
    globalThis.window = { dispatchEvent: (event) => events.push(event) }
    t.after(() => { globalThis.window = previousWindow })
    openTimelineAction({ type: 'peer-message', messageId: 7 })
    assert.equal(events.length, 1)
    assert.equal(events[0].type, 'twicc:open-peer-inbox')
    assert.deepEqual(events[0].detail, { messageId: 7 })
})
