import test from 'node:test'
import assert from 'node:assert/strict'
import { effectScope, reactive, watchEffect } from 'vue'
import { sharedComputed } from './sharedComputed.js'

// A shared list over `state.items`, keyed by `scope`; `runs` counts the computations.
function makeShared(options) {
    const state = reactive({ items: [1, 2, 3, 4] })
    const counter = { runs: 0 }
    const use = sharedComputed(
        ({ scope }) => scope,
        ({ scope }) => {
            counter.runs++
            return state.items.filter(item => (scope === 'even' ? item % 2 === 0 : item % 2 === 1))
        },
        options,
    )
    return { state, counter, use }
}

// A consumer: a detached effect scope, as a component's setup.
function consumer(use, inputs) {
    const scope = effectScope(true)
    const list = scope.run(() => use(inputs))
    return { list, stop: () => scope.stop() }
}

test('consumers with the same inputs share one computation, and follow its dependencies', () => {
    const { state, counter, use } = makeShared()
    const a = consumer(use, () => ({ scope: 'even' }))
    const b = consumer(use, () => ({ scope: 'even' }))
    assert.deepEqual(a.list.value, [2, 4])
    assert.equal(b.list.value, a.list.value, 'the same array')
    assert.equal(counter.runs, 1)
    state.items = [1, 2, 3, 4, 6]
    assert.deepEqual(b.list.value, [2, 4, 6])
    assert.deepEqual(a.list.value, [2, 4, 6])
    assert.equal(counter.runs, 2)
    const other = consumer(use, () => ({ scope: 'odd' }))
    assert.deepEqual(other.list.value, [1, 3])
    assert.equal(counter.runs, 3, 'other inputs, their own computation')
})

test('a consumer follows its inputs to another shared computation', () => {
    const { counter, use } = makeShared()
    const inputs = reactive({ scope: 'even' })
    const a = consumer(use, () => ({ scope: inputs.scope }))
    const b = consumer(use, () => ({ scope: 'odd' }))
    assert.deepEqual(a.list.value, [2, 4])
    assert.deepEqual(b.list.value, [1, 3])
    inputs.scope = 'odd'
    assert.equal(a.list.value, b.list.value, 'joins the computation of its new inputs')
    assert.equal(counter.runs, 2)
})

test('the last consumer releases the computation: no more work on a change, a later one computes afresh', () => {
    const { state, counter, use } = makeShared()
    // Each consumer reads the list in a live effect, as a component's render does.
    const live = (inputs) => {
        const scope = effectScope(true)
        const seen = []
        const list = scope.run(() => {
            const shared = use(inputs)
            watchEffect(() => seen.push(shared.value.length), { flush: 'sync' })
            return shared
        })
        return { list, seen, stop: () => scope.stop() }
    }
    const a = live(() => ({ scope: 'even' }))
    const b = live(() => ({ scope: 'even' }))
    assert.equal(counter.runs, 1)
    state.items = [2, 4, 6]
    assert.equal(counter.runs, 2, 'one computation for both live readers')
    assert.deepEqual([...a.seen], [2, 3])
    assert.deepEqual([...b.seen], [2, 3])
    a.stop()
    state.items = [2]
    assert.equal(counter.runs, 3, 'still live for b')
    assert.deepEqual([...b.seen], [2, 3, 1])
    b.stop()
    // Released: a change runs nothing (no live reader is left on the shared computation).
    state.items = [2, 8]
    assert.equal(counter.runs, 3)
    // The key is forgotten: a new consumer gets a new computation even with no change.
    const c = live(() => ({ scope: 'even' }))
    assert.equal(counter.runs, 4)
    const d = live(() => ({ scope: 'even' }))
    assert.equal(counter.runs, 4, 'a held key is reused')
    // A consumer that moves away releases its old key too.
    c.stop()
    d.stop()
    const inputs = reactive({ scope: 'even' })
    const e = live(() => ({ scope: inputs.scope }))
    assert.equal(counter.runs, 5)
    inputs.scope = 'odd'
    assert.equal(counter.runs, 6)
    inputs.scope = 'even'
    assert.equal(counter.runs, 7, 'the even key was forgotten when e left it')
    e.stop()
})

test('a disposed consumer keeps its last value (or the initial one), never undefined', () => {
    const { use } = makeShared({ initial: [] })
    const read = consumer(use, () => ({ scope: 'even' }))
    assert.deepEqual([...read.list.value], [2, 4])
    read.stop()
    assert.deepEqual([...read.list.value], [2, 4], 'a read after unmount')
    const unread = consumer(use, () => ({ scope: 'odd' }))
    unread.stop()
    assert.deepEqual([...unread.list.value], [], 'never read before its disposal: the initial value')
})
