// frontend/src/homes/widgetModule.js
/**
 * Pure decisions of the widget modules (design 2026-12-09, "Widget module",
 * "Missing pieces"): when the grid tells the pooled widget frames that a module
 * moved, and what a widget module shows while its bookmark's discovery runs.
 */

/** The entrance animation of a module (HomeModuleHost) — also the cascade of the cards inside a module. */
export const MODULE_ENTRANCE_ANIMATION = 'home-card-in'
/** The class of a module host's content, the element the entrance animates. */
export const MODULE_CONTENT_CLASS = 'home-module-content'

/**
 * True for the end of a module's entrance: it moves the module after it was placed.
 * The same animation also runs on the cards inside a module (their cascade): not a move.
 */
export function isModuleEntranceEnd(event) {
    return event.animationName === MODULE_ENTRANCE_ANIMATION && !!event.target?.classList?.contains(MODULE_CONTENT_CLASS)
}

/** True for the end of the module's own move (the event bubbles from every transition inside it, a hover). */
export function isModuleMoveEnd(event) {
    return event.target === event.currentTarget && event.propertyName === 'transform'
}

/**
 * True when the discovery of the widget's bookmark arrived without this widget:
 * its file is gone (the module shows "file missing", never an iframe on a 404).
 * @param {{ known: boolean, discovered: object|null }} state
 */
export function isWidgetFileMissing({ known, discovered }) {
    return known && !discovered
}

/**
 * True when the widget's frame loads: the widget was discovered, or the discovery
 * failed with no result known for its bookmark (the frame loads anyway).
 * @param {{ known: boolean, discovered: object|null, discoveryFailed: boolean }} state
 */
export function showsWidgetFrame({ known, discovered, discoveryFailed }) {
    return !!discovered || (discoveryFailed && !known)
}
