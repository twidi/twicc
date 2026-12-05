import { computed, nextTick, onScopeDispose, ref, shallowRef, toRaw, watch } from 'vue'
import { SYNTHETIC_ITEM } from '../constants.js'
import { textFollowTop } from '../utils/assistantTextFollow.js'
import { lastAssistantTextBlock, visualTurnIndex } from '../utils/chatBlocks.js'
import { getParsedContent } from '../utils/parsedContent.js'

export const READING_DELAY_MS = 20_000
const SCROLL_MOMENTUM_GAP_MS = 250

function pinPosition(scroller, textTop) {
    const el = scroller.$el
    const inset = parseFloat(el?.ownerDocument?.defaultView?.getComputedStyle(el).scrollPaddingTop) || 0
    return Math.max(0, textTop - inset)
}

function rowBounds(scroller, key, state, text = false) {
    const container = scroller.$el
    const bubble = container?.querySelector(`.session-item[data-line-num="${key}"]`)
    if (bubble) {
        const elements = text ? bubble.querySelectorAll('.text-content[role="assistant"]') : []
        const plan = text && bubble.querySelector('.assistant-message-with-plan')
        const first = plan || elements[0] || bubble
        const last = plan || elements[elements.length - 1] || bubble
        const origin = state.scrollTop - container.getBoundingClientRect().top - container.clientTop
        const timestamp = text && bubble.querySelector(':scope > .message-timestamp')
        return { top: origin + first.getBoundingClientRect().top,
            bottom: origin + last.getBoundingClientRect().bottom,
            timestampBottom: timestamp ? origin + timestamp.getBoundingClientRect().bottom : null,
            measured: true, element: last }
    }
    const row = scroller.positions?.findLast(position => position.key === key)
    return row ? { top: row.top, bottom: row.top + row.height, measured: false } : null
}

// Keep the storage key so an outstanding send survives an update in this tab.
const storageKey = id => `twicc:turn-end-reveal:${id}`

