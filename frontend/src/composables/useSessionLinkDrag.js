// Shared session drag state and the registry of chats that can receive a link.

import { computed, nextTick, reactive, shallowReactive } from 'vue'
import { useRoute } from 'vue-router'
import { useFramePoolStore } from '../stores/framePool.js'
import {
    DRAG_HOVER_DELAY, hideDragHoverIndicator, moveDragHoverIndicator, showDragHoverIndicator,
} from '../utils/dragHoverIndicator.js'
import { getScrollStep } from '../utils/listReorder.js'

// sessionId -> { el: () => HTMLElement | null, insert: (markdown, { input }) => Promise<boolean> }
// Shallow: entries stay raw objects, so an unregister can compare them by identity.
const composers = shallowReactive(new Map())

/**
 * Register the chat of `sessionId` as able to receive a session link. Returns
 * the unregister function; an older unregister never removes a newer entry.
 */
export function registerSessionLinkComposer(sessionId, entry) {
    composers.set(sessionId, entry)
    return () => {
        if (composers.get(sessionId) === entry) composers.delete(sessionId)
    }
}

export function getSessionLinkComposer(sessionId) {
    return (sessionId && composers.get(sessionId)) || null
}

/**
 * The session that receives a link: the session open in the main pane, when
 * its chat shows a composer. Null otherwise.
 */
export function useSessionLinkTarget(route = useRoute()) {
    const targetSessionId = computed(() => {
        const id = route.params.sessionId
        return id && composers.has(id) ? id : null
    })
    return { targetSessionId }
}

// Eligible destinations drive feedback in the chat and the sidebar.
export const sessionLinkDrag = reactive({
    session: null, x: 0, y: 0, pointerType: null, overSessionId: null, overSidebarSessionId: null,
})

// A release counts as a drop only after this much travel since the drag started:
// in the narrow layout the finger is already over the chat when the drawer closes.
const MIN_DROP_TRAVEL = 10
// Elements of the chat that can receive a dropped link carry this attribute.
export const SESSION_LINK_DROP_ATTR = 'data-session-link-drop'
export const SIDEBAR_SESSION_DROP_ATTR = 'data-sidebar-session-drop'
// The rail and the floating button that reopen the narrow drawer carry this attribute.
export const SESSION_DRAG_REOPEN_ATTR = 'data-session-drag-reopen'

let active = null
let nextDragId = 0

// No hit test before the travel threshold, nor while the drawer animates open or closed.
function elementAt(x, y) {
    if (active.travel < MIN_DROP_TRAVEL || active.drawerFlush) return null
    return document.elementFromPoint(x, y)
}

function destinationAt(element) {
    if (!element) return null
    const { session } = sessionLinkDrag
    const { sidebarDrop } = active
    if (sidebarDrop) {
        const row = element.closest(`[${SIDEBAR_SESSION_DROP_ATTR}]`)
        if (row) {
            if (!sidebarDrop.root.contains(row)) return null
            const id = row.getAttribute(SIDEBAR_SESSION_DROP_ATTR)
            if (!id) return null
            return { kind: 'sidebar', id, eligibility: sidebarDrop.eligibility(session.id, id) }
        }
    }

    const zone = element.closest(`[${SESSION_LINK_DROP_ATTR}]`)
    const id = zone?.getAttribute(SESSION_LINK_DROP_ATTR)
    const composer = id !== session.id && getSessionLinkComposer(id)
    return composer ? { kind: 'chat', id, composer } : null
}

function moveTo(x, y) {
    if (active.releasing) return
    recordPoint(x, y)
    exitSidebarToChat(x, y)
    refreshDestination()
    scheduleAutoScroll()
}

// The list keeps its scroll pin across the handoff: the drag can reopen the drawer.
function exitSidebarToChat(x, y) {
    const drag = active
    if (drag.travel < MIN_DROP_TRAVEL || drag.exitedToChat || !drag.sidebarDrop?.exitToChat?.(drag.dragId, x, y)) return
    drag.exitedToChat = true
    waitForDrawer(drag)
}

function reopenSidebar(drag) {
    if (!drag.sidebarDrop.reopen(drag.dragId)) return
    drag.exitedToChat = false
    waitForDrawer(drag)
}

// Hit tests wait until Vue applies the drawer change.
function waitForDrawer(drag) {
    const flush = nextTick(() => {
        if (drag.drawerFlush !== flush) return
        drag.drawerFlush = null
        if (active === drag && !drag.releasing) refreshDestination()
    })
    drag.drawerFlush = flush
}

