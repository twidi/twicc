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

import { effectScope, ref, watch } from 'vue'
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

/**
 * A kind of statistics reader: displayed while at least one registration is
 * live and the document is visible.
 * @param {() => unknown} onShow - the read to run once when the kind becomes
 *   displayed with a stale signal.
 * @returns {{ register: () => () => void, isDisplayed: () => boolean, onSignal: (read: () => unknown) => void }}
 */
export function createReaderKind(onShow) {
    const registrations = ref(0)
    let stale = false

    const isDisplayed = () => registrations.value > 0 && isDocumentVisible()

    // Sync: the read on show starts in the same tick as the change that shows the kind.
    // Detached scope: the kind is often created during a component's setup or
    // mount (a lazy store kind), and must not stop when that component unmounts.
    effectScope(true).run(() => watch(isDisplayed, displayed => {
        if (!displayed || !stale) return
        stale = false
        onShow()
    }, { flush: 'sync' }))

    return {
        /** Register one reader; the returned function unregisters it (once). */
        register() {
            let live = true
            registrations.value++
            return () => {
                if (!live) return
                live = false
                registrations.value--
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
