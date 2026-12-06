// Run with: node --test src/composables/useSendAnchor.test.js (from the frontend dir)
// Send anchor (docs/plans/2026-12-04-anchor-sent-message-design.md §B3-§B5): the composable in an
// effect scope, with a fake scroller exposing PLAIN values (like VirtualScroller through Vue's
// expose proxy) over reactive test-controlled variables, and a fake store.
import test from 'node:test'
import assert from 'node:assert/strict'
import { effectScope, nextTick, reactive, ref, shallowRef } from 'vue'

import { useSendAnchor } from './useSendAnchor.js'

const SID = 's1'
const anchorAt = (rowLineNum, extra = {}) => ({ seq: 1, rowLineNum, requestId: 'r1', preservePosition: true, ...extra })
const layout = rows => {
    let top = 0
    return rows.map(([key, height]) => { const position = { key, top, height }; top += height; return position })
}
const rowsOf = positions => positions.map(position => ({ lineNum: position.key }))

/**
 * Fake VirtualScroller. The DOM content is `total + tail + pad` (pad: the list's bottom padding);
 * `setScrollTop` / `scrollToAnchor` clamp like Task 6 (max of the reactive and the DOM limits).
 */
function makeScroller(init, log) {
    const s = reactive({ total: 1500, viewportHeight: 600, clientHeight: 600, pad: 0, scrollTop: 0, positions: [],
        revision: 0, userRevision: 0, correctionSeq: 0, suspended: false, atBottom: false, ...init })
    let tail = () => 0
    const reactiveMax = () => s.total + tail() - s.viewportHeight
    const domMax = () => s.total + tail() + s.pad - s.clientHeight
    const clampTop = top => Math.max(0, Math.min(top, Math.max(reactiveMax(), domMax())))
    const scroller = {
        get totalHeight() { return s.total },
        get viewportHeight() { return s.viewportHeight },
        get positions() { return s.positions },
        get anchorCorrectionSeq() { return s.correctionSeq },
        get suspended() { return s.suspended },
        get scrollTop() { return s.scrollTop },
        getScrollState() {
            return { scrollTop: s.scrollTop, clientHeight: s.clientHeight,
                get scrollHeight() { return s.total + tail() + s.pad } }
        },
        getScrollRevision: () => s.revision,
        getUserScrollRevision: () => s.userRevision,
        getScrollAnchor: () => null,
        isAtBottom: () => s.atBottom,
        setScrollTop(top) {
            log.push(['setScrollTop', top])
            const clamped = clampTop(top)
            if (Math.abs(clamped - s.scrollTop) <= 0.5) return
            s.revision++
            s.scrollTop = clamped
        },
        async scrollToKey(key, options) {
            log.push(['scrollToKey', key, options.align])
            const row = s.positions.find(position => position.key === key)
            if (!row) return false
            s.revision++
            // Merely visible, not exactly at the top (like the real scrollToKey's success test).
            s.scrollTop = clampTop(row.top - (options.offset ?? 0) - 40)
            return true
        },
        scrollToAnchor(anchor) {
            log.push(['scrollToAnchor', anchor])
            const row = s.positions.find(position => position.key === anchor.key)
            if (!row) return
            s.revision++
            s.scrollTop = clampTop(row.top + anchor.offset)
        },
    }
    return { s, scroller, domMax, bindTail: fn => { tail = fn } }
}

function setup({ enabled = true, anchor = null, scroller: init = {}, attach = true } = {}) {
    const log = []
    const store = reactive({
        localState: { sendAnchors: anchor ? { [SID]: anchor } : {} },
        endSendAnchor(sessionId) { delete this.localState.sendAnchors?.[sessionId] },
    })
    const fake = makeScroller(init, log)
    const enabledRef = ref(enabled)
    const scrollerRef = shallowRef(attach ? fake.scroller : null)
    const scope = effectScope()
    const sa = scope.run(() => useSendAnchor({ sessionId: ref(SID), enabled: enabledRef, scrollerRef, store }))
    fake.bindTail(() => sa.tailHeight.value)
    return { sa, store, log, enabledRef, scrollerRef, scope, ...fake }
}