function refreshDestination() {
    const { x, y } = sessionLinkDrag
    const element = elementAt(x, y)
    const destination = destinationAt(element)
    sessionLinkDrag.overSessionId = destination?.kind === 'chat' ? destination.id : null
    sessionLinkDrag.overSidebarSessionId = destination?.kind === 'sidebar' && destination.eligibility === 'eligible'
        ? destination.id : null
    refreshSpring(springTargetAt(element))
}

// Spring-loaded hover, as for a native drag (composables/useDragHover.js): a drag
// that rests on a sidebar row opens that session. After the handoff to the chat, a
// drag that rests on the rail or the floating button reopens the drawer.
function springTargetAt(element) {
    const drag = active
    const sidebar = drag.sidebarDrop
    if (!element || !sidebar) return null
    if (drag.exitedToChat) {
        return sidebar.reopen && element.closest(`[${SESSION_DRAG_REOPEN_ATTR}]`)
            ? { key: 'reopen', activate: () => reopenSidebar(drag) } : null
    }
    if (!sidebar.open) return null
    const row = element.closest(`[${SIDEBAR_SESSION_DROP_ATTR}]`)
    const id = row && sidebar.root.contains(row) ? row.getAttribute(SIDEBAR_SESSION_DROP_ATTR) : null
    if (!id || id === sessionLinkDrag.session.id || sidebar.canOpen?.(id) === false) return null
    return { key: id, activate: () => sidebar.open(id) }
}

// The timer restarts only when the target changes. Once activated, the target
// stays inert until the drag leaves it.
function refreshSpring(target) {
    const drag = active
    const { x, y } = sessionLinkDrag
    if ((target?.key ?? null) === drag.springKey) {
        if (drag.springTimer !== null) moveDragHoverIndicator(x, y)
        return
    }
    stopSpring(drag)
    if (!target) return
    drag.springKey = target.key
    showDragHoverIndicator(x, y, DRAG_HOVER_DELAY)
    drag.springTimer = setTimeout(() => {
        drag.springTimer = null
        hideDragHoverIndicator()
        if (active === drag && !drag.releasing) target.activate()
    }, DRAG_HOVER_DELAY)
}

function stopSpring(drag) {
    drag.springKey = null
    if (drag.springTimer === null) return
    clearTimeout(drag.springTimer)
    drag.springTimer = null
    hideDragHoverIndicator()
}

function onSidebarScroll() {
    const drag = active
    refreshDestination()
    // VirtualScroller requeues its frame on each scroll. Requeue this one as
    // well, so Vue can flush the latest range before the trailing hit test.
    if (drag.sidebarScrollFrame !== null) window.cancelAnimationFrame(drag.sidebarScrollFrame)
    drag.sidebarScrollFrame = window.requestAnimationFrame(() => {
        drag.sidebarScrollFrame = null
        nextTick(() => {
            if (active === drag) refreshDestination()
        })
    })
}

// A drag from the sidebar scrolls the list when the pointer nears its top or
// bottom edge, so a row out of view can be reached (to group or to open it). Only while the pointer is over the
// list's width: a drag on its way to the chat leaves the list alone. A frame
// runs only while there is something to scroll.
function autoScrollStep(drag) {
    const root = drag.sidebarDrop?.root
    if (!root?.isConnected || drag.releasing || drag.exitedToChat || drag.travel < MIN_DROP_TRAVEL) return 0
    const { x, y } = sessionLinkDrag
    const rect = root.getBoundingClientRect()
    if (x < rect.left || x > rect.right) return 0
    return getScrollStep(y, Math.max(0, rect.top), Math.min(window.innerHeight, rect.bottom))
}

function scheduleAutoScroll() {
    const drag = active
    if (!drag || drag.autoScrollFrame !== null || !autoScrollStep(drag)) return
    drag.autoScrollFrame = window.requestAnimationFrame(() => {
        drag.autoScrollFrame = null
        if (active !== drag) return
        const step = autoScrollStep(drag)
        if (!step) return
        const root = drag.sidebarDrop.root
        // A touch drag pins the list: scroll through the pin, which keeps the new position.
        let moved
        if (drag.scrollListBy) moved = drag.scrollListBy(root, step)
        else {
            const before = root.scrollTop
            root.scrollTop += step
            moved = root.scrollTop !== before
        }
        // At the list's end, wait for the next move.
        if (moved) scheduleAutoScroll()
    })
}

