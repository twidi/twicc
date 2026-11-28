// frontend/src/stores/statisticsReaders.store.test.js
//
// The weekly reader kind of the data store (design
// 2026-11-28-statistics-refresh-traffic §7). data.js cannot be imported under
// Node: cut the helper and the actions out of its source.

import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { effectScope } from 'vue'
import { createReaderKind, setDocumentVisibleForTests } from '../utils/statisticsReaders.js'

const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')

function action(name) {
    const start = source.indexOf(`        ${name}(`)
    assert.notEqual(start, -1, `action ${name} not found`)
    return source.slice(start, source.indexOf('        /**', start))
}

function helper() {
    const start = source.indexOf('const weeklyReaderKinds = new WeakMap()')
    assert.notEqual(start, -1, 'weeklyReaderKinds not found')
    const fn = source.indexOf('function weeklyReaderKind(', start)
    return source.slice(start, source.indexOf('\n}\n', fn) + 3)
}

afterEach(() => setDocumentVisibleForTests(null))

function makeStore() {
    const window = new EventTarget()
    const events = []
    for (const type of ['twicc:activity-updated', 'twicc:statistics-stale']) {
        window.addEventListener(type, event => events.push({ type, detail: event.detail }))
    }
    const names = ['registerWeeklyReader', 'onActivityUpdated', 'markStatisticsStale']
    const actions = new Function('createReaderKind', 'window', 'CustomEvent',
        `${helper()}\nreturn {${names.map(action).join('')}}`)(createReaderKind, window, CustomEvent)
    const newStore = () => ({ ...actions, loads: 0, loadHomeData() { this.loads++; return Promise.resolve() } })
    return { store: newStore(), newStore, events }
}

test('markStatisticsStale reads at once while a weekly reader is displayed', () => {
    const { store, events } = makeStore()
    store.registerWeeklyReader()
    store.markStatisticsStale()
    assert.equal(store.loads, 1)
    assert.deepEqual(events, [{ type: 'twicc:statistics-stale', detail: null }])
})

test('markStatisticsStale reads only on show when no weekly reader is displayed', () => {
    const { store } = makeStore()
    store.markStatisticsStale()
    assert.equal(store.loads, 0)
    const unregister = store.registerWeeklyReader()
    assert.equal(store.loads, 1, 'the first registration shows the kind')
    unregister()
    store.registerWeeklyReader()
    assert.equal(store.loads, 1, 'the stale flag cleared')
})

test('markStatisticsStale with a hidden document reads when the document becomes visible', () => {
    const { store } = makeStore()
    store.registerWeeklyReader()
    setDocumentVisibleForTests(false)
    store.markStatisticsStale()
    assert.equal(store.loads, 0)
    setDocumentVisibleForTests(true)
    assert.equal(store.loads, 1)
})

test('onActivityUpdated reads while displayed and dispatches one event with the project ids', () => {
    const { store, events } = makeStore()
    store.registerWeeklyReader()
    store.onActivityUpdated(['p1', 'p2'])
    assert.equal(store.loads, 1)
    assert.deepEqual(events, [{ type: 'twicc:activity-updated', detail: { projectIds: ['p1', 'p2'] } }])
})

test('onActivityUpdated forwards null project ids (older backend) to the event', () => {
    const { store, events } = makeStore()
    store.onActivityUpdated(null)
    assert.deepEqual(events, [{ type: 'twicc:activity-updated', detail: { projectIds: null } }])
})

test('onActivityUpdated without a displayed reader reads nothing but still dispatches the event', () => {
    const { store, events } = makeStore()
    store.onActivityUpdated([])
    store.onActivityUpdated(['p'])
    assert.equal(store.loads, 0)
    assert.equal(events.length, 2)
    store.registerWeeklyReader()
    assert.equal(store.loads, 1, 'one read on show for both signals')
})

test('each store has its own weekly kind', () => {
    const { store: first, newStore } = makeStore()
    const second = newStore()
    first.registerWeeklyReader()
    second.markStatisticsStale()
    assert.equal(first.loads, 0)
    assert.equal(second.loads, 0)
})

test('a first registerWeeklyReader() inside a component scope survives its unmount', () => {
    const { store } = makeStore()
    const component = effectScope()
    const unregister = component.run(() => store.registerWeeklyReader())
    unregister()
    component.stop()
    store.markStatisticsStale()
    assert.equal(store.loads, 0)
    store.registerWeeklyReader()
    assert.equal(store.loads, 1, 'the next reader still reads on show')
})
