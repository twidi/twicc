/**
 * Whether a click on a whole tree line should open or close it: not when it
 * ends a text selection made in the line, nor on the repeats of a double click.
 */
export function isLineClick(event) {
    if (event.detail > 1) return false
    const selection = window.getSelection()
    return !selection || selection.isCollapsed || !event.currentTarget.contains(selection.anchorNode)
}
