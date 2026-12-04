import { nextTick, onScopeDispose, ref, watch } from 'vue'
import { bindTimelineEvents } from '../utils/timeline/liveEvents.js'
import { getTurnEndRevealDecision, turnEndingForMessage, turnEndTextTarget, turnUserIdentity } from '../utils/turnEndReveal.js'

export const TURN_END_READING_DELAY_MS = 30_000
const SCROLL_MOMENTUM_GAP_MS = 250
const VISIBLE_BLOCK_SETTLE_MS = 150
const TIMELINE_RETRY_MS = 5000

function rowTop(scroller, lineNum, scrollTop, text = false) {
    const container = scroller.$el
    const bubble = container?.querySelector(`.session-item[data-line-num="${lineNum}"]`)
    const element = text ? bubble?.querySelector('.text-content') ?? bubble : bubble
    if (element) {
        return scrollTop + element.getBoundingClientRect().top - container.getBoundingClientRect().top - container.clientTop
    }
    return scroller.positions?.findLast(position => position.key === lineNum)?.top ?? null
}

// A send anchor places the bubble once. Tracking its logical turn has a longer
// lifetime: the chat can remount or the page can reload while tools are running.
const storageKey = id => `twicc:turn-end-reveal:${id}`

function readPendingTurn(id, storage) {
    try {
        const tab = storage ?? globalThis.window?.sessionStorage
        const saved = JSON.parse(tab?.getItem(storageKey(id)) ?? 'null')
        if (saved?.user?.lineNum > 0 && Array.isArray(saved.user.keys)) return saved
        if (saved?.requestId && saved.user === null) return saved
    } catch {
        // Storage is optional. The mounted chat still follows its local send.
    }
    return null
}

function writePendingTurn(id, value, storage) {
    try {
        const tab = storage ?? globalThis.window?.sessionStorage
        if (value) tab?.setItem(storageKey(id), JSON.stringify(value))
        else tab?.removeItem(storageKey(id))
    } catch {
        // Private browsing or a full store can refuse writes.
    }
}

