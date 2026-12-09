import test from 'node:test'
import assert from 'node:assert/strict'

import { createPinia, setActivePinia } from 'pinia'
import { ref, watch } from 'vue'
import { useFramePoolStore } from '../stores/framePool.js'
import {
    registerSessionLinkComposer, getSessionLinkComposer, useSessionLinkTarget,
    sessionLinkDrag, startSessionLinkDrag, cancelSessionLinkDrag, isSessionLinkDragActive,
} from './useSessionLinkDrag.js'

// The module reads `window` and `document` only while a drag runs; stub them
// after the imports (Vue's DOM runtime probes `document` when it loads).
const win = new EventTarget()
const animationFrames = new Map()
let frameId = 0
win.requestAnimationFrame = callback => {
    const id = ++frameId
    animationFrames.set(id, callback)
    return id
}
win.cancelAnimationFrame = id => animationFrames.delete(id)
function runAnimationFrame() {
    const callbacks = [...animationFrames.values()]
    animationFrames.clear()
    callbacks.forEach(callback => callback())
}

let zoneAt = () => null
globalThis.window = win
// The spring-loaded hover ring (utils/dragHoverIndicator.js): the mounted rings.
const rings = new Set()
globalThis.document = {
    elementFromPoint: (x, y) => zoneAt(x, y),
    body: {
        style: { userSelect: '' }, classList: { add() {}, remove() {} },
        appendChild: element => rings.add(element),
    },
    createElement: () => {
        const ring = { style: { setProperty() {} }, remove: () => rings.delete(ring) }
        return ring
    },
}
globalThis.requestAnimationFrame = () => 0
globalThis.cancelAnimationFrame = () => {}

setActivePinia(createPinia())

const session = { id: 'src', title: 'Source', projectId: 'p', markdown: '[Source](/project/p/session/src)' }
const move = (type, x, y) => Object.assign(new Event(type), { pointerId: 7, clientX: x, clientY: y })
const chat = id => ({ closest: selector => selector === '[data-session-link-drop]' ? { getAttribute: () => id } : null })
const point = ([clientX, clientY, identifier = 1]) => ({ clientX, clientY, identifier })
const touchEvent = (type, touches, changed = touches) => Object.assign(new Event(type),
    { touches: touches.map(point), changedTouches: changed.map(point) })

function recordDragEvents() {
    const starts = []
    const ends = []
    const start = event => starts.push(event.detail)
    const end = event => ends.push(event.detail)
    win.addEventListener('twicc:session-link-drag-start', start)
    win.addEventListener('twicc:session-link-drag-end', end)
    return { starts, ends, stop() {
        win.removeEventListener('twicc:session-link-drag-start', start)
        win.removeEventListener('twicc:session-link-drag-end', end)
    } }
}

function sidebarFixture({ eligibility = () => 'eligible', write = async () => true } = {}) {
    const rows = new Set()
    const root = Object.assign(new EventTarget(), { contains: row => rows.has(row) })
    const moves = []
    let cycles = 0
    return {
        row(id, withinRoot = true, chatId = null) {
            const row = { getAttribute: () => id }
            if (withinRoot) rows.add(row)
            return { closest: selector => selector === '[data-sidebar-session-drop]'
                ? row : chatId ? chat(chatId).closest(selector) : null }
        },
        // The rail or the floating button that reopens the narrow drawer.
        reopenButton: { closest: selector => selector === '[data-session-drag-reopen]' ? {} : null },
        sidebarDrop: {
            root, eligibility,
            move: (source, target) => { moves.push([source, target]); return write() },
            rejectCycle: () => { cycles++ },
        },
        moves,
        cycleCount: () => cycles,
    }
}

const flush = () => new Promise(resolve => setImmediate(resolve))

