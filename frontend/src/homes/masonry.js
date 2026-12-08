// Adaptive masonry grid of the home page (design: docs/plans/2026-12-06-home-modules-design.md).
//
// Pure functions, no DOM: the grid component measures the container width and
// each module's height, then asks this file where every module goes.
//
// - The column count follows the container width (columns of at least
//   `minWidth`, at most MAX_COLUMNS). The grid gives the minimum width and the
//   gap in CSS pixels, measured from rem lengths (they follow the font size).
// - A module spans 1..N columns, or "full". Its span is clamped to the column
//   count, so the same home works from a phone (one column) to a wide screen.
// - Each module, in list order, goes to the lowest run of `span` adjacent
//   columns (leftmost on a tie). In one column, the list order is the
//   vertical order.
// - "Lowest" counts each module's `weight` when it has one: a fixed nominal
//   height, not its content of the moment. Then the column of a module depends
//   only on the order, the spans, the weights and the column count: when a
//   module grows, shrinks, empties or fills, no module changes column. Only the
//   modules below it, in its columns, move up or down. Without a weight, the
//   measured height counts (a plain masonry).
// - The vertical position always follows the measured heights. A module whose
//   measured height is 0 (it renders nothing right now) takes no room and adds
//   no gap, but its weight still counts for the choice of the columns.

export const MAX_COLUMNS = 6
export const FULL_SPAN = 'full'

/** Number of columns for a container of `width` pixels, with columns of at least `minWidth` pixels. */
export function columnCount(width, gap, minWidth, maxColumns = MAX_COLUMNS) {
    if (!(width > 0) || !(minWidth > 0)) return 1
    const count = Math.floor((width + gap) / (minWidth + gap))
    return Math.min(Math.max(count, 1), maxColumns)
}

/** Width of one column. */
export function columnWidth(width, columns, gap) {
    return Math.max(0, (width - gap * (columns - 1)) / columns)
}

/** The number of columns a module really covers. */
export function effectiveSpan(span, columns) {
    if (span === FULL_SPAN) return columns
    const value = Number.isInteger(span) && span > 0 ? span : 1
    return Math.min(value, columns)
}

/**
 * Place modules on the grid.
 *
 * @param {Array<{key: string, span: number|'full', height: number, weight?: number}>} items - In list
 *   order. `height`: the measured height. `weight`: the nominal height used to choose the
 *   columns (the measured height when absent).
 * @param {{columns: number, columnWidth: number, gap: number}} grid
 * @returns {{positions: Object<string, {x: number, y: number, width: number, span: number}>, height: number}}
 */
export function layoutMasonry(items, { columns, columnWidth: colWidth, gap }) {
    // `bottoms`: where each column really ends (measured heights). `loads`: how full each
    // column counts for the choice of the columns (weights, else measured heights).
    const bottoms = new Array(columns).fill(0)
    const loads = new Array(columns).fill(0)
    const positions = {}
    for (const item of items) {
        const span = effectiveSpan(item.span, columns)
        let bestStart = 0
        let bestLoad = Infinity
        for (let start = 0; start + span <= columns; start++) {
            let load = 0
            for (let c = start; c < start + span; c++) load = Math.max(load, loads[c])
            if (load < bestLoad) {
                bestLoad = load
                bestStart = start
            }
        }
        let top = 0
        for (let c = bestStart; c < bestStart + span; c++) top = Math.max(top, bottoms[c])
        positions[item.key] = {
            x: bestStart * (colWidth + gap),
            y: top,
            width: span * colWidth + (span - 1) * gap,
            span,
        }
        const height = item.height > 0 ? item.height : 0
        if (height > 0) {
            for (let c = bestStart; c < bestStart + span; c++) bottoms[c] = top + height + gap
        }
        const weight = item.weight === undefined ? height : Math.max(item.weight, 0)
        if (weight > 0) {
            for (let c = bestStart; c < bestStart + span; c++) loads[c] = bestLoad + weight + gap
        }
    }
    const height = Math.max(0, ...bottoms.map((bottom) => bottom - gap))
    return { positions, height: Math.max(0, height) }
}

/** Move one entry of a list (a copy is returned). */
export function moveEntry(list, from, to) {
    const copy = [...list]
    if (from < 0 || from >= copy.length || to < 0 || to >= copy.length || from === to) return copy
    const [entry] = copy.splice(from, 1)
    copy.splice(to, 0, entry)
    return copy
}

/**
 * The index where a dragged module lands.
 *
 * Every possible index is tried: the module is inserted there, the grid is laid
 * out, and the slot whose center is the closest to the dragged module's center
 * wins. This is a pure function of the pointer, so the result does not flicker
 * when the other modules move out of the way. The current index wins unless an
 * other one is closer by more than `hysteresis` pixels.
 *
 * @param {Array<{key, span, height, weight?}>} items - In list order, the dragged one included.
 * @param {string} draggedKey
 * @param {{x: number, y: number}} center - Center of the dragged module, in grid coordinates.
 * @param {{columns, columnWidth, gap}} grid
 * @param {number} currentIndex - The index the dragged module has in the preview now.
 */
export function pickDropIndex(items, draggedKey, center, grid, currentIndex, hysteresis = 12) {
    const from = items.findIndex((item) => item.key === draggedKey)
    if (from < 0) return currentIndex
    const dragged = items[from]
    const others = items.filter((item) => item.key !== draggedKey)
    let best = currentIndex
    let bestDistance = Infinity
    let currentDistance = Infinity
    for (let index = 0; index <= others.length; index++) {
        const candidate = [...others.slice(0, index), dragged, ...others.slice(index)]
        const slot = layoutMasonry(candidate, grid).positions[draggedKey]
        const height = dragged.height > 0 ? dragged.height : 0
        const distance = Math.hypot(slot.x + slot.width / 2 - center.x, slot.y + height / 2 - center.y)
        if (index === currentIndex) currentDistance = distance
        if (distance < bestDistance) {
            bestDistance = distance
            best = index
        }
    }
    return bestDistance < currentDistance - hysteresis ? best : currentIndex
}