/** One opportunity to reveal the completed turn after each locally anchored send. */
export function useTurnEndReveal({
    anchor, sessionId, active, rows, sourceRows = rows, scrollerRef, anchorIsReady, fetchEndings,
    enabled = ref(true), viewReady = () => true, storage,
    eventTarget = globalThis.window, now = () => Date.now(),
}) {
    let job = null
    let finishedSeq = null

    function save(current) {
        if (!current || current.done || (!current.user && !current.requestId)) return
        const { requestId, user, lastManualAt, readingAnchor } = current
        writePendingTurn(current.id, { requestId, user, lastManualAt, readingAnchor }, storage)
    }

    function rememberPosition(current) {
        if (current && !current.done && !current.restoreReadingAnchor
            && current.lastManualAt !== null && current.id === sessionId.value) {
            current.readingAnchor = scrollerRef.value?.getScrollAnchor?.() ?? current.readingAnchor
        }
        save(current)
    }

    function release(current) {
        current.unbind?.()
        current.stopTargetWatch?.()
        current.request?.abort()
        clearTimeout(current.timer)
        clearTimeout(current.retry)
    }

    function finish(current) {
        current.done = true
        release(current)
        writePendingTurn(current.id, null, storage)
        finishedSeq = current.seq
    }

    function owns(current) {
        return current === job && enabled.value && active.value && sessionId.value === current.id
            && (!anchor.value || anchor.value.seq === current.seq)
    }

    function identify(current) {
        if (current.user) return true
        const key = anchor.value?.rowLineNum
        if (!(key > 0)) return false
        // A hidden session defers its visual rows. Its source array is still
        // indexed by line number when the server confirms the optimistic send.
        current.user = turnUserIdentity(sourceRows.value[key - 1])
        if (current.user?.lineNum !== key) {
            current.user = turnUserIdentity(rows.value.findLast(row => row.lineNum === key))
        }
        if (current.user) save(current)
        return !!current.user
    }

    async function refresh(current) {
        if (!owns(current) || current.done || current.ending || !identify(current)) return
        clearTimeout(current.retry)
        if (current.request) {
            current.refreshAgain = true
            return
        }
        current.request = new AbortController()
        try {
            const events = await fetchEndings(current.id, current.request.signal)
            if (!owns(current) || current.done) return
            current.ending = turnEndingForMessage(events, current.user, current.id)
            if (current.ending) {
                if (events.some(event => event.session_id === current.id && event.kind === 'turn.started'
                    && event.id > current.ending.id)) {
                    finish(current)
                    return
                }
                current.unbind?.()
                // Hydration can fill a source row in place without changing the
                // visual list. Resolve the target on data changes, not on scroll.
                current.stopTargetWatch = watch(
                    () => turnEndTextTarget(rows.value, current.user, current.ending, sourceRows.value),
                    key => {
                        current.key = key
                        onLayout()
                    },
                    { immediate: true, flush: 'post' },
                )
            }
        } catch {
            // A failed read can be the last signal for this turn.
            if (owns(current) && !current.done) current.retry = setTimeout(() => refresh(current), TIMELINE_RETRY_MS)
        } finally {
            current.request = null
            if (current.refreshAgain) {
                current.refreshAgain = false
                void refresh(current)
            }
        }
    }

    async function reveal(current, scroller, key) {
        current.revealing = true
        const userRevision = scroller.getUserScrollRevision()
        const lastManualAt = current.lastManualAt
        const stillWanted = () => owns(current) && current.key === key && scroller === scrollerRef.value && current.lastManualAt === lastManualAt
            && scroller.getUserScrollRevision() === userRevision
        const reached = await scroller.scrollToKey(key, { align: 'start', isCurrent: stillWanted })
        current.revealing = false
        if (!owns(current) || current.done) return
        if (!reached || !stillWanted()) {
            // A gesture or a layout change can interrupt a jump before it lands.
            current.timer = setTimeout(() => tryReveal(current), VISIBLE_BLOCK_SETTLE_MS)
            return
        }
        const { scrollTop, scrollHeight, clientHeight } = scroller.getScrollState()
        if (!clientHeight || scroller.suspended) return
        const textTop = rowTop(scroller, key, scrollTop, true)
        if (textTop !== null) {
            scroller.setScrollTop(Math.min(textTop, scrollHeight - clientHeight))
            finish(current)
        }
    }

    async function restorePosition(current, scroller) {
        const anchor = current.restoreReadingAnchor
        const row = scroller.positions.find(row => row.key === anchor.key)
            ?? scroller.positions[Math.min(anchor.index, scroller.positions.length - 1)]
        // The first heights after remount are estimates. Measuring the saved row
        // first avoids mistaking an older-history position for a view of the turn.
        current.revealing = true
        const userRevision = scroller.getUserScrollRevision()
        const stillWanted = () => owns(current) && scrollerRef.value === scroller
            && current.restoreReadingAnchor === anchor && scroller.getUserScrollRevision() === userRevision
        const offset = anchor.offset < row.height ? anchor.offset : 0
        await scroller.scrollToKey(row.key, { align: 'start', offset: -offset, isCurrent: stillWanted })
        current.revealing = false
        if (!owns(current)) return
        if (scroller.suspended || !viewReady()) return
        if (stillWanted()) scroller.scrollToAnchor({ ...anchor, key: row.key })
        current.restoreReadingAnchor = null
        onLayout()
    }

    function tryReveal(current, layoutSettled = false) {
        if (current.done || current.revealing || !owns(current) || !viewReady() || (anchor.value && !anchorIsReady())) return
        const scroller = scrollerRef.value
        if (!scroller || scroller.suspended) return
        const state = scroller.getScrollState()
        if (!state.clientHeight) return
        if (current.restoreReadingAnchor) {
            // Wait for this transcript. scrollToAnchor can then fall back to
            // the saved index if a tool group no longer exposes the saved row.
            if (!scroller.positions?.some(row => row.key === current.user?.lineNum)) return
            void restorePosition(current, scroller)
            return
        }
        if (current.key == null) return
        clearTimeout(current.timer)
        current.timer = null
        const userTop = rowTop(scroller, current.user.lineNum, state.scrollTop)
        // Re-evaluate the current reading position. A visit to older history
        // protects it only for as long as the reader stays there.
        const viewportBottom = state.scrollTop + state.clientHeight
        const defaultPlacement = current.reopened && current.lastManualAt === null
        if (userTop === null || (!defaultPlacement && userTop >= viewportBottom)) return
        const key = current.key
        const textTop = rowTop(scroller, key, state.scrollTop, true)
        if (textTop === null) return
        // An evicted chat opens at the bottom, possibly past the beginning
        // of a long reply that arrived while its reader was in another chat.
        const needsScroll = defaultPlacement
            ? textTop < state.scrollTop || textTop >= viewportBottom
            : getTurnEndRevealDecision(state, userTop, textTop).action === 'scroll'
        if (!needsScroll) {
            // The ending and the final rows can arrive before the list measures
            // changes above the text. Confirm visibility once the layout settles.
            if (layoutSettled) finish(current)
            else current.timer = setTimeout(() => tryReveal(current, true), VISIBLE_BLOCK_SETTLE_MS)
            return
        }
        const delay = current.lastManualAt === null ? 0 : TURN_END_READING_DELAY_MS - (now() - current.lastManualAt)
        if (delay > 0) {
            current.timer = setTimeout(() => tryReveal(current), delay)
            return
        }
        void reveal(current, scroller, key)
    }

    function onLayout() {
        const current = job
        if (!current || current.done || current.layoutQueued) return
        // The list can restore the old reading position after the rows change.
        current.layoutQueued = true
        void nextTick(() => {
            current.layoutQueued = false
            tryReveal(current)
        })
    }

    function onManualNavigation() {
        if (!job || job.done || !active.value) return
        job.restoreReadingAnchor = null
        job.lastManualAt = now()
        onLayout()
    }

    function onGesture(event) {
        const scroller = scrollerRef.value
        if (!job || job.done || !active.value || !scroller) return
        if (event.type === 'touchmove' || event.type === 'keydown'
            || (event.type === 'wheel' && event.deltaY && !event.ctrlKey)
            || (event.type === 'pointerdown' && event.target === scroller.$el
                && event.offsetX >= scroller.$el.clientWidth)) {
            job.gesture = {
                at: now(),
                // A passive wheel listener can run after the browser has moved
                // the container, but before the corresponding scroll event.
                top: job.lastScrollTop ?? scroller.getScrollState().scrollTop,
                explicitRevision: scroller.getScrollRevision() - scroller.getUserScrollRevision(),
                correction: scroller.anchorCorrectionSeq,
            }
        }
    }

    function onScroll() {
        const current = job
        const scroller = scrollerRef.value
        if (!current || current.done || !active.value || !scroller) return
        const top = scroller.getScrollState().scrollTop
        current.lastScrollTop = top
        const gesture = current.gesture
        if (gesture && top !== gesture.top && now() - gesture.at <= SCROLL_MOMENTUM_GAP_MS
            && gesture.explicitRevision === scroller.getScrollRevision() - scroller.getUserScrollRevision()
            && gesture.correction === scroller.anchorCorrectionSeq) {
            gesture.top = top
            gesture.at = now()
            current.lastManualAt = gesture.at
            current.restoreReadingAnchor = null
        }
        onLayout()
    }

    watch([() => anchor.value?.seq, sessionId, active, enabled], ([seq, id, isActive, isEnabled], [, , wasActive, wasEnabled]) => {
        const previous = job
        job = null
        const migrating = previous && !previous.done && seq != null && previous.seq === seq && previous.id !== id
        if (previous && !previous.done) {
            if (migrating) {
                release(previous)
                writePendingTurn(previous.id, null, storage)
            } else if (!isEnabled || (previous.id === id && seq != null && previous.seq !== seq)) {
                finish(previous)
            } else {
                if (wasActive) rememberPosition(previous)
                release(previous)
            }
        }
        if (!isEnabled) {
            if (wasEnabled) writePendingTurn(id, null, storage)
            return
        }
        if (seq != null && seq === finishedSeq) return

        const continuing = migrating || (previous && !previous.done && previous.id === id)
        const saved = continuing ? previous : readPendingTurn(id, storage)
        const requestId = anchor.value?.requestId
        const resume = seq == null || requestId === saved?.requestId ? saved : null
        if (seq == null && !saved?.user) {
            if (saved) writePendingTurn(id, null, storage)
            return
        }
        if (saved && !resume) writePendingTurn(id, null, storage)
        const current = {
            seq, id, requestId: requestId ?? resume?.requestId, done: false,
            user: resume?.user ?? null, lastManualAt: resume?.lastManualAt ?? null,
            readingAnchor: resume?.readingAnchor,
            restoreReadingAnchor: continuing ? resume?.restoreReadingAnchor : resume?.readingAnchor,
            reopened: !!resume && seq == null,
            ending: null, request: null, timer: null,
        }
        if (migrating) save(current)
        current.lastScrollTop = scrollerRef.value?.getScrollState().scrollTop
        job = current
        if (!isActive) {
            identify(current)
            return
        }
        const check = () => { void refresh(current) }
        current.unbind = eventTarget && bindTimelineEvents(eventTarget, { notifyLatest: check, refresh: check })
        check()
        onLayout()
    }, { immediate: true, flush: 'post' })

    watch([() => anchor.value?.rowLineNum, rows, viewReady], () => {
        if (!job || job.done) return
        if (!job.user && identify(job)) void refresh(job)
        onLayout()
    }, { flush: 'post' })

    const saveReadingPosition = () => { if (active.value) rememberPosition(job) }
    eventTarget?.addEventListener('pagehide', saveReadingPosition)
    onScopeDispose(() => {
        eventTarget?.removeEventListener('pagehide', saveReadingPosition)
        if (job) {
            saveReadingPosition()
            release(job)
            job = null
        }
    })
    return { onGesture, onScroll, onLayout, onManualNavigation }
}