test('the registry follows the mounted composers and drives the link target', () => {
    const entry = { el: () => null, insert: async () => true }
    const route = { params: { sessionId: 'a' } }
    const { targetSessionId } = useSessionLinkTarget(route)
    assert.equal(targetSessionId.value, null)
    const unregister = registerSessionLinkComposer('a', entry)
    assert.equal(getSessionLinkComposer('a').insert, entry.insert)
    assert.equal(targetSessionId.value, 'a')
    const newer = { el: () => null, insert: async () => true }
    const unregisterNewer = registerSessionLinkComposer('a', newer)
    unregister()
    assert.equal(getSessionLinkComposer('a').insert, newer.insert, 'an older unregister keeps the newer entry')
    unregisterNewer()
    assert.equal(targetSessionId.value, null)
})

test('a release over another chat after 10 px of travel inserts the link', async t => {
    const inserted = []
    const unregister = registerSessionLinkComposer('target', { el: () => null, insert: async (markdown, opts) => { inserted.push([markdown, opts]); return true } })
    const { starts, ends, stop } = recordDragEvents()
    t.after(() => { stop(); unregister() })
    zoneAt = () => chat('target')
    startSessionLinkDrag(session, { pointerType: 'touch', x: 0, y: 0 })
    win.dispatchEvent(move('pointercancel', 0, 6))
    assert.equal(isSessionLinkDragActive(), true, 'a touch drag ignores pointer events (the browser may scroll)')
    win.dispatchEvent(touchEvent('touchmove', [[6, 0]]))
    assert.equal(sessionLinkDrag.overSessionId, null, 'not yet 10 px')
    win.dispatchEvent(touchEvent('touchmove', [[6, 12]]))
    assert.equal(sessionLinkDrag.overSessionId, 'target')
    win.dispatchEvent(touchEvent('touchend', [], [[6, 12]]))
    await flush()
    assert.deepEqual(inserted, [[session.markdown, { input: 'touch' }]])
    assert.equal(starts[0].keepsSidebar, false)
    assert.deepEqual(ends, [{ dragId: starts[0].dragId, inserted: true, grouped: false }])
    assert.equal(isSessionLinkDragActive(), false)
    assert.equal(sessionLinkDrag.session, null)
})

test('a release elsewhere, on the source chat, or after Escape inserts nothing', async () => {
    let calls = 0
    const unregisters = ['target', 'src'].map(id => registerSessionLinkComposer(id, { el: () => null, insert: async () => { calls++; return true } }))
    const { ends, stop } = recordDragEvents()
    for (const [zone, end] of [[null, 'up'], ['src', 'up'], ['target', 'escape']]) {
        zoneAt = () => (zone ? chat(zone) : null)
        startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 0, y: 0 })
        win.dispatchEvent(move('pointermove', 30, 0))
        if (end === 'up') win.dispatchEvent(move('pointerup', 30, 0))
        else win.dispatchEvent(Object.assign(new Event('keydown'), { key: 'Escape' }))
        await new Promise(resolve => setImmediate(resolve))
    }
    assert.equal(calls, 0)
    assert.deepEqual(ends.map(end => end.inserted), [false, false, false])
    stop(); unregisters.forEach(unregister => unregister())
})

test('mouse and touch releases group a session without any composer', async t => {
    const { starts, ends, stop } = recordDragEvents()
    t.after(() => { stop(); cancelSessionLinkDrag() })
    const { row, sidebarDrop, moves } = sidebarFixture()
    const destination = row('parent')
    zoneAt = x => x >= 10 ? destination : null
    startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 0, y: 0, sidebarDrop })
    win.dispatchEvent(move('pointermove', 20, 0))
    assert.equal(sessionLinkDrag.overSidebarSessionId, 'parent')
    assert.equal(sessionLinkDrag.overSessionId, null)
    win.dispatchEvent(move('pointerup', 20, 0))
    await flush()

    startSessionLinkDrag(session, { pointerType: 'touch', x: 0, y: 0, sidebarDrop })
    win.dispatchEvent(touchEvent('touchend', [], [[20, 0]]))
    await flush()
    assert.deepEqual(moves, [['src', 'parent'], ['src', 'parent']])
    assert.equal(starts.length, 2)
    assert.ok(starts.every(start => start.keepsSidebar && typeof start.dragId === 'number'))
    assert.notEqual(starts[0].dragId, starts[1].dragId)
    assert.deepEqual(ends, starts.map(({ dragId }) => ({ dragId, inserted: false, grouped: true })))
    assert.equal(sessionLinkDrag.overSidebarSessionId, null)
})

