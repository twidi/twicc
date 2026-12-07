// Lock scroll containers during a touch drag.
//
// A browser can keep panning under the finger even when the page cancels every
// touch move. Firefox for Android does so once its own long press fired
// (500 ms): from then on, the touch block counts as "not prevented" and the
// page follows the finger. A locked container hides its overflow (the browser
// has nothing left to pan) and undoes any scroll that still lands. The drag can
// still scroll it on purpose through `scrollBy` (auto-scroll near the edges):
// hidden overflow keeps programmatic scrolling.

/**
 * @param {Iterable<HTMLElement>} elements - Scroll containers. The page is `document.scrollingElement`.
 * @returns {{
 *     keep: () => void,
 *     scrollBy: (element: HTMLElement, dx: number, dy: number) => boolean,
 *     release: () => void,
 * }}
 */
export function lockScroll(elements) {
    const entries = new Map()

    function restore(entry) {
        const { element } = entry
        if (element.scrollTop !== entry.top) element.scrollTop = entry.top
        if (entry.left !== undefined && element.scrollLeft !== entry.left) element.scrollLeft = entry.left
    }

    for (const element of elements) {
        if (!element || entries.has(element)) continue
        const doc = element.ownerDocument
        const entry = {
            element,
            // The page's scroll events fire on the document, not on its scrolling element.
            target: doc && element === doc.scrollingElement ? doc : element,
            top: element.scrollTop,
            left: element.scrollLeft,
            overflowX: element.style.overflowX,
            overflowY: element.style.overflowY,
        }
        entry.onScroll = () => restore(entry)
        element.style.overflowX = 'hidden'
        element.style.overflowY = 'hidden'
        entry.target.addEventListener('scroll', entry.onScroll, { passive: true })
        entries.set(element, entry)
    }

    return {
        /** Undo any scroll the browser applied since the lock (or the last `scrollBy`). */
        keep() {
            entries.forEach(restore)
        },
        /** Scroll on purpose; false when the container cannot move that way. An unlocked element scrolls as usual. */
        scrollBy(element, dx, dy) {
            const entry = entries.get(element)
            const top = element.scrollTop
            const left = element.scrollLeft
            if (dy) element.scrollTop = top + dy
            if (dx && left !== undefined) element.scrollLeft = left + dx
            if (entry) {
                entry.top = element.scrollTop
                entry.left = element.scrollLeft
            }
            return element.scrollTop !== top || element.scrollLeft !== left
        },
        /** Give the containers back their overflow, at the position the drag left them. */
        release() {
            for (const entry of entries.values()) {
                entry.target.removeEventListener('scroll', entry.onScroll)
                entry.element.style.overflowX = entry.overflowX
                entry.element.style.overflowY = entry.overflowY
                restore(entry)
            }
            entries.clear()
        },
    }
}
