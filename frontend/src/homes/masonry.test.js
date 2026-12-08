import test from 'node:test'
import assert from 'node:assert/strict'
import { cleanColumn, columnCount, columnStart, columnWidth, effectiveSpan, layoutMasonry, moveEntry, pickDrop } from './masonry.js'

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
    assert.deepEqual(positions.a, { x: 0, y: 0, width: 100, span: 1, start: 0 })
    assert.deepEqual(positions.b, { x: 110, y: 0, width: 100, span: 1, start: 1 })
    assert.deepEqual(positions.c, { x: 220, y: 0, width: 100, span: 1, start: 2 })
    // b and c end at the same height: the leftmost wins.
    assert.deepEqual(positions.d, { x: 110, y: 50, width: 100, span: 1, start: 1 })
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
    assert.deepEqual(positions.d, { x: 110, y: 60, width: 210, span: 2, start: 1 })
    assert.deepEqual(positions.e, { x: 0, y: 110, width: 320, span: 3, start: 0 })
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

test('a column is well formed or dropped', () => {
    assert.deepEqual(cleanColumn({ index: 2, of: 4 }), { index: 2, of: 4 })
    for (const bad of [null, 'x', { index: 4, of: 4 }, { index: -1, of: 4 }, { index: 0, of: 7 }, { index: 0, of: 0 }, { index: 1.5, of: 4 }]) {
        assert.equal(cleanColumn(bad), null, JSON.stringify(bad))
    }
})

test('a placed module keeps its position across the width on every column count', () => {
    // Columns of a 6-column grid, on 4, 3, 2 and 1 columns: neighbours merge, left stays left.
    const on = (columns) => [0, 1, 2, 3, 4, 5].map((index) => columnStart({ index, of: 6 }, 1, columns))
    assert.deepEqual(on(6), [0, 1, 2, 3, 4, 5])
    assert.deepEqual(on(4), [0, 0, 1, 2, 2, 3])
    assert.deepEqual(on(3), [0, 0, 1, 1, 2, 2])
    assert.deepEqual(on(2), [0, 0, 0, 1, 1, 1])
    assert.deepEqual(on(1), [0, 0, 0, 0, 0, 0])
    // A wide module moves left to fit: columns 2 and 3 of 3 become 1 and 2 of 2.
    assert.equal(columnStart({ index: 1, of: 3 }, 2, 2), 0)
})

test('placed modules stay in their column whatever the heights', () => {
    const layout = (height) => layoutMasonry([
        { key: 'a', span: 1, height, column: { index: 0, of: 3 } },
        { key: 'b', span: 1, height: 10, column: { index: 2, of: 3 } },
        { key: 'c', span: 1, height: 10, column: { index: 0, of: 3 } },
        { key: 'd', span: 2, height: 10, column: { index: 1, of: 3 } },
    ], grid(3)).positions
    for (const height of [0, 10, 500]) {
        const positions = layout(height)
        assert.deepEqual(['a', 'b', 'c', 'd'].map((key) => positions[key].start), [0, 2, 0, 1], `height ${height}`)
    }
    // "c" is under "a", "d" (columns 2 and 3) is under "b".
    assert.equal(layout(500).c.y, 510)
    assert.equal(layout(500).d.y, 20)
    // The empty column 2 stays empty: "d" starts at the top of its columns' real end.
    assert.equal(layout(0).c.y, 0)
})

const placed = (key, index, of, height = 50, span = 1) => ({ key, span, height, column: { index, of } })

test('a drop goes under the modules above it, in the column under the left edge', () => {
    // Three columns: a / b, c / d.
    const items = [placed('a', 0, 3), placed('b', 0, 3), placed('c', 1, 3), placed('d', 2, 3)]
    // "d" dropped in column 2 (left edge near x = 110), its middle at y = 80: under "c".
    assert.deepEqual(pickDrop(items, 'd', { left: 100, middle: 80 }, grid(3)), { index: 3, column: { index: 1, of: 3 } })
    // In column 1 between "a" (middle 25) and "b" (middle 85): after "a", with a's column.
    assert.deepEqual(pickDrop(items, 'd', { left: 0, middle: 50 }, grid(3)), { index: 1, column: { index: 0, of: 3 } })
    // At the top of column 1: before "a".
    assert.deepEqual(pickDrop(items, 'd', { left: 0, middle: 5 }, grid(3)), { index: 0, column: { index: 0, of: 3 } })
    // Missing key.
    assert.equal(pickDrop(items, 'zz', { left: 0, middle: 0 }, grid(3)), null)
})

test('a drop where columns merged takes the column of the module above it', () => {
    // Arranged on 4 columns, shown on 1: a (col 2 of 4) then b (col 3 of 4).
    const items = [placed('a', 1, 4), placed('b', 2, 4), placed('new', 0, 4)]
    // "new" dropped between a (middle 25) and b (middle 85): under a, in a's column.
    assert.deepEqual(pickDrop(items, 'new', { left: 0, middle: 50 }, grid(1)), { index: 1, column: { index: 1, of: 4 } })
    // Above a: nothing above, so it takes a's column (the module below).
    assert.deepEqual(pickDrop(items, 'new', { left: 0, middle: 5 }, grid(1)), { index: 0, column: { index: 1, of: 4 } })
})

test('a drop in an empty column takes that column', () => {
    const items = [placed('a', 0, 3), placed('b', 0, 3)]
    assert.deepEqual(pickDrop(items, 'b', { left: 220, middle: 25 }, grid(3)), { index: 1, column: { index: 2, of: 3 } })
})

test('a wide module is dropped where it fits, and a full one keeps its column', () => {
    const items = [placed('a', 0, 3), placed('w', 0, 3, 50, 2), { key: 'f', span: 'full', height: 50 }]
    // Two columns wide, left edge over the last column: moved left to columns 2 and 3, before
    // "f" (the first module below it in its columns; "a" is not in them).
    assert.deepEqual(pickDrop(items, 'w', { left: 220, middle: 5 }, grid(3)), { index: 1, column: { index: 1, of: 3 } })
    assert.deepEqual(pickDrop(items, 'f', { left: 220, middle: 5 }, grid(3)), { index: 0, column: { index: 0, of: 3 } })
})

test('a neighbour moved left by its own span does not lend its column', () => {
    // "w" (2 wide) wants column 3 of 3 but is moved to column 2; "x" dropped in column 2 under it.
    const items = [placed('w', 2, 3, 50, 2), placed('x', 0, 3)]
    assert.deepEqual(pickDrop(items, 'x', { left: 110, middle: 80 }, grid(3)), { index: 1, column: { index: 1, of: 3 } })
})