test('a grouping drag can still insert a link into a chat', async t => {
    const inserted = []
    const unregister = registerSessionLinkComposer('target', { insert: async (...args) => { inserted.push(args); return true } })
    const { starts, ends, stop } = recordDragEvents()
    t.after(() => { stop(); unregister(); cancelSessionLinkDrag() })
    const { sidebarDrop, moves } = sidebarFixture()
    zoneAt = () => chat('target')
    startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 0, y: 0, sidebarDrop })
    win.dispatchEvent(move('pointerup', 20, 0))
    await flush()
    assert.deepEqual(inserted, [[session.markdown, { input: 'mouse' }]])
    assert.deepEqual(moves, [])
    assert.deepEqual(ends, [{ dragId: starts[0].dragId, inserted: true, grouped: false }])
})

test('a sidebar handoff respects the travel threshold and keeps the scroll pin until the end', async t => {
    const { sidebarDrop } = sidebarFixture()
    const { starts, ends, stop } = recordDragEvents()
    t.after(() => { stop(); cancelSessionLinkDrag() })
    zoneAt = () => null
    const exits = []
    let pinsReleased = 0
    sidebarDrop.exitToChat = (...args) => { exits.push(args); return true }
    startSessionLinkDrag(session, { pointerType: 'touch', touchId: 1, x: 100, y: 30, sidebarDrop,
        releaseScrollPin: () => { pinsReleased++ } })
    win.dispatchEvent(touchEvent('touchmove', [[109, 30]]))
    assert.deepEqual(exits, [])
    assert.equal(pinsReleased, 0)
    win.dispatchEvent(touchEvent('touchmove', [[110, 30]]))
    assert.deepEqual(exits, [[starts[0].dragId, 110, 30]])
    assert.equal(pinsReleased, 0, 'the drag can still reopen the drawer')
    win.dispatchEvent(touchEvent('touchmove', [[125, 30]]))
    win.dispatchEvent(touchEvent('touchend', [], [[125, 30]]))
    await flush()
    assert.equal(exits.length, 1)
    assert.equal(pinsReleased, 1)
    assert.deepEqual(ends, [{ dragId: starts[0].dragId, inserted: false, grouped: false }])
})

test('a release waiting for the drawer can be cancelled without inserting or ending twice', async t => {
    const { sidebarDrop } = sidebarFixture()
    const { starts, ends, stop } = recordDragEvents()
    let inserted = 0
    const unregister = registerSessionLinkComposer('target', { insert: async () => { inserted++; return true } })
    t.after(() => { unregister(); stop(); cancelSessionLinkDrag() })
    sidebarDrop.exitToChat = () => true
    zoneAt = () => chat('target')
    startSessionLinkDrag(session, { pointerType: 'mouse', pointerId: 7, x: 100, y: 30, sidebarDrop })
    win.dispatchEvent(move('pointerup', 120, 30))
    assert.equal(isSessionLinkDragActive(), true, 'the release waits for the drawer')
    win.dispatchEvent(Object.assign(new Event('keydown'), { key: 'Escape' }))
    await flush()
    assert.equal(inserted, 0)
    assert.deepEqual(ends, [{ dragId: starts[0].dragId, inserted: false, grouped: false }])
})

test('a touch gesture releases its own scroll pin before the placement write settles', async t => {
    const { starts, ends, stop } = recordDragEvents()
    t.after(() => { stop(); cancelSessionLinkDrag() })
    let settle
    const { row, sidebarDrop } = sidebarFixture({ write: () => new Promise(resolve => { settle = resolve }) })
    zoneAt = () => row('parent')
    let firstPin = true
    let nextPin = true
    const touch = { pointerType: 'touch', touchId: 1, x: 20, y: 20, sidebarDrop }
    startSessionLinkDrag(session, { ...touch, releaseScrollPin: () => { firstPin = false } })
    win.dispatchEvent(touchEvent('touchend', [], [[20, 40]]))
    assert.equal(firstPin, false)
    assert.deepEqual(ends, [])
    startSessionLinkDrag(session, { ...touch, releaseScrollPin: () => { nextPin = false } })
    settle(true)
    await flush()
    assert.equal(nextPin, true)
    assert.deepEqual(ends, [{ dragId: starts[0].dragId, inserted: false, grouped: true }])
})

