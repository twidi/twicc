import { nextTick, onScopeDispose, watch } from 'vue'
import { bindTimelineEvents } from '../utils/timeline/liveEvents.js'
import { hasContent } from '../utils/parsedContent.js'
import { getTurnEndRevealDecision, turnEndingForMessage, turnEndTextTarget } from '../utils/turnEndReveal.js'

export const TURN_END_READING_DELAY_MS = 30_000
const SCROLL_MOMENTUM_GAP_MS = 250
const VISIBLE_BLOCK_SETTLE_MS = 150

function rowTop(scroller, lineNum, scrollTop, text = false) {
    const container = scroller.$el
    const bubble = container?.querySelector(`.session-item[data-line-num="${lineNum}"]`)
    const element = text ? bubble?.querySelector('.text-content') ?? bubble : bubble
    if (element) {
        return scrollTop + element.getBoundingClientRect().top - container.getBoundingClientRect().top - container.clientTop
    }
    return scroller.positions?.findLast(position => position.key === lineNum)?.top ?? null
}

/** One opportunity to reveal the completed turn after each locally anchored send. */
export function useTurnEndReveal({
    anchor, sessionId, active, rows, sourceRows = rows, scrollerRef, anchorIsReady, fetchEndings,
    eventTarget = globalThis.window, now = () => performance.now(),
}) {
    let job = null
    let finishedSeq = null

    function finish(current) {
        current.done = true
        current.unbind?.()
        current.request?.abort()
        clearTimeout(current.timer)
        finishedSeq = current.seq
    }

    function stop() {
        if (job) finish(job)
        job = null
    }

    function owns(current) {
        return current === job && active.value && sessionId.value === current.id && anchor.value?.seq === current.seq
    }

    function currentUser(current) {
        if (current.done || !owns(current)) return null
        const key = anchor.value.rowLineNum
        if (key <= 0) return null
        return rows.value.findLast(row => row.lineNum === key && row.kind === 'user_message' && hasContent(row)) ?? null
    }

    async function refresh(current) {
        const user = currentUser(current)
        if (!user || current.ending) return
        if (current.request) {
            current.refreshAgain = true
            return
        }
        current.checkedUser = user.lineNum
        current.request = new AbortController()
        try {
            const events = await fetchEndings(current.id, current.request.signal)
            const latestUser = currentUser(current)
            if (!latestUser) return
            current.ending = turnEndingForMessage(events, latestUser, current.id)
            if (current.ending) {
                current.unbind?.()
                onLayout()
            }
        } catch {
            // A live update or reconnect can retry. Reading never depends on
            // a successful Timeline request.
        } finally {
            current.request = null
            if (current.refreshAgain) {
                current.refreshAgain = false
                void refresh(current)
            }
        }
    }

    async function reveal(current, scroller, key) {
        finish(current)
        const userRevision = scroller.getUserScrollRevision()
        const lastManualAt = current.lastManualAt
        const stillWanted = () => owns(current) && scroller === scrollerRef.value && current.lastManualAt === lastManualAt
            && scroller.getUserScrollRevision() === userRevision
        const reached = await scroller.scrollToKey(key, { align: 'start', isCurrent: stillWanted })
        if (!reached || !stillWanted()) return
        const { scrollTop, scrollHeight, clientHeight } = scroller.getScrollState()
        if (!clientHeight || scroller.suspended) return
        const textTop = rowTop(scroller, key, scrollTop, true)
        if (textTop !== null) scroller.setScrollTop(Math.min(textTop, scrollHeight - clientHeight))
    }

    function tryReveal(current, layoutSettled = false) {
        if (current.done || !owns(current) || !anchorIsReady()) return
        if (!current.ending && current.lastManualAt === null) return
        clearTimeout(current.timer)
        current.timer = null
        const scroller = scrollerRef.value
        if (!scroller || scroller.suspended) return
        const state = scroller.getScrollState()
        if (!state.clientHeight) return
        const userTop = rowTop(scroller, anchor.value.rowLineNum, state.scrollTop)
        if (userTop === null) return
        if (userTop >= state.scrollTop + state.clientHeight) {
            if (current.lastManualAt !== null) finish(current)
            return
        }
        if (!current.ending) return
        const user = currentUser(current)
        if (!user) return
        const key = turnEndTextTarget(rows.value, user, current.ending, sourceRows.value)
        if (key === null) return
        const textTop = rowTop(scroller, key, state.scrollTop, true)
        if (textTop === null) return
        if (getTurnEndRevealDecision(state, userTop, textTop).action === 'none') {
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
        if (!job) return
        job.lastManualAt = now()
        onLayout()
    }

    function onGesture(event) {
        const scroller = scrollerRef.value
        if (!job || !scroller) return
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
        if (!current || !scroller) return
        const top = scroller.getScrollState().scrollTop
        current.lastScrollTop = top
        const gesture = current.gesture
        if (gesture && top !== gesture.top && now() - gesture.at <= SCROLL_MOMENTUM_GAP_MS
            && gesture.explicitRevision === scroller.getScrollRevision() - scroller.getUserScrollRevision()
            && gesture.correction === scroller.anchorCorrectionSeq) {
            gesture.top = top
            gesture.at = now()
            current.lastManualAt = gesture.at
        }
        onLayout()
    }

    watch([() => anchor.value?.seq, sessionId, active], ([seq, id, isActive]) => {
        const migrating = isActive && job && !job.done && job.seq === seq && job.id !== id
        const lastManualAt = migrating ? job.lastManualAt : null
        stop()
        if (migrating) finishedSeq = null
        if (seq == null || seq === finishedSeq || !isActive) return
        const current = { seq, id, done: false, lastManualAt, ending: null, request: null, timer: null }
        current.lastScrollTop = scrollerRef.value?.getScrollState().scrollTop
        job = current
        const check = () => { void refresh(current) }
        current.unbind = eventTarget && bindTimelineEvents(eventTarget, { notifyLatest: check, refresh: check })
        check()
        onLayout()
    }, { immediate: true, flush: 'post' })

    watch([() => anchor.value?.rowLineNum, rows, sourceRows], ([key]) => {
        if (!job || job.done) return
        if (!job.ending && key !== job.checkedUser) void refresh(job)
        onLayout()
    }, { flush: 'post' })

    onScopeDispose(stop)
    return { onGesture, onScroll, onLayout, onManualNavigation }
}
