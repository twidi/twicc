import { nextTick } from 'vue'

/**
 * A navigation can hide the element that holds DOM full screen: a pooled
 * artifact iframe (kept alive with `visibility: hidden`) or a `<video>` in a
 * pane that stays mounted. The document stays in full screen. The hidden top
 * layer element keeps covering the page, so the whole UI stops answering, and
 * a mobile app has no Escape key to leave it.
 *
 * Leave full screen when its element is no longer visible. A visible full
 * screen element stays untouched.
 *
 * Returns true when it asked the browser to leave full screen.
 */
export function exitHiddenFullscreen(doc = document) {
    const element = doc.fullscreenElement
    if (!element || typeof doc.exitFullscreen !== 'function') return false
    // Without checkVisibility (old engines), keep the full screen: never guess.
    const visible = element.isConnected && (typeof element.checkVisibility !== 'function'
        || element.checkVisibility({ visibilityProperty: true }))
    if (visible) return false
    doc.exitFullscreen().catch(() => {})
    return true
}

/**
 * Check after each navigation, once the new route has rendered and hidden
 * what it hides. Costs nothing outside full screen.
 */
export function registerFullscreenGuard(router) {
    router.afterEach(async () => {
        if (!document.fullscreenElement) return
        await nextTick()
        requestAnimationFrame(() => exitHiddenFullscreen())
    })
}
