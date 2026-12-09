import test from 'node:test'
import assert from 'node:assert/strict'
import { ref, nextTick } from 'vue'
import { useVisibleComputed } from './useVisibleComputed.js'

test('default: hidden on first read returns the initial value without reading the source', () => {
    let reads = 0
    const source = ref(1)
    const value = useVisibleComputed(ref(false))(() => { reads++; return source.value }, 'initial')
    assert.equal(value.value, 'initial')
    assert.equal(reads, 0)
})

test('seedWhenHidden: hidden on first read computes once, then freezes until active', async () => {
    let reads = 0
    const active = ref(false)
    const source = ref(1)
    const value = useVisibleComputed(active, { seedWhenHidden: true })(() => { reads++; return source.value })
    assert.equal(value.value, 1)
    assert.equal(reads, 1)
    source.value = 2
    await nextTick()
    assert.equal(value.value, 1)
    source.value = 3
    await nextTick()
    assert.equal(value.value, 1)
    const frozenReads = reads
    active.value = true
    assert.equal(value.value, 3)
    assert.equal(reads, frozenReads + 1)
})

test('seedWhenHidden: after an active run, hiding again freezes without re-running the getter', async () => {
    let reads = 0
    const active = ref(true)
    const source = ref(1)
    const value = useVisibleComputed(active, { seedWhenHidden: true })(() => { reads++; return source.value })
    assert.equal(value.value, 1)
    assert.equal(reads, 1)
    active.value = false
    assert.equal(value.value, 1)
    source.value = 2
    await nextTick()
    assert.equal(value.value, 1)
    assert.equal(reads, 1)
    active.value = true
    assert.equal(value.value, 2)
    assert.equal(reads, 2)
})
