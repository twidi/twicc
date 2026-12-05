import test from 'node:test'
import assert from 'node:assert/strict'

import { countLabels, previewParts, selectLines, shapeOf } from './jsonLinesView.js'

test('previews show the first level only, in file order', () => {
    assert.deepEqual(previewParts({ type: 'a', input: { x: 1 }, tags: [1], none: [], n: null }, 'type'), [
        { key: 'input', text: '{…}' },
        { key: 'tags', text: '[…]' },
        { key: 'none', text: '[]' },
        { key: 'n', text: 'null' },
    ])
    assert.deepEqual(previewParts([1, { a: 2 }]), [{ key: null, text: '1' }, { key: null, text: '{…}' }])
    assert.deepEqual(previewParts('hello'), [{ key: null, text: 'hello' }])
    assert.equal(previewParts(Array(100).fill(1)).length, 31)
})

test('shapes', () => {
    assert.deepEqual(shapeOf({ a: 1 }), { kind: 'object', count: 1 })
    assert.deepEqual(shapeOf([]), { kind: 'array', count: 0 })
    assert.deepEqual(shapeOf('x'), { kind: 'text' })
    assert.deepEqual(shapeOf(null), { kind: 'null' })
})

test('lines are filtered by label and text', () => {
    const entries = ['{"type":"a"}', '{"type":"b","m":"Hello"}', '[1]']
    const labels = ['a', 'b', null]
    assert.deepEqual(selectLines(entries, { labels }), [0, 1, 2])
    assert.deepEqual(selectLines(entries, { labels, label: null }), [2])
    assert.deepEqual(selectLines(entries, { labels, label: 'b', search: 'hello' }), [1])
    assert.deepEqual(countLabels([null, 'a', 'b', 'b']), [['b', 2], ['a', 1], [null, 1]])
})
