import test from 'node:test'
import assert from 'node:assert/strict'
import { claimBrowserSender } from './browserSendIdentity.js'

function tab(type, storage) {
    const events = new Map()
    return {
        performance: { getEntriesByType: () => [{ type }] },
        sessionStorage: {
            getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value),
            removeItem: key => storage.delete(key),
        },
        addEventListener: (event, fn) => events.set(event, fn),
        dispatch: event => events.get(event)(),
    }
}

test('only a reload inherits the departing sender, and a live tab has no proof to clone', () => {
    const storage = new Map()
    const original = tab('navigate', storage)
    const sender = claimBrowserSender(original)
    assert.match(sender, /^[a-f0-9]{32}$/)
    assert.notEqual(claimBrowserSender(tab('reload', new Map(storage))), sender)
    original.dispatch('pagehide')
    assert.notEqual(claimBrowserSender(tab('navigate', new Map(storage))), sender)
    const reload = tab('reload', storage)
    assert.equal(claimBrowserSender(reload), sender)
    assert.equal(storage.size, 0)
    reload.dispatch('pagehide')
    reload.dispatch('pageshow')
    assert.equal(storage.size, 0)
})
