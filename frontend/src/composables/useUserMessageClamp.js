import { computed, nextTick, reactive } from 'vue'
import { SYNTHETIC_ITEM } from '../constants.js'
import { anchoredClampPx } from '../utils/sendAnchorGeometry.js'
import { getUserMessageClampScrollTop } from '../utils/userMessageClamp.js'

/** Expansion state belongs to the list so virtual rows can unmount safely. */
export function useUserMessageClamp({ enabled, scrollerRef, sendAnchor, onItemResized, readingRow }) {
    const expandedKeys = reactive(new Set())
    let toggleRevision = 0

    const budget = computed(previous => {
        if (!enabled.value) return null
        const height = scrollerRef.value?.observedClientHeight
        if (!(height > 0)) return previous ?? null
        return anchoredClampPx(sendAnchor.getPlacementViewport()?.height ?? height)
    })

    function budgetFor(item) {
        if (!enabled.value || item.kind !== 'user_message' || item.syntheticKind === SYNTHETIC_ITEM.FAILED_USER_MESSAGE.kind) return null
        const held = readingRow?.value
        return held && held.key === item.lineNum ? anchoredClampPx(held.clientHeight) : budget.value
    }

    function isExpanded(lineNum) {
        return enabled.value && expandedKeys.has(lineNum)
    }

    function expandForSearch(lineNum) {
        if (enabled.value) expandedKeys.add(lineNum)
    }

    function follow(from, to) {
        if (expandedKeys.delete(from) && to != null) expandedKeys.add(to)
    }

    async function toggle(lineNum, { bubble, body, getRetainedRange }) {
        const scroller = scrollerRef.value
        const container = scroller?.$el
        if (!enabled.value || !container || !container.contains(body)) return

        // The toggle preserves the reader's position even when activated by keyboard.
        sendAnchor.releasePlacement()
        const revision = ++toggleRevision
        let scrollRevision = scroller.getScrollRevision()
        const viewportTop = () => container.getBoundingClientRect().top + container.clientTop
        const previousViewportTop = viewportTop()
        const previousBodyTop = body.getBoundingClientRect().top - previousViewportTop
        const previousBubbleBottom = bubble.getBoundingClientRect().bottom - previousViewportTop
        const row = bubble.closest('.virtual-scroller-item')
        const nextRow = row?.nextElementSibling
        const followingRow = nextRow?.matches('.virtual-scroller-item') ? nextRow : null
        const previousFollowingTop = followingRow ? followingRow.getBoundingClientRect().top - previousViewportTop : null
        const keepFollowingRow = previousFollowingTop !== null && previousFollowingTop < container.clientHeight
        scroller.holdScrollPosition()
        const closing = expandedKeys.delete(lineNum)
        if (!closing) expandedKeys.add(lineNum)

        const isCurrent = () => revision === toggleRevision && scroller === scrollerRef.value
            && enabled.value && !scroller.suspended
            && scrollRevision === scroller.getScrollRevision()
        await nextTick()
        if (!isCurrent() || !container.contains(body)) return

        function restore() {
            const { scrollTop, scrollHeight, clientHeight } = scroller.getScrollState()
            const documentOffset = scrollTop - viewportTop()
            const { end, lineTop } = closing ? getRetainedRange() : { end: Infinity, lineTop: 0 }
            const target = getUserMessageClampScrollTop({
                previousBodyTop,
                previousBubbleBottom,
                bodyTop: body.getBoundingClientRect().top + documentOffset,
                bubbleBottom: bubble.getBoundingClientRect().bottom + documentOffset,
                retainedEnd: end,
                retainedLineTop: lineTop,
                previousFollowingTop,
                followingTop: keepFollowingRow && container.contains(followingRow)
                    ? followingRow.getBoundingClientRect().top + documentOffset : null,
            })
            if (row) scroller.seedItemHeight(lineNum, row.getBoundingClientRect().height)
            const reachable = Math.max(0, Math.min(target, scrollHeight - clientHeight))
            if (Math.abs(scrollTop - reachable) > 0.5) {
                sendAnchor.writeKeepingApplied(() => scroller.setScrollTop(reachable))
            }
        }

        // Move the virtual window before the height update can unload the
        // closed row. Then account for the new window and tail before paint.
        restore()
        scrollRevision = scroller.getScrollRevision()
        await nextTick()
        if (isCurrent() && container.contains(body)) restore()
        onItemResized()
    }

    return { budgetFor, isExpanded, expandForSearch, follow, toggle }
}
