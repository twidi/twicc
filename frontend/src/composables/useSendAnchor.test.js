// Run with: node --test src/composables/useSendAnchor.test.js (from the frontend dir)
// Send anchor (docs/plans/2026-12-04-anchor-sent-message-design.md §B3-§B5): the composable in an
// effect scope, with a fake scroller exposing PLAIN values (like VirtualScroller through Vue's
// expose proxy) over reactive test-controlled variables, and a fake store.
import test from 'node:test'
import assert from 'node:assert/strict'
import { effectScope, nextTick, reactive, ref, shallowRef } from 'vue'

import { useSendAnchor } from './useSendAnchor.js'

const SID = 's1'
const anchorAt = (rowLineNum, extra = {}) => ({ seq: 1, rowLineNum, requestId: 'r1', clamp: true, clampPx: null,
    expanded: false, ...extra })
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
            log.push(['scrollToKey', key, options])
            const row = s.positions.find(position => position.key === key)
            if (!row) return false
            s.revision++
            // Merely visible, not exactly at the top (like the real scrollToKey's success test).
            s.scrollTop = clampTop(row.top - 40)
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
        freezeSendAnchorClamp(sessionId, clampPx) {
            log.push(['freeze', sessionId, clampPx])
            const current = this.localState.sendAnchors?.[sessionId]
            if (!current || current.clampPx !== null) return
            this.localState.sendAnchors[sessionId] = { ...current, clampPx }
        },
        growSendAnchorClamp(sessionId, clampPx) {
            log.push(['grow', sessionId, clampPx])
            const current = this.localState.sendAnchors?.[sessionId]
            if (!current || (current.clampPx !== null && clampPx <= current.clampPx)) return
            this.localState.sendAnchors[sessionId] = { ...current, clampPx }
        },
        expandSendAnchorClamp(sessionId) {
            const current = this.localState.sendAnchors?.[sessionId]
            if (!current || current.expanded) return
            this.localState.sendAnchors[sessionId] = { ...current, expanded: true }
        },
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

test('clampFor returns the frozen height only for the anchored row', () => {
    const { sa } = setup({ anchor: anchorAt(-2001, { clampPx: 300 }) })
    assert.equal(sa.clampFor(-2001), 300)
    assert.equal(sa.clampFor(5), null)
})

test('clampFor is null once expanded, for a failed-bubble anchor, or when disabled', async () => {
    const env = setup({ anchor: anchorAt(-2001, { clampPx: 300 }) })
    env.store.expandSendAnchorClamp(SID)
    assert.equal(env.sa.clampFor(-2001), null)
    const failed = setup({ anchor: anchorAt(-3001, { clampPx: 300, clamp: false }) })
    assert.equal(failed.sa.clampFor(-3001), null)
    const disabled = setup({ enabled: false, anchor: anchorAt(-2001, { clampPx: 300 }) })
    assert.equal(disabled.sa.clampFor(-2001), null)
    assert.equal(disabled.sa.anchor.value, null)
})

test('apply freezes the clamp before scrolling, then writes the exact top', async () => {
    const env = await appliedEnv()
    assert.deepEqual(env.log, [['freeze', SID, 300], ['scrollToKey', -2001, { align: 'start' }], ['setScrollTop', 1000]])
    assert.equal(env.s.scrollTop, 1000)
    assert.equal(env.store.localState.sendAnchors[SID].clampPx, 300)
    assert.equal(env.sa.tailHeight.value, 500) // 1000 + 600 - 1100
    assert.equal(env.sa.isApplied(), true)
    assert.equal(env.sa.scrolledSinceApply(), false)
})

// The visible height changes (mobile keyboard): both the reactive and the DOM values move.
async function resizeViewport(env, height) {
    env.s.viewportHeight = height
    env.s.clientHeight = height
    await nextTick()
}
const grows = env => env.log.filter(entry => entry[0] === 'grow')

test('the clamp grows with the visible height after apply, and never shrinks', async () => {
    const env = await appliedEnv()
    assert.equal(env.store.localState.sendAnchors[SID].clampPx, 300)
    await resizeViewport(env, 900)
    assert.deepEqual(grows(env), [['grow', SID, 450]])
    assert.equal(env.sa.clampFor(-2001), 450)
    await resizeViewport(env, 400)
    assert.equal(env.sa.clampFor(-2001), 450, 'the keyboard re-opening does not shrink it')
})