// A user scroll: the scroller bumps its user revision, the DOM moves, then the scroll event.
function userScroll(env, top) {
    env.s.revision++
    env.s.userRevision++
    env.s.scrollTop = top
    env.sa.onScroll()
}

// The anchored bubble -2001 at 1000 (100 tall) below 1000px of history; clientHeight 600.
async function appliedEnv(extra = {}) {
    const env = setup({ anchor: anchorAt(-2001), scroller: { total: 1100, positions: layout([[1, 1000], [-2001, 100]]),
        scrollTop: 400, ...extra } })
    assert.equal(await env.sa.apply(), true)
    return env
}

test('apply aligns the bottom of the sent message with the middle of the visible chat', async () => {
    const env = await appliedEnv()
    assert.deepEqual(env.log, [['scrollToKey', -2001, 'start'], ['setScrollTop', 800]])
    assert.equal(env.s.scrollTop, 800)
    assert.equal(env.sa.tailHeight.value, 300) // 800 + 600 - 1100
    assert.equal(env.sa.isApplied(), true)
    assert.equal(env.sa.scrolledSinceApply(), false)
})

test('the anchored tail tracks a keyboard resize with unchanged rows', async () => {
    const env = await appliedEnv({ viewportHeight: 90, clientHeight: 90 })
    assert.equal(env.sa.tailContentBelow.value, 100)
    assert.equal(env.sa.tailHeight.value, 0)
    env.s.clientHeight = 470
    env.s.viewportHeight = 470
    await nextTick()
    assert.equal(env.s.scrollTop, 865)
    assert.equal(env.sa.tailHeight.value, 235)
})

test('placement measures the bubble border inside the virtual row', async () => {
    const env = setup({ anchor: anchorAt(2), scroller: { total: 1150, positions: layout([[1, 1000], [2, 150]]) } })
    env.scroller.$el = { querySelector: () => ({
        closest: () => ({ getBoundingClientRect: () => ({ top: 40 }) }),
        getBoundingClientRect: () => ({ top: 52, bottom: 166 }),
    }) }
    await env.sa.apply()
    assert.equal(env.s.scrollTop, 826) // bubble bottom at 1126, viewport midpoint at 300
    env.s.clientHeight = env.s.viewportHeight = 120
    await nextTick()
    assert.equal(env.s.scrollTop, 1012) // oversized bubble: its first line stays visible
})

test('a short first message stays visible when there is no history above it', async () => {
    const env = await appliedEnv({ total: 100, positions: layout([[-2001, 100]]), scrollTop: 0 })
    assert.equal(env.s.scrollTop, 0)
    assert.deepEqual(env.log, [])
})

test('a few lines of history leave an already visible bubble in place', async () => {
    for (const scrollTop of [0, 20]) {
        const env = await appliedEnv({ total: 180, positions: layout([[1, 100], [-2001, 80]]), scrollTop })
        assert.equal(env.s.scrollTop, scrollTop)
        assert.deepEqual(env.log, [])
    }
})

test('expanding a message hands placement to the reader across later measurements', async () => {
    const env = await appliedEnv()
    env.sa.releasePlacement()
    env.s.positions = layout([[1, 1000], [-2001, 700]])
    env.s.total = 1700
    await nextTick()
    assert.equal(env.s.scrollTop, 800)
})

test('a visible response stays still through activity resizes and follows keyboard closure', async () => {
    const env = await appliedEnv()
    const stage = { clientHeight: 600 }
    env.scroller.$el = { closest: () => stage, querySelector: () => null }
    env.sa.rememberAssistantPosition()
    env.s.clientHeight = env.s.viewportHeight = 560 // 40px of activity
    await nextTick()
    assert.equal(env.s.scrollTop, 800)
    stage.clientHeight = 900 // keyboard closes with the activity still visible
    env.s.clientHeight = env.s.viewportHeight = 860
    await nextTick()
    assert.equal(env.s.scrollTop, 670)
    env.s.clientHeight = env.s.viewportHeight = 900 // activity disappears
    await nextTick()
    assert.equal(env.s.scrollTop, 670)
})

