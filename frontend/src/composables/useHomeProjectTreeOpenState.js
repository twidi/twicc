// The open or closed state of the folders of the home project tree, chosen by
// the user and kept on the device: a map from a folder's path to a boolean. A
// path without an entry takes its default (decided by the tree). One map for
// the whole app.
import { ref, watch } from 'vue'

const STORAGE_KEY = 'twicc-home-project-tree-open'

function readStored() {
    try {
        const stored = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}')
        if (!stored || typeof stored !== 'object' || Array.isArray(stored)) return {}
        return Object.fromEntries(Object.entries(stored).filter(([, value]) => typeof value === 'boolean'))
    } catch {
        return {}
    }
}

let openState = null

/** The stored choices, a ref shared by every caller: `{ [path]: boolean }`. Replace the object to change it. */
export function useHomeProjectTreeOpenState() {
    if (!openState) {
        openState = ref(readStored())
        watch(openState, (value) => {
            try {
                localStorage.setItem(STORAGE_KEY, JSON.stringify(value))
            } catch {
                // Storage unavailable (private mode, quota): the choices last for this page only.
            }
        })
    }
    return openState
}

/** Injection key of the home project tree: `{ isOpen, toggle, select, menuSelect }` for its rows. */
export const HOME_PROJECT_TREE_KEY = Symbol('homeProjectTree')
