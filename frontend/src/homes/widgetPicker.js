// frontend/src/homes/widgetPicker.js
/**
 * Content of the "Add a widget" dialog (design 2026-12-09, "Add a widget"):
 * which bookmarks it asks discovery for, and the groups it lists.
 */

import { isHtmlArtifactPath } from '../utils/artifactBookmark.js'
import { WIDGET_MODULE_TYPE, widgetIdentity } from './homeConfig.js'

/** The bookmarks that can offer widgets: the HTML ones, in the given order. */
export function widgetPickerBookmarks(bookmarks) {
    return (Array.isArray(bookmarks) ? bookmarks : []).filter(
        (bookmark) => bookmark && isHtmlArtifactPath(bookmark.relative_path),
    )
}

/**
 * One group per bookmark with at least one discovered widget, in bookmark order;
 * widgets in discovery order. A bookmark not discovered yet is skipped.
 * @param {Array<{id, name, relative_path}>} bookmarks
 * @param {Object<string, Array<{path, name, span, height}>>} byBookmark discovery cache
 * @param {Set<string>} placed `widgetIdentity` values already on the page
 * @returns {Array<{bookmarkId: number, name: string, widgets: Array<{identity, path, name, span, height, placed: boolean}>}>}
 */
export function widgetPickerGroups(bookmarks, byBookmark, placed) {
    const groups = []
    for (const bookmark of bookmarks) {
        const discovered = byBookmark?.[String(bookmark.id)]
        if (!discovered?.length) continue
        const bookmarkId = Number(bookmark.id)
        groups.push({
            bookmarkId,
            name: bookmark.name || bookmark.relative_path,
            widgets: discovered.map((widget) => {
                const identity = widgetIdentity({ type: WIDGET_MODULE_TYPE, widget: { bookmarkId, path: widget.path } })
                return {
                    identity,
                    path: widget.path,
                    // The backend always names a widget (`_widget` in src/twicc/artifacts/widgets.py).
                    name: widget.name,
                    span: widget.span,
                    height: widget.height,
                    placed: !!placed?.has(identity),
                }
            }),
        })
    }
    return groups
}
