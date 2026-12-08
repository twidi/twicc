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

test('with weights, a module that grows, shrinks or empties moves no module to another column', () => {
    const layout = (attentionHeight) => layoutMasonry([
        { key: 'composer', span: 1, height: 60, weight: 60 },
        { key: 'attention', span: 1, height: attentionHeight, weight: 50 },
        { key: 'recent', span: 1, height: 120, weight: 120 },
        { key: 'projects', span: 1, height: 90, weight: 90 },
        { key: 'quotas', span: 1, height: 40, weight: 40 },
        { key: 'wide', span: 2, height: 30, weight: 30 },
    ], grid(3)).positions
    const empty = layout(0)
    for (const attentionHeight of [20, 50, 200]) {
        const filled = layout(attentionHeight)
        for (const key of Object.keys(empty)) assert.equal(filled[key].x, empty[key].x, `${key} at ${attentionHeight}`)
    }
    // The empty module takes no room: the module below it in its column starts at the top.
    assert.equal(empty.attention.x, empty.projects.x)
    assert.equal(empty.projects.y, 0)
    // Filled, it pushes that module down by its real height (and the gap).
    assert.equal(layout(200).projects.y, 210)
})

test('with weights, the measured heights set the vertical positions', () => {
    const { positions, height } = layoutMasonry([
        { key: 'a', span: 1, height: 10, weight: 100 },
        { key: 'b', span: 1, height: 80, weight: 20 },
        { key: 'c', span: 1, height: 10, weight: 10 },
        { key: 'd', span: 2, height: 10, weight: 10 },
    ], grid(2))
    // Columns by weight: b goes right of a; c goes under b (load 30 < 110), though b is taller.
    assert.deepEqual([positions.a.x, positions.b.x, positions.c.x], [0, 110, 110])
    assert.equal(positions.c.y, 90)
    // A wide module starts below the lowest real end of its columns.
    assert.equal(positions.d.y, 110)
    assert.equal(height, 120)
})

test('the drop index counts the weights', () => {
    // "a" is short but weighs a lot: the module after it goes to the second column.
    const items = [
        { key: 'a', span: 1, height: 10, weight: 200 },
        { key: 'b', span: 1, height: 10, weight: 10 },
    ]
    // Dragging "b" before "a" puts it in the first column; after "a", in the second.
    assert.equal(pickDropIndex(items, 'b', { x: 160, y: 5 }, grid(2), 0), 1)
    assert.equal(pickDropIndex(items, 'b', { x: 50, y: 5 }, grid(2), 1), 0)
})
