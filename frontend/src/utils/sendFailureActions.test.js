import test from 'node:test'
import assert from 'node:assert/strict'
import { createSendFailureActions } from './sendFailureActions.js'

// A late ack after a mid-turn orphan conversion (spec §A5): only the real line heals it.

/** A store whose `r` send became the failed bubble `code`, its in-flight entry consumed. */
function failedSendStore(code) {
    const inflight = new Map(), deleted = []
    const store = {
        sessions: {},
        localState: { failedSends: { s: { r: { requestId: 'r', sessionId: 's', text: 'go', code } } } },
        ...createSendFailureActions(inflight, { deleteInflight: async id => deleted.push(id) }),
    }
    store.removeFailedSend = (sessionId, requestId) => { delete store.localState.failedSends[sessionId][requestId] }
    return { store, inflight, deleted }
}

test('a late ack keeps a mid-turn message the agent did not take', () => {
    const { store, deleted } = failedSendStore('mid_turn_not_taken')
    store.confirmInflightSend('s', 'r')
    assert.ok(store.localState.failedSends.s.r, 'the failed bubble stays')
    assert.deepEqual(deleted, [], 'its stored snapshot stays: it survives a reload')
    store.markInflightSendAccepted('s', 'r')
    assert.ok(store.localState.failedSends.s.r, 'an async acceptance does not revive it either')
})

test('a late ack still removes any other failed send', () => {
    const { store, deleted } = failedSendStore('delivery_unconfirmed')
    store.confirmInflightSend('s', 'r')
    assert.equal(store.localState.failedSends.s.r, undefined)
    assert.deepEqual(deleted, ['r'])
})

test('an ack with a live in-flight entry confirms it even beside a not-taken failure', () => {
    const { store, inflight, deleted } = failedSendStore('mid_turn_not_taken')
    inflight.set('r', { sessionId: 's', text: 'go' })
    store.confirmInflightSend('s', 'r')
    assert.equal(inflight.has('r'), false)
    assert.deepEqual(deleted, ['r'])
})

test('failInflightSend applies the failure directly and ignores an old ephemeral field', () => {
    const inflight = new Map(), applied = []
    const store = {
        sessions: {},
        localState: { failedSends: {}, draftAliases: {} },
        ...createSendFailureActions(inflight, { deleteInflight: async () => {} }),
        _applySendFailure: (requestId, entry, info) => applied.push([requestId, entry.sessionId, info]),
    }
    // A record stored before the removal can still hold `ephemeral: true`; its session is not loaded.
    inflight.set('r1', { sessionId: 'gone', text: 'one', ephemeral: true })
    inflight.set('r2', { sessionId: 's', text: 'two' })
    inflight.set('r3', { sessionId: 's', text: 'three', status: 'accepted' })
    assert.equal(store.failInflightSend('r1', 'boom'), true)
    assert.equal(store.failInflightSend('r2', 'boom'), true)
    assert.equal(store.failInflightSend('r3', 'boom'), true)
    assert.equal(store.failInflightSend('missing', 'boom'), false)
    assert.deepEqual(applied, [['r1', 'gone', 'boom'], ['r2', 's', 'boom']])
    assert.deepEqual([...inflight.keys()], ['r3'], 'an accepted send waits for its acknowledgement')
})