test('Escape and touch cancel release the owning scroll pin once', t => {
    t.after(cancelSessionLinkDrag)
    for (const event of [Object.assign(new Event('keydown'), { key: 'Escape' }),
        touchEvent('touchcancel', [], [[10, 10]])]) {
        let releases = 0
        startSessionLinkDrag(session, { pointerType: 'touch', touchId: 1, x: 0, y: 0,
            releaseScrollPin: () => { releases++ } })
        win.dispatchEvent(event)
        assert.equal(releases, 1)
        cancelSessionLinkDrag()
        assert.equal(releases, 1)
    }
})

test('a stale ownership callback cannot cancel a newer drag', t => {
    t.after(cancelSessionLinkDrag)
    const pointer = { pointerId: 7, pointerType: 'mouse', x: 0, y: 0 }
    const cancelFirst = startSessionLinkDrag(session, pointer)
    const cancelSecond = startSessionLinkDrag({ ...session, id: 'next' }, pointer)
    cancelFirst()
    assert.equal(sessionLinkDrag.session?.id, 'next')
    cancelSecond()
    assert.equal(isSessionLinkDragActive(), false)
})

test('ineligible rows, rows outside the scope, Escape, and touch cancel cannot group or insert', async t => {
    const inserted = []
    const unregister = registerSessionLinkComposer('chat', { insert: async () => { inserted.push(true); return true } })
    const { starts, ends, stop } = recordDragEvents()
    t.after(() => { stop(); unregister(); cancelSessionLinkDrag() })
    const { row, sidebarDrop, moves } = sidebarFixture({
        eligibility: (_, id) => id === 'same' ? 'same_parent' : 'eligible',
    })
    const mouse = { pointerId: 7, pointerType: 'mouse', x: 0, y: 0, sidebarDrop }
    for (const zone of [row('same', true, 'chat'), row('elsewhere', false), null]) {
        zoneAt = () => zone
        startSessionLinkDrag(session, mouse)
        win.dispatchEvent(move('pointerup', 30, 0))
    }
    zoneAt = () => row('valid')
    startSessionLinkDrag(session, mouse)
    win.dispatchEvent(move('pointermove', 30, 0))
    win.dispatchEvent(Object.assign(new Event('keydown'), { key: 'Escape' }))
    win.dispatchEvent(move('pointerup', 30, 0))
    startSessionLinkDrag(session, { pointerType: 'touch', x: 0, y: 0, sidebarDrop })
    win.dispatchEvent(touchEvent('touchmove', [[30, 0]]))
    win.dispatchEvent(touchEvent('touchcancel', [], [[30, 0]]))
    win.dispatchEvent(touchEvent('touchend', [], [[30, 0]]))
    await flush()
    assert.deepEqual(moves, [])
    assert.deepEqual(inserted, [])
    assert.equal(starts.length, 5)
    assert.deepEqual(ends, starts.map(({ dragId }) => ({ dragId, inserted: false, grouped: false })))
})

test('release rechecks the node at the release coordinates', async t => {
    const { row, sidebarDrop, moves } = sidebarFixture({
        eligibility: (_, id) => id === 'invalid' ? 'invalid' : 'eligible',
    })
    t.after(cancelSessionLinkDrag)
    const mouse = { pointerId: 7, pointerType: 'mouse', x: 0, y: 0, sidebarDrop }
    const old = row('old')
    for (const id of ['current', 'invalid']) {
        zoneAt = () => old
        startSessionLinkDrag(session, mouse)
        win.dispatchEvent(move('pointermove', 20, 0))
        assert.equal(sessionLinkDrag.overSidebarSessionId, 'old')
        const replacement = row(id)
        zoneAt = x => x === 30 ? replacement : old
        win.dispatchEvent(move('pointerup', 30, 0))
        await flush()
    }
    assert.deepEqual(moves, [['src', 'current']])
})

