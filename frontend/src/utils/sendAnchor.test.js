// Run with: node --test src/utils/sendAnchor.test.js (from the frontend dir)
// The per-session send anchor: the sent message's row it follows
// (docs/plans/2026-12-04-anchor-sent-message-design.md §B2, §B3).
import test from 'node:test'
import assert from 'node:assert/strict'
import { anchorRowMissing, createSendAnchor, followSendAnchor, moveSessionKeyed } from './sendAnchor.js'

test('createSendAnchor starts clamped and not expanded', () => {
    assert.deepEqual(createSendAnchor(1, -2000, 'r1'),
        { seq: 1, rowLineNum: -2000, requestId: 'r1', preservePosition: true })
})

test('moveSessionKeyed moves an entry and ignores a missing one', () => {
    const value = { rowLineNum: -2000 }
    const map = { draft: value, other: 1 }
    moveSessionKeyed(map, 'draft', 'real')
    assert.deepEqual(map, { real: value, other: 1 })
    assert.strictEqual(map.real, value)
    moveSessionKeyed(map, 'missing', 'elsewhere')
    assert.deepEqual(map, { real: value, other: 1 })
    assert.equal('elsewhere' in map, false)
    moveSessionKeyed(undefined, 'draft', 'real')
})

test('anchorRowMissing is true only when the anchored row is absent', () => {
    const anchor = createSendAnchor(1, -2001, 'r1')
    assert.equal(anchorRowMissing(anchor, [{ lineNum: 3 }, { lineNum: -2001 }]), false)
    assert.equal(anchorRowMissing(anchor, [{ lineNum: 3 }, { lineNum: -2002 }]), true)
    assert.equal(anchorRowMissing(anchor, []), true)
    assert.equal(anchorRowMissing(null, []), false)
})

test('followSendAnchor ignores another row', () => {
    const anchor = createSendAnchor(1, -2001, 'r1')
    assert.strictEqual(followSendAnchor(anchor, -2002, 12), anchor)
    assert.strictEqual(followSendAnchor(anchor, -2002, null), anchor)
    assert.equal(followSendAnchor(null, -2001, 12), null)
})

test('followSendAnchor moves to the real line', () => {
    const anchor = createSendAnchor(1, -2001, 'r1')
    const moved = followSendAnchor(anchor, -2001, 12)
    assert.deepEqual(moved, { ...anchor, rowLineNum: 12, preservePosition: true })
    assert.notStrictEqual(moved, anchor)
    assert.equal(anchor.rowLineNum, -2001, 'the anchor is never mutated')
})

test('followSendAnchor moves to the merged line', () => {
    // One real line replaces two bubbles: each follow carries its own anchor.
    const first = createSendAnchor(1, -2001, 'r1')
    const second = createSendAnchor(2, -2002, 'r2')
    const matches = [[-2001, 12], [-2002, 12]]
    assert.equal(matches.reduce((anchor, [from, to]) => followSendAnchor(anchor, from, to), first).rowLineNum, 12)
    assert.equal(matches.reduce((anchor, [from, to]) => followSendAnchor(anchor, from, to), second).rowLineNum, 12)
})

test('following a failed send keeps the normal reading-position restore', () => {
    const anchor = createSendAnchor(1, -2001, 'r1')
    const moved = followSendAnchor(anchor, -2001, -3000, { preservePosition: false })
    assert.deepEqual(moved, { ...anchor, rowLineNum: -3000, preservePosition: false })
    assert.equal(followSendAnchor(moved, -3000, 14).preservePosition, false, 'a later heal keeps the reading position')
})

test('followSendAnchor to null ends the anchor', () => {
    assert.equal(followSendAnchor(createSendAnchor(1, -2000, 'r1'), -2000, null), null)
})

test('anchorRowMissing scans from the end: a row near the end never reads the older rows', () => {
    const anchor = createSendAnchor(1, -2001, 'r1')
    const untouchable = { get lineNum() { throw new Error('read an older row') } }
    const items = [...Array.from({ length: 50 }, () => untouchable), { lineNum: 40 }, { lineNum: -2001 }, { lineNum: 41 }]
    assert.equal(anchorRowMissing(anchor, items), false)
})