test('the clamp does not grow before apply, once expanded, without a clamp, when hidden or disabled', async () => {
    const before = setup({ anchor: anchorAt(-2001), scroller: { total: 1100, positions: layout([[1, 1000], [-2001, 100]]) } })
    await resizeViewport(before, 900)
    assert.deepEqual(grows(before), [])

    const expanded = await appliedEnv()
    expanded.store.expandSendAnchorClamp(SID)
    await resizeViewport(expanded, 900)
    assert.deepEqual(grows(expanded), [])

    const failed = await appliedEnv()
    failed.store.localState.sendAnchors[SID] = { ...failed.store.localState.sendAnchors[SID], clamp: false }
    await resizeViewport(failed, 900)
    assert.deepEqual(grows(failed), [])

    const hidden = await appliedEnv()
    hidden.s.suspended = true
    await resizeViewport(hidden, 900)
    assert.deepEqual(grows(hidden), [])

    const disabled = await appliedEnv()
    disabled.enabledRef.value = false
    await nextTick()
    await resizeViewport(disabled, 900)
    assert.deepEqual(grows(disabled), [])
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
    assert.equal(snapshot.anchorOffset, null)
    assert.equal(snapshot.eventSnapshot.atBottom, false) // follow: false
    assert.deepEqual(snapshot.eventSnapshot.anchor, { key: 2, index: 1, offset: 100 })
    const hidden = setup({ scroller: { positions: layout([[1, 500]]), clientHeight: 0 } })
    assert.equal(hidden.sa.captureRows(rowsOf(hidden.s.positions)), null)
})

test('restoreRows keeps the anchored row offset when not scrolled, on the followed key', async () => {
    const env = await appliedEnv()
    await nextTick()
    // The store follows the anchor (bubble -> real line 12) in the action that changes the rows.
    env.store.localState.sendAnchors[SID] = { ...env.store.localState.sendAnchors[SID], rowLineNum: 12 }
    const snapshot = env.sa.captureRows(rowsOf(env.s.positions))
    assert.equal(snapshot.anchorOffset, 0) // measured on the rendered key -2001
    env.s.positions = layout([[1, 1000], [11, 200], [12, 100]]) // a merged line landed higher
    env.s.total = 1300
    await nextTick()
    env.log.length = 0
    env.sa.restoreRows(snapshot, rowsOf(env.s.positions))
    assert.deepEqual(env.log, [['setScrollTop', 1200]])
    assert.equal(env.s.scrollTop, 1200)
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
    const env = setup({ anchor: anchorAt(-2001), scroller: { total: 1300,
        positions: layout([[1, 1000], [-2001, 100], [7, 200]]) } })
    await env.sa.apply()
    await nextTick()
    env.store.localState.sendAnchors[SID] = { ...env.store.localState.sendAnchors[SID], rowLineNum: -3001, clamp: false }
    const snapshot = env.sa.captureRows(rowsOf(env.s.positions))
    env.s.positions = layout([[1, 1000], [7, 200], [-3001, 100]])
    await nextTick()
    env.log.length = 0
    env.sa.restoreRows(snapshot, rowsOf(env.s.positions))
    // No jump to the failed bubble (1200): the first visible rows stay in place.
    assert.deepEqual(env.log, [['scrollToAnchor', { key: 7, index: 1, offset: -100 }]])
    assert.equal(env.s.scrollTop, 900)
})

test('restoreRows keeps the first visible rows when the anchored row vanished', async () => {
    const env = setup({ anchor: anchorAt(-2001), scroller: { total: 1300,
        positions: layout([[1, 1000], [-2001, 100], [7, 200]]) } })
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
    assert.deepEqual(env.log, [['scrollToAnchor', { key: 7, index: 1, offset: -100 }]])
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
    assert.equal(env.sa.tailHeight.value, 500)
    userScroll(env, env.domMax()) // "Bottom": 1020, one bottom padding below the anchored position
    assert.equal(env.s.scrollTop, 1020)
    assert.equal(env.sa.tailHeight.value, 500)
    env.store.endSendAnchor(SID)
    assert.equal(env.sa.tailHeight.value, 500) // restingTop stayed 1000, not 1020
})

test('repeated scrolls to the bottom keep the tail constant', async () => {
    const env = await appliedEnv({ pad: 20 })
    await nextTick()
    for (let i = 0; i < 5; i++) {
        userScroll(env, env.domMax())
        assert.equal(env.sa.tailHeight.value, 500)
        env.sa.onScroll() // a scroll event without a new revision, at the same place
        assert.equal(env.sa.tailHeight.value, 500)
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

test('apply writes the exact top of the row the anchor followed to during the settle', async () => {
    const env = settleEnv(env => {
        env.store.localState.sendAnchors[SID] = { ...env.store.localState.sendAnchors[SID], rowLineNum: 12 }
        env.s.positions = layout([[1, 1000], [11, 100], [12, 100]])
        env.s.total = 1200
    })
    assert.equal(await env.sa.apply(), true)
    assert.deepEqual(env.log.at(-1), ['setScrollTop', 1100])
    assert.equal(env.s.scrollTop, 1100)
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
    // A visible scroller that cannot reach the row still reports it missing.
    const missing = setup({ anchor: anchorAt(-2001), scroller: { total: 1100, positions: layout([[1, 1000], [-2001, 100]]) } })
    missing.scroller.scrollToKey = async () => false
    assert.equal(await missing.sa.apply(), 'missing')
})

test('writeKeepingApplied: a list write keeps the applied state, and never creates it', async () => {
    const env = await appliedEnv()
    env.sa.writeKeepingApplied(() => env.scroller.setScrollTop(900))
    assert.equal(env.s.scrollTop, 900)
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
