import { computed, nextTick, ref, shallowRef, watch } from 'vue'

// A mobile viewport resize can clamp the DOM scrollTop before ResizeObserver
// runs. Keep the last reading position from the previous viewport.
export function useChatKeyboardScroll({ scrollerRef, active, sessionId, sendAnchor, followsBottom, onSettled }) {
    const retainedTop = ref(null)
    const readingRow = shallowRef(null)
    let restoring = false
    const tailContentBelow = computed(() => {
        const below = sendAnchor.tailContentBelow.value
        if (retainedTop.value === null || !scrollerRef.value) return below
        return Math.min(below ?? Infinity, scrollerRef.value.totalHeight - retainedTop.value)
    })
    const tailHeight = computed(() => {
        const height = sendAnchor.tailHeight.value
        if (retainedTop.value === null || !scrollerRef.value) return height
        return Math.max(height, scrollerRef.value.observedClientHeight - tailContentBelow.value)
    })
    watch(sessionId, () => {
        retainedTop.value = null
        readingRow.value = null
    }, { flush: 'sync' })

    watch([scrollerRef, active, sessionId], ([scroller, visible], _, onCleanup) => {
        const el = scroller?.$el
        const win = el?.ownerDocument?.defaultView
        if (!visible || !win || !(win.navigator.maxTouchPoints || win.matchMedia?.('(hover: none)').matches)) return
        const viewport = win.visualViewport
        const viewHeight = () => Math.min(win.innerHeight, viewport?.height ?? win.innerHeight)
        const clippedTop = () => viewport?.offsetTop > 0
            ? Math.max(0, viewport.offsetTop - el.getBoundingClientRect().top - el.clientTop) : 0
        let width = win.innerWidth
        let height = viewHeight()
        let pan = viewport?.offsetTop ?? 0
        let closedHeight = null
        let reading = null
        let pending = null
        let frame = null
        const seq = () => sendAnchor.anchor.value?.seq

        function capture() {
            if (pending || scroller.suspended || !el.clientHeight || viewHeight() !== height || win.innerWidth !== width
                || (viewport && (viewport.scale !== 1 || pan !== viewport.offsetTop))) return
            const top = el.scrollTop
            if (retainedTop.value !== null) {
                if (scroller.totalHeight - top >= el.clientHeight) retainedTop.value = null
                else retainedTop.value = Math.min(retainedTop.value, top)
            }
            const anchor = scroller.getScrollAnchor(top + clippedTop())
            if (anchor?.key !== readingRow.value?.key) readingRow.value = null
            // scrollTop is fractional. The DOM rounds scrollHeight and clientHeight.
            reading = { anchor, bottom: el.scrollHeight - el.clientHeight - top <= 1,
                clientHeight: el.clientHeight, seq: seq() }
        }

        function finish() {
            pending = null
            restoring = false
            if (frame !== null) win.cancelAnimationFrame(frame)
            frame = null
            capture()
        }

        function restore() {
            if (!pending) return
            if (pending.seq !== seq() || pending.revision !== scroller.getScrollRevision() || scroller.suspended) {
                finish()
                return
            }
            if (!el.clientHeight) return
            let target = el.scrollHeight - el.clientHeight
            if (!pending.bottom) {
                const anchor = pending.anchor
                const row = scroller.positions[anchor.index]
                const current = row?.key === anchor.key ? row : scroller.positions.find(pos => pos.key === anchor.key)
                if (!current) return finish()
                target = current.top + anchor.offset - clippedTop()
                if (target > el.scrollHeight - el.clientHeight + 0.5 && retainedTop.value !== target) {
                    // The newly visible space can extend beyond the end of the
                    // transcript. Make the old first line reachable before paint.
                    retainedTop.value = target
                    nextTick(restore)
                    return
                }
            }
            scroller.setScrollTop(target)
            pending.revision = scroller.getScrollRevision()
        }

        function settle() {
            if (frame !== null) win.cancelAnimationFrame(frame)
            // Let the virtual rows measure after the viewport and composer resize.
            frame = win.requestAnimationFrame(() => {
                restore()
                if (!pending) return
                frame = win.requestAnimationFrame(() => {
                    restore()
                    if (!pending) return
                    finish()
                    onSettled()
                })
            })
        }

        function layout() {
            const previousHeight = height
            height = viewHeight()
            const previousPan = pan
            pan = viewport?.offsetTop ?? 0
            if (width !== win.innerWidth || (viewport && viewport.scale !== 1)) {
                width = win.innerWidth
                closedHeight = null
                reading = null
                readingRow.value = null
                finish()
                return
            }
            if ((height !== previousHeight || pan !== previousPan) && reading && !scroller.suspended) {
                const field = el.ownerDocument.activeElement
                const editing = field?.matches('textarea, input, wa-textarea, wa-input') || field?.isContentEditable
                if (!editing && closedHeight === null) {
                    finish()
                    return
                }
                if (closedHeight === null && height < previousHeight) {
                    closedHeight = previousHeight
                    sendAnchor.releasePlacement()
                } else if (closedHeight !== null && height >= closedHeight) {
                    closedHeight = null
                }
                // An explicit send with the keyboard open still gets its own
                // placement when the keyboard closes.
                if (sendAnchor.anchor.value && (sendAnchor.isApplying() || !sendAnchor.scrolledSinceApply())) {
                    finish()
                    return
                }
                const bottom = reading.bottom && followsBottom()
                if (!pending && reading.seq === seq() && (bottom || reading.anchor)) {
                    pending = { ...reading, bottom, revision: scroller.getScrollRevision() }
                    restoring = true
                    if (pending.bottom) {
                        readingRow.value = null
                        retainedTop.value = null
                        sendAnchor.releaseRestingPosition()
                    } else if (pending.anchor.offset > 0 && !readingRow.value) {
                        // Shrinking a collapsed bubble can hide the line at its saved offset.
                        readingRow.value = { key: pending.anchor.key, clientHeight: pending.clientHeight }
                    }
                }
            }
            if (pending) {
                restore()
                if (pending && (frame === null || previousHeight !== height || previousPan !== pan)) settle()
            } else capture()
        }

        const stop = watch(() => [scroller.observedClientHeight, scroller.totalHeight, seq()], layout, { flush: 'post' })
        el.addEventListener('scroll', capture, { passive: true })
        win.addEventListener('resize', layout)
        viewport?.addEventListener('resize', layout)
        viewport?.addEventListener('scroll', layout)
        capture()
        onCleanup(() => {
            stop()
            win.removeEventListener('resize', layout)
            viewport?.removeEventListener('resize', layout)
            viewport?.removeEventListener('scroll', layout)
            el.removeEventListener('scroll', capture)
            pending = null
            restoring = false
            if (frame !== null) win.cancelAnimationFrame(frame)
        })
    }, { immediate: true, flush: 'post' })

    return { tailHeight, tailContentBelow, readingRow, isRestoring: () => restoring }
}
