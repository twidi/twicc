import test from 'node:test'
import assert from 'node:assert/strict'
import { buildTreeRows, rowGuides } from './orchestrationRows.js'

const n = (id, ...children) => ({ id, children })
const open = () => false
// root ─ a ─ a1
//      │    └ a2
//      └ b
const tree = n('root', n('a', n('a1'), n('a2')), n('b'))

test('rows follow depth-first order with depth, last-child and through flags', () => {
    const rows = buildTreeRows([tree], { isCollapsed: open })
    assert.deepEqual(rows.map(r => [r.id, r.depth, r.isLast, r.through, r.hasChildren, r.expanded, r.isFirst]), [
        ['root', 0, true, [], true, true, true],
        ['a', 1, false, [], true, true, false],
        ['a1', 2, false, [true], false, true, false],
        ['a2', 2, true, [true], false, true, false],
        ['b', 1, true, [], false, true, false],
    ])
    assert.equal(rows[1].node, tree.children[0])
    assert.equal(rows[1].key, 'node:a')
})

test('a forest: every root is depth 0 and last, without guides', () => {
    const rows = buildTreeRows([n('x'), n('y', n('y1'))], { isCollapsed: open })
    assert.deepEqual(rows.map(r => [r.id, r.depth, r.isLast]), [['x', 0, true], ['y', 0, true], ['y1', 1, true]])
    assert.equal(rowGuides(rows[0]), null)
    assert.deepEqual(rowGuides(rows[2]), { columns: [], ownColumn: 0, ownEnds: true })
})

test('a collapsed node lists no descendant and says so', () => {
    const rows = buildTreeRows([tree], { isCollapsed: id => id === 'a' })
    assert.deepEqual(rows.map(r => r.id), ['root', 'a', 'b'])
    assert.equal(rows[1].expanded, false)
})

test('guides: continuing ancestor columns, own column, own line ending at the last child', () => {
    const rows = buildTreeRows([tree], { isCollapsed: open })
    assert.deepEqual(rowGuides(rows[2]), { columns: [0], ownColumn: 1, ownEnds: false })
    assert.deepEqual(rowGuides(rows[3]), { columns: [0], ownColumn: 1, ownEnds: true })
})

test('unchanged rows keep their objects; an unchanged list is the previous array', () => {
    const first = buildTreeRows([tree], { isCollapsed: open })
    assert.equal(buildTreeRows([tree], { isCollapsed: open, previous: first }), first)
    const collapsed = buildTreeRows([tree], { isCollapsed: id => id === 'a', previous: first })
    assert.equal(collapsed[0], first[0])
    assert.notEqual(collapsed[1], first[1])
    assert.equal(collapsed[2], first[4])
})

test('reordered rows with unchanged flags give a new array in the new order', () => {
    const roots = [n('x'), n('m1'), n('m2'), n('y')]
    const first = buildTreeRows(roots, { isCollapsed: open })
    const rows = buildTreeRows([0, 2, 1, 3].map(i => roots[i]), { isCollapsed: open, previous: first })
    assert.notEqual(rows, first)
    assert.deepEqual(rows.map(r => r.id), ['x', 'm2', 'm1', 'y'])
    assert.equal(rows[1], first[2])
})

test('a node replaced by a new object with the same id gets a new row', () => {
    const first = buildTreeRows([n('x'), n('y')], { isCollapsed: open })
    const y = n('y')
    const rows = buildTreeRows([first[0].node, y], { isCollapsed: open, previous: first })
    assert.equal(rows[0], first[0])
    assert.notEqual(rows[1], first[1])
    assert.equal(rows[1].node, y)
})

test('an appended sibling gives the previous last child a new row', () => {
    const x = n('x')
    const first = buildTreeRows([n('r', x)], { isCollapsed: open })
    const rows = buildTreeRows([n('r', x, n('y'))], { isCollapsed: open, previous: first })
    assert.notEqual(rows[1], first[1])
    assert.equal(rows[1].isLast, false)
})

test('a change of through values only gives the descendant a new row', () => {
    const a1 = n('a1')
    const a = n('a', a1)
    const first = buildTreeRows([n('r', a)], { isCollapsed: open })
    const rows = buildTreeRows([n('r', a, n('b'))], { isCollapsed: open, previous: first })
    assert.equal(rows[2].node, first[2].node)
    assert.equal(rows[2].isLast, first[2].isLast)
    assert.notEqual(rows[2], first[2])
    assert.deepEqual([first[2].through, rows[2].through], [[false], [true]])
})
