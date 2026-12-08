import test, { afterEach, beforeEach, mock } from 'node:test'
import assert from 'node:assert/strict'
import {
    HEIGHT_WRITE_DELAY_MS,
    MAX_HEIGHT_ENTRIES,
    moduleHeightKey,
    readModuleHeight,
    resetModuleHeightCache,
    writeModuleHeight,
} from './moduleHeightCache.js'

const STORAGE_KEY = 'twicc-home-module-heights'
let store

beforeEach(() => {
    store = new Map()
    globalThis.localStorage = {
        getItem: (key) => (store.has(key) ? store.get(key) : null),
        setItem: (key, value) => store.set(key, String(value)),
    }
    mock.timers.enable({ apis: ['setTimeout'] })
    resetModuleHeightCache()
})

afterEach(() => {
    resetModuleHeightCache()
    mock.timers.reset()
    delete globalThis.localStorage
})

function stored() {
    return JSON.parse(store.get(STORAGE_KEY) || '{}')
}

test('a key names the home, the module, the span and the column count', () => {
    assert.equal(moduleHeightKey('overview', 'recent', 1, 3), 'overview|recent|1|3')
})

test('a height reads back at once, and reaches the storage after the quiet delay', () => {
    const key = moduleHeightKey('overview', 'recent', 1, 3)
    assert.equal(readModuleHeight(key), null)
    writeModuleHeight(key, 12.345)
    assert.equal(readModuleHeight(key), 12.35)
    assert.equal(store.has(STORAGE_KEY), false)
    mock.timers.tick(HEIGHT_WRITE_DELAY_MS)
    assert.deepEqual(stored(), { [key]: 12.35 })
})

test('a module that keeps changing writes the storage once', () => {
    let writes = 0
    const setItem = globalThis.localStorage.setItem
    globalThis.localStorage.setItem = (...args) => { writes++; setItem(...args) }
    const key = moduleHeightKey('overview', 'timeline', 1, 2)
    for (let i = 0; i < 10; i++) {
        writeModuleHeight(key, 30 + i)
        mock.timers.tick(HEIGHT_WRITE_DELAY_MS / 2)
    }
    mock.timers.tick(HEIGHT_WRITE_DELAY_MS)
    assert.equal(writes, 1)
    assert.equal(stored()[key], 39)
})

test('a tiny change is not written', () => {
    const key = moduleHeightKey('overview', 'pinned', 1, 3)
    writeModuleHeight(key, 10)
    mock.timers.tick(HEIGHT_WRITE_DELAY_MS)
    let writes = 0
    const setItem = globalThis.localStorage.setItem
    globalThis.localStorage.setItem = (...args) => { writes++; setItem(...args) }
    writeModuleHeight(key, 10.04)
    mock.timers.tick(HEIGHT_WRITE_DELAY_MS)
    assert.equal(writes, 0)
    assert.equal(readModuleHeight(key), 10)
})

test('the stored heights come back on the next page load', () => {
    store.set(STORAGE_KEY, JSON.stringify({ 'a|b|1|2': 8, 'bad|value|1|2': 'x', 'neg|value|1|2': -1 }))
    resetModuleHeightCache()
    assert.equal(readModuleHeight('a|b|1|2'), 8)
    assert.equal(readModuleHeight('bad|value|1|2'), null)
    assert.equal(readModuleHeight('neg|value|1|2'), null)
})

test('an unreadable storage starts empty', () => {
    store.set(STORAGE_KEY, '{not json')
    resetModuleHeightCache()
    assert.equal(readModuleHeight('a|b|1|2'), null)
})

test('past the cap, the oldest written entries go', () => {
    for (let i = 0; i < MAX_HEIGHT_ENTRIES + 5; i++) writeModuleHeight(`h|m${i}|1|1`, i + 1)
    assert.equal(readModuleHeight('h|m0|1|1'), null)
    assert.equal(readModuleHeight('h|m4|1|1'), null)
    assert.equal(readModuleHeight('h|m5|1|1'), 6)
    // A rewrite makes an entry the newest again.
    writeModuleHeight('h|m5|1|1', 50)
    writeModuleHeight('h|new|1|1', 1)
    assert.equal(readModuleHeight('h|m5|1|1'), 50)
    assert.equal(readModuleHeight('h|m6|1|1'), null)
    mock.timers.tick(HEIGHT_WRITE_DELAY_MS)
    assert.equal(Object.keys(stored()).length, MAX_HEIGHT_ENTRIES)
})
