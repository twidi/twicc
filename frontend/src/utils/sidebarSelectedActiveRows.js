// The session list's registry of mounted rows that are open and drawn as selected (multi-select
// or armed link drag), for the gliding ink's `glide-ink--selected-active` class (SessionList.vue).
// A class on the ink replaced a `:has(.sidebar-row-wrapper--selected .sidebar-row--active)` on the
// list, which made every DOM mutation of the page restyle it.
import { inject, onBeforeUnmount, watch } from 'vue'

/** The provide/inject key of the registry (a reactive Set, provided by SessionList.vue). */
export const SELECTED_ACTIVE_ROWS_KEY = 'sidebarSelectedActiveRows'

/**
 * Register the calling row in the list's registry while `isSelectedActive()` is true and the row
 * is mounted. Outside a session list (no registry provided) it does nothing.
 */
export function registerSelectedActiveRow(isSelectedActive) {
    const rows = inject(SELECTED_ACTIVE_ROWS_KEY, null)
    if (!rows) return
    const token = Symbol('row')
    watch(isSelectedActive, (on) => {
        if (on) rows.add(token)
        else rows.delete(token)
    }, { immediate: true, flush: 'sync' })
    onBeforeUnmount(() => rows.delete(token))
}