function recordPoint(x, y) {
    active.travel += Math.hypot(x - sessionLinkDrag.x, y - sessionLinkDrag.y)
    sessionLinkDrag.x = x
    sessionLinkDrag.y = y
}

async function release(x, y) {
    const drag = active
    if (drag.releasing) return
    drag.releasing = true
    stopSpring(drag)
    const { dragId, sidebarDrop } = drag
    const { session, pointerType } = sessionLinkDrag
    let inserted = false
    let grouped = false
    try {
        // The pointer and the row at this point can both have changed since the last move.
        recordPoint(x, y)
        exitSidebarToChat(x, y)
        // The drawer can still intercept hit tests until Vue applies the close.
        while (drag.drawerFlush) await drag.drawerFlush
        if (active !== drag) return
        const destination = destinationAt(elementAt(x, y))
        finish()
        if (destination?.kind === 'chat') {
            inserted = await destination.composer.insert(session.markdown, { input: pointerType === 'mouse' ? 'mouse' : 'touch' })
        } else if (destination?.eligibility === 'eligible') {
            grouped = await sidebarDrop.move(session.id, destination.id)
        } else if (destination?.eligibility === 'cycle') {
            sidebarDrop.rejectCycle()
        }
    } catch (error) {
        console.error('Failed to complete the session drag', error)
    } finally {
        if (active === drag) finish()
        if (!drag.cancelled) notifyEnd(dragId, inserted, grouped)
    }
}

// Mouse: pointer events.
function onPointerMove(event) {
    if (event.pointerId !== active.pointerId) return
    event.preventDefault()
    moveTo(event.clientX, event.clientY)
}

function onPointerUp(event) {
    if (event.pointerId === active.pointerId) release(event.clientX, event.clientY)
}

function onPointerCancel(event) {
    if (event.pointerId === active.pointerId) cancelSessionLinkDrag()
}

// Touch: touch events, which keep coming even when the browser scrolls the list
// under the finger (pointer events would be cancelled). Only the initiating finger
// can move and release this drag.
function activeTouch(touches) {
    const touch = touches[0]
    return touches.length === 1 && (active.touchId == null || touch.identifier === active.touchId) ? touch : null
}

function onTouchMove(event) {
    const touch = activeTouch(event.touches)
    if (!touch) return cancelSessionLinkDrag()
    moveTo(touch.clientX, touch.clientY)
}

function onTouchEnd(event) {
    if (event.type === 'touchcancel' || event.touches.length > 0) return cancelSessionLinkDrag()
    const touch = activeTouch(event.changedTouches)
    if (touch) release(touch.clientX, touch.clientY)
    else cancelSessionLinkDrag()
}

function onKeydown(event) {
    if (event.key !== 'Escape') return
    event.preventDefault()
    cancelSessionLinkDrag()
}

// A drag that ends over another element of the page must not click it.
function onCapturedClick(event) {
    if (Date.now() >= suppressClickUntil) return
    event.preventDefault()
    event.stopPropagation()
}
let suppressClickUntil = 0
let clickGuardInstalled = false

function releaseScrollPin(drag) {
    const releasePin = drag.releaseScrollPin
    drag.releaseScrollPin = null
    drag.scrollListBy = null
    releasePin?.()
}

function finish() {
    stopSpring(active)
    active.sidebarDrop?.root.removeEventListener('scroll', onSidebarScroll)
    if (active.sidebarScrollFrame !== null) window.cancelAnimationFrame(active.sidebarScrollFrame)
    if (active.autoScrollFrame !== null) window.cancelAnimationFrame(active.autoScrollFrame)
    window.removeEventListener('pointermove', onPointerMove)
    window.removeEventListener('pointerup', onPointerUp)
    window.removeEventListener('pointercancel', onPointerCancel)
    window.removeEventListener('touchstart', cancelSessionLinkDrag, true)
    window.removeEventListener('touchmove', onTouchMove)
    window.removeEventListener('touchend', onTouchEnd)
    window.removeEventListener('touchcancel', onTouchEnd)
    window.removeEventListener('keydown', onKeydown)
    releaseScrollPin(active)
    document.body.style.userSelect = active.previousUserSelect
    document.body.classList.remove('session-link-dragging')
    active.framePool.endDividerDrag()
    suppressClickUntil = Date.now() + 500
    active = null
    Object.assign(sessionLinkDrag, { session: null, pointerType: null, overSessionId: null, overSidebarSessionId: null })
}