test('activity cannot recenter the send when the first streamed row appears', async () => {
    const env = setup({ anchor: anchorAt(2), scroller: { total: 1100, positions: layout([[1, 1000], [2, 100]]) } })
    const stage = { clientHeight: 640 } // 600px of messages, 40px of activity
    env.scroller.$el = { closest: () => stage, querySelector: () => null }
    await env.sa.apply()
    assert.equal(env.s.scrollTop, 800)

    const snapshot = env.sa.captureRows(rowsOf(env.s.positions))
    env.s.positions = layout([[1, 1000], [2, 100], [-1000, 40]])
    env.s.total = 1140
    env.s.clientHeight = 640 // The DOM changes before ResizeObserver fires.
    env.sa.restoreRows(snapshot, rowsOf(env.s.positions))
    assert.equal(env.s.scrollTop, 800)
    env.s.viewportHeight = 640
    await nextTick()
    assert.equal(env.s.scrollTop, 800)

    env.s.clientHeight = env.s.viewportHeight = 560 // Activity returns with two lines.
    await nextTick()
    assert.equal(env.s.scrollTop, 800)
    stage.clientHeight = 840 // The keyboard closes with both lines visible.
    env.s.clientHeight = env.s.viewportHeight = 760
    await nextTick()
    assert.equal(env.s.scrollTop, 720)

    env.s.clientHeight = env.s.viewportHeight = 840
    env.s.positions = layout([[1, 1000], [2, 120], [-1000, 40]]) // Late attachment measurement.
    env.s.total = 1160
    await nextTick()
    assert.equal(env.s.scrollTop, 740)

    env.store.localState.sendAnchors[SID] = anchorAt(3, { seq: 2 })
    env.s.positions = layout([[1, 1000], [2, 120], [4, 40], [3, 80]])
    env.s.total = 1240
    await env.sa.apply()
    assert.equal(env.s.scrollTop, 820) // The next send uses the current 840px.
})

test('apply returns missing when the row is missing, hidden when the scroller is hidden, and always clears isApplying', async () => {
    assert.equal(await setup().sa.apply(), 'missing') // no anchor
    const missing = setup({ anchor: anchorAt(-2001), scroller: { positions: layout([[1, 1500]]) } })
    const pending = missing.sa.apply()
    assert.equal(missing.sa.isApplying(), true)
    assert.equal(await pending, 'missing')
    assert.equal(missing.sa.isApplying(), false)
    const suspended = setup({ anchor: anchorAt(-2001), scroller: { suspended: true } })
    assert.equal(await suspended.sa.apply(), 'hidden')
    assert.equal(suspended.sa.isApplied(), false)
    const zero = setup({ anchor: anchorAt(-2001), scroller: { clientHeight: 0 } })
    assert.equal(await zero.sa.apply(), 'hidden')
    assert.equal(zero.log.length, 0)
    const throwing = setup({ anchor: anchorAt(-2001), scroller: { positions: layout([[1, 1000], [-2001, 100]]) } })
    throwing.scroller.scrollToKey = async () => { throw new Error('boom') }
    await assert.rejects(throwing.sa.apply(), /boom/)
    assert.equal(throwing.sa.isApplying(), false)
})

test('isApplied is false before apply and true after; a new seq resets it', async () => {
    const env = setup({ anchor: anchorAt(-2001), scroller: { total: 1100, positions: layout([[1, 1000], [-2001, 100]]) } })
    assert.equal(env.sa.isApplied(), false)
    await env.sa.apply()
    assert.equal(env.sa.isApplied(), true)
    env.store.localState.sendAnchors[SID] = anchorAt(-2002, { seq: 2 })
    assert.equal(env.sa.isApplied(), false)
})

test('captureRows returns null while applying or before apply', async () => {
    const env = setup({ anchor: anchorAt(-2001), scroller: { total: 1100, positions: layout([[1, 1000], [-2001, 100]]) } })
    const rows = rowsOf(env.s.positions)
    assert.equal(env.sa.captureRows(rows), null) // before apply
    const pending = env.sa.apply()
    assert.equal(env.sa.captureRows(rows), null) // applying
    await pending
    assert.notEqual(env.sa.captureRows(rows), null)
    env.enabledRef.value = false
    assert.equal(env.sa.captureRows(rows), null)
})

