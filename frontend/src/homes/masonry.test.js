import test from 'node:test'
import assert from 'node:assert/strict'
import { columnCount, columnWidth, effectiveSpan, layoutMasonry, moveEntry, pickDropIndex } from './masonry.js'

const GAP = 10
const MIN_WIDTH = 300

function grid(columns, colWidth = 100) {
    return { columns, columnWidth: colWidth, gap: GAP }
}

test('the column count follows the width, between 1 and 6', () => {
    assert.equal(columnCount(0, GAP, MIN_WIDTH), 1)
    assert.equal(columnCount(250, GAP, MIN_WIDTH), 1)
    assert.equal(columnCount(610, GAP, MIN_WIDTH), 2)
    assert.equal(columnCount(919, GAP, MIN_WIDTH), 2)
    assert.equal(columnCount(920, GAP, MIN_WIDTH), 3)
    assert.equal(columnCount(10000, GAP, MIN_WIDTH), 6)
    // Before the grid's measure (no minimum width yet): one column.
    assert.equal(columnCount(920, GAP, 0), 1)
    // A larger font: the same width holds fewer columns.
    assert.equal(columnCount(920, GAP * 1.25, MIN_WIDTH * 1.25), 2)
    assert.equal(columnWidth(310, 2, GAP), 150)
})

test('a span is clamped to the column count; full covers every column', () => {
    assert.equal(effectiveSpan('full', 3), 3)
    assert.equal(effectiveSpan(2, 3), 2)
    assert.equal(effectiveSpan(5, 3), 3)
    assert.equal(effectiveSpan(0, 3), 1)
    assert.equal(effectiveSpan('x', 3), 1)
})

test('one column: the list order is the vertical order', () => {
    const { positions, height } = layoutMasonry([
        { key: 'a', span: 2, height: 50 },
        { key: 'b', span: 'full', height: 30 },
        { key: 'c', span: 1, height: 20 },
    ], grid(1))
    assert.deepEqual(Object.values(positions).map((p) => [p.x, p.y, p.width]), [[0, 0, 100], [0, 60, 100], [0, 100, 100]])
    assert.equal(height, 120)
})

test('each module goes to the lowest run of columns, leftmost on a tie', () => {
    const { positions } = layoutMasonry([
        { key: 'a', span: 1, height: 100 },
        { key: 'b', span: 1, height: 40 },
        { key: 'c', span: 1, height: 40 },
        { key: 'd', span: 1, height: 10 },
    ], grid(3))
    assert.deepEqual(positions.a, { x: 0, y: 0, width: 100, span: 1 })
    assert.deepEqual(positions.b, { x: 110, y: 0, width: 100, span: 1 })
    assert.deepEqual(positions.c, { x: 220, y: 0, width: 100, span: 1 })
    // b and c end at the same height: the leftmost wins.
    assert.deepEqual(positions.d, { x: 110, y: 50, width: 100, span: 1 })
})

test('a wide module waits for the lowest run of adjacent columns', () => {
    const { positions, height } = layoutMasonry([
        { key: 'a', span: 1, height: 100 },
        { key: 'b', span: 1, height: 20 },
        { key: 'c', span: 1, height: 50 },
        { key: 'd', span: 2, height: 10 },
        { key: 'e', span: 'full', height: 10 },
    ], grid(3))
    // Runs of two: [a, b] ends at 110, [b, c] ends at 60.
    assert.deepEqual(positions.d, { x: 110, y: 60, width: 210, span: 2 })
    assert.deepEqual(positions.e, { x: 0, y: 110, width: 320, span: 3 })
    assert.equal(height, 120)
})

test('an empty module takes no room and adds no gap', () => {
    const { positions, height } = layoutMasonry([
        { key: 'a', span: 1, height: 0 },
        { key: 'b', span: 1, height: 40 },
    ], grid(1))
    assert.equal(positions.b.y, 0)
    assert.equal(height, 40)
    assert.equal(layoutMasonry([], grid(2)).height, 0)
})

test('moveEntry returns a moved copy and ignores invalid moves', () => {
    const list = ['a', 'b', 'c']
    assert.deepEqual(moveEntry(list, 0, 2), ['b', 'c', 'a'])
    assert.deepEqual(moveEntry(list, 2, 0), ['c', 'a', 'b'])
    assert.deepEqual(moveEntry(list, 0, 5), ['a', 'b', 'c'])
    assert.deepEqual(list, ['a', 'b', 'c'])
})

test('the drop index is the slot closest to the dragged module', () => {
    const items = [
        { key: 'a', span: 1, height: 50 },
        { key: 'b', span: 1, height: 50 },
        { key: 'c', span: 1, height: 50 },
    ]
    // One column of three 50px modules: slots at y = 0, 60, 120 (centers 25, 85, 145).
    assert.equal(pickDropIndex(items, 'a', { x: 50, y: 25 }, grid(1), 0), 0)
    assert.equal(pickDropIndex(items, 'a', { x: 50, y: 140 }, grid(1), 0), 2)
    assert.equal(pickDropIndex(items, 'c', { x: 50, y: 20 }, grid(1), 2), 0)
    // Three columns: dragging "a" over the third column.
    assert.equal(pickDropIndex(items, 'a', { x: 270, y: 25 }, grid(3), 0), 2)
})

test('the current drop index wins unless another one is clearly closer', () => {
    const items = [
        { key: 'a', span: 1, height: 50 },
        { key: 'b', span: 1, height: 50 },
    ]
    // Centers: index 0 → 25, index 1 → 85. At y = 60 index 1 is closer by 10px only.
    assert.equal(pickDropIndex(items, 'a', { x: 50, y: 60 }, grid(1), 0, 12), 0)
    assert.equal(pickDropIndex(items, 'a', { x: 50, y: 70 }, grid(1), 0, 12), 1)
    assert.equal(pickDropIndex(items, 'missing', { x: 0, y: 0 }, grid(1), 1), 1)
})
