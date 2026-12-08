// The order in which the modules of a home grid enter once ready (HomeModuleHost.vue):
// the modules ready close together enter one after the other, a little apart; a
// module ready after a quiet moment enters at once. Pure: the grid provides one
// counter per grid.

/** Injection key of the grid's counter: `{ next() => index }`. */
export const HOME_MODULE_ENTER = Symbol('homeModuleEnter')

/** The highest index: the modules past it share its delay. */
export const MAX_ENTER_INDEX = 6
/** Past this quiet time (ms) since the last entrance, the count starts over. */
export const ENTER_RESET_MS = 400

/** A counter: `next(now)` gives the entrance index of a module ready at `now` (ms). */
export function createEnterCounter() {
    let count = 0
    let last = -Infinity
    return {
        next(now = performance.now()) {
            if (now - last > ENTER_RESET_MS) count = 0
            last = now
            return Math.min(count++, MAX_ENTER_INDEX)
        },
    }
}
