import assert from 'node:assert/strict'
import test from 'node:test'

import { FOCUS_CLASS, FOCUS_DURATION_MS, focusPeerRow } from './peerFocus.js'

function fakeRow(peerId) {
    const classes = new Set()
    return {
        dataset: { peerId },
        scrolled: [],
        classList: { add: (name) => classes.add(name), remove: (name) => classes.delete(name), contains: (name) => classes.has(name) },
        scrollIntoView(options) { this.scrolled.push(options) },
    }
}

function fakeRoot(rows) {
    const selectors = []
    return { selectors, querySelectorAll: (selector) => { selectors.push(selector); return rows } }
}

test('focuses the row of a known peer', (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const rows = [fakeRow('pe1'), fakeRow('pe2')]
    const root = fakeRoot(rows)
    const found = focusPeerRow(root, 'pe2')
    assert.equal(found, rows[1])
    // The id is never part of a selector.
    assert.deepEqual(root.selectors, ['[data-peer-id]'])
    assert.equal(FOCUS_CLASS, 'pm-row--focus')
    assert.ok(rows[1].classList.contains('pm-row--focus'))
    assert.ok(!rows[0].classList.contains('pm-row--focus'))
    assert.equal(rows[1].scrolled.length, 1)
    assert.equal(FOCUS_DURATION_MS, 2000)
    t.mock.timers.tick(1999)
    assert.ok(rows[1].classList.contains('pm-row--focus'))
    t.mock.timers.tick(1)
    assert.ok(!rows[1].classList.contains('pm-row--focus'), 'the highlight ends after 2 s')
})

test('peer manager action ignores a missing peer', () => {
    const rows = [fakeRow('pe1')]
    assert.equal(focusPeerRow(fakeRoot(rows), 'gone'), null)
    assert.ok(!rows[0].classList.contains('pm-row--focus'))
    assert.equal(rows[0].scrolled.length, 0)
    // No id, no root, an id that would break a selector: nothing happens, nothing throws.
    assert.equal(focusPeerRow(fakeRoot(rows), null), null)
    assert.equal(focusPeerRow(null, 'pe1'), null)
    assert.equal(focusPeerRow(fakeRoot(rows), '"] , *'), null)
})

test('a second focus restarts the highlight', (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const rows = [fakeRow('pe1')]
    focusPeerRow(fakeRoot(rows), 'pe1')
    t.mock.timers.tick(1500)
    focusPeerRow(fakeRoot(rows), 'pe1')
    t.mock.timers.tick(1000)
    assert.ok(rows[0].classList.contains('pm-row--focus'), 'the first timer does not end the second highlight')
    t.mock.timers.tick(1000)
    assert.ok(!rows[0].classList.contains('pm-row--focus'))
})
