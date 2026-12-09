import test from 'node:test'
import assert from 'node:assert/strict'
import { effectScope, reactive } from 'vue'
import { sharedComputed } from './sharedComputed.js'

// A shared list over `state.items`, keyed by `scope`; `runs` counts the computations.
function makeShared() {
    const state = reactive({ items: [1, 2, 3, 4] })
    const counter = { runs: 0 }
    const use = sharedComputed(
        ({ scope }) => scope,
        ({ scope }) => {
            counter.runs++
            return state.items.filter(item => (scope === 'even' ? item % 2 === 0 : item % 2 === 1))
        },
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

test('the last consumer releases the computation; a later one computes afresh', () => {
    const { state, counter, use } = makeShared()
    const a = consumer(use, () => ({ scope: 'even' }))
    const b = consumer(use, () => ({ scope: 'even' }))
    assert.deepEqual(a.list.value, [2, 4])
    a.stop()
    // Still held by b: a new consumer reuses the cached value.
    const c = consumer(use, () => ({ scope: 'even' }))
    assert.deepEqual(c.list.value, [2, 4])
    assert.equal(counter.runs, 1)
    b.stop()
    c.stop()
    // Released: nothing recomputes on a change, and a new consumer gets a new computation.
    state.items = [2]
    assert.equal(counter.runs, 1)
    const d = consumer(use, () => ({ scope: 'even' }))
    assert.deepEqual(d.list.value, [2])
    assert.equal(counter.runs, 2)
    // A consumer that moves away releases its old computation too.
    const inputs = reactive({ scope: 'even' })
    d.stop()
    const e = consumer(use, () => ({ scope: inputs.scope }))
    assert.deepEqual(e.list.value, [2])
    assert.equal(counter.runs, 3)
    inputs.scope = 'odd'
    inputs.scope = 'even'
    assert.deepEqual(e.list.value, [2])
    assert.equal(counter.runs, 4, 'the even computation was released when e left it')
})
