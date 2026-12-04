/**
 * Send anchor (docs/plans/2026-12-04-anchor-sent-message-design.md §B3-§B5): keeps a sent
 * message at the top of the chat view without any automatic scrolling.
 *
 * - `tailHeight`: the empty space after the content that keeps the anchored position and
 *   the resting position (where the user sits) reachable.
 * - `apply()`: places the anchored row at the top of the view, once per anchor.
 * - `captureRows()` / `restoreRows()`: keep the view in place across a rows change.
 * - `onScroll()`: undoes a browser clamp (content shrink, viewport growth) and records the
 *   resting position.
 * - a watch on the list height updates the anchored message's clamp.
 * - `writeKeepingApplied(write)`: runs a programmatic scroll write of the list without
 *   counting it as a user scroll since the apply.
 *
 * Values exposed by VirtualScroller arrive unwrapped through Vue's expose proxy: read
 * `scrollerRef.value?.totalHeight` (etc.) as plain values, never `.value` on them. The
 * geometry uses DOM values (`getScrollState()`); the scroller's reactive `totalHeight`,
 * `viewportHeight` and `positions` are the reactive triggers.
 */
import { computed, nextTick, ref, watch } from 'vue'

import { captureEventScroll, planEventScrollRestore } from '../utils/chatEvents/scroll.js'
import { anchoredClampPx, classifyScroll, computeTailSpace, planAnchoredRowRestore } from '../utils/sendAnchorGeometry.js'

/** Top of the row `key` in `positions`, or null. Searches from the end: the anchored row is recent. */
function rowTopOf(positions, key) {
    if (!positions || key === null || key === undefined) return null
    for (let index = positions.length - 1; index >= 0; index -= 1) {
        if (positions[index].key === key) return positions[index].top
    }
    return null
}

/** The scroller cannot measure anything: KeepAlive detach, hidden tab, not mounted. */
function isHidden(scroller) {
    return !scroller || scroller.suspended || scroller.getScrollState().clientHeight === 0
}

/**
 * @param {Object} options
 * @param {import('vue').Ref<string>} options.sessionId
 * @param {import('vue').Ref<boolean>} options.enabled - The anchorSentMessage setting.
 * @param {import('vue').Ref<Object|null>} options.scrollerRef - The VirtualScroller instance.
 * @param {Object} options.store - The data store (localState.sendAnchors, setSendAnchorClamp).
 */
