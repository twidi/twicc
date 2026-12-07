// Drag gesture of the home modules (design: docs/plans/2026-12-06-home-modules-design.md).
//
// One Pointer Events gesture for mouse, pen and touch:
// - Mouse: the drag starts once the pointer moves MOUSE_THRESHOLD pixels.
// - Touch and pen: the drag starts after a LONG_PRESS_MS press that stays within
//   TOUCH_TOLERANCE pixels. A finger that moves earlier scrolls the page as
//   usual: the gesture gives up and nothing is dragged. This keeps a scroll
//   from moving modules by accident.
// While the drag is active, the page does not scroll under the finger (see
// utils/scrollLock.js: cancelling touchmove is not enough on Firefox for
// Android), it auto-scrolls near the viewport edges on both axes, and Escape
// cancels it.

import { getReorderScrollParents, getScrollStep } from '../utils/listReorder.js'
import { lockScroll } from '../utils/scrollLock.js'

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
 * @param {() => number} [callbacks.pageInsetTop] - Viewport pixels hidden at the top (a sticky bar):
 *     the page's auto-scroll zone starts below them.
 * @returns {() => void} Cancels the gesture.
 */
export function startDragGesture(event, element, { onPending = () => {}, onStart, onMove, onEnd, pageInsetTop = () => 0 }) {
    if (event.isPrimary === false) return () => {}
    if (event.pointerType === 'mouse' && event.button !== 0) return () => {}

    const doc = element.ownerDocument
    const view = doc.defaultView
    const longPress = needsLongPress(event.pointerType)
    const origin = { x: event.clientX, y: event.clientY }
    const point = { ...origin }
    const page = doc.scrollingElement || doc.documentElement
    // Closest first; the page is the last resort.
    const scrollers = [...new Set([...getReorderScrollParents(element, view).filter((node) => node !== page), page])]
    let scrollLock = null
    // Auto-scroll waits for a first move: a module pressed near an edge does not scroll away at once.
    let activationPoint = null
    let leftActivationPoint = false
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
        if (longPress) {
            scrollLock = lockScroll(scrollers)
            view.navigator?.vibrate?.(10)
        }
        activationPoint = { ...point }
        onStart({ ...point })
    }

    /** The visible box of a scroller, in viewport coordinates. */
    function scrollArea(scroller) {
        if (scroller === page) {
            return { left: 0, top: Math.min(Math.max(0, pageInsetTop()), view.innerHeight / 2), right: view.innerWidth, bottom: view.innerHeight }
        }
        const rect = scroller.getBoundingClientRect()
        return {
            left: Math.max(0, rect.left), top: Math.max(0, rect.top),
            right: Math.min(view.innerWidth, rect.right), bottom: Math.min(view.innerHeight, rect.bottom),
        }
    }

    /** The auto-scroll steps of a scroller at the pointer: each axis only within the other's band. */
    function steps(scroller) {
        const area = scrollArea(scroller)
        return {
            dx: point.y >= area.top && point.y <= area.bottom ? getScrollStep(point.x, area.left, area.right) : 0,
            dy: point.x >= area.left && point.x <= area.right ? getScrollStep(point.y, area.top, area.bottom) : 0,
        }
    }

    // Auto-scroll: a frame runs only while the pointer sits in an edge zone and
    // something can still scroll that way.
    function schedule() {
        if (frame !== null || ended || !active || !leftActivationPoint) return
        if (scrollers.some((scroller) => { const { dx, dy } = steps(scroller); return dx || dy })) {
            frame = view.requestAnimationFrame(tick)
        }
    }

    function tick() {
        frame = null
        if (ended) return
        // Scroll the closest container that can still move that way.
        for (const scroller of scrollers) {
            const { dx, dy } = steps(scroller)
            if ((dx || dy) && scrollBy(scroller, dx, dy)) {
                onMove({ ...point })
                schedule()
                return
            }
        }
    }

    function scrollBy(scroller, dx, dy) {
        if (scrollLock) return scrollLock.scrollBy(scroller, dx, dy)
        const { scrollLeft, scrollTop } = scroller
        scroller.scrollLeft += dx
        scroller.scrollTop += dy
        return scroller.scrollLeft !== scrollLeft || scroller.scrollTop !== scrollTop
    }

    function move(pointer) {
        if (pointer.pointerId !== event.pointerId) return
        point.x = pointer.clientX
        point.y = pointer.clientY
        if (!active) {
            const distance = Math.hypot(point.x - origin.x, point.y - origin.y)
            if (longPress) {
                if (distance > TOUCH_TOLERANCE) finish(false)
            } else if (distance >= MOUSE_THRESHOLD) {
                activate()
            }
            return
        }
        pointer.preventDefault()
        if (!leftActivationPoint) {
            leftActivationPoint = Math.hypot(point.x - activationPoint.x, point.y - activationPoint.y) > TOUCH_TOLERANCE
        }
        onMove({ ...point })
        schedule()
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
        if (!active) return
        if (touch.cancelable) touch.preventDefault()
        scrollLock?.keep()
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
        scrollLock?.release()
        scrollLock = null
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