test('captureRows still captures with no anchor (first-visible branch only)', () => {
    const env = setup({ scroller: { positions: layout([[1, 500], [2, 1000]]), scrollTop: 600, atBottom: true } })
    const snapshot = env.sa.captureRows(rowsOf(env.s.positions))
    assert.equal(snapshot.atBottom, false) // follow: false
    assert.deepEqual(snapshot.anchor, { key: 2, index: 1, offset: 100 })
    const hidden = setup({ scroller: { positions: layout([[1, 500]]), clientHeight: 0 } })
    assert.equal(hidden.sa.captureRows(rowsOf(hidden.s.positions)), null)
})

test('restoreRows aligns the new key even when the confirmed bubble is taller', async () => {
    const env = await appliedEnv()
    await nextTick()
    // The store follows the anchor (bubble -> real line 12) in the action that changes the rows.
    env.store.localState.sendAnchors[SID] = { ...env.store.localState.sendAnchors[SID], rowLineNum: 12 }
    const snapshot = env.sa.captureRows(rowsOf(env.s.positions))
    env.log.length = 0
    env.s.positions = layout([[1, 1000], [11, 200], [12, 150]]) // a merged line landed higher
    env.s.total = 1350
    await nextTick()
    env.sa.restoreRows(snapshot, rowsOf(env.s.positions))
    assert.deepEqual(env.log, [['setScrollTop', 1050]])
    assert.equal(env.s.scrollTop, 1050)
    assert.equal(env.sa.scrolledSinceApply(), false) // its own write keeps the "not scrolled" state
})

test('a restore after a user scroll keeps scrolledSinceApply true', async () => {
    const env = await appliedEnv()
    await nextTick()
    userScroll(env, 600)
    assert.equal(env.sa.scrolledSinceApply(), true)
    const snapshot = env.sa.captureRows(rowsOf(env.s.positions))
    env.s.positions = layout([[0, 50], [1, 1000], [-2001, 100]]) // a session event above the view
    env.s.total = 1150
    await nextTick()
    env.log.length = 0
    env.sa.restoreRows(snapshot, rowsOf(env.s.positions))
    assert.deepEqual(env.log, [['scrollToAnchor', { key: 1, index: 1, offset: 600 }]]) // first-visible branch
    assert.equal(env.s.scrollTop, 650)
    assert.equal(env.sa.scrolledSinceApply(), true)
})

test('restoreRows keeps the view when the anchor followed to a failed bubble', async () => {
    const env = setup({ anchor: anchorAt(-2001), scroller: { total: 1500,
        positions: layout([[1, 1000], [-2001, 300], [7, 200]]) } })
    await env.sa.apply()
    await nextTick()
    env.store.localState.sendAnchors[SID] = { ...env.store.localState.sendAnchors[SID], rowLineNum: -3001, preservePosition: false }
    const snapshot = env.sa.captureRows(rowsOf(env.s.positions))
    env.s.positions = layout([[1, 1000], [7, 200], [-3001, 100]])
    await nextTick()
    env.log.length = 0
    env.sa.restoreRows(snapshot, rowsOf(env.s.positions))
    // No jump to the failed bubble (1200): the first visible rows stay in place.
    assert.deepEqual(env.log, [['scrollToAnchor', { key: 7, index: 1, offset: -300 }]])
    assert.equal(env.s.scrollTop, 700)
})

test('restoreRows keeps the first visible rows when the anchored row vanished', async () => {
    const env = setup({ anchor: anchorAt(-2001), scroller: { total: 1500,
        positions: layout([[1, 1000], [-2001, 300], [7, 200]]) } })
    await env.sa.apply()
    await nextTick()
    env.store.endSendAnchor(SID) // the anchor ends in the action that removes its row
    const snapshot = env.sa.captureRows(rowsOf(env.s.positions))
    assert.notEqual(snapshot, null)
    env.s.positions = layout([[1, 1000], [7, 200]])
    env.s.total = 1200
    await nextTick()
    env.log.length = 0
    env.sa.restoreRows(snapshot, rowsOf(env.s.positions))
    assert.deepEqual(env.log, [['scrollToAnchor', { key: 7, index: 1, offset: -300 }]])
})

