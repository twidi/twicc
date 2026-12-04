// Pure geometry of the send anchor (docs/plans/2026-12-04-anchor-sent-message-design.md §B3-§B5).
// The `useSendAnchor` composable feeds these functions with DOM values (see each function).

/**
 * Smallest empty space after the content that keeps both kept positions reachable:
 * the anchored position (`anchorTop`, while an anchor is live) and the resting
 * position (`restingTop`, the position the user sits at). `null` means "nothing to keep".
 * @param {{ contentHeight: number, viewportHeight: number, anchorTop: number|null, restingTop: number|null }} geometry
 * @returns {number}
 */
export function computeTailSpace({ contentHeight, viewportHeight, anchorTop, restingTop }) {
    const top = Math.max(anchorTop ?? -Infinity, restingTop ?? -Infinity)
    if (top === -Infinity) return 0
    return Math.max(0, top + viewportHeight - contentHeight)
}

/**
 * Maximum height of the anchored message: half of the visible height when the anchor
 * applies (the one-line minimum is applied in CSS).
 * @param {number} viewportHeight - The DOM clientHeight of the scroller.
 * @returns {number}
 */
export function anchoredClampPx(viewportHeight) {
    return Math.floor(viewportHeight / 2)
}

/**
 * Tell a browser clamp from any other scroll event. The browser clamps `scrollTop` at
 * layout when the content shrinks or the viewport grows; the ResizeObserver then grows
 * the tail in the same Vue flush, and only then is the scroll event dispatched.
 * All inputs are DOM values; the `previousTop` / `last*` values are those seen at the
 * previous scroll event.
 * @returns {'rest'|'clamp'}
 */
export function classifyScroll({ previousTop, top, currentMax, revisionChanged, compensated, totalHeight, lastTotal,
    clientHeight, lastClientHeight, tailHeight, lastTail }) {
    // Not a user or explicit scroll, nor the scroller's own height compensation.
    if (revisionChanged || compensated) return 'rest'
    // The view went up.
    if (!(top < previousTop - 0.5)) return 'rest'
    // The geometry shrank since the previous event (without it, every event of a
    // continuous upward scroll would look like a clamp).
    if (!(totalHeight < lastTotal - 0.5 || clientHeight > lastClientHeight + 0.5)) return 'rest'
    // `top` sits at the transient max the browser had before the tail grew again.
    if (!(top <= currentMax - (tailHeight - lastTail) + 1)) return 'rest'
    // The previous position is reachable again.
    if (!(previousTop <= currentMax + 1)) return 'rest'
    return 'clamp'
}

/**
 * Keep the anchored row at its screen offset after a rows change, on its new key.
 * `anchorKeyBefore` is only used by the caller to measure `anchorOffset`.
 * @returns {{ action: 'top', top: number } | { action: 'none' }}
 */
export function planAnchoredRowRestore({ anchorKeyBefore, anchorOffset, rowLineNum, positions }) {
    // From the end: the anchored row is recent.
    const row = positions?.findLast(position => position.key === rowLineNum)
    if (!row) return { action: 'none' }
    return { action: 'top', top: row.top - anchorOffset }
}
