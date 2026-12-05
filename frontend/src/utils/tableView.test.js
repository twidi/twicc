import test from 'node:test'
import assert from 'node:assert/strict'

import {
    MIN_COLUMN_WIDTH, describeColumns, fitColumnWidths, isUrl, parseCellJson, selectRows, toNumber,
} from './tableView.js'

test('numbers, with decimal comma, grouped thousands and percent', () => {
    assert.equal(toNumber('1 234,5'), 1234.5)
    assert.equal(toNumber('-3.5e2'), -350)
    assert.equal(toNumber('12 %'), 12)
    assert.equal(toNumber('12a'), null)
    assert.equal(toNumber('2026-12-05'), null)
})

test('URL and JSON cells', () => {
    assert.equal(isUrl('https://example.com/a?b=1'), true)
    assert.equal(isUrl('javascript:alert(1)'), false)
    assert.equal(isUrl('see https://example.com'), false)
    assert.deepEqual(parseCellJson('{"a": 1}'), { a: 1 })
    assert.equal(parseCellJson('42'), null)
    assert.equal(parseCellJson('[broken'), null)
})

test('columns follow the widest row and ignore empty cells for typing', () => {
    const columns = describeColumns(['n', ''], [['1', 'x'], ['', 'y', 'extra']])
    assert.deepEqual(columns.map(c => [c.name, c.numeric]), [['n', true], [null, false], [null, false]])
})

test('columns fill the width, shrink to the minimum, then overflow', () => {
    assert.deepEqual(fitColumnWidths([200, 200], 800), [400, 400])
    assert.deepEqual(fitColumnWidths([300, 300], 400), [200, 200])
    assert.deepEqual(fitColumnWidths([300, 300, 300], 200), Array(3).fill(MIN_COLUMN_WIDTH))
})

test('search, column filters and sort', () => {
    const rows = [['b', '10'], ['a', '9'], ['c', ''], ['ab', '100']]
    assert.deepEqual(selectRows(rows, { search: 'A', searchColumns: [0] }), [1, 3])
    assert.deepEqual(selectRows(rows, { search: 'a', searchColumns: [1] }), [])
    assert.deepEqual(selectRows(rows, { filters: { 0: 'a', 1: '10' } }), [3])
    assert.deepEqual(selectRows(rows, { sort: { column: 1, direction: 'asc', numeric: true } }), [1, 0, 3, 2])
    assert.deepEqual(selectRows(rows, { sort: { column: 1, direction: 'desc', numeric: true } }), [3, 0, 1, 2])
    assert.deepEqual(selectRows(rows, { sort: { column: 0, direction: 'asc', numeric: false } }), [1, 3, 0, 2])
})