test('onResume keeps a non-null restingTop and seeds a null one from the reactive scrollTop', async () => {
    const env = setup({ attach: false, scroller: { total: 1000, scrollTop: 700 } })
    env.scrollerRef.value = env.scroller
    assert.equal(env.sa.tailHeight.value, 0) // restingTop null: nothing to keep
    env.sa.onResume()
    assert.equal(env.sa.tailHeight.value, 300) // 700 + 600 - 1000
    env.s.scrollTop = 200
    env.sa.onResume()
    assert.equal(env.sa.tailHeight.value, 300)
})

test('tailHeight is 0 when disabled', () => {
    const env = setup({ enabled: false, anchor: anchorAt(-2001), scroller: { total: 1100, scrollTop: 900,
        positions: layout([[1, 1000], [-2001, 100]]) } })
    assert.equal(env.sa.tailHeight.value, 0)
})

test('restingTop is seeded from the current scrollTop when enabled turns on', async () => {
    const env = setup({ enabled: false, scroller: { total: 1000, scrollTop: 700 } })
    assert.equal(env.sa.tailHeight.value, 0)
    env.enabledRef.value = true
    await nextTick()
    assert.equal(env.sa.tailHeight.value, 300)
    env.enabledRef.value = false
    await nextTick()
    assert.equal(env.sa.tailHeight.value, 0)
})

test('onScroll restores the previous position after a clamp', async () => {
    const env = setup({ scroller: { total: 1500 } })
    userScroll(env, 700)
    assert.equal(env.sa.tailHeight.value, 0)
    // The content shrinks by 250: the browser clamps to the old max, then the tail grows.
    const oldTail = env.sa.tailHeight.value
    env.s.total = 1250
    env.s.scrollTop = Math.min(env.s.scrollTop, env.s.total + oldTail + env.s.pad - env.s.clientHeight)
    assert.equal(env.s.scrollTop, 650)
    assert.equal(env.sa.tailHeight.value, 50) // keeps 700 reachable
    env.sa.onScroll()
    assert.equal(env.s.scrollTop, 650) // restored in the next tick, not synchronously
    await nextTick()
    assert.equal(env.s.scrollTop, 700)
    env.sa.onScroll() // the restore's own scroll event
    assert.equal(env.sa.tailHeight.value, 50)
})

function growViewportAndHistory(env) {
    // The browser clamps the viewport before the older row grows by 90 px.
    // VirtualScroller compensates for that row's growth relative to the clamped view.
    const transientMax = env.domMax() - 300
    env.s.clientHeight += 300
    env.s.viewportHeight = env.s.clientHeight
    env.s.positions = layout([[1, 1090], [-2001, 165]])
    env.s.total = 1255
    env.s.scrollTop = Math.min(env.s.scrollTop, transientMax) + 90
    env.s.correctionSeq++
    env.sa.onScroll()
}

test('viewport growth keeps the bottom of the sent message at the midpoint when an older row grows too', async () => {
    const env = await appliedEnv()
    growViewportAndHistory(env)
    await nextTick()
    assert.equal(env.s.scrollTop, 805)
    assert.equal(env.sa.scrolledSinceApply(), false)
})

test('viewport growth does not restore an anchor that a newer scroll displaced', async () => {
    const reading = await appliedEnv()
    userScroll(reading, 450)
    growViewportAndHistory(reading)
    await nextTick()
    assert.equal(reading.s.scrollTop, 540)

    const interrupted = await appliedEnv()
    growViewportAndHistory(interrupted)
    userScroll(interrupted, 625)
    await nextTick()
    assert.equal(interrupted.s.scrollTop, 625)
})

