// Run with: node --test src/utils/sendAnchorGeometry.test.js (from the frontend dir)
// Send-anchor geometry (docs/plans/2026-12-04-anchor-sent-message-design.md §B3-§B5).
import test from 'node:test'
import assert from 'node:assert/strict'

import { anchoredClampPx, classifyScroll, contentBelowReadingPosition } from './sendAnchorGeometry.js'

test('content below the reading position starts at the lower of the anchor and the resting position', () => {
    assert.equal(contentBelowReadingPosition({ contentHeight: 1000, anchorTop: 900, restingTop: 0 }), 100)
    assert.equal(contentBelowReadingPosition({ contentHeight: 1000, anchorTop: 900, restingTop: 950 }), 50)
})
test('content below the reading position can become negative after content shrinks', () =>
    assert.equal(contentBelowReadingPosition({ contentHeight: 800, anchorTop: null, restingTop: 900 }), -100))
test('no reading position requires no tail', () =>
    assert.equal(contentBelowReadingPosition({ contentHeight: 100, anchorTop: null, restingTop: null }), null))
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
