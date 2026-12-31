// Run with: node --test src/utils/scrollMemory.test.js (from the frontend dir)
import test from 'node:test'
import assert from 'node:assert/strict'

import { SCROLL_SETTLE_MS, createScrollMemory } from './scrollMemory.js'

/** A scroll container, as far as the scroll memory looks at one. */
function fakeElement({ skip = null, inSkippedTree = false } = {}) {
    return {
        nodeType: 1,
        isConnected: true,
        clientHeight: 300,
        clientWidth: 400,
        scrollTop: 0,
        scrollLeft: 0,
        getAttribute: () => skip,
        closest: () => (inSkippedTree ? {} : null),
    }
}

/** What the browser does to an element whose box goes away, then comes back. */
function hide(el) {
    el.clientHeight = 0
    el.clientWidth = 0
    el.scrollTop = 0
    el.scrollLeft = 0
}

function show(el) {
    el.clientHeight = 300
    el.clientWidth = 400
}

function setup() {
    let clock = 0
    let timers = []
    let paints = []
    const observed = new Set()
    let report = null
    let observerCount = 0

    const memory = createScrollMemory({
        now: () => clock,
        setTimer: (fn, ms) => {
            const timer = { fn, at: clock + ms }
            timers.push(timer)
            return timer
        },
        clearTimer: (timer) => {
            timers = timers.filter((other) => other !== timer)
        },
        afterPaint: (fn) => paints.push(fn),
        createObserver: (callback) => {
            observerCount++
            report = callback
            return {
                observe: (el) => observed.add(el),
                unobserve: (el) => observed.delete(el),
                disconnect: () => observed.clear(),
            }
        },
    })

    function paint() {
        const due = paints
        paints = []
        for (const fn of due) fn()
    }

    return {
        memory,
        observed,
        observerCount: () => observerCount,
        timerCount: () => timers.length,
        scroll(el, top, left = 0) {
            el.scrollTop = top
            el.scrollLeft = left
            memory.noteScroll({ target: el })
        },
        /** Let `ms` pass: run the timers that come due, then the paint they asked for. */
        advance(ms) {
            clock += ms
            for (const timer of timers.filter((candidate) => candidate.at <= clock)) {
                timers = timers.filter((other) => other !== timer)
                timer.fn()
            }
            paint()
        },
        paint,
        /** The observer reports that these elements are (not) shown. */
        intersect(isIntersecting, ...elements) {
            report(elements.map((target) => ({ target, isIntersecting })))
        },
    }
}

/** Scroll `el`, then wait until the position is read. */
function settle(env, el, top, left = 0) {
    env.scroll(el, top, left)
    env.advance(SCROLL_SETTLE_MS)
}

test('a hidden element gets its position back when it is shown again', () => {
    const env = setup()
    env.memory.resume()
    const el = fakeElement()
    settle(env, el, 500, 40)
    assert.ok(env.observed.has(el))

    hide(el)
    env.intersect(false, el)
    show(el)
    env.intersect(true, el)

    assert.equal(el.scrollTop, 500)
    assert.equal(el.scrollLeft, 40)
})

test('the scroll event of a reset does not replace the remembered position', () => {
    const env = setup()
    env.memory.resume()
    const el = fakeElement()
    settle(env, el, 500)

    hide(el)
    env.memory.noteScroll({ target: el })
    env.advance(SCROLL_SETTLE_MS)
    env.intersect(false, el)
    show(el)
    env.intersect(true, el)

    assert.equal(el.scrollTop, 500)
})

test('a scroll read after the element was hidden is dropped', () => {
    const env = setup()
    env.memory.resume()
    const el = fakeElement()
    settle(env, el, 500)

    env.scroll(el, 800)
    hide(el) // before the read
    env.advance(SCROLL_SETTLE_MS)
    env.intersect(false, el)
    show(el)
    env.intersect(true, el)

    assert.equal(el.scrollTop, 500)
})

test('a detached element is not read', () => {
    const env = setup()
    env.memory.resume()
    const el = fakeElement()
    env.scroll(el, 500)
    el.isConnected = false
    env.advance(SCROLL_SETTLE_MS)

    assert.equal(env.observed.size, 0)
})