export function useSendAnchor({ sessionId, enabled, scrollerRef, store }) {
    const anchor = computed(() => (enabled.value && store.localState.sendAnchors?.[sessionId.value]) || null)

    // The position the user sits at, kept reachable by the tail (null: nothing to keep).
    const restingTop = ref(null)

    let appliedSeq = null
    let applying = false
    // Revision at the anchored position (input of scrolledSinceApply).
    let appliedRevision = null
    // Values seen at the previous scroll event (inputs of classifyScroll).
    let lastRevision = null
    let previousTop = null
    let lastTotal = null
    let lastClientHeight = null
    let lastTail = null
    let lastCorrectionSeq = null
    // The anchored row key as of the last render: the store follows the anchor inside the
    // action that changes the rows, before the rows watcher captures the old layout.
    let renderedAnchorKey = null

    const tailHeight = computed(previous => {
        if (!enabled.value) return 0
        const scroller = scrollerRef.value
        if (!scroller) return 0
        // Reactive triggers; the geometry itself uses the DOM clientHeight (its unit is stable).
        const totalHeight = scroller.totalHeight
        void scroller.viewportHeight
        const positions = scroller.positions
        const clientHeight = scroller.getScrollState().clientHeight
        // Hidden: no measure. Keep the tail, so the position restored on resume stays reachable.
        if (scroller.suspended || clientHeight === 0) return previous ?? 0
        const current = anchor.value
        const anchorTop = current ? rowTopOf(positions, current.rowLineNum) : null
        return computeTailSpace({ contentHeight: totalHeight, viewportHeight: clientHeight, anchorTop,
            restingTop: restingTop.value })
    })

    function clampFor(lineNum) {
        const current = anchor.value
        if (!current || !current.clamp || current.expanded || lineNum !== current.rowLineNum) return null
        return current.clampPx ?? null
    }

    function scrolledSinceApply() {
        return scrollerRef.value?.getScrollRevision() !== appliedRevision
    }

    function isApplied() {
        return anchor.value !== null && appliedSeq === anchor.value.seq
    }

    function isApplying() {
        return applying
    }

    /**
     * A write keeps the "not scrolled since apply" state, never creates it. Exposed as
     * `writeKeepingApplied(write)` for the list's own position restores (streaming swap).
     */
    function writeKeepingApplied(scroller, write) {
        const kept = !scrolledSinceApply()
        write()
        if (kept) appliedRevision = scroller.getScrollRevision()
    }

    function recordSeen(scroller, state) {
        lastRevision = scroller.getScrollRevision()
        lastCorrectionSeq = scroller.anchorCorrectionSeq
        previousTop = state.scrollTop
        lastTotal = scroller.totalHeight
        lastClientHeight = state.clientHeight
        lastTail = tailHeight.value
    }

    /** @returns {Promise<true|'missing'|'hidden'>} */
    async function apply() {
        const current = anchor.value
        if (!current) return 'missing'
        const scroller = scrollerRef.value
        if (isHidden(scroller)) return 'hidden'
        appliedSeq = current.seq
        applying = true
        try {
            // The clamp shapes the row height: set it before the scroll.
            store.setSendAnchorClamp(sessionId.value, anchoredClampPx(scroller.getScrollState().clientHeight))
            await nextTick()
            // The store may have followed the anchor (bubble -> real line) meanwhile, or ended it.
            if (anchor.value?.seq !== current.seq) return 'missing'
            const userRevision = scroller.getUserScrollRevision()
            if (!await scroller.scrollToKey(anchor.value.rowLineNum, { align: 'start' })) {
                // Hidden during the settle (tab hide, KeepAlive deactivation): the row is not
                // missing, the anchor stays live and not applied, so the next placement re-applies.
                if (isHidden(scrollerRef.value)) {
                    appliedSeq = null
                    return 'hidden'
                }
                return 'missing'
            }
            if (anchor.value?.seq !== current.seq) return 'missing'
            if (scroller.getUserScrollRevision() !== userRevision) {
                // The user scrolled during the settle: never undo it. The anchor stays applied,
                // the view counts as scrolled since apply, and onScroll keeps restingTop.
                appliedRevision = null
                return true
            }
            // scrollToKey succeeds as soon as the row is visible: write the exact top once.
            const rowTop = rowTopOf(scroller.positions, anchor.value.rowLineNum)
            if (rowTop === null) return 'missing'
            scroller.setScrollTop(rowTop)
            restingTop.value = rowTop
            // Unconditional: apply defines the anchored position.
            appliedRevision = scroller.getScrollRevision()
            recordSeen(scroller, scroller.getScrollState())
            return true
        } finally {
            applying = false
        }
    }

    /**
     * Snapshot taken BEFORE a rows change (`rows`: the display rows before the change).
     * @returns {{ anchorOffset: number|null, eventSnapshot: Object|null }|null}
     */
    function captureRows(rows) {
        if (!enabled.value) return null
        const scroller = scrollerRef.value
        if (isHidden(scroller)) return null
        if (anchor.value && (applying || !isApplied())) return null
        const anchorTop = rowTopOf(scroller.positions, renderedAnchorKey)
        return {
            anchorOffset: anchorTop === null ? null : anchorTop - scroller.getScrollState().scrollTop,
            eventSnapshot: captureEventScroll({ scroller, rows, intent: 0, follow: false }),
        }
    }

    /**
     * Restore after a rows change. Call it once the change is rendered (after nextTick);
     * `rows`: the display rows after the change.
     */
    function restoreRows(snapshot, rows) {
        if (!snapshot || !enabled.value) return
        const scroller = scrollerRef.value
        if (isHidden(scroller)) return
        const current = anchor.value
        if (current && !scrolledSinceApply() && current.clamp !== false && snapshot.anchorOffset !== null) {
            const plan = planAnchoredRowRestore({ anchorKeyBefore: renderedAnchorKey, anchorOffset: snapshot.anchorOffset,
                rowLineNum: current.rowLineNum, positions: scroller.positions })
            if (plan.action === 'top') {
                if (Math.abs(plan.top - scroller.getScrollState().scrollTop) > 0.5) {
                    writeKeepingApplied(scroller, () => scroller.setScrollTop(plan.top))
                }
                return
            }
        }
        // Keep the first visible rows ('bottom' cannot happen: captured with follow: false).
        const plan = planEventScrollRestore({ snapshot: snapshot.eventSnapshot, rows, positions: scroller.positions,
            intent: 0, revision: scroller.getScrollRevision() })
        if (plan.action === 'anchor') writeKeepingApplied(scroller, () => scroller.scrollToAnchor(plan.anchor))
    }

    function onScroll() {
        if (!enabled.value) return
        const scroller = scrollerRef.value
        if (isHidden(scroller)) return
        const state = scroller.getScrollState()
        const top = state.scrollTop
        const clientHeight = state.clientHeight
        const currentMax = state.scrollHeight - clientHeight
        const totalHeight = scroller.totalHeight
        const tail = tailHeight.value
        const kind = previousTop === null ? 'rest' : classifyScroll({
            previousTop, top, currentMax,
            revisionChanged: scroller.getScrollRevision() !== lastRevision,
            compensated: scroller.anchorCorrectionSeq !== lastCorrectionSeq,
            totalHeight, lastTotal, clientHeight, lastClientHeight, tailHeight: tail, lastTail,
        })
        if (kind === 'clamp') {
            // restingTop stays: the tail already keeps previousTop reachable.
            const target = previousTop
            nextTick(() => {
                const current = scrollerRef.value
                if (!enabled.value || current !== scroller || isHidden(current)) return
                writeKeepingApplied(current, () => current.setScrollTop(target))
            })
        } else {
            // The resting position never goes past what is already kept: the anchored position
            // (while live), the end of the content, or the resting position the tail already
            // keeps (after a content shrink it legitimately exceeds the content end). Past it,
            // the user is in the tail's over-allocation (bottom padding, sentinel): recording
            // `top` there would grow the tail, move the DOM max down by up to that padding, and
            // repeat at every scroll event towards the bottom (an endless empty space).
            const anchorTop = anchor.value ? rowTopOf(scroller.positions, anchor.value.rowLineNum) : null
            const ceiling = Math.max(anchorTop ?? -Infinity, totalHeight - clientHeight, restingTop.value ?? -Infinity)
            restingTop.value = Math.min(top, ceiling)
        }
        recordSeen(scroller, state)
    }

    function onResume() {
        if (!enabled.value || restingTop.value !== null) return
        // The reactive scrollTop is the position the resume intends; the DOM value is often
        // clamped right after a reattach.
        const top = scrollerRef.value?.scrollTop
        if (Number.isFinite(top)) restingTop.value = top
    }

    watch(enabled, on => {
        const top = scrollerRef.value?.scrollTop
        restingTop.value = on && Number.isFinite(top) ? top : null
        // A new scroll-event baseline: values seen while disabled are stale.
        previousTop = null
    }, { immediate: true })

    watch(() => anchor.value?.rowLineNum ?? null, key => { renderedAnchorKey = key }, { flush: 'post', immediate: true })

    // Follow the current list height as the composer or mobile keyboard changes size.
    // The ResizeObserver value is stable across scrolls, unlike viewportHeight.
    watch([() => scrollerRef.value?.observedClientHeight, () => scrollerRef.value?.suspended], () => {
        const current = anchor.value
        if (!current || !isApplied() || !current.clamp || current.expanded) return
        const scroller = scrollerRef.value
        if (!scroller || scroller.suspended) return
        const { clientHeight } = scroller.getScrollState()
        if (clientHeight > 0) store.setSendAnchorClamp(sessionId.value, anchoredClampPx(clientHeight))
    })

    return {
        anchor,
        tailHeight,
        clampFor,
        apply,
        captureRows,
        restoreRows,
        onScroll,
        onResume,
        scrolledSinceApply,
        isApplied,
        isApplying,
        writeKeepingApplied: write => {
            const scroller = scrollerRef.value
            if (scroller) writeKeepingApplied(scroller, write)
            else write()
        },
    }
}
