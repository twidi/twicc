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
// - A module the user placed has a `column`: `{ index, of }`, "column `index`
//   (from 0) of a grid of `of` columns", a position across the width. The same
//   value serves every column count: on N columns the module starts at column
//   `floor(index * N / of)`, moved left when its span does not fit. On a narrower
//   grid, neighbouring columns merge; the left stays left, the right stays right.
// - A module without a `column` (a home never arranged by the user) goes, in
//   list order, to the lowest run of `span` adjacent columns (leftmost on a tie).
//   "Lowest" counts each module's `weight` when it has one: a fixed nominal
//   height, not its content of the moment, so its column never depends on the
//   content. Without a weight, the measured height counts (a plain masonry).
// - In a column, the modules follow the list order. In one column, the list
//   order is the vertical order.
// - The vertical position always follows the measured heights: when a module
//   grows, shrinks, empties or fills, only the modules below it, in its
//   columns, move. A module whose measured height is 0 (it renders nothing right
//   now) takes no room and adds no gap, but its weight still counts for the
//   choice of the columns.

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

/** A well-formed `{ index, of }` column, or null. */
export function cleanColumn(column) {
    if (!column || typeof column !== 'object') return null
    const { index, of } = column
    if (!Number.isInteger(of) || of < 1 || of > MAX_COLUMNS) return null
    if (!Number.isInteger(index) || index < 0 || index >= of) return null
    return { index, of }
}

/** The first column a placed module covers on a grid of `columns` columns. */
export function columnStart(column, span, columns) {
    return Math.max(0, Math.min(Math.floor((column.index * columns) / column.of), columns - span))
}

/**
 * Place modules on the grid.
 *
 * @param {Array<{key: string, span: number|'full', height: number, weight?: number, column?: {index, of}}>} items
 *   In list order. `height`: the measured height. `column`: the position the user chose (see
 *   the file header). `weight`: the nominal height used to choose the columns of a module
 *   without `column` (the measured height when absent).
 * @param {{columns: number, columnWidth: number, gap: number}} grid
 * @returns {{positions: Object<string, {x: number, y: number, width: number, span: number, start: number}>, height: number}}
 */
export function layoutMasonry(items, { columns, columnWidth: colWidth, gap }) {
    // `bottoms`: where each column really ends (measured heights). `loads`: how full each
    // column counts for the choice of the columns (weights, else measured heights).
    const bottoms = new Array(columns).fill(0)
    const loads = new Array(columns).fill(0)
    const positions = {}
    const loadOver = (start, span) => {
        let load = 0
        for (let c = start; c < start + span; c++) load = Math.max(load, loads[c])
        return load
    }
    for (const item of items) {
        const span = effectiveSpan(item.span, columns)
        const column = cleanColumn(item.column)
        let bestStart = 0
        let bestLoad = Infinity
        if (column) {
            bestStart = columnStart(column, span, columns)
            bestLoad = loadOver(bestStart, span)
        } else {
            for (let start = 0; start + span <= columns; start++) {
                const load = loadOver(start, span)
                if (load < bestLoad) {
                    bestLoad = load
                    bestStart = start
                }
            }
        }
        let top = 0
        for (let c = bestStart; c < bestStart + span; c++) top = Math.max(top, bottoms[c])
        positions[item.key] = {
            x: bestStart * (colWidth + gap),
            y: top,
            width: span * colWidth + (span - 1) * gap,
            span,
            start: bestStart,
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
 * Where a dragged module lands, and the column it takes.
 *
 * The other modules are laid out without it. The dragged module goes to the
 * column under its left edge (moved left when its span does not fit), and in
 * that column below every module whose middle is above its own middle.
 * - Order: right after the last module above it in its columns, else right
 *   before the first one below it (else at the end).
 * - Column: the one of the module just above it that starts in the same column,
 *   else of the module just below it, else the column itself. On a grid where
 *   columns merged (a home arranged on more columns), "under that module" then
 *   keeps the module with its neighbour on every grid.
 * Both depend only on the pointer and on the other modules: the result does not
 * flicker while the other modules move out of the way.
 *
 * @param {Array<{key, span, height, weight?, column?}>} items - In list order, the dragged one included.
 * @param {string} draggedKey
 * @param {{left: number, middle: number}} point - The dragged module's left edge and vertical
 *   middle, in grid coordinates.
 * @param {{columns, columnWidth, gap}} grid
 * @returns {{index: number, column: {index, of}}|null} `index`: among the other modules.
 */
export function pickDrop(items, draggedKey, point, grid) {
    const dragged = items.find((item) => item.key === draggedKey)
    if (!dragged) return null
    const others = items.filter((item) => item.key !== draggedKey)
    const { columns, columnWidth: colWidth, gap } = grid
    const span = effectiveSpan(dragged.span, columns)
    const step = colWidth + gap
    const target = Math.max(0, Math.min(step > 0 ? Math.round(point.left / step) : 0, columns - span))
    const { positions } = layoutMasonry(others, grid)
    const middleOf = (item) => positions[item.key].y + (item.height > 0 ? item.height : 0) / 2
    const isAbove = (item) => middleOf(item) < point.middle

    const covering = others.filter((item) => {
        const position = positions[item.key]
        return position.start < target + span && target < position.start + position.span
    })
    const above = covering.filter(isAbove)
    const below = covering.filter((item) => !isAbove(item))
    let index = others.length
    if (above.length) index = Math.max(...above.map((item) => others.indexOf(item))) + 1
    else if (below.length) index = Math.min(...below.map((item) => others.indexOf(item)))

    let column = cleanColumn(dragged.column) ?? { index: 0, of: columns }
    if (dragged.span !== FULL_SPAN) {
        const sameStart = others.filter((item) => item.span !== FULL_SPAN && positions[item.key].start === target)
        const neighbour = sameStart.filter(isAbove).sort((a, b) => middleOf(b) - middleOf(a))[0]
            ?? sameStart.filter((item) => !isAbove(item)).sort((a, b) => middleOf(a) - middleOf(b))[0]
        // A neighbour moved left to fit its own span may sit further right on its own:
        // its column is taken only when it lands the dragged module in the target column.
        const taken = neighbour ? cleanColumn(neighbour.column) : null
        column = taken && columnStart(taken, span, columns) === target ? taken : { index: target, of: columns }
    }
    return { index, column }
}
