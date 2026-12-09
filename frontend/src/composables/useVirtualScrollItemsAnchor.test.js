// Run with: node --test src/composables/useVirtualScrollItemsAnchor.test.js (from the frontend dir)
// The opt-in `keepAnchorOnItemsChange` option (docs/plans/2026-12-09-orchestration-virtual-scroller-design.md
// §5.7): when the key order of the items changes, the first visible row keeps its place on
// screen, driven with a fake container.
import test from 'node:test'
import assert from 'node:assert/strict'
import { nextTick, ref, shallowRef } from 'vue'

import { useVirtualScroll } from './useVirtualScroll.js'

// Node has no animation frames: the scroll handler's frame runs on a timer.
globalThis.requestAnimationFrame ??= (callback) => setTimeout(callback, 0)
globalThis.cancelAnimationFrame ??= (handle) => clearTimeout(handle)

const PADDING = 4
const CLIENT_HEIGHT = 400

/**
 * A fake scroll container: clientHeight, a scrollHeight computed from the current
 * positions plus the padding, a scrollTop the browser clamps to the real range (every
 * accepted write is recorded, scrollBy included), and EventTarget-like listeners.
 * scrollBy is there by default, like in a browser: the corrections take that path.
 */
function makeContainer() {
    const listeners = new Map()
    let top = 0
    const clamp = (value, el) => Math.max(0, Math.min(value, el.scrollHeight - el.clientHeight))
    const container = {
        clientHeight: CLIENT_HEIGHT,
        contentHeight: () => 0,
        writes: [],
        get scrollHeight() { return Math.max(this.clientHeight, this.contentHeight() + 2 * PADDING) },
        get scrollTop() { return top },
        set scrollTop(value) {
            top = clamp(value, this)
            this.writes.push(top)
        },
        scrollBy({ top: delta }) { this.scrollTop = top + delta },
        addEventListener(type, handler) {
            if (!listeners.has(type)) listeners.set(type, new Set())
            listeners.get(type).add(handler)
        },
        removeEventListener(type, handler) {
            listeners.get(type)?.delete(handler)
        },
    }
    return container
}

/** A scroller over `count` rows of `height` px, all measured, wired like VirtualScroller. */
function setup({ count = 40, height = 36, keepAnchorOnItemsChange = undefined, scrollBy = true } = {}) {
    const items = ref(Array.from({ length: count }, (_, i) => ({ id: `s${i}` })))
    const container = makeContainer()
    if (!scrollBy) delete container.scrollBy
    // shallowRef: like a template ref to a DOM element, the value is the element itself.
    const containerRef = shallowRef(container)
    // Outside a component, onUnmounted only warns: keep the output readable.
    const warn = console.warn
    console.warn = (...args) => { if (!String(args[0]).includes('onUnmounted')) warn(...args) }
    let vs
    try {
        vs = useVirtualScroll({ items, itemKey: (item) => item.id, minItemHeight: height, containerRef, keepAnchorOnItemsChange })
    } finally {
        console.warn = warn
    }
    container.contentHeight = () => vs.totalHeight.value
    container.addEventListener('scroll', vs.handleScroll)
    vs.batchUpdateItemHeights(new Map(items.value.map((item) => [item.id, height])))
    vs.syncScrollPosition()
    container.writes.length = 0
    return { vs, container, containerRef, items }
}

/** Set the scroll like a user would (no explicit call), then sync the scroller's state. */
function placeAt(vs, container, value) {
    container.scrollTop = value
    vs.syncScrollPosition()
    container.writes.length = 0
}

/** Change the heights of rows `from`..`to` (inclusive). */
function grow(vs, from, to, height) {
    const updates = new Map()
    for (let i = from; i <= to; i++) updates.set(`s${i}`, height)
    vs.batchUpdateItemHeights(updates)
}

test('rows inserted above the viewport keep the first visible row in place', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360)
    items.value = [{ id: 'n0' }, { id: 'n1' }, ...items.value]
    await nextTick()
    assert.equal(container.scrollTop, 360 + 72)
})

test('rows removed above the viewport keep the first visible row in place', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360)
    items.value = items.value.slice(2)
    await nextTick()
    assert.equal(container.scrollTop, 360 - 72)
})

test('a removed anchor row hands over to the nearest earlier surviving row', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 370) // row s10 at the top, 10 px scrolled into it; s9 sits at -46 px
    items.value = items.value.filter(item => !['s2', 's3', 's10'].includes(item.id))
    await nextTick()
    assert.equal(container.scrollTop, 324 - 72 + 46)
})

test('at the top, new rows before the first one show: the list stays at its top', async () => {
    const { container, items } = setup({ keepAnchorOnItemsChange: true })
    items.value = [{ id: 'n0' }, ...items.value]
    await nextTick()
    assert.equal(container.scrollTop, 0)
    assert.deepEqual(container.writes, [])
})

test('a replacement with the same keys leaves no pending correction behind', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360)
    items.value = items.value.map(item => (item.id === 's20' ? { ...item } : item))
    await nextTick()
    placeAt(vs, container, 400)
    grow(vs, 0, 0, 46) // row s0 grows by 10 px above the viewport: only the height compensation applies
    await nextTick()
    assert.equal(container.scrollTop, 410)
})