test('onScroll ignores events while suspended or hidden', async () => {
    const env = setup({ scroller: { total: 1500 } })
    userScroll(env, 700)
    env.s.total = 1250
    env.s.scrollTop = 650
    assert.equal(env.sa.tailHeight.value, 50)
    env.s.suspended = true
    userScroll(env, 0)
    env.s.suspended = false
    assert.equal(env.sa.tailHeight.value, 50)
    env.s.clientHeight = 0
    userScroll(env, 0)
    env.s.clientHeight = 600
    assert.equal(env.sa.tailHeight.value, 50)
    await nextTick()
    assert.equal(env.log.length, 0)
})

test('a rest at the DOM max does not raise restingTop beyond the kept positions', async () => {
    const env = await appliedEnv({ pad: 20 })
    await nextTick()
    assert.equal(env.sa.tailHeight.value, 300)
    userScroll(env, env.domMax()) // "Bottom": 820, one bottom padding below the anchored position
    assert.equal(env.s.scrollTop, 820)
    assert.equal(env.sa.tailHeight.value, 300)
    env.store.endSendAnchor(SID)
    assert.equal(env.sa.tailHeight.value, 300) // restingTop stayed 800, not 820
})

test('repeated scrolls to the bottom keep the tail constant', async () => {
    const env = await appliedEnv({ pad: 20 })
    await nextTick()
    for (let i = 0; i < 5; i++) {
        userScroll(env, env.domMax())
        assert.equal(env.sa.tailHeight.value, 300)
        env.sa.onScroll() // a scroll event without a new revision, at the same place
        assert.equal(env.sa.tailHeight.value, 300)
    }
})

test('scroll events just below the DOM max never push the bottom further down', async () => {
    // A wheel, a fling or a scrollbar drag towards the bottom fires scroll events a few pixels
    // above the DOM max. Recording them as the resting position must not grow the tail: the
    // over-allocation (bottom padding) would then move the DOM max down at every event.
    const env = await appliedEnv({ pad: 20 })
    await nextTick()
    const tail = env.sa.tailHeight.value
    for (let i = 0; i < 10; i++) {
        userScroll(env, env.domMax() - 5)
        assert.equal(env.sa.tailHeight.value, tail)
    }
})

test('with no anchor, approaching the content end never creates a tail', () => {
    const env = setup({ scroller: { total: 1500, pad: 20 } })
    for (let i = 0; i < 10; i++) {
        userScroll(env, env.domMax() - 5)
        assert.equal(env.sa.tailHeight.value, 0)
    }
})

test('opening a short transcript without a local send leaves its first message fully visible', () => {
    const env = setup({ attach: false, scroller: { total: 132, pad: 40, positions: layout([[1, 84], [2, 48]]) } })
    env.scrollerRef.value = env.scroller
    env.sa.onResume()
    assert.equal(env.sa.tailContentBelow.value, null)
    assert.equal(env.sa.tailHeight.value, 0)
    assert.equal(Math.max(0, env.domMax()), 0)
})

// No anchor, clientHeight 600, bottom padding 20; the user sits at the DOM max (920) of 1500 of content.
function atContentEnd() {
    const env = setup({ scroller: { total: 1500, pad: 20 } })
    userScroll(env, env.domMax())
    return env
}

test('a rest at the real content end with no tail keeps the tail at 0', () => {
    const env = atContentEnd()
    assert.equal(env.s.scrollTop, 920)
    assert.equal(env.sa.tailHeight.value, 0)
    env.sa.onScroll()
    assert.equal(env.sa.tailHeight.value, 0)
})

async function clampAtContentEnd() {
    const env = atContentEnd()
    const oldTail = env.sa.tailHeight.value
    env.s.total = 1450 // the working message disappears at turn end
    env.s.scrollTop = Math.min(env.s.scrollTop, env.s.total + oldTail + env.s.pad - env.s.clientHeight)
    assert.equal(env.s.scrollTop, 870)
    assert.equal(env.sa.tailHeight.value, 50) // keeps restingTop 900 reachable
    env.sa.onScroll()
    await nextTick()
    return env
}

test('a clamp at the DOM max does not raise restingTop', async () => {
    const env = await clampAtContentEnd()
    assert.equal(env.sa.tailHeight.value, 50)
    env.sa.onScroll() // the restore's own scroll event, at the DOM max
    assert.equal(env.sa.tailHeight.value, 50)
})