function readPendingTurn(id, storage) {
    try {
        const tab = storage ?? globalThis.window?.sessionStorage
        const saved = JSON.parse(tab?.getItem(storageKey(id)) ?? 'null')
        if (saved?.user?.lineNum > 0) return { ...saved, userLine: saved.user.lineNum }
        if (saved?.userLine > 0 || saved?.requestId) return saved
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

/** Follow successive assistant text blocks after a local send in this tab. */
export function useAssistantTextFollow({
    anchor, sessionId, active, rows, transcriptRows = rows, sourceRows = rows, scrollerRef, anchorIsReady,
    enabled = ref(true), ephemeral = ref(false), viewReady = () => true, getActivityHeight = () => 0, onTextPlaced, storage,
    eventTarget = globalThis.window, now = () => Date.now(),
}) {
    let job = null
    let finishedSeq = null
    const liveTail = shallowRef(null)
    // Stream start can create an empty row far outside the rendered window.
    // Wake on its first published text even if there is no DOM resize yet.
    const hasText = computed(() => !liveTail.value || !!getParsedContent(liveTail.value)?.message?.content?.[0]?.text)

    function save(current) {
        if (!current || current.done || (!current.userLine && !current.requestId)) return
        const { requestId, userLine, lastManualAt, readingAnchor, seen, pinned } = current
        writePendingTurn(current.id, { requestId, userLine, lastManualAt, readingAnchor, seen, pinned }, storage)
    }

    function rememberPosition(current) {
        if (current && !current.done && !current.restoreReadingAnchor
            && current.lastManualAt !== null && current.id === sessionId.value) {
            current.readingAnchor = scrollerRef.value?.getScrollAnchor?.() ?? current.readingAnchor
        }
        save(current)
    }

    function release(current) {
        clearTimeout(current.timer)
        current.observer?.disconnect()
    }

    function finish(current) {
        current.done = true
        release(current)
        liveTail.value = null
        writePendingTurn(current.id, null, storage)
        finishedSeq = current.seq
    }

    function owns(current) {
        return current === job && enabled.value && active.value && sessionId.value === current.id
            && (!anchor.value || anchor.value.seq === current.seq)
    }

    function updateBlock(current) {
        const key = anchor.value?.rowLineNum
        // A one-shot session keeps its prompt on the optimistic row permanently.
        if (!current.userLine && ephemeral.value && key === SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum) {
            current.userLine = key
            save(current)
        }
        if (!current.userLine && key > 0) {
            const source = sourceRows.value[key - 1]
            const row = source?.line_num === key ? source : rows.value.findLast(row => row.lineNum === key)
            if (row?.kind === 'user_message' && (row.line_num ?? row.lineNum) === key) {
                current.userLine = key
                save(current)
            }
        }
        if (!current.userLine || !active.value) return
        const items = transcriptRows.value
        // Inspect a snapshot. Only the live tail needs a reactive row for hasText.
        const snapshot = toRaw(items)
        const turn = visualTurnIndex.get(snapshot)
        const latestUserLine = turn?.userLine
        if (latestUserLine != null && latestUserLine > current.userLine) {
            finish(current)
            return
        }
        const range = latestUserLine === current.userLine ? lastAssistantTextBlock(snapshot, turn) : null
        if (!range) {
            liveTail.value = null
            current.block = null
            return
        }
        const first = snapshot[range.first]
        const last = snapshot[range.last]
        liveTail.value = last.syntheticKind === SYNTHETIC_ITEM.STREAMING_BLOCK.kind ? items[range.last] : null
        current.block = { first: first.lineNum, last: last.lineNum,
            streamId: first.publicationIdentity?.messageId ?? null }
    }

    // Keep a long block pinned when its live row is replaced by the transcript
    // row. The next stream can reuse the same negative line number.
    function onRowsRetired(pairs) {
        if (!job || job.done) return
        for (const { streamingLineNum, realLineNum } of pairs) {
            if (job.pinned?.first === streamingLineNum) Object.assign(job.pinned, { first: realLineNum, streamId: null })
            if (job.seen?.first === streamingLineNum) Object.assign(job.seen, { first: realLineNum, streamId: null })
            if (job.seen?.last === streamingLineNum) job.seen.last = realLineNum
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

    function tryReveal(current) {
        if (current.done || current.revealing || !owns(current) || !viewReady() || (anchor.value && !anchorIsReady())) return
        const scroller = scrollerRef.value
        if (!scroller || scroller.suspended) return
        const state = scroller.getScrollState()
        if (!state.clientHeight) return
        if (current.restoreReadingAnchor) {
            // Wait for this transcript. scrollToAnchor can then fall back to
            // the saved index if a tool group no longer exposes the saved row.
            if (!scroller.positions?.some(row => row.key === current.userLine)) return
            void restorePosition(current, scroller)
            return
        }
        const block = current.block
        if (!block || !hasText.value) {
            observeText(current, null)
            return
        }
        const pinned = current.pinned
        if (pinned?.first === block.first && pinned.streamId === block.streamId) {
            observeText(current, null)
            // A stream swap restores a pixel offset. If the confirmed text
            // starts higher, that offset can now cut off the first line.
            if (pinned.keepTop && !(current.gesture && now() - current.gesture.at <= SCROLL_MOMENTUM_GAP_MS)) {
                const first = rowBounds(scroller, block.first, state, true)
                if (first?.measured) {
                    const limit = pinPosition(scroller, first.top)
                    if (state.scrollTop > limit + 0.5) scroller.setScrollTop(limit)
                }
            }
            return
        }
        clearTimeout(current.timer)
        current.timer = null
        const remaining = current.lastManualAt === null ? 0 : READING_DELAY_MS - (now() - current.lastManualAt)
        if (remaining > 0) {
            current.timer = setTimeout(() => tryReveal(current), remaining)
            return
        }
        if (current.lastManualAt !== null) {
            const user = rowBounds(scroller, current.userLine, state)
            if (!user || user.top >= state.scrollTop + state.clientHeight) return
        }
        const first = rowBounds(scroller, block.first, state, true)
        const last = block.first === block.last ? first : rowBounds(scroller, block.last, state, true)
        if (!first || !last) return
        observeText(current, last.element)
        const limit = pinPosition(scroller, first.top)
        // Include the rendered timestamp only if it can fit without
        // scrolling past the first-line limit.
        const timestampFits = last.timestampBottom != null && last.timestampBottom <= limit + state.clientHeight
        const bottom = timestampFits
            ? Math.max(last.bottom, last.timestampBottom)
            : last.bottom
        // Moving an unchanged block (e.g. opening a tool above it) is not new
        // text. A virtual scroll correction after our write can still need a retry.
        const seen = current.seen
        const measured = first.measured && last.measured
        const height = Math.max(last.bottom, last.timestampBottom ?? last.bottom) - first.top
        const activityHeight = getActivityHeight()
        // Include the normal end spacing once the last text row is confirmed.
        // Leave the send/keyboard tail alone and keep the first line visible.
        const lastRow = rows.value.at(-1)
        const revealEnd = measured && !liveTail.value && lastRow?.lineNum === block.last
            && !lastRow.hasToolSuffix && block.last === scroller.positions.at(-1)?.key
            && scroller.scrollableHeight === scroller.totalHeight
            && state.scrollHeight - state.clientHeight <= limit
        // The dock will give its height back to the chat. Consume only the
        // end spacing that will still fit then, while always revealing text.
        const endSpacing = revealEnd ? Math.max(0, state.scrollHeight - bottom - activityHeight) : 0
        if (seen && seen.first === block.first && seen.last === block.last && seen.streamId === block.streamId
            && Math.abs(height - seen.height) < 1 && !current.reopened && seen.measured === measured) {
            const previousHeight = seen.activityHeight ?? 0
            // A taller activity line can hide text that was visible. Move only
            // if the whole block still fits. Releasing space keeps the reader still.
            if (activityHeight < previousHeight || (activityHeight > previousHeight && bottom > limit + state.clientHeight)) {
                seen.activityHeight = activityHeight
                seen.timestampFits = timestampFits
                seen.endSpacing = endSpacing
                return
            }
            const settled = Math.abs(endSpacing - (seen.endSpacing ?? 0)) < 1 && Math.abs(state.scrollTop - seen.scrollTop) < 1
            if (activityHeight === previousHeight && timestampFits === seen.timestampFits
                && (seen.manualAt !== current.lastManualAt || settled)) return
        }
        if (last.measured && last.bottom <= last.top) return
        const top = textFollowTop(state, limit, bottom + endSpacing, current.reopened && current.lastManualAt === null)
        if (Math.abs(top - state.scrollTop) > 0.5) scroller.setScrollTop(top)
        const actualTop = scroller.getScrollState().scrollTop
        // Virtual rows can initially have estimated heights. Settle again once
        // they mount instead of declaring the first line pinned on an estimate.
        if (Math.abs(actualTop - top) > 1) return
        current.seen = { ...block, height, activityHeight, timestampFits, endSpacing, measured,
            scrollTop: actualTop, manualAt: current.lastManualAt }
        if (measured) onTextPlaced?.()
        if (first.measured && last.bottom - limit >= state.clientHeight - 1 && actualTop >= limit - 1) {
            const keepTop = actualTop <= limit + 1 || current.lastManualAt === null
            current.pinned = { first: block.first, streamId: block.streamId, keepTop }
            if (keepTop && actualTop > limit + 0.5) scroller.setScrollTop(limit)
        }
        if (first.measured) current.reopened = false
    }

    // Markdown can add a line inside a virtual row whose minimum height is
    // still held by the streaming swap. The row itself need not resize.
    function observeText(current, element) {
        if (element === current.observed || typeof ResizeObserver === 'undefined') return
        current.observer?.disconnect()
        current.observed = element
        if (!element) return
        current.observer ??= new ResizeObserver(onLayout)
        current.observer.observe(element)
    }

    function onLayout() {
        const current = job
        if (!current || current.done || current.layoutQueued || !owns(current)) return
        // The list can restore the old reading position after the rows change.
        current.layoutQueued = true
        const check = () => {
            current.layoutQueued = false
            tryReveal(current)
        }
        if (typeof requestAnimationFrame === 'function') requestAnimationFrame(check)
        else void nextTick(check)
    }

    function onManualNavigation() {
        if (!job || job.done || !active.value) return
        if (job.pinned) job.pinned.keepTop = false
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
            if (current.pinned) current.pinned.keepTop = false
        }
        onLayout()
    }

    watch([() => anchor.value?.seq, sessionId, active, enabled], ([seq, id, isActive, isEnabled], [, , wasActive, wasEnabled]) => {
        const previous = job
        job = null
        liveTail.value = null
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
        if (seq == null && !saved?.userLine) {
            if (saved) writePendingTurn(id, null, storage)
            return
        }
        if (saved && !resume) writePendingTurn(id, null, storage)
        const current = {
            seq, id, requestId: requestId ?? resume?.requestId, done: false,
            userLine: resume?.userLine ?? null, lastManualAt: resume?.lastManualAt ?? null,
            readingAnchor: resume?.readingAnchor,
            restoreReadingAnchor: continuing ? resume?.restoreReadingAnchor : resume?.readingAnchor,
            reopened: !!resume && seq == null && resume.lastManualAt == null,
            seen: resume?.seen, pinned: resume?.pinned, timer: null,
        }
        if (migrating) save(current)
        current.lastScrollTop = scrollerRef.value?.getScrollState().scrollTop
        job = current
        if (current.reopened && current.lastManualAt === null) current.pinned = null
        updateBlock(current)
        save(current)
        if (isActive) onLayout()
    }, { immediate: true, flush: 'post' })

    watch(hasText, onLayout, { flush: 'post' })
    // Wrapping the docked activity changes the scrollport even when every
    // transcript row and the virtual range stay identical.
    watch(() => scrollerRef.value?.viewportHeight, onLayout, { flush: 'post' })
    watch([() => anchor.value?.rowLineNum, transcriptRows, viewReady, ephemeral], () => {
        if (!job || job.done) return
        updateBlock(job)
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
    function onViewportRestored() {
        // A keyboard resize can move the exact bottom. Accept that position
        // for the last measured text. New text still gets its normal reveal.
        if (job?.seen && !job.done) job.seen.scrollTop = scrollerRef.value.getScrollState().scrollTop
        onLayout()
    }

    return { onGesture, onScroll, onLayout, onManualNavigation, onRowsRetired, onViewportRestored }
}
