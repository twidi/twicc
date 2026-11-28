// frontend/src/utils/statisticsReaders.js
//
// When a statistics view is "displayed" (design
// 2026-11-28-statistics-refresh-traffic §6): a reader kind reads on a
// statistics signal only while at least one reader is registered and the
// document is visible. Otherwise the signal marks the kind stale, and the kind
// reads once when it becomes displayed again.
//
// The document visibility is not `utils/presence.js` (on desktop it means
// recent input: a page watched without input would stop updating) nor
// `isPageActive()` (it requires window focus: a visible second screen would
// stop updating).

import { ref, watch } from 'vue'
import { useDocumentVisibility } from '@vueuse/core'

// One listener for the whole app. Without a `document` (tests) it reads as visible.
const visibility = useDocumentVisibility()
const testOverride = ref(null)

/**
 * Whether the document is visible. Reactive: a `watch` on it re-runs on every change.
 * @returns {boolean}
 */
export function isDocumentVisible() {
    return testOverride.value ?? visibility.value === 'visible'
}

/**
 * Force the document visibility (tests only). `null` restores the real value.
 * @param {boolean|null} value
 */
export function setDocumentVisibleForTests(value) {
    testOverride.value = value
}

// The kinds that have at least one registered reader. Only these can become
// displayed when the document becomes visible. A kind without readers is not
// held here: its owner (a store) can be released.
const liveKinds = new Set()

// One watcher for every kind, created at import: no component instance is
// current then, so it holds none (a watcher created during a component's setup
// or mount would keep that instance alive, even in a detached scope). Sync: the
// read on show starts in the same tick as the change that shows the document.
watch(isDocumentVisible, visible => {
    if (!visible) return
    for (const showIfStale of [...liveKinds]) showIfStale()
}, { flush: 'sync' })

/**
 * A kind of statistics reader: displayed while at least one registration is
 * live and the document is visible.
 * @param {() => unknown} onShow - the read to run once when the kind becomes
 *   displayed with a stale signal.
 * @returns {{ register: () => () => void, isDisplayed: () => boolean, onSignal: (read: () => unknown) => void }}
 */
export function createReaderKind(onShow) {
    let registrations = 0
    let stale = false

    const isDisplayed = () => registrations > 0 && isDocumentVisible()

    // Called when the kind may have just become displayed: the first
    // registration, or the document becoming visible (module watcher).
    function showIfStale() {
        if (!stale || !isDisplayed()) return
        stale = false
        onShow()
    }

    return {
        /** Register one reader; the returned function unregisters it (once). */
        register() {
            let live = true
            registrations++
            if (registrations === 1) {
                liveKinds.add(showIfStale)
                showIfStale()
            }
            return () => {
                if (!live) return
                live = false
                registrations--
                if (registrations === 0) liveKinds.delete(showIfStale)
            }
        },
        isDisplayed,
        /** A statistics signal: read now if displayed, else mark stale. */
        onSignal(read) {
            if (isDisplayed()) read()
            else stale = true
        },
    }
}