test('onScroll restores the previous position after a clamp at the DOM max', async () => {
    const env = await clampAtContentEnd()
    assert.deepEqual(env.log, [['setScrollTop', 920]])
    assert.equal(env.s.scrollTop, 920) // max(reactive 900, DOM 920)
})

test('a continuous upward scroll is never undone', async () => {
    const env = atContentEnd()
    env.s.scrollTop = 900
    env.sa.onScroll() // smooth-scroll frames: no revision bump between events
    env.s.scrollTop = 880
    env.sa.onScroll()
    await nextTick()
    assert.equal(env.log.length, 0)
    assert.equal(env.s.scrollTop, 880)
})

test('tailHeight keeps its value while the scroller is hidden or suspended', () => {
    const env = setup({ scroller: { total: 1000, scrollTop: 700 } })
    assert.equal(env.sa.tailHeight.value, 300)
    env.s.clientHeight = 0 // KeepAlive detach: the resumed position must stay reachable
    env.s.total = 900
    assert.equal(env.sa.tailHeight.value, 300)
    env.s.clientHeight = 600
    env.s.suspended = true
    env.s.total = 800
    assert.equal(env.sa.tailHeight.value, 300)
    env.s.suspended = false
    assert.equal(env.sa.tailHeight.value, 500) // 700 + 600 - 800
})

// The anchored bubble -2001 at 1000 below 1000px of history; `during` runs while scrollToKey settles.
function settleEnv(during) {
    const env = setup({ anchor: anchorAt(-2001), scroller: { total: 1100, positions: layout([[1, 1000], [-2001, 100]]) } })
    const scrollToKey = env.scroller.scrollToKey
    env.scroller.scrollToKey = async (key, options) => {
        const reached = await scrollToKey(key, options)
        during(env)
        return reached
    }
    return env
}

test('apply never undoes a user scroll made while scrollToKey settles', async () => {
    const env = settleEnv(env => {
        env.s.revision++
        env.s.userRevision++
        env.s.scrollTop = 500
    })
    assert.equal(await env.sa.apply(), true)
    assert.equal(env.log.some(([name]) => name === 'setScrollTop'), false) // no exact write
    assert.equal(env.s.scrollTop, 500)
    assert.equal(env.sa.isApplied(), true)
    assert.equal(env.sa.scrolledSinceApply(), true)
})

test('apply aligns the bubble the anchor followed to during the settle', async () => {
    const env = settleEnv(env => {
        env.store.localState.sendAnchors[SID] = { ...env.store.localState.sendAnchors[SID], rowLineNum: 12 }
        env.s.positions = layout([[1, 1000], [11, 100], [12, 100]])
        env.s.total = 1200
    })
    assert.equal(await env.sa.apply(), true)
    assert.deepEqual(env.log.at(-1), ['setScrollTop', 900])
    assert.equal(env.s.scrollTop, 900)
    assert.equal(env.sa.scrolledSinceApply(), false)
})

test('apply returns missing without writing when the anchor is replaced during the settle', async () => {
    const env = settleEnv(env => { env.store.localState.sendAnchors[SID] = anchorAt(-2002, { seq: 2 }) })
    assert.equal(await env.sa.apply(), 'missing')
    assert.equal(env.log.some(([name]) => name === 'setScrollTop'), false)
    assert.equal(env.sa.isApplying(), false)
    const ended = settleEnv(env => env.store.endSendAnchor(SID))
    assert.equal(await ended.sa.apply(), 'missing')
    assert.equal(ended.log.some(([name]) => name === 'setScrollTop'), false)
})

test('the clamp undo does nothing once the setting is turned off', async () => {
    const env = setup({ scroller: { total: 1500 } })
    userScroll(env, 700)
    env.s.total = 1250
    env.s.scrollTop = 650
    env.sa.onScroll() // a clamp: the undo waits for the next tick
    env.enabledRef.value = false
    await nextTick()
    assert.equal(env.log.length, 0)
    assert.equal(env.s.scrollTop, 650)
})

