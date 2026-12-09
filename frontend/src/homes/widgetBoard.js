// frontend/src/homes/widgetBoard.js
/**
 * The board filter of the Artifacts mode's widget board (design 2026-12-09, "Board
 * filter"): the board shows the widget modules whose bookmark the artifacts sidebar
 * lists in the current context. The board has one stored layout for every context;
 * a module this filter hides keeps its stored place.
 */

import { WIDGET_MODULE_TYPE } from './homeConfig.js'

/** The ids (as strings) of the bookmarks that pass the board filter. */
export function boardBookmarkIds(bookmarks) {
    return new Set((Array.isArray(bookmarks) ? bookmarks : []).map((bookmark) => String(bookmark.id)))
}

/**
 * True when the board shows `module`: a widget module whose bookmark is in
 * `bookmarkIds` (see `boardBookmarkIds`). Any other module is never shown.
 */
export function isShownBoardModule(module, bookmarkIds) {
    if (!module || module.type !== WIDGET_MODULE_TYPE) return false
    const bookmarkId = module.widget?.bookmarkId
    return bookmarkId != null && bookmarkIds.has(String(bookmarkId))
}

/** The distinct bookmark ids (numbers) of the shown widget modules, in module order. */
export function shownWidgetBookmarkIds(modules) {
    const ids = new Set()
    for (const module of modules) {
        if (module.type === WIDGET_MODULE_TYPE) ids.add(module.widget.bookmarkId)
    }
    return [...ids]
}
