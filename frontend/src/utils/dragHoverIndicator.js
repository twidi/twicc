// Spring-loaded drag hover: a drag that rests on a target for DRAG_HOVER_DELAY
// opens it. A wa-progress-ring follows the cursor and fills up during the delay.
// Shared by the native drag (files, text: composables/useDragHover.js) and the
// sidebar session drag (composables/useSessionLinkDrag.js). Only one ring exists
// at a time: a new one replaces the previous one.

import { i18n } from '../i18n/index.js'

export const DRAG_HOVER_DELAY = 1000

let indicatorEl = null
let animationFrame = null

/** Show the ring at the cursor and fill it from 0 to 100% over `delay` ms. */
export function showDragHoverIndicator(x, y, delay = DRAG_HOVER_DELAY) {
    hideDragHoverIndicator()
    const el = document.createElement('wa-progress-ring')
    el.value = 0
    el.label = i18n.global.t('navigation.dragHover.switching')
    el.className = 'drag-hover-indicator'
    el.style.setProperty('--x', x)
    el.style.setProperty('--y', y)
    document.body.appendChild(el)
    indicatorEl = el

    const start = performance.now()
    function tick(now) {
        if (indicatorEl !== el) return
        const progress = Math.min(100, ((now - start) / delay) * 100)
        el.value = progress
        animationFrame = progress < 100 ? requestAnimationFrame(tick) : null
    }
    animationFrame = requestAnimationFrame(tick)
}

/** Keep the ring next to the cursor. */
export function moveDragHoverIndicator(x, y) {
    if (!indicatorEl) return
    indicatorEl.style.setProperty('--x', x)
    indicatorEl.style.setProperty('--y', y)
}

export function hideDragHoverIndicator() {
    if (animationFrame) {
        cancelAnimationFrame(animationFrame)
        animationFrame = null
    }
    if (indicatorEl) {
        indicatorEl.remove()
        indicatorEl = null
    }
}
