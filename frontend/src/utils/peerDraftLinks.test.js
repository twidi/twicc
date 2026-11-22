import test from 'node:test'
import assert from 'node:assert/strict'

import { addPeerMessageLink, removePeerMessageLink, restorePeerMessageIds } from './peerDraftLinks.js'

test('adds without duplicates', () => {
    const ids = [7]
    const next = addPeerMessageLink(ids, 9)
    assert.deepEqual(next, [7, 9])
    assert.notStrictEqual(next, ids)
    assert.deepEqual(ids, [7])
    // Same message again (a redelivery to the same draft): no second entry.
    assert.deepEqual(addPeerMessageLink(next, 9), [7, 9])
    // A route or prop can carry the pk as a string.
    assert.deepEqual(addPeerMessageLink(next, '9'), [7, 9])
    assert.deepEqual(addPeerMessageLink(undefined, 3), [3])
    assert.deepEqual(addPeerMessageLink(null, 3), [3])
    assert.deepEqual(addPeerMessageLink([3], null), [3])
})

test('restores a legacy scalar', () => {
    assert.deepEqual(restorePeerMessageIds({ peerMessageId: 12 }), [12])
    assert.deepEqual(restorePeerMessageIds({ peerMessageId: 0 }), [0])
})

test('restores the new list', () => {
    assert.deepEqual(restorePeerMessageIds({ peerMessageIds: [4, 5] }), [4, 5])
    // The list wins over a stale scalar.
    assert.deepEqual(restorePeerMessageIds({ peerMessageIds: [4], peerMessageId: 1 }), [4])
    assert.deepEqual(restorePeerMessageIds({ peerMessageIds: [] }), [])
})

test('restores nothing', () => {
    assert.deepEqual(restorePeerMessageIds({}), [])
    assert.deepEqual(restorePeerMessageIds({ peerMessageId: null }), [])
    assert.deepEqual(restorePeerMessageIds({ peerMessageId: undefined }), [])
    assert.deepEqual(restorePeerMessageIds(null), [])
})

test('removes one message', () => {
    const ids = [7, 9]
    const next = removePeerMessageLink(ids, '9')
    assert.deepEqual(next, [7])
    assert.notStrictEqual(next, ids)
    assert.deepEqual(ids, [7, 9])
    assert.deepEqual(removePeerMessageLink([7], 3), [7])
    assert.deepEqual(removePeerMessageLink(undefined, 3), [])
})
