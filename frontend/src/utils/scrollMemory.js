// Scroll memory. A browser resets a scroll position to (0, 0) when the element loses its box:
// an ancestor gets `display: none` (an inactive tab or dock panel), or the node leaves the
// document (a KeepAlive deactivation, a Teleport that changes target). This module remembers
// the position of each element scrolled under a root, and writes it back when the element is
// shown again.
//
// Cost rules:
//  - a scroll event does no DOM read: it adds the element to a set;
//  - the positions are read once the scrolling has stopped for SCROLL_SETTLE_MS, after a paint
//    (the layout is clean then, so the read forces no reflow);
//  - only the elements with a remembered position other than (0, 0) are observed, and nothing
//    is observed while suspended (a view cached by KeepAlive costs nothing).
//
// A position is written back only to an element found at (0, 0), which is what a reset gives: an
// element a component has positioned itself when it was shown again is left alone.
//
// Opt-out, with the SKIP_ATTRIBUTE attribute: `off` on a scroll container that restores its own
// position (its descendants are still remembered), `off-tree` on the root of a whole subtree.
//
// The DOM access goes through `env`, so the logic runs under `node --test` (see scrollMemory.test.js);
// composables/useScrollMemory.js gives the browser one.

/** How long the scrolling must have stopped before the positions are read. */
export const SCROLL_SETTLE_MS = 100

export const SKIP_ATTRIBUTE = 'data-scroll-memory'
const SKIP_ELEMENT = 'off'
const SKIP_TREE_SELECTOR = `[${SKIP_ATTRIBUTE}="off-tree"]`

/** An element with no box (detached, or under `display: none`) measures 0×0. */
function hasBox(el) {
    return el.isConnected && (el.clientHeight !== 0 || el.clientWidth !== 0)
}

/**
 * @param {object} env
 * @param {() => number} env.now - a monotonic clock, in ms
 * @param {(fn: () => void, ms: number) => unknown} env.setTimer
 * @param {(handle: unknown) => void} env.clearTimer
 * @param {(fn: () => void) => void} env.afterPaint - calls `fn` once the next frame is painted
 * @param {(callback: (entries: Array<{ target: Element, isIntersecting: boolean }>) => void) =>
 *   { observe(el: Element): void, unobserve(el: Element): void, disconnect(): void }} env.createObserver
 *   - an IntersectionObserver on the viewport
 */
export function createScrollMemory(env) {
    // element -> { ref, top, left, suspect }. `suspect`: the element may have been reset since the
    // position was read, so its (0, 0) is not a position the user chose. Weak, like `refs`: an
    // element removed for good is collected with its record, there is nothing to prune.
    const records = new WeakMap()
    /** @type {Set<WeakRef<Element>>} One per record, to walk them (resume, suspend, invalidate). */
    const refs = new Set()
    /** @type {WeakMap<Element, boolean>} Opt-out verdict per element, computed once. */
    const skipVerdicts = new WeakMap()
    /** @type {Set<Element>} Elements scrolled since the last read. */
    const pending = new Set()

    let lastScrollAt = 0
    let settleTimer = null
    let readQueued = false
    let passQueued = false
    /** Non-null while running (between resume and suspend). */
    let observer = null

    function isSkipped(el) {
        let verdict = skipVerdicts.get(el)
        if (verdict === undefined) {
            verdict = el.getAttribute(SKIP_ATTRIBUTE) === SKIP_ELEMENT || el.closest(SKIP_TREE_SELECTOR) !== null
            skipVerdicts.set(el, verdict)
        }
        return verdict
    }

    /** The `scroll` listener (capture, passive) of the root. */
    function noteScroll(event) {
        const el = event.target
        // The document itself can be a scroll target; it is not an element.
        if (observer === null || el.nodeType !== 1 || isSkipped(el)) return
        pending.add(el)
        lastScrollAt = env.now()
        if (settleTimer === null) settleTimer = env.setTimer(onSettleTimer, SCROLL_SETTLE_MS)
    }

    // One timer per SCROLL_SETTLE_MS of scrolling, not one per event: while the scrolling goes
    // on, the timer re-arms itself for the time that is left.
    function onSettleTimer() {
        settleTimer = null
        const remaining = SCROLL_SETTLE_MS - (env.now() - lastScrollAt)
        if (remaining > 0) {
            settleTimer = env.setTimer(onSettleTimer, remaining)
            return
        }
        if (readQueued) return
        readQueued = true
        env.afterPaint(() => {
            readQueued = false
            readPending()
        })
    }

    function readPending() {
        if (observer === null) return
        const scrolled = [...pending]
        pending.clear()
        for (const el of scrolled) read(el)
    }

    function read(el) {
        // No box: the browser has reset the position, or is about to. Keep the remembered one.
        if (!hasBox(el)) return
        const record = records.get(el)
        if (record?.suspect && restore(el, record)) return
        const top = el.scrollTop
        const left = el.scrollLeft
        if (top === 0 && left === 0) {
            if (record) forget(el, record)
        } else if (record) {
            record.top = top
            record.left = left
        } else {
            const ref = new WeakRef(el)
            records.set(el, { ref, top, left, suspect: false })
            refs.add(ref)
            observer.observe(el)
        }
    }

    function forget(el, record) {
        records.delete(el)
        refs.delete(record.ref)
        observer.unobserve(el)
    }

    /** Write the remembered position back to a suspect element. Returns whether it wrote. */
    function restore(el, record) {
        if (!hasBox(el)) return false // still hidden: it stays suspect
        record.suspect = false
        if (el.scrollTop !== 0 || el.scrollLeft !== 0) return false // not reset, or positioned by its owner
        if (record.top !== 0) el.scrollTop = record.top
        if (record.left !== 0) el.scrollLeft = record.left
        return true
    }

    function onIntersection(entries) {
        if (observer === null) return
        for (const entry of entries) {
            const record = records.get(entry.target)
            if (!record) continue
            if (!entry.isIntersecting) record.suspect = true
            else if (record.suspect) restore(entry.target, record)
        }
    }

    /** Call `fn(el, record)` for each remembered element still alive. */
    function forEachRecord(fn) {
        for (const ref of refs) {
            const el = ref.deref()
            if (el === undefined) refs.delete(ref)
            else fn(el, records.get(el))
        }
    }

    function markSuspect(el, record) {
        record.suspect = true
    }

    /** Start (or start again) to listen and to observe. */
    function resume() {
        if (observer !== null) return
        observer = env.createObserver(onIntersection)
        // The first report of each element says whether it is shown: that restores it.
        forEachRecord((el) => observer.observe(el))
    }

    /** Stop all work: the root is about to lose its place in the document (or is unmounted). */
    function suspend() {
        if (observer === null) return
        observer.disconnect()
        observer = null
        pending.clear()
        if (settleTimer !== null) {
            env.clearTimer(settleTimer)
            settleTimer = null
        }
        forEachRecord(markSuspect)
    }

    /**
     * Elements may have moved in the document without ever being hidden for a whole frame (a
     * Teleport that changes target), which the observer cannot see: check them all after the
     * next paint.
     */
    function invalidate() {
        if (observer === null || refs.size === 0) return
        forEachRecord(markSuspect)
        if (passQueued) return
        passQueued = true
        env.afterPaint(() => {
            passQueued = false
            if (observer === null) return
            forEachRecord((el, record) => {
                if (record.suspect) restore(el, record)
            })
        })
    }

    return { noteScroll, resume, suspend, invalidate }
}