test('a hide during the settle reports hidden, keeps the anchor live and not applied', async () => {
    for (const hide of [s => { s.suspended = true }, s => { s.clientHeight = 0 }]) {
        const env = setup({ anchor: anchorAt(-2001), scroller: { total: 1100, positions: layout([[1, 1000], [-2001, 100]]) } })
        // The real scrollToKey gives up (returns false) when the scroller suspends mid-settle.
        env.scroller.scrollToKey = async () => { hide(env.s); return false }
        assert.equal(await env.sa.apply(), 'hidden')
        assert.equal(env.sa.isApplied(), false, 'the next placement re-applies')
        assert.equal(env.sa.isApplying(), false)
        assert.ok(env.sa.anchor.value, 'the anchor stays live')
        assert.equal(env.log.some(([name]) => name === 'setScrollTop'), false)
    }
    // A missing row on a visible scroller ends the anchor.
    const missing = setup({ anchor: anchorAt(-2001), scroller: { total: 1000, positions: layout([[1, 1000]]) } })
    missing.scroller.scrollToKey = async () => false
    assert.equal(await missing.sa.apply(), 'missing')
})

test('writeKeepingApplied: a list write keeps the applied state, and never creates it', async () => {
    const env = await appliedEnv()
    env.sa.writeKeepingApplied(() => env.scroller.setScrollTop(750))
    assert.equal(env.s.scrollTop, 750)
    assert.equal(env.sa.scrolledSinceApply(), false, 'not a user scroll')
    // The same write without it counts as scrolled.
    env.scroller.setScrollTop(800)
    assert.equal(env.sa.scrolledSinceApply(), true)
    // Already scrolled: the write does not reset it.
    env.sa.writeKeepingApplied(() => env.scroller.setScrollTop(700))
    assert.equal(env.sa.scrolledSinceApply(), true)
    // No scroller: the write still runs.
    const detached = setup({ attach: false })
    let ran = false
    detached.sa.writeKeepingApplied(() => { ran = true })
    assert.equal(ran, true)
})

test('late measurements above a pinned send keep its row aligned after scrollTop rounding', async () => {
    const env = await appliedEnv()
    env.s.positions = layout([[1, 1000.375], [-2001, 100]])
    await nextTick()
    env.s.positions = layout([[1, 1305.375], [-2001, 100]])
    env.s.total = 1405.375
    await nextTick()
    assert.ok(Math.abs(env.s.scrollTop - 1105.375) <= 0.5)
    assert.equal(env.sa.scrolledSinceApply(), false)
    userScroll(env, 710)
    env.s.positions = layout([[1, 1450], [-2001, 100]])
    await nextTick()
    assert.equal(env.s.scrollTop, 710)
})

test('confirmation during an unsuccessful jump to the optimistic row still places the confirmed row', async () => {
    const env = setup({ anchor: anchorAt(-2001), scroller: { total: 1100, positions: layout([[1, 1000], [-2001, 100]]) } })
    env.scroller.scrollToKey = async () => {
        env.store.localState.sendAnchors[SID] = { ...env.sa.anchor.value, rowLineNum: 12 }
        env.s.positions = layout([[1, 1000], [12, 100]])
        return false
    }
    assert.equal(await env.sa.apply(), true)
    assert.equal(env.s.scrollTop, 800)
})

test('a new send can take over while the preceding placement settles', async () => {
    const env = setup({ anchor: anchorAt(-2001), scroller: { total: 1300, positions: layout([[1, 1000], [-2001, 100], [-2002, 200]]) } })
    const pending = new Map()
    env.scroller.scrollToKey = key => new Promise(resolve => pending.set(key, resolve))
    const first = env.sa.apply()
    await nextTick()
    env.store.localState.sendAnchors[SID] = anchorAt(-2002, { seq: 2 })
    assert.equal(env.sa.isApplying(), false, 'the previous placement cannot block this send')
    const second = env.sa.apply()
    await nextTick()
    pending.get(-2001)(false)
    assert.equal(await first, 'missing')
    assert.equal(env.sa.isApplying(), true)
    pending.get(-2002)(true)
    assert.equal(await second, true)
    assert.equal(env.s.scrollTop, 1000)
})
