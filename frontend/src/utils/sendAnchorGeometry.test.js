// Run with: node --test src/utils/sendAnchorGeometry.test.js (from the frontend dir)
// Send-anchor geometry (docs/plans/2026-12-04-anchor-sent-message-design.md §B3-§B5).
import test from 'node:test'
import assert from 'node:assert/strict'

import { anchoredClampPx, classifyScroll, computeTailSpace, planAnchoredRowRestore } from './sendAnchorGeometry.js'

test('computeTailSpace fills the viewport right after a send', () =>
    assert.equal(computeTailSpace({ contentHeight: 1000, viewportHeight: 600, anchorTop: 900, restingTop: 0 }), 500))
test('computeTailSpace shrinks to 0 as content grows', () =>
    assert.equal(computeTailSpace({ contentHeight: 2000, viewportHeight: 600, anchorTop: 900, restingTop: 900 }), 0))
test('computeTailSpace keeps the resting position reachable after a shrink', () =>
    assert.equal(computeTailSpace({ contentHeight: 1450, viewportHeight: 600, anchorTop: null, restingTop: 900 }), 50))
test('computeTailSpace is 0 with nothing to keep', () =>
    assert.equal(computeTailSpace({ contentHeight: 100, viewportHeight: 600, anchorTop: null, restingTop: null }), 0))
test('anchoredClampPx is half the viewport', () => assert.equal(anchoredClampPx(601), 300))

// base: a 50px content shrink at the end; clientHeight 600; before: total 1500, tail 0, top 900 (= max);
// after the shrink the browser clamped to 850, then the tail grew to 50 (currentMax back to 900)
const shrink = { previousTop: 900, top: 850, currentMax: 900, revisionChanged: false, compensated: false,
    totalHeight: 1450, lastTotal: 1500, clientHeight: 600, lastClientHeight: 600, tailHeight: 50, lastTail: 0 }
test('classifyScroll detects a browser clamp once the tail made the old position reachable again', () =>
    assert.equal(classifyScroll(shrink), 'clamp'))
test('classifyScroll detects a clamp caused by a viewport growth', () =>
    assert.equal(classifyScroll({ ...shrink, totalHeight: 1500, lastTotal: 1500, clientHeight: 650, lastClientHeight: 600 }), 'clamp'))
test('classifyScroll treats a user or explicit move as rest', () =>
    assert.equal(classifyScroll({ ...shrink, revisionChanged: true }), 'rest'))
test('classifyScroll treats the scroller height compensation as rest', () =>
    assert.equal(classifyScroll({ ...shrink, compensated: true }), 'rest'))
test('classifyScroll treats a continuous upward scroll as rest', () =>
    assert.equal(classifyScroll({ ...shrink, top: 860, totalHeight: 1500, lastTotal: 1500 }), 'rest')) // no shrink
test('classifyScroll treats a drop below an unreachable old position as rest', () =>
    assert.equal(classifyScroll({ ...shrink, currentMax: 850 }), 'rest'))
test('classifyScroll treats a downward move as rest', () =>
    assert.equal(classifyScroll({ ...shrink, top: 950 }), 'rest'))
test('classifyScroll treats an upward stop above the transient max as rest', () =>
    assert.equal(classifyScroll({ ...shrink, top: 880 }), 'rest'))

test('planAnchoredRowRestore keeps the anchored row at its offset on its new key', () => {
    const positions = [{ key: 10, top: 0, height: 960 }, { key: 12, top: 960, height: 80 }]
    assert.deepEqual(planAnchoredRowRestore({ anchorKeyBefore: -2001, anchorOffset: 0, rowLineNum: 12, positions }),
        { action: 'top', top: 960 })
    assert.deepEqual(planAnchoredRowRestore({ anchorKeyBefore: -2001, anchorOffset: 20, rowLineNum: 12, positions }),
        { action: 'top', top: 940 })
})
test('planAnchoredRowRestore does nothing when the row is not rendered', () => {
    const positions = [{ key: 10, top: 0, height: 960 }]
    assert.deepEqual(planAnchoredRowRestore({ anchorKeyBefore: -2001, anchorOffset: 0, rowLineNum: 12, positions }),
        { action: 'none' })
})

test('planAnchoredRowRestore scans the positions from the end', () => {
    const untouchable = { get key() { throw new Error('read an older position') } }
    const positions = [...Array.from({ length: 50 }, () => untouchable), { key: 11, top: 5000 }, { key: 12, top: 5100 }]
    assert.deepEqual(planAnchoredRowRestore({ anchorKeyBefore: 12, anchorOffset: 100, rowLineNum: 12, positions }),
        { action: 'top', top: 5000 })
})