test('scrolling updates sidebar feedback at the stationary pointer', t => {
    const { row, sidebarDrop } = sidebarFixture()
    t.after(cancelSessionLinkDrag)
    const old = row('old')
    const current = row('current')
    zoneAt = () => old
    startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 0, y: 0, sidebarDrop })
    sidebarDrop.root.dispatchEvent(new Event('scroll'))
    assert.equal(sessionLinkDrag.overSidebarSessionId, null, 'scroll does not satisfy the travel threshold')
    win.dispatchEvent(move('pointermove', 20, 0))
    assert.equal(sessionLinkDrag.overSidebarSessionId, 'old')
    zoneAt = () => current
    sidebarDrop.root.dispatchEvent(new Event('scroll'))
    assert.equal(sessionLinkDrag.overSidebarSessionId, 'current')
    cancelSessionLinkDrag()
    assert.equal(animationFrames.size, 0)
    sidebarDrop.root.dispatchEvent(new Event('scroll'))
    assert.equal(sessionLinkDrag.overSidebarSessionId, null)
})

test('sidebar feedback follows a new row mounted after consecutive scroll events', async t => {
    const { row, sidebarDrop } = sidebarFixture()
    const old = row('old')
    const current = row('current')
    const renderedStart = ref(0)
    const stop = watch(renderedStart, () => { zoneAt = () => current }, { flush: 'post' })
    t.after(() => { stop(); cancelSessionLinkDrag() })
    // VirtualScroller reschedules its range update on each scroll. Vue then
    // mounts the rows while the pointer stays over the spacer.
    let renderFrame = null
    sidebarDrop.root.addEventListener('scroll', () => {
        if (renderFrame !== null) win.cancelAnimationFrame(renderFrame)
        renderFrame = win.requestAnimationFrame(() => { renderedStart.value++ })
    })
    zoneAt = () => old
    startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 0, y: 0, sidebarDrop })
    win.dispatchEvent(move('pointermove', 20, 0))
    assert.equal(sessionLinkDrag.overSidebarSessionId, 'old')
    zoneAt = () => null
    sidebarDrop.root.dispatchEvent(new Event('scroll'))
    sidebarDrop.root.dispatchEvent(new Event('scroll'))
    assert.equal(sessionLinkDrag.overSidebarSessionId, null)
    runAnimationFrame()
    await flush()
    assert.equal(sessionLinkDrag.overSidebarSessionId, 'current')
})

test('a trailing sidebar scroll refresh belongs to the drag that scheduled it', async t => {
    const { row, sidebarDrop } = sidebarFixture()
    const old = row('old')
    const current = row('current')
    t.after(cancelSessionLinkDrag)
    const pointer = { pointerId: 7, pointerType: 'mouse', x: 0, y: 0, sidebarDrop }
    zoneAt = () => old
    startSessionLinkDrag(session, pointer)
    win.dispatchEvent(move('pointermove', 20, 0))
    sidebarDrop.root.dispatchEvent(new Event('scroll'))
    assert.equal(animationFrames.size, 1)
    runAnimationFrame()
    cancelSessionLinkDrag()

    zoneAt = () => current
    startSessionLinkDrag(session, pointer)
    win.dispatchEvent(move('pointermove', 20, 0))
    assert.equal(sessionLinkDrag.overSidebarSessionId, 'current')
    zoneAt = () => old
    await flush()
    assert.equal(sessionLinkDrag.overSidebarSessionId, 'current')
})

test('a cycle has no highlight and only reports a refusal on release', async t => {
    const inserted = []
    const unregister = registerSessionLinkComposer('chat', { insert: async () => { inserted.push(true); return true } })
    t.after(() => { unregister(); cancelSessionLinkDrag() })
    const { row, sidebarDrop, moves, cycleCount } = sidebarFixture({ eligibility: () => 'cycle' })
    zoneAt = () => row('descendant', true, 'chat')
    startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 0, y: 0, sidebarDrop })
    win.dispatchEvent(move('pointermove', 20, 0))
    assert.equal(sessionLinkDrag.overSidebarSessionId, null)
    assert.equal(cycleCount(), 0)
    win.dispatchEvent(move('pointerup', 20, 0))
    await flush()
    assert.equal(cycleCount(), 1)
    assert.deepEqual(moves, [])
    assert.deepEqual(inserted, [])
})

