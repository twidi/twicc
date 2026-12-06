import assert from 'node:assert/strict'
import test from 'node:test'
import { effectScope, nextTick, ref, shallowRef } from 'vue'
import { useChatKeyboardScroll } from './useChatKeyboardScroll.js'

function setup(t, top, followsBottom = () => true) {
    const frames = new Map()
    let id = 0
    const win = Object.assign(new EventTarget(), {
        innerWidth: 400, innerHeight: 900, navigator: { maxTouchPoints: 1 },
        requestAnimationFrame(fn) { frames.set(++id, fn); return id },
        cancelAnimationFrame(key) { frames.delete(key) },
    })
    const viewport = Object.assign(new EventTarget(), { height: 900, scale: 1, offsetTop: 0 })
    win.visualViewport = viewport
    let scroll
    let revision = 0
    let released = false
    const observed = ref(500)
    const el = Object.assign(new EventTarget(), {
        ownerDocument: { defaultView: win, activeElement: { matches: () => true } },
        clientHeight: 500, clientTop: 0, scrollTop: top, getBoundingClientRect: () => ({ top: 50 }),
    })
    // 20px of real end padding is outside the virtual rows.
    Object.defineProperty(el, 'scrollHeight', { get: () => 2020 + (scroll?.tailHeight.value ?? 0) })
    const scroller = {
        $el: el, positions: [{ key: 1, top: 0, height: 2000 }], totalHeight: 2000,
        get observedClientHeight() { return observed.value },
        getScrollAnchor: offset => ({ index: 0, key: 1, offset }),
        getScrollRevision: () => revision,
        setScrollTop(value) {
            const next = Math.min(value, el.scrollHeight - el.clientHeight)
            if (next !== el.scrollTop) { revision++; el.scrollTop = next }
        },
    }
    const sendAnchor = {
        anchor: ref(null), tailHeight: ref(0), tailContentBelow: ref(null),
        releasePlacement() { released = true }, releaseRestingPosition() {},
        isApplying: () => false, scrolledSinceApply: () => released,
    }
    const scope = effectScope()
    t.after(() => scope.stop())
    scroll = scope.run(() => useChatKeyboardScroll({ scrollerRef: shallowRef(scroller), sessionId: ref('a'),
        active: ref(true), sendAnchor, followsBottom, onSettled() {} }))
    function resize(height) {
        win.innerHeight += height - el.clientHeight
        viewport.height = win.innerHeight
        el.clientHeight = height
        el.scrollTop = Math.min(el.scrollTop, el.scrollHeight - height)
        el.dispatchEvent(new Event('scroll')) // browser clamp can precede its resize notification
        observed.value = height
        win.dispatchEvent(new Event('resize'))
    }
    function readAt(top) {
        revision++
        el.scrollTop = top
        el.dispatchEvent(new Event('scroll'))
    }
    async function settle() {
        await nextTick()
        while (frames.size) {
            const queue = [...frames.values()]
            frames.clear()
            for (const fn of queue) fn()
            await nextTick()
        }
    }
    return { el, scroll, viewport, resize, readAt, settle, markSend() { released = false; sendAnchor.anchor.value = { seq: 1 } } }
}

test('the exact bottom follows the keyboard in normal mode', async t => {
    const f = setup(t, 1520)
    f.resize(250)
    await f.settle()
    assert.equal(f.el.scrollTop, 1770)
    f.resize(500)
    await f.settle()
    assert.equal(f.el.scrollTop, 1520)
})

test('anchor mode preserves the first visible line even at the exact bottom', async t => {
    const f = setup(t, 1520, () => false)
    f.resize(250)
    await f.settle()
    assert.equal(f.el.scrollTop, 1520)
    f.resize(500)
    await f.settle()
    assert.equal(f.el.scrollTop, 1520)

    f.resize(250)
    await f.settle()
    f.readAt(1770) // The reader reaches the bottom with the keyboard open.
    f.resize(500)
    await f.settle()
    assert.equal(f.el.scrollTop, 1770)
})

test('closing preserves the latest reading position even just above the bottom', async t => {
    const f = setup(t, 900)
    f.resize(250)
    await f.settle()
    assert.equal(f.el.scrollTop, 900)
    f.readAt(1760)
    f.resize(500)
    await f.settle()
    assert.equal(f.el.scrollTop, 1760)
    assert.ok(f.scroll.tailHeight.value > 0)
    f.readAt(1000)
    assert.equal(f.scroll.tailHeight.value, 0)
})

test('a gesture during a resize takes ownership immediately', async t => {
    const f = setup(t, 1520)
    f.resize(250)
    f.readAt(1100)
    await f.settle()
    assert.equal(f.el.scrollTop, 1100)
})

test('panning the visual viewport preserves the line at its visible top', async t => {
    const f = setup(t, 900)
    f.viewport.height = 600
    f.viewport.offsetTop = 140
    f.viewport.dispatchEvent(new Event('resize'))
    await f.settle()
    assert.equal(f.el.scrollTop, 810)
    f.viewport.offsetTop = 0
    f.viewport.height = 900
    f.viewport.dispatchEvent(new Event('resize'))
    await f.settle()
    assert.equal(f.el.scrollTop, 900)
})

test('a new send owns keyboard closure and a later opening preserves the reading row', async t => {
    const f = setup(t, 900)
    f.resize(250)
    await f.settle()
    f.markSend()
    f.readAt(1200)
    f.resize(500)
    assert.equal(f.scroll.isRestoring(), false)
    await f.settle()
    f.resize(250)
    assert.equal(f.scroll.isRestoring(), true)
    await f.settle()
    assert.equal(f.el.scrollTop, 1200)
})
