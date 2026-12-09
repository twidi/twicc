// Last measured height of each home module, kept on the device (design:
// docs/plans/2026-12-06-home-modules-design.md, "Loading"). The grid gives a
// module's placeholder this height while the module loads, so a known home is
// laid out at once and barely moves when its modules arrive. It is only the
// placeholder's height: the module then takes its real height.
//
// One entry per home, module, span and column count (a module is not as high
// in a narrow column as in a wide one), in rem (it follows the font size).
// Local only, never synced: the heights belong to this screen.

const STORAGE_KEY = 'twicc-home-module-heights'
/** The entries kept at most: the oldest written go first. */
export const MAX_HEIGHT_ENTRIES = 300
/** Writes to the storage wait this long after the last change (a module that keeps moving writes once). */
export const HEIGHT_WRITE_DELAY_MS = 1000
/** A smaller change than this (rem) is not worth a write. */
const MIN_CHANGE_REM = 0.1

let heights = null
let writeTimer = null

function load() {
    if (heights) return heights
    heights = new Map()
    try {
        const stored = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}')
        if (stored && typeof stored === 'object' && !Array.isArray(stored)) {
            for (const [key, value] of Object.entries(stored)) {
                if (typeof value === 'number' && Number.isFinite(value) && value >= 0) heights.set(key, value)
            }
        }
    } catch {
        // Unreadable storage: start empty.
    }
    return heights
}

function persist() {
    writeTimer = null
    try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(Object.fromEntries(load())))
    } catch {
        // Storage unavailable (private mode, quota): the heights last for this page only.
    }
}

/**
 * The key of one module's height: home, module, effective span, column count, and its maximum-height
 * level (left out for the default level, so an entry saved before the levels existed still reads).
 */
export function moduleHeightKey(homeId, moduleKey, span, columns, height = null) {
    return `${homeId}|${moduleKey}|${span}|${columns}${height ? `|${height}` : ''}`
}

/** The stored height (rem) for `key`, or null. */
export function readModuleHeight(key) {
    const value = load().get(key)
    return value === undefined ? null : value
}

/** Store `rem` for `key`. The newest entries are kept; the storage is written after a quiet delay. */
export function writeModuleHeight(key, rem) {
    const map = load()
    const value = Math.round(rem * 100) / 100
    const previous = map.get(key)
    if (previous !== undefined && Math.abs(previous - value) < MIN_CHANGE_REM) return
    // Re-insert: the Map's order is the write order, oldest first.
    map.delete(key)
    map.set(key, value)
    while (map.size > MAX_HEIGHT_ENTRIES) map.delete(map.keys().next().value)
    if (writeTimer) clearTimeout(writeTimer)
    writeTimer = setTimeout(persist, HEIGHT_WRITE_DELAY_MS)
}

/** Tests only: forget the in-memory copy and any pending write. */
export function resetModuleHeightCache() {
    if (writeTimer) clearTimeout(writeTimer)
    writeTimer = null
    heights = null
}