test('a rejected group callback cleans up immediately and reports an unsuccessful end', async t => {
    const { starts, ends, stop } = recordDragEvents()
    t.after(() => { stop(); cancelSessionLinkDrag() })
    let reject
    const framePool = useFramePoolStore()
    const before = framePool.dividerDragDepth
    const { row, sidebarDrop } = sidebarFixture({ write: () => new Promise((_, fail) => { reject = fail }) })
    zoneAt = () => row('parent')
    startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 0, y: 0, sidebarDrop })
    win.dispatchEvent(move('pointerup', 20, 0))
    assert.equal(isSessionLinkDragActive(), false)
    assert.equal(framePool.dividerDragDepth, before)
    assert.equal(document.body.style.userSelect, '')
    assert.deepEqual(ends, [])
    const consoleError = t.mock.method(console, 'error', () => {})
    reject(new Error('Placement callback rejected'))
    await flush()
    assert.equal(consoleError.mock.callCount(), 1)
    assert.deepEqual(ends, [{ dragId: starts[0].dragId, inserted: false, grouped: false }])
})

test('a click right after a drag is swallowed', () => {
    startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 0, y: 0 })
    cancelSessionLinkDrag()
    const click = new Event('click', { cancelable: true })
    win.dispatchEvent(click)
    assert.equal(click.defaultPrevented, true)
})

test('pooled iframes stop taking pointer events during the drag', () => {
    const framePool = useFramePoolStore()
    const before = framePool.dividerDragDepth
    startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 0, y: 0 })
    assert.equal(framePool.dividerDragDepth, before + 1)
    cancelSessionLinkDrag()
    assert.equal(framePool.dividerDragDepth, before)
})

test('a second finger or a touchcancel cancels a touch drag', async () => {
    let calls = 0
    const unregister = registerSessionLinkComposer('target', { el: () => null, insert: async () => { calls++; return true } })
    zoneAt = () => chat('target')
    for (const end of [
        () => win.dispatchEvent(touchEvent('touchmove', [[30, 0], [80, 80]])),
        () => win.dispatchEvent(touchEvent('touchcancel', [], [[30, 0]])),
    ]) {
        startSessionLinkDrag(session, { pointerType: 'touch', x: 0, y: 0 })
        win.dispatchEvent(touchEvent('touchmove', [[30, 0]]))
        end()
        assert.equal(isSessionLinkDragActive(), false)
        await new Promise(resolve => setImmediate(resolve))
    }
    assert.equal(calls, 0)
    unregister()
})

test('a second touch cancels even with no touchmove before either touch ends', async t => {
    const { row, sidebarDrop, moves } = sidebarFixture()
    const destination = row('parent')
    zoneAt = x => x >= 20 ? destination : null
    t.after(cancelSessionLinkDrag)
    startSessionLinkDrag(session, { pointerType: 'touch', touchId: 1, x: 0, y: 0, sidebarDrop })
    win.dispatchEvent(touchEvent('touchstart', [[0, 0, 1], [40, 0, 2]], [[40, 0, 2]]))
    assert.equal(isSessionLinkDragActive(), false)
    win.dispatchEvent(touchEvent('touchend', [[40, 0, 2]], [[0, 0, 1]]))
    win.dispatchEvent(touchEvent('touchend', [], [[40, 0, 2]]))
    await flush()
    assert.deepEqual(moves, [])
})

test('a release from a different touch cannot group the source', async t => {
    const { row, sidebarDrop, moves } = sidebarFixture()
    const destination = row('parent')
    zoneAt = () => destination
    t.after(cancelSessionLinkDrag)
    startSessionLinkDrag(session, { pointerType: 'touch', touchId: 1, x: 0, y: 0, sidebarDrop })
    win.dispatchEvent(touchEvent('touchend', [], [[40, 0, 2]]))
    await flush()
    assert.deepEqual(moves, [])
    assert.equal(isSessionLinkDragActive(), false)
})

