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
import { classifyScroll, contentBelowReadingPosition, planAnchoredRowRestore } from '../utils/sendAnchorGeometry.js'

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
 * @param {Object} options.store - The data store (localState.sendAnchors).
 */
export function useSendAnchor({ sessionId, enabled, scrollerRef, store }) {
    const anchor = computed(() => (enabled.value && store.localState.sendAnchors?.[sessionId.value]) || null)

    // The position the user sits at, kept reachable by the tail (null: nothing to keep).
    const restingTop = ref(null)

    let appliedSeq = null
    let applyingSeq = null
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

    // CSS sizes the tail against the live scrollport during layout, including
    // the frame when the keyboard closes and before ResizeObserver can run.
    const tailContentBelow = computed(() => {
        if (!enabled.value) return null
        const scroller = scrollerRef.value
        if (!scroller) return null
        return contentBelowReadingPosition({ contentHeight: scroller.totalHeight,
            anchorTop: rowTopOf(scroller.positions, anchor.value?.rowLineNum), restingTop: restingTop.value })
    })
    const tailHeight = computed(previous => {
        const below = tailContentBelow.value
        if (below === null) return 0
        const scroller = scrollerRef.value
        void scroller.viewportHeight
        const clientHeight = scroller.getScrollState().clientHeight
        // Hidden: no measure. Keep the tail, so the position restored on resume stays reachable.
        if (scroller.suspended || clientHeight === 0) return previous ?? 0
        return Math.max(0, clientHeight - below)
    })

    function scrolledSinceApply() {
        return scrollerRef.value?.getScrollRevision() !== appliedRevision
    }

    function isApplied() {
        return anchor.value !== null && appliedSeq === anchor.value.seq
    }

    function isApplying() {
        return applyingSeq !== null && applyingSeq === anchor.value?.seq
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
        applyingSeq = current.seq
        try {
            await nextTick()
            // The store may have followed the anchor (bubble -> real line) meanwhile, or ended it.
            if (anchor.value?.seq !== current.seq) return 'missing'
            const userRevision = scroller.getUserScrollRevision()
            const key = anchor.value.rowLineNum
            await scroller.scrollToKey(key, { align: 'start', isCurrent: () =>
                anchor.value?.seq === current.seq && anchor.value.rowLineNum === key
                && scroller.getUserScrollRevision() === userRevision })
            // A jump can end early when confirmation replaces its optimistic key.
            // Test the current rendered row to decide whether the send still exists.
            await nextTick()
            if (anchor.value?.seq !== current.seq) return 'missing'
            if (isHidden(scrollerRef.value)) {
                appliedSeq = null
                return 'hidden'
            }
            const rowTop = rowTopOf(scroller.positions, anchor.value.rowLineNum)
            if (rowTop === null) return 'missing'
            if (scroller.getUserScrollRevision() !== userRevision) {
                // The user scrolled during the settle: never undo it. The anchor stays applied,
                // the view counts as scrolled since apply, and onScroll keeps restingTop.
                appliedRevision = null
                return true
            }
            // scrollToKey succeeds as soon as the row is visible: write the exact top once.
            scroller.setScrollTop(rowTop)
            restingTop.value = rowTop
            // Unconditional: apply defines the anchored position.
            appliedRevision = scroller.getScrollRevision()
            recordSeen(scroller, scroller.getScrollState())
            return true
        } finally {
            if (applyingSeq === current.seq) applyingSeq = null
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
        if (anchor.value && (isApplying() || !isApplied())) return null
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
        if (current && !scrolledSinceApply() && current.preservePosition && snapshot.anchorOffset !== null) {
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
        const current = anchor.value
        const anchorTop = rowTopOf(scroller.positions, current?.rowLineNum)
        const revision = scroller.getScrollRevision()
        // A viewport increase can clamp the scroll before VirtualScroller corrects
        // for older rows changing height. Keep the sent row itself as the target.
        const keepAnchor = current?.preservePosition && isApplied() && !isApplying() && !scrolledSinceApply()
            && lastClientHeight !== null && clientHeight > lastClientHeight + 0.5
            && anchorTop !== null && Math.abs(anchorTop - top) > 0.5
        const kind = previousTop === null ? 'rest' : classifyScroll({
            previousTop, top, currentMax,
            revisionChanged: revision !== lastRevision,
            compensated: scroller.anchorCorrectionSeq !== lastCorrectionSeq,
            totalHeight, lastTotal, clientHeight, lastClientHeight, tailHeight: tail, lastTail,
        })
        if (keepAnchor || kind === 'clamp') {
            // Keep restingTop until the tail makes the position reachable again.
            const previousPosition = previousTop
            nextTick(() => {
                if (!enabled.value || scrollerRef.value !== scroller || isHidden(scroller)
                    || scroller.getScrollRevision() !== revision || anchor.value?.seq !== current?.seq) return
                const target = keepAnchor
                    ? rowTopOf(scroller.positions, anchor.value?.rowLineNum)
                    : previousPosition
                if (target !== null) writeKeepingApplied(scroller, () => scroller.setScrollTop(target))
            })
        } else {
            // The resting position never goes past what is already kept: the anchored position
            // (while live), the end of the content, or the resting position the tail already
            // keeps (after a content shrink it legitimately exceeds the content end). Past it,
            // the user is in the tail's over-allocation (bottom padding, sentinel): recording
            // `top` there would grow the tail, move the DOM max down by up to that padding, and
            // repeat at every scroll event towards the bottom (an endless empty space).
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

    // The browser can round scrollTop just inside the preceding row. When that
    // row resizes, the virtual scroller preserves it as the first visible row.
    // While the send still owns the position, keep the sent row itself at the top.
    watch(() => anchor.value?.preservePosition
        ? rowTopOf(scrollerRef.value?.positions, anchor.value.rowLineNum)
        : null, top => {
        const scroller = scrollerRef.value
        if (top === null || isHidden(scroller) || isApplying() || !isApplied() || scrolledSinceApply()) return
        if (Math.abs(scroller.getScrollState().scrollTop - top) > 0.5) {
            writeKeepingApplied(scroller, () => scroller.setScrollTop(top))
        }
    }, { flush: 'post' })

    return {
        anchor,
        tailHeight,
        tailContentBelow,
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
