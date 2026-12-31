import test from 'node:test'
import assert from 'node:assert/strict'

import { exitHiddenFullscreen } from './fullscreenGuard.js'

function fakeDocument(element) {
    const doc = { fullscreenElement: element, exits: 0 }
    doc.exitFullscreen = () => { doc.exits++; return Promise.resolve() }
    return doc
}

function element({ connected = true, visible = true } = {}) {
    const target = { isConnected: connected, checks: [] }
    target.checkVisibility = (options) => { target.checks.push(options); return visible }
    return target
}

test('does nothing outside full screen', () => {
    const doc = fakeDocument(null)
    assert.equal(exitHiddenFullscreen(doc), false)
    assert.equal(doc.exits, 0)
})

test('keeps a visible full screen element', () => {
    const target = element()
    const doc = fakeDocument(target)
    assert.equal(exitHiddenFullscreen(doc), false)
    assert.deepEqual(target.checks, [{ visibilityProperty: true }])
    assert.equal(doc.exits, 0)
})

test('leaves full screen when its element is hidden', () => {
    const doc = fakeDocument(element({ visible: false }))
    assert.equal(exitHiddenFullscreen(doc), true)
    assert.equal(doc.exits, 1)
})

test('leaves full screen when its element left the document', () => {
    const doc = fakeDocument(element({ connected: false }))
    assert.equal(exitHiddenFullscreen(doc), true)
    assert.equal(doc.exits, 1)
})

test('keeps full screen when the engine cannot tell visibility', () => {
    const doc = fakeDocument({ isConnected: true })
    assert.equal(exitHiddenFullscreen(doc), false)
    assert.equal(doc.exits, 0)
})