// A list 0..300 wide, 100..700 high, in an 800px window: its edge zones are 90px high.
function scrollingSidebar({ maxScroll = 1000 } = {}) {
    const fixture = sidebarFixture()
    let top = 0
    Object.assign(fixture.sidebarDrop.root, {
        isConnected: true,
        getBoundingClientRect: () => ({ left: 0, right: 300, top: 100, bottom: 700 }),
    })
    Object.defineProperty(fixture.sidebarDrop.root, 'scrollTop', {
        get: () => top,
        set: value => { top = Math.max(0, Math.min(maxScroll, value)) },
    })
    return fixture
}

test('a grouping drag scrolls the list near its edges, without touching them', t => {
    win.innerHeight = 800
    const { sidebarDrop } = scrollingSidebar({ maxScroll: 40 })
    const { root } = sidebarDrop
    t.after(cancelSessionLinkDrag)
    zoneAt = () => null
    startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 150, y: 400, sidebarDrop })
    win.dispatchEvent(move('pointermove', 150, 420))
    assert.equal(animationFrames.size, 0, 'the middle of the list never schedules a frame')

    win.dispatchEvent(move('pointermove', 150, 650))
    assert.equal(animationFrames.size, 1, '50px above the bottom edge')
    runAnimationFrame()
    assert.ok(root.scrollTop > 0, 'the list scrolls down')
    while (animationFrames.size) runAnimationFrame()
    assert.equal(root.scrollTop, 40, 'it keeps scrolling to the end of the list, then stops')

    win.dispatchEvent(move('pointermove', 150, 110))
    runAnimationFrame()
    assert.ok(root.scrollTop < 40, 'near the top edge, the list scrolls up')

    const before = root.scrollTop
    win.dispatchEvent(move('pointermove', 450, 110))
    while (animationFrames.size) runAnimationFrame()
    assert.equal(root.scrollTop, before, 'outside the list width (on the way to the chat), nothing scrolls')
})

test('a touch grouping drag scrolls through the pin, and stops after a handoff to the chat', t => {
    win.innerHeight = 800
    const { sidebarDrop } = scrollingSidebar()
    t.after(cancelSessionLinkDrag)
    zoneAt = () => null
    const scrolls = []
    let exit = false
    sidebarDrop.exitToChat = () => exit
    startSessionLinkDrag(session, { pointerType: 'touch', touchId: 1, x: 150, y: 400, sidebarDrop,
        releaseScrollPin() {}, scrollListBy: (element, dy) => { scrolls.push([element, dy]); return true } })
    win.dispatchEvent(touchEvent('touchmove', [[150, 690]]))
    runAnimationFrame()
    assert.equal(scrolls.length, 1)
    assert.equal(scrolls[0][0], sidebarDrop.root)
    assert.ok(scrolls[0][1] > 0)
    assert.equal(sidebarDrop.root.scrollTop, 0, 'the pin scrolls the list, not the drag directly')
    exit = true
    win.dispatchEvent(touchEvent('touchmove', [[150, 695]]))
    while (animationFrames.size) runAnimationFrame()
    assert.equal(scrolls.length, 1, 'once handed off to the chat, the list stays still')
})

// Spring-loaded hover: the native drag's delay (utils/dragHoverIndicator.js).
const SPRING_DELAY = 1000

