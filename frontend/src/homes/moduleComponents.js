// The components of the home module types, loaded once for the whole app (not per
// grid): back on the home, or on another home, a module whose code is already here
// mounts at once, with no placeholder (see HomeModuleHost.vue).

import { getHomeModuleType } from './moduleRegistry.js'

const loaded = new Map()
const pending = new Map()

/** The component of `type` if its code is already loaded, else null. */
export function loadedHomeModuleComponent(type) {
    return loaded.get(type) || null
}

/** The component of `type`, loaded once. Rejects for an unknown type or a failed import. */
export function loadHomeModuleComponent(type) {
    if (loaded.has(type)) return Promise.resolve(loaded.get(type))
    if (!pending.has(type)) {
        const entry = getHomeModuleType(type)
        const promise = entry
            ? entry.load().then((module) => {
                const component = module.default || module
                loaded.set(type, component)
                return component
            })
            : Promise.reject(new Error(`Unknown home module type: ${type}`))
        // A failed import can be tried again on the next mount.
        promise.catch(() => pending.delete(type))
        pending.set(type, promise)
    }
    return pending.get(type)
}
