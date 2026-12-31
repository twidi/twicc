// Keeps the scroll position of everything scrolled under a root element across the moments the
// browser resets it: a hidden tab or dock panel, a KeepAlive deactivation, a Teleport that
// changes target. The logic and its cost rules are in utils/scrollMemory.js.
import { onActivated, onBeforeUnmount, onDeactivated, onMounted, unref } from 'vue'

import { createScrollMemory } from '../utils/scrollMemory.js'

// `scroll` does not bubble: only a capture listener on the root sees its descendants' scrolls.
const LISTENER_OPTIONS = { capture: true, passive: true }

const browserEnv = {
    now: () => performance.now(),
    setTimer: (fn, ms) => setTimeout(fn, ms),
    clearTimer: (handle) => clearTimeout(handle),
    // A task queued from an animation frame runs once that frame is painted.
    afterPaint: (fn) => requestAnimationFrame(() => setTimeout(fn, 0)),
    createObserver: (callback) => new IntersectionObserver(callback),
}

/**
 * @param {import('vue').Ref<HTMLElement | null>} rootRef - a root element that exists for the
 *   whole life of the component
 * @returns {{ invalidate: () => void }} `invalidate`: call it when elements under the root move
 *   in the document while they stay shown (a Teleport that changes target)
 */
export function useScrollMemory(rootRef) {
    const memory = createScrollMemory(browserEnv)
    let root = null

    onMounted(() => {
        root = unref(rootRef)
        root?.addEventListener('scroll', memory.noteScroll, LISTENER_OPTIONS)
        memory.resume()
    })
    // Under a KeepAlive: no work at all while the view is cached.
    onActivated(memory.resume)
    onDeactivated(memory.suspend)
    onBeforeUnmount(() => {
        memory.suspend()
        root?.removeEventListener('scroll', memory.noteScroll, LISTENER_OPTIONS)
        root = null
    })

    return { invalidate: memory.invalidate }
}
