// Drag gesture of the home modules (design: docs/plans/2026-12-06-home-modules-design.md).
//
// One Pointer Events gesture for mouse, pen and touch:
// - Mouse: the drag starts once the pointer moves MOUSE_THRESHOLD pixels.
// - Touch and pen: the drag starts after a LONG_PRESS_MS press that stays within
//   TOUCH_TOLERANCE pixels. A finger that moves earlier scrolls the page as
//   usual: the gesture gives up and nothing is dragged. This keeps a scroll
//   from moving modules by accident.
// While the drag is active, the page does not scroll under the finger
// (touchmove is cancelled), it auto-scrolls near the viewport edges, and Escape
// cancels it.

import { getReorderScrollParents, getScrollStep } from '../utils/listReorder.js'

export const LONG_PRESS_MS = 400
export const TOUCH_TOLERANCE = 8
export const MOUSE_THRESHOLD = 4

/** Whether a pointer type needs the long press. */
export function needsLongPress(pointerType) {
    return pointerType === 'touch' || pointerType === 'pen'
}

/**
 * Start watching a pointer for a drag.
 *
 * @param {PointerEvent} event - The pointerdown event.
 * @param {HTMLElement} element - The element the gesture belongs to (gets the pointer capture).
 * @param {Object} callbacks
 * @param {(pending: boolean) => void} [callbacks.onPending] - A long press started / ended without a drag.
 * @param {(point: {x, y}) => void} callbacks.onStart - The drag starts (viewport coordinates).
 * @param {(point: {x, y}) => void} callbacks.onMove - The pointer moved, or the page scrolled under it.
 * @param {(commit: boolean) => void} callbacks.onEnd - The drag ends: dropped (true) or cancelled (false).
 * @returns {() => void} Cancels the gesture.
 */
export function startDragGesture(event, element, { onPending = () => {}, onStart, onMove, onEnd }) {
    if (event.isPrimary === false) return () => {}
    if (event.pointerType === 'mouse' && event.button !== 0) return () => {}

    const doc = element.ownerDocument
    const view = doc.defaultView
    const longPress = needsLongPress(event.pointerType)
    const origin = { x: event.clientX, y: event.clientY }
    const point = { ...origin }
    const parents = getReorderScrollParents(element, view)
    let active = false
    let ended = false
    let timer = null
    let frame = null

    if (event.pointerType === 'mouse') event.preventDefault()

    function activate() {
        if (ended || active) return
        active = true
        timer = null
        onPending(false)
        try { element.setPointerCapture(event.pointerId) } catch { /* the pointer is gone */ }
        if (longPress) view.navigator?.vibrate?.(10)
        onStart({ ...point })
        frame = view.requestAnimationFrame(tick)
    }

    function tick() {
        if (ended) return
        // Scroll the closest ancestor that can still move; the document is the last resort.
        let scrolled = false
        for (const parent of parents) {
            const rect = parent.getBoundingClientRect()
            const step = getScrollStep(point.y, Math.max(0, rect.top), Math.min(view.innerHeight, rect.bottom))
            const before = parent.scrollTop
            parent.scrollTop += step
            if (parent.scrollTop !== before) { scrolled = true; break }
        }
        if (!scrolled) {
            const step = getScrollStep(point.y, 0, view.innerHeight)
            if (step) {
                const before = view.scrollY
                view.scrollBy(0, step)
                scrolled = view.scrollY !== before
            }
        }
        if (scrolled) onMove({ ...point })
        frame = view.requestAnimationFrame(tick)
    }

    function move(pointer) {
        if (pointer.pointerId !== event.pointerId) return
        point.x = pointer.clientX
        point.y = pointer.clientY
        const distance = Math.hypot(point.x - origin.x, point.y - origin.y)
        if (!active) {
            if (longPress) {
                if (distance > TOUCH_TOLERANCE) finish(false)
            } else if (distance >= MOUSE_THRESHOLD) {
                activate()
            }
            return
        }
        pointer.preventDefault()
        onMove({ ...point })
    }

    function up(pointer) {
        if (pointer.pointerId !== event.pointerId) return
        finish(true)
    }

    function cancel(pointer) {
        if (pointer?.pointerId === undefined || pointer.pointerId === event.pointerId) finish(false)
    }

    function keydown(key) {
        if (key.key !== 'Escape' || !active) return
        key.preventDefault()
        key.stopPropagation()
        finish(false)
    }

    // An active touch drag owns the finger: the page must not scroll, and the
    // long press must not open the context menu.
    function touchmove(touch) {
        if (active && touch.cancelable) touch.preventDefault()
    }

    function contextmenu(menu) {
        if (longPress) menu.preventDefault()
    }

    function finish(commit) {
        if (ended) return
        ended = true
        if (timer !== null) view.clearTimeout(timer)
        if (frame !== null) view.cancelAnimationFrame(frame)
        doc.removeEventListener('pointermove', move, true)
        doc.removeEventListener('pointerup', up, true)
        doc.removeEventListener('pointercancel', cancel, true)
        doc.removeEventListener('keydown', keydown, true)
        doc.removeEventListener('touchmove', touchmove, true)
        doc.removeEventListener('contextmenu', contextmenu, true)
        view.removeEventListener('blur', cancel)
        try {
            if (element.hasPointerCapture?.(event.pointerId)) element.releasePointerCapture(event.pointerId)
        } catch { /* the pointer is gone */ }
        if (active) onEnd(commit)
        else onPending(false)
    }

    doc.addEventListener('pointermove', move, { capture: true, passive: false })
    doc.addEventListener('pointerup', up, true)
    doc.addEventListener('pointercancel', cancel, true)
    doc.addEventListener('keydown', keydown, true)
    doc.addEventListener('touchmove', touchmove, { capture: true, passive: false })
    doc.addEventListener('contextmenu', contextmenu, true)
    view.addEventListener('blur', cancel)
    if (longPress) {
        onPending(true)
        timer = view.setTimeout(activate, LONG_PRESS_MS)
    }
    return () => finish(false)
}
