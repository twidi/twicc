// When a home module is "ready" (design: docs/plans/2026-12-06-home-modules-design.md,
// "Loading"). The grid shows a placeholder in a module's place until the module is
// ready, then shows the module. A module is ready once mounted, unless something
// inside it holds it: a module (or a component inside one) that loads its own data
// calls `holdHomeModuleUntil(isLoaded)` in its setup, and the module waits for that
// data. Outside a home module, the call does nothing.

import { inject, onBeforeUnmount, onMounted, watch } from 'vue'

/** Injection key of a module's host: `{ hold() => release }`. */
export const HOME_MODULE_READY = Symbol('homeModuleReady')

/**
 * Hold the home module this component sits in until `isLoaded()` is true. Call it in
 * setup. `isLoaded` is first read once the component is mounted (after its own
 * earlier `onMounted` hooks, so a load they start counts), then watched.
 */
export function holdHomeModuleUntil(isLoaded) {
    const host = inject(HOME_MODULE_READY, null)
    if (!host) return
    const release = host.hold()
    let stop = null
    onMounted(() => {
        if (isLoaded()) {
            release()
            return
        }
        stop = watch(isLoaded, (loaded) => {
            if (!loaded) return
            stop?.()
            stop = null
            release()
        })
    })
    onBeforeUnmount(() => {
        stop?.()
        release()
    })
}
