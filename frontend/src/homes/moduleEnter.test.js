import test from 'node:test'
import assert from 'node:assert/strict'
import { createEnterCounter, ENTER_RESET_MS, MAX_ENTER_INDEX } from './moduleEnter.js'

test('modules ready close together enter one after the other', () => {
    const counter = createEnterCounter()
    assert.deepEqual([0, 50, 100, 150].map((now) => counter.next(now)), [0, 1, 2, 3])
})

test('the index stops at its cap', () => {
    const counter = createEnterCounter()
    const indexes = Array.from({ length: MAX_ENTER_INDEX + 4 }, (_, i) => counter.next(i * 10))
    assert.equal(Math.max(...indexes), MAX_ENTER_INDEX)
    assert.equal(indexes.at(-1), MAX_ENTER_INDEX)
})

test('a module ready after a quiet moment enters at once', () => {
    const counter = createEnterCounter()
    counter.next(0)
    counter.next(100)
    assert.equal(counter.next(100 + ENTER_RESET_MS + 1), 0)
    assert.equal(counter.next(100 + ENTER_RESET_MS + 50), 1)
})