test('an element its owner positioned when shown again is left alone', () => {
    const env = setup()
    env.memory.resume()
    const el = fakeElement()
    settle(env, el, 500)

    hide(el)
    env.intersect(false, el)
    show(el)
    el.scrollTop = 120
    env.intersect(true, el)
    assert.equal(el.scrollTop, 120)

    // The owner's position is the one remembered from now on.
    settle(env, el, 120)
    hide(el)
    env.intersect(false, el)
    show(el)
    env.intersect(true, el)
    assert.equal(el.scrollTop, 120)
})

test('an element the user scrolled back to the origin is forgotten', () => {
    const env = setup()
    env.memory.resume()
    const el = fakeElement()
    settle(env, el, 500)
    settle(env, el, 0)
    assert.equal(env.observed.has(el), false)

    hide(el)
    show(el)
    assert.equal(el.scrollTop, 0)
})

test('a shown element found at the origin is restored only when it is suspect', () => {
    const env = setup()
    env.memory.resume()
    const el = fakeElement()
    settle(env, el, 500)

    // First report of the observer, the element was never hidden: the user's jump to the top stays.
    el.scrollTop = 0
    env.intersect(true, el)
    assert.equal(el.scrollTop, 0)
})

test('the positions are read once the scrolling has stopped, with one timer at a time', () => {
    const env = setup()
    env.memory.resume()
    const el = fakeElement()

    env.scroll(el, 100)
    env.advance(60)
    env.scroll(el, 200)
    assert.equal(env.timerCount(), 1)
    env.advance(60) // 120 ms after the first scroll, 60 ms after the last one
    assert.equal(env.observed.has(el), false)
    assert.equal(env.timerCount(), 1)
    env.advance(40)
    assert.ok(env.observed.has(el))
    assert.equal(env.timerCount(), 0)

    hide(el)
    env.intersect(false, el)
    show(el)
    env.intersect(true, el)
    assert.equal(el.scrollTop, 200)
})

test('a read that finds a suspect element at the origin restores it', () => {
    const env = setup()
    env.memory.resume()
    const el = fakeElement()
    settle(env, el, 500)

    // Hidden then shown again; the read of the reset's scroll event comes before the observer's report.
    hide(el)
    env.intersect(false, el)
    env.memory.noteScroll({ target: el })
    show(el)
    env.advance(SCROLL_SETTLE_MS)

    assert.equal(el.scrollTop, 500)
    assert.ok(env.observed.has(el))
})

test('opted-out elements are not remembered', () => {
    const env = setup()
    env.memory.resume()
    const own = fakeElement({ skip: 'off' })
    const inTree = fakeElement({ inSkippedTree: true })
    settle(env, own, 500)
    settle(env, inTree, 500)

    assert.equal(env.observed.size, 0)
    assert.equal(env.timerCount(), 0)
})

test('a scroll of the document is ignored', () => {
    const env = setup()
    env.memory.resume()
    env.memory.noteScroll({ target: { nodeType: 9 } })

    assert.equal(env.timerCount(), 0)
})

test('suspend stops all work, resume restores what was reset meanwhile', () => {
    const env = setup()
    env.memory.resume()
    const el = fakeElement()
    settle(env, el, 500)

    env.scroll(el, 800) // not read yet
    env.memory.suspend()
    assert.equal(env.observed.size, 0)
    assert.equal(env.timerCount(), 0)

    hide(el) // the cached view left the document
    env.memory.noteScroll({ target: el })
    assert.equal(env.timerCount(), 0)
    env.paint()

    env.memory.resume()
    env.memory.resume() // idempotent
    assert.equal(env.observerCount(), 2)
    assert.ok(env.observed.has(el))
    show(el)
    env.intersect(true, el)
    assert.equal(el.scrollTop, 500)
})

test('invalidate restores, after a paint, the elements that moved while shown', () => {
    const env = setup()
    env.memory.resume()
    const moved = fakeElement()
    const still = fakeElement()
    const hidden = fakeElement()
    settle(env, moved, 500)
    settle(env, still, 300)
    settle(env, hidden, 200)

    moved.scrollTop = 0 // reset by the move, never hidden for a whole frame
    hide(hidden)
    env.memory.invalidate()
    env.memory.invalidate()
    assert.equal(moved.scrollTop, 0)
    env.paint()

    assert.equal(moved.scrollTop, 500)
    assert.equal(still.scrollTop, 300)
    assert.equal(hidden.scrollTop, 0)

    // The hidden one is still suspect: it is restored when it is shown.
    show(hidden)
    env.intersect(true, hidden)
    assert.equal(hidden.scrollTop, 200)
})
