/**
 * Keep the old text offset, or move to the last readable line if closing
 * hides the old position. The previous offsets are viewport-relative, while
 * bodyTop and bubbleBottom are scroll coordinates after layout.
 */
export function getUserMessageClampScrollTop({
    previousBodyTop, previousBubbleBottom, bodyTop, bubbleBottom, retainedEnd, retainedLineTop,
    previousFollowingTop, followingTop,
}) {
    if (previousBubbleBottom <= 0) return bubbleBottom - previousBubbleBottom
    if (previousBodyTop + retainedEnd <= 0) {
        return followingTop == null ? bodyTop + retainedLineTop : followingTop - previousFollowingTop
    }
    return bodyTop - previousBodyTop
}