test('a drag that rests on a row opens its session after the delay, with the ring', async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const { row, sidebarDrop, moves } = sidebarFixture()
    const opened = []
    Object.assign(sidebarDrop, { canOpen: id => id !== 'current', open: id => opened.push(id) })
    t.after(cancelSessionLinkDrag)
    const rows = { 10: row('src'), 20: row('current'), 30: row('first'), 40: row('second') }
    zoneAt = (x, y) => rows[y] ?? null
    startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 0, y: 10, sidebarDrop })

    win.dispatchEvent(move('pointermove', 0, 30))
    assert.equal(rings.size, 1)
    t.mock.timers.tick(SPRING_DELAY - 1)
    win.dispatchEvent(move('pointermove', 2, 30))
    win.dispatchEvent(move('pointermove', 0, 40))
    t.mock.timers.tick(SPRING_DELAY - 1)
    assert.deepEqual(opened, [], 'a move within a row keeps its timer, a new row restarts it')
    t.mock.timers.tick(1)
    assert.deepEqual(opened, ['second'])
    assert.equal(rings.size, 0)
    t.mock.timers.tick(SPRING_DELAY * 2)
    assert.deepEqual(opened, ['second'], 'resting on the opened row opens it once')

    for (const y of [10, 20]) {
        win.dispatchEvent(move('pointermove', 0, y))
        t.mock.timers.tick(SPRING_DELAY)
    }
    assert.deepEqual(opened, ['second'], 'neither the dragged session nor the open one')
    assert.equal(rings.size, 0)

    win.dispatchEvent(move('pointermove', 0, 30))
    win.dispatchEvent(move('pointerup', 0, 30))
    t.mock.timers.tick(SPRING_DELAY)
    await flush()
    assert.deepEqual(opened, ['second'], 'a release before the delay groups instead')
    assert.deepEqual(moves, [['src', 'first']])
    assert.equal(rings.size, 0)
})

test('Escape and a release on the chat stop a pending opening', async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const { row, sidebarDrop } = sidebarFixture()
    const opened = []
    sidebarDrop.open = id => opened.push(id)
    t.after(cancelSessionLinkDrag)
    zoneAt = () => row('first')
    startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 0, y: 0, sidebarDrop })
    win.dispatchEvent(move('pointermove', 0, 20))
    win.dispatchEvent(Object.assign(new Event('keydown'), { key: 'Escape' }))
    t.mock.timers.tick(SPRING_DELAY)
    assert.deepEqual(opened, [])
    assert.equal(rings.size, 0)
})

test('after the handoff to the chat, resting on the rail reopens the drawer, and the next exit closes it again', async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const { row, sidebarDrop, reopenButton } = sidebarFixture()
    const opened = []
    const exits = []
    const reopens = []
    let drawerOpen = true
    Object.assign(sidebarDrop, {
        open: id => opened.push(id),
        exitToChat: (dragId, x) => {
            if (!drawerOpen || x < 300) return false
            exits.push(dragId)
            drawerOpen = false
            return true
        },
        reopen: dragId => { reopens.push(dragId); drawerOpen = true; return true },
    })
    t.after(cancelSessionLinkDrag)
    let releases = 0
    zoneAt = x => (x < 50 ? (drawerOpen ? row('first') : reopenButton) : null)
    startSessionLinkDrag(session, { pointerType: 'touch', touchId: 1, x: 100, y: 0, sidebarDrop,
        releaseScrollPin: () => { releases++ } })

    win.dispatchEvent(touchEvent('touchmove', [[320, 0]]))
    assert.equal(exits.length, 1)
    await flush()
    win.dispatchEvent(touchEvent('touchmove', [[20, 0]]))
    assert.equal(rings.size, 1, 'the floating button counts while the drawer is closed')
    t.mock.timers.tick(SPRING_DELAY)
    assert.equal(reopens.length, 1)
    assert.deepEqual(opened, [], 'the reopen is not a row opening')
    await flush()
    assert.equal(rings.size, 1, 'the row now under the finger starts its own timer')
    win.dispatchEvent(touchEvent('touchmove', [[320, 0]]))
    assert.equal(exits.length, 2)
    assert.equal(releases, 0)
    win.dispatchEvent(touchEvent('touchend', [], [[320, 0]]))
    await flush()
    assert.equal(releases, 1)
})

test('with the drawer open, the rail never reopens anything', t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const { sidebarDrop, reopenButton } = sidebarFixture()
    const reopens = []
    sidebarDrop.reopen = () => { reopens.push(true); return true }
    t.after(cancelSessionLinkDrag)
    zoneAt = () => reopenButton
    startSessionLinkDrag(session, { pointerId: 7, pointerType: 'mouse', x: 0, y: 0, sidebarDrop })
    win.dispatchEvent(move('pointermove', 0, 20))
    t.mock.timers.tick(SPRING_DELAY)
    assert.deepEqual(reopens, [])
    assert.equal(rings.size, 0)
})
