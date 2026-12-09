import test from 'node:test'
import assert from 'node:assert/strict'
import { createPinia, setActivePinia } from 'pinia'
import { useArtifactWidgetsStore, widgetsTransport } from './artifactWidgets.js'

test('requests in one tick merge into one fetch and skip cached ids', async (context) => {
    const calls = []
    const original = widgetsTransport.fetch
    widgetsTransport.fetch = async (ids) => { calls.push(ids); return Object.fromEntries(ids.map((id) => [String(id), []])) }
    context.after(() => { widgetsTransport.fetch = original })
    setActivePinia(createPinia())
    const store = useArtifactWidgetsStore()
    await Promise.all([store.request([1, 2]), store.request([2, 3])])
    assert.deepEqual(calls, [[1, 2, 3]])
    await store.request([1])
    assert.equal(calls.length, 1)
    await store.request([1], { force: true })
    assert.deepEqual(calls[1], [1])
})

test('a failed fetch rejects every waiting caller and caches nothing', async (context) => {
    const original = widgetsTransport.fetch
    widgetsTransport.fetch = async () => { throw new Error('offline') }
    context.after(() => { widgetsTransport.fetch = original })
    setActivePinia(createPinia())
    const store = useArtifactWidgetsStore()
    const results = await Promise.allSettled([store.request([9]), store.request([9])])
    assert.deepEqual(results.map((r) => r.status), ['rejected', 'rejected'])
    assert.equal(store.known(9), false)
})

test('an in-flight id is not requested again and an id absent from the answer is cached empty', async (context) => {
    const calls = []
    let release
    const original = widgetsTransport.fetch
    widgetsTransport.fetch = async (ids) => {
        calls.push(ids)
        await new Promise((resolve) => { release = resolve })
        return { 1: [{ path: 'twicc_widget.html', name: 'Main', span: 2, height: null }] }
    }
    context.after(() => { widgetsTransport.fetch = original })
    setActivePinia(createPinia())
    const store = useArtifactWidgetsStore()
    const first = store.request([1, 2])
    await new Promise((resolve) => setTimeout(resolve, 0))
    const second = store.request([2], { force: true })
    release()
    await Promise.all([first, second])
    assert.deepEqual(calls, [[1, 2]])
    assert.deepEqual(store.widget(1, 'twicc_widget.html'), { path: 'twicc_widget.html', name: 'Main', span: 2, height: null })
    assert.equal(store.widget(1, 'twicc_widgets/other.html'), null)
    assert.equal(store.known(2), true)
    assert.equal(store.widget(2, 'twicc_widget.html'), null)
    await store.request([2])
    assert.equal(calls.length, 1)
})

test('more than 200 ids are split into requests of 200 at most', async (context) => {
    const calls = []
    const original = widgetsTransport.fetch
    widgetsTransport.fetch = async (ids) => { calls.push(ids); return {} }
    context.after(() => { widgetsTransport.fetch = original })
    setActivePinia(createPinia())
    const store = useArtifactWidgetsStore()
    const ids = Array.from({ length: 201 }, (_, index) => index + 1)
    await store.request(ids)
    assert.deepEqual(calls.map((chunk) => chunk.length), [200, 1])
    assert.equal(store.known(201), true)
})
