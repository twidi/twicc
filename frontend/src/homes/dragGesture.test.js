import test from 'node:test'
import assert from 'node:assert/strict'
import { LONG_PRESS_MS, startDragGesture } from './dragGesture.js'

// A 400x800 viewport over a page that scrolls from 0 to 1000.
function fixture({ scrollTop = 500 } = {}) {
    const timers = new Map()
    const frames = new Map()
    let nextId = 0
    const view = Object.assign(new EventTarget(), {
        innerWidth: 400,
        innerHeight: 800,
        navigator: {},
        setTimeout: (callback) => { timers.set(++nextId, callback); return nextId },
        clearTimeout: (id) => timers.delete(id),
        requestAnimationFrame: (callback) => { frames.set(++nextId, callback); return nextId },
        cancelAnimationFrame: (id) => frames.delete(id),
        getComputedStyle: () => ({ overflowX: 'visible', overflowY: 'visible' }),
    })
    const doc = Object.assign(new EventTarget(), { defaultView: view })
    let top = scrollTop
    const page = { scrollLeft: 0, style: { overflowX: '', overflowY: '' }, ownerDocument: doc }
    Object.defineProperty(page, 'scrollTop', { get: () => top, set: (value) => { top = Math.max(0, Math.min(1000, value)) } })
    Object.assign(doc, { scrollingElement: page, documentElement: page })
    const element = {
        nodeType: 1, ownerDocument: doc, parentElement: null, getRootNode: () => ({}),
        setPointerCapture() {}, hasPointerCapture: () => false, releasePointerCapture() {},
    }
    const calls = { start: [], move: [], end: [] }
    const callbacks = {
        onStart: (point) => calls.start.push(point),
        onMove: (point) => calls.move.push(point),
        onEnd: (commit) => calls.end.push(commit),
    }
    const pointer = (type, x, y) => doc.dispatchEvent(Object.assign(new Event(type, { cancelable: true }), { pointerId: 1, clientX: x, clientY: y }))
    return {
        view, doc, page, element, calls, callbacks, frames, pointer,
        press(type, x, y, options = {}) {
            const down = { pointerId: 1, pointerType: type, isPrimary: true, button: 0, clientX: x, clientY: y, preventDefault() {} }
            return startDragGesture(down, element, { ...callbacks, ...options })
        },
        longPress() { [...timers.values()].forEach((callback) => callback()); timers.clear() },
        runFrames() {
            let count = 0
            while (frames.size && count < 1000) {
                const callbacks = [...frames.values()]
                frames.clear()
                callbacks.forEach((callback) => callback())
                count++
            }
            return count
        },
    }
}

test('a touch drag locks the page: a scroll the browser still applies is undone, until the drop', () => {
    const f = fixture()
    f.press('touch', 200, 400)
    assert.equal(f.page.style.overflowY, '', 'nothing is locked during the long press')
    f.longPress()
    assert.equal(f.calls.start.length, 1, `the drag starts after ${LONG_PRESS_MS} ms`)
    assert.equal(f.page.style.overflowY, 'hidden')
    // Firefox for Android pans the page after its own long press, even with touchmove cancelled.
    f.page.scrollTop = 560
    f.doc.dispatchEvent(new Event('scroll'))
    assert.equal(f.page.scrollTop, 500)
    f.page.scrollTop = 530
    const touch = new Event('touchmove', { cancelable: true })
    f.doc.dispatchEvent(touch)
    assert.equal(touch.defaultPrevented, true)
    assert.equal(f.page.scrollTop, 500, 'each touch move restores the position too')
    f.pointer('pointerup', 200, 400)
    assert.deepEqual(f.calls.end, [true])
    assert.equal(f.page.style.overflowY, '', 'the page scrolls again after the drop')
})

test('the module follows the finger on both axes while the page stays still', () => {
    const f = fixture()
    f.press('touch', 200, 400)
    f.longPress()
    f.pointer('pointermove', 260, 300)
    f.pointer('pointermove', 120, 480)
    assert.deepEqual(f.calls.move, [{ x: 260, y: 300 }, { x: 120, y: 480 }])
    assert.equal(f.frames.size, 0, 'the middle of the viewport never schedules an auto-scroll frame')
    assert.equal(f.page.scrollTop, 500)
})

test('the page auto-scrolls near an edge, without touching it, once the finger moved', () => {
    const f = fixture()
    f.press('touch', 200, 760)
    f.longPress()
    assert.equal(f.frames.size, 0, 'a module pressed near an edge does not scroll away at once')
    f.pointer('pointermove', 200, 740)
    assert.equal(f.frames.size, 1, '60px above the bottom edge')
    f.runFrames()
    assert.equal(f.page.scrollTop, 1000, 'the page scrolls down to its end, then the frames stop')
    assert.ok(f.calls.move.length > 2, 'each scroll moves the module under the still finger')

    f.pointer('pointermove', 200, 30)
    f.runFrames()
    assert.equal(f.page.scrollTop, 0, 'near the top edge, the page scrolls up to its start')
    f.pointer('pointerup', 200, 30)
    assert.equal(f.page.scrollTop, 0, 'the drop keeps the scrolled position')
    assert.equal(f.page.style.overflowY, '')
})

test('the top zone starts below a sticky bar', () => {
    const f = fixture()
    f.press('touch', 200, 400, { pageInsetTop: () => 150 })
    f.longPress()
    f.pointer('pointermove', 200, 300)
    assert.equal(f.frames.size, 0, '150px below the bar: no scroll')
    f.pointer('pointermove', 200, 200)
    f.runFrames()
    assert.ok(f.page.scrollTop < 500, '50px below the bar: the page scrolls up')
})

test('a mouse drag auto-scrolls without locking the page', () => {
    const f = fixture()
    f.press('mouse', 200, 400)
    f.pointer('pointermove', 200, 410)
    assert.equal(f.calls.start.length, 1)
    assert.equal(f.page.style.overflowY, '')
    f.pointer('pointermove', 200, 790)
    f.runFrames()
    assert.equal(f.page.scrollTop, 1000)
    f.pointer('pointerup', 200, 790)
    assert.deepEqual(f.calls.end, [true])
})

test('a finger that moves during the long press scrolls the page: no drag, no lock', () => {
    const f = fixture()
    f.press('touch', 200, 400)
    f.pointer('pointermove', 200, 380)
    f.longPress()
    assert.equal(f.calls.start.length, 0)
    assert.equal(f.page.style.overflowY, '')
})