function notifyEnd(dragId, inserted = false, grouped = false) {
    window.dispatchEvent(new CustomEvent('twicc:session-link-drag-end', { detail: { dragId, inserted, grouped } }))
}

/**
 * Start dragging a sidebar session, followed on the window: pointer events for
 * the mouse (`pointerId` required), touch events for touch. `session` is
 * `{ id, title, projectId, markdown }`.
 * The optional `sidebarDrop` adapter comes with a drag from the sidebar list. It
 * provides the list root, live grouping eligibility (`invalid` outside the tree),
 * move and cycle feedback, the spring-loaded opening of a row (`canOpen`, `open`),
 * and the narrow drawer handoff (`exitToChat`, `reopen`). With it, the drawer
 * stays open at the start (`keepsSidebar` in the start event). Start and end
 * events identify this drag so the mobile drawer can coordinate its state.
 * @param {{ id: string, title: string, projectId: string, markdown: string }} session
 * @param {{
 *     pointerId?: number, pointerType: string, touchId?: number, x: number, y: number,
 *     releaseScrollPin?: () => void,
 *     scrollListBy?: (element: HTMLElement, dy: number) => boolean,
 *     sidebarDrop?: {
 *         root: HTMLElement,
 *         eligibility: (sourceId: string, targetId: string) => 'eligible' | 'same_parent' | 'cycle' | 'invalid',
 *         move: (sourceId: string, targetId: string) => Promise<boolean>,
 *         rejectCycle: () => void,
 *         canOpen?: (sessionId: string) => boolean,
 *         open?: (sessionId: string) => void,
 *         exitToChat?: (dragId: number, x: number, y: number) => boolean,
 *         reopen?: (dragId: number) => boolean,
 *     } | null,
 * }} options
 * @returns {() => void} Cancel this drag if it is still active.
 */
export function startSessionLinkDrag(session, { pointerId, pointerType, touchId, x, y, sidebarDrop, releaseScrollPin, scrollListBy }) {
    if (active) cancelSessionLinkDrag()
    if (!clickGuardInstalled) {
        window.addEventListener('click', onCapturedClick, true)
        clickGuardInstalled = true
    }
    // Like the layout tab drag: the pooled iframes (inline artifacts, previews) stop taking
    // pointer events, so the drag keeps receiving them and sees the chat under an iframe.
    const framePool = useFramePoolStore()
    framePool.beginDividerDrag()
    const dragId = ++nextDragId
    active = {
        dragId, pointerId, touchId, sidebarDrop, sidebarScrollFrame: null, autoScrollFrame: null, travel: 0,
        releaseScrollPin, scrollListBy, releasing: false, cancelled: false, exitedToChat: false, drawerFlush: null,
        springKey: null, springTimer: null,
        previousUserSelect: document.body.style.userSelect, framePool,
    }
    Object.assign(sessionLinkDrag, { session, x, y, pointerType })
    document.body.style.userSelect = 'none'
    document.body.classList.add('session-link-dragging')
    // The virtual scroller can move a different row under a stationary pointer.
    sidebarDrop?.root.addEventListener('scroll', onSidebarScroll, { passive: true })
    if (pointerType === 'mouse') {
        window.addEventListener('pointermove', onPointerMove, { passive: false })
        window.addEventListener('pointerup', onPointerUp)
        window.addEventListener('pointercancel', onPointerCancel)
    } else {
        window.addEventListener('touchstart', cancelSessionLinkDrag, { capture: true, passive: true })
        window.addEventListener('touchmove', onTouchMove, { passive: true })
        window.addEventListener('touchend', onTouchEnd)
        window.addEventListener('touchcancel', onTouchEnd)
    }
    window.addEventListener('keydown', onKeydown)
    window.dispatchEvent(new CustomEvent('twicc:session-link-drag-start', { detail: { dragId, keepsSidebar: !!sidebarDrop } }))
    return () => {
        if (active?.dragId === dragId) cancelSessionLinkDrag()
    }
}

export function cancelSessionLinkDrag() {
    if (!active) return
    const { dragId } = active
    active.cancelled = true
    finish()
    notifyEnd(dragId)
}

export function isSessionLinkDragActive() {
    return !!active
}
