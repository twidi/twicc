// frontend/src/utils/statisticsReaders.test.js
//
// The "displayed" rule of the statistics readers (design
// 2026-11-28-statistics-refresh-traffic §6-7).

import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { watch, nextTick, effectScope, createRenderer, h, onMounted } from 'vue'
import { createReaderKind, isDocumentVisible, setDocumentVisibleForTests } from './statisticsReaders.js'

afterEach(() => setDocumentVisibleForTests(null))

function kindWithCounters() {
    const counts = { shows: 0, reads: 0 }
    const kind = createReaderKind(() => { counts.shows++ })
    const read = () => { counts.reads++ }
    return { kind, counts, read }
}

test('without a document the page reads as visible', () => {
    assert.equal(isDocumentVisible(), true)
})

test('with no reader a signal marks stale and reads nothing; a registration then reads once', () => {
    const { kind, counts, read } = kindWithCounters()
    assert.equal(kind.isDisplayed(), false)
    kind.onSignal(read)
    kind.onSignal(read)
    assert.deepEqual(counts, { shows: 0, reads: 0 })
    const unregister = kind.register()
    assert.equal(kind.isDisplayed(), true)
    assert.deepEqual(counts, { shows: 1, reads: 0 }, 'one read on show for the two signals')
    unregister()
    kind.register()
    assert.deepEqual(counts, { shows: 1, reads: 0 }, 'the stale flag cleared: no second read')
})

test('a displayed reader reads on the signal', () => {
    const { kind, counts, read } = kindWithCounters()
    kind.register()
    kind.onSignal(read)
    kind.onSignal(read)
    assert.deepEqual(counts, { shows: 0, reads: 2 })
})

test('two registrations, one removed: still displayed', () => {
    const { kind, counts, read } = kindWithCounters()
    const first = kind.register()
    kind.register()
    first()
    first()
    assert.equal(kind.isDisplayed(), true, 'an unregister counts once')
    kind.onSignal(read)
    assert.deepEqual(counts, { shows: 0, reads: 1 })
})

test('the last unregister makes the kind not displayed', () => {
    const { kind, counts, read } = kindWithCounters()
    kind.register()()
    assert.equal(kind.isDisplayed(), false)
    kind.onSignal(read)
    assert.deepEqual(counts, { shows: 0, reads: 0 })
})

test('a hidden document counts as not displayed; visible again reads once when stale', () => {
    const { kind, counts, read } = kindWithCounters()
    kind.register()
    setDocumentVisibleForTests(false)
    assert.equal(isDocumentVisible(), false)
    assert.equal(kind.isDisplayed(), false)
    kind.onSignal(read)
    kind.onSignal(read)
    assert.deepEqual(counts, { shows: 0, reads: 0 })
    setDocumentVisibleForTests(true)
    assert.deepEqual(counts, { shows: 1, reads: 0 })
    setDocumentVisibleForTests(false)
    setDocumentVisibleForTests(true)
    assert.deepEqual(counts, { shows: 1, reads: 0 }, 'not stale: no read on a second show')
})

test('a document that becomes visible without a stale signal reads nothing', () => {
    const { kind, counts } = kindWithCounters()
    kind.register()
    setDocumentVisibleForTests(false)
    setDocumentVisibleForTests(true)
    assert.deepEqual(counts, { shows: 0, reads: 0 })
})

test('a watch on isDocumentVisible() fires on setDocumentVisibleForTests', async () => {
    const seen = []
    const stop = watch(() => isDocumentVisible(), value => seen.push(value))
    setDocumentVisibleForTests(false)
    await nextTick()
    setDocumentVisibleForTests(true)
    await nextTick()
    stop()
    assert.deepEqual(seen, [false, true])
})

test('a kind created inside a component scope keeps its show watcher after that scope stops', () => {
    const scope = effectScope()
    const { kind, counts, read } = scope.run(() => kindWithCounters())
    scope.run(() => kind.register())()
    scope.stop()
    kind.onSignal(read)
    kind.register()
    assert.deepEqual(counts, { shows: 1, reads: 0 }, 'a later registration still reads on show')
    setDocumentVisibleForTests(false)
    kind.onSignal(read)
    setDocumentVisibleForTests(true)
    assert.deepEqual(counts, { shows: 2, reads: 0 }, 'a later document show still reads')
})

test('a kind created and registered by a component holds no component instance', t => {
    t.mock.method(console, 'warn', () => {})
    const captured = []
    const failure = new Error('read on show failed')
    let shows = 0
    let kind
    const Child = { setup() {
        kind = createReaderKind(() => { shows++; throw failure })
        kind.register()
        onMounted(() => kind.register())
        return () => null
    } }
    const Parent = {
        errorCaptured(error) { captured.push(['errorCaptured', error]); return false },
        setup: () => () => h(Child),
    }
    const renderer = createRenderer({
        createElement: () => ({}), createText: () => ({}), createComment: () => ({}),
        setText() {}, setElementText() {}, insert() {}, remove() {}, patchProp() {},
        parentNode: () => null, nextSibling: () => null,
    })
    const app = renderer.createApp(Parent)
    app.config.errorHandler = error => captured.push(['errorHandler', error])
    app.mount({})
    app.unmount()
    // The registrations stay live: the kind is still in the module watcher's set.
    setDocumentVisibleForTests(false)
    kind.onSignal(() => {})
    let thrown = null
    try { setDocumentVisibleForTests(true) } catch (error) { thrown = error }
    assert.equal(shows, 1, 'the module watcher showed the kind')
    assert.deepEqual(captured, [], 'no error went through the unmounted component')
    assert.ok(thrown === null || thrown === failure)
})