test('off by default: an insert above the viewport writes nothing', async () => {
    const { vs, container, items } = setup()
    placeAt(vs, container, 360)
    items.value = [{ id: 'n0' }, ...items.value]
    await nextTick()
    assert.deepEqual(container.writes, [])
})

test('a height compensation then an insert in the same tick anchor against the compensated position', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 400) // row s11 at the top, 4 px scrolled into it
    grow(vs, 0, 0, 46) // the compensation writes 410: s11 now starts at 406
    items.value = [{ id: 'n0' }, ...items.value]
    await nextTick()
    assert.equal(container.scrollTop, 406 + 36 + 4)
})

test('keys reverted within the tick leave no pending correction behind', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360)
    const original = items.value
    items.value = [{ id: 'n0' }, ...original]
    items.value = original
    await nextTick()
    placeAt(vs, container, 400)
    grow(vs, 0, 0, 46) // only the height compensation applies
    await nextTick()
    assert.equal(container.scrollTop, 410)
})

test('an insert then a height compensation in the same tick: the row still keeps its place', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360) // row s10 at the top
    items.value = [{ id: 'n0' }, { id: 'n1' }, ...items.value]
    grow(vs, 0, 0, 46) // compensated against the new keys: the DOM moves to 370
    await nextTick()
    assert.equal(container.scrollTop, 72 + 360 + 10)
})

test('an explicit scroll after the change in the same tick wins: scrollToTop', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360)
    items.value = [{ id: 'n0' }, { id: 'n1' }, ...items.value]
    vs.scrollToTop()
    await nextTick()
    assert.equal(container.scrollTop, 0)
})

test('an explicit scroll after the change in the same tick wins: setScrollTop', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360)
    items.value = [{ id: 'n0' }, { id: 'n1' }, ...items.value]
    vs.setScrollTop(100)
    await nextTick()
    assert.equal(container.scrollTop, 100)
})

test('the correction is a delta, not an explicit scroll', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360)
    const scrollBys = []
    const scrollBy = container.scrollBy
    container.scrollBy = (options) => { scrollBys.push(options); scrollBy.call(container, options) }
    const revision = vs.getScrollRevision()
    const corrections = vs.anchorCorrectionSeq.value
    items.value = [{ id: 'n0' }, { id: 'n1' }, ...items.value]
    await nextTick()
    assert.deepEqual(scrollBys, [{ top: 72, behavior: 'instant' }])
    assert.equal(vs.getScrollRevision(), revision)
    assert.equal(vs.anchorCorrectionSeq.value, corrections + 1)
})

test('without scrollBy, the correction writes the position', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true, scrollBy: false })
    placeAt(vs, container, 360)
    items.value = [{ id: 'n0' }, { id: 'n1' }, ...items.value]
    await nextTick()
    assert.deepEqual(container.writes, [360 + 72])
})

test('a suspension before the flush drops the pending correction: the resume restore owns the position', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360)
    const corrections = vs.anchorCorrectionSeq.value
    items.value = [{ id: 'n0' }, { id: 'n1' }, ...items.value]
    // Suspended and resumed before the post flush: only the restore writes.
    vs.suspend()
    vs.resume()
    await nextTick()
    assert.equal(container.scrollTop, 360)
    assert.equal(vs.anchorCorrectionSeq.value, corrections)
})

test('while a resume restore still retries, a key change records nothing', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360)
    vs.suspend()
    // The reattached DOM is still short: the restore write is clamped to 200 and retries.
    container.contentHeight = () => 200 + CLIENT_HEIGHT - 2 * PADDING
    vs.resume()
    assert.deepEqual(container.writes, [200])
    const corrections = vs.anchorCorrectionSeq.value
    items.value = [{ id: 'n0' }, { id: 'n1' }, ...items.value]
    await nextTick()
    assert.deepEqual(container.writes, [200])
    assert.equal(vs.anchorCorrectionSeq.value, corrections)
    // The DOM grows back: the next retry restores row s10, now 2 rows lower.
    container.contentHeight = () => vs.totalHeight.value
    await new Promise((resolve) => setTimeout(resolve, 0))
    assert.equal(container.scrollTop, 360 + 72)
    assert.equal(vs.anchorCorrectionSeq.value, corrections)
})

test('a programmatic smooth scroll in flight drops the pending correction without writing', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    container.scrollTo = () => {} // the animation has not moved yet
    placeAt(vs, container, 360)
    vs.scrollToTop({ behavior: 'smooth' })
    const corrections = vs.anchorCorrectionSeq.value
    items.value = [{ id: 'n0' }, { id: 'n1' }, ...items.value]
    await nextTick()
    assert.deepEqual(container.writes, [])
    assert.equal(vs.anchorCorrectionSeq.value, corrections)
    // An instant scroll ends the smooth one; no stale correction waits for a later flush.
    vs.scrollToTop()
    placeAt(vs, container, 400)
    grow(vs, 0, 0, 46) // only the height compensation applies
    await nextTick()
    assert.equal(container.scrollTop, 410)
})

test('no surviving row at or before the anchor: nothing is written', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 370) // row s10 at the top
    const corrections = vs.anchorCorrectionSeq.value
    items.value = items.value.slice(11)
    await nextTick()
    assert.deepEqual(container.writes, [])
    assert.equal(vs.anchorCorrectionSeq.value, corrections)
})
