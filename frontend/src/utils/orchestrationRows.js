/**
 * Flat rows for the Orchestration tab trees: each view renders its tree as one
 * ordered list of rows in a virtual scroller, one card per row.
 * Spec: docs/plans/2026-12-09-orchestration-virtual-scroller-design.md (section 5.1).
 *
 * The connector information follows `flattenTree` / `treeGuides` in
 * `sessionTree.js`, without their maximum indentation depth.
 * No Vue or Pinia import: this module must load under plain `node --test`.
 */

/**
 * @typedef {Object} TreeRow
 * Read-only for consumers: rows and their `through` arrays are shared (between
 * siblings and across builds) and must not be mutated.
 * @property {string} key - `node:<id>`
 * @property {'node'} type
 * @property {string} id
 * @property {Object} node - the tree node as given, `children` included
 * @property {number} depth - 0 for roots
 * @property {boolean} isFirst - first row of the list
 * @property {boolean} isLast - last child of its parent (roots: true)
 * @property {boolean[]} through - length `max(depth - 1, 0)`; entry `i` is true
 *   when the ancestor at depth `i + 1` is not the last child of its parent
 * @property {boolean} hasChildren
 * @property {boolean} expanded
 */

/**
 * @param {boolean[]} a
 * @param {boolean[]} b
 * @returns {boolean} same values
 */
function sameThrough(a, b) {
    if (a.length !== b.length) return false
    for (let i = 0; i < a.length; i++) {
        if (a[i] !== b[i]) return false
    }
    return true
}

/**
 * Flatten trees into display rows, depth-first. Children are listed only under
 * expanded nodes. Every root has depth 0 and `isLast: true`.
 *
 * A row equal to the `previous` row with the same key is that previous object.
 * When every row is reused at its previous index and the length is the same,
 * `previous` itself is returned.
 *
 * @param {Object[]} roots - nodes `{ id, children }`
 * @param {{ isCollapsed: (id: string) => boolean, previous?: ?TreeRow[] }} opts
 * @returns {TreeRow[]}
 */
export function buildTreeRows(roots, { isCollapsed, previous = null }) {
    let previousByKey = null
    if (previous?.length) {
        previousByKey = new Map()
        for (const row of previous) previousByKey.set(row.key, row)
    }
    const rows = []
    // `previous` itself is returned only when every row is its row at the same index.
    let samePositions = true

    // `notLast`: for each ancestor at depth >= 1, whether it is not the last child.
    const visit = (node, depth, isLast, notLast) => {
        const children = node.children || []
        const hasChildren = children.length > 0
        const expanded = !isCollapsed(node.id)
        const isFirst = rows.length === 0
        const key = `node:${node.id}`
        const old = previousByKey?.get(key)
        if (
            old
            && old.node === node
            && old.depth === depth
            && old.isFirst === isFirst
            && old.isLast === isLast
            && old.hasChildren === hasChildren
            && old.expanded === expanded
            && sameThrough(old.through, notLast)
        ) {
            if (old !== previous[rows.length]) samePositions = false
            rows.push(old)
        } else {
            samePositions = false
            rows.push({
                key, type: 'node', id: node.id, node, depth, isFirst, isLast, through: notLast, hasChildren, expanded,
            })
        }
        if (!expanded) return
        const next = depth >= 1 ? [...notLast, !isLast] : notLast
        children.forEach((child, i) => visit(child, depth + 1, i === children.length - 1, next))
    }
    for (const root of roots) visit(root, 0, true, [])

    return samePositions && previous && rows.length === previous.length ? previous : rows
}

/**
 * Guide lines of a child row, in columns (column `c` is the vertical line of
 * the ancestor at depth `c`, one indentation step wide).
 *
 * - `columns`: ancestor columns whose line continues through the row.
 * - `ownColumn`: the column of the row's own line and elbow.
 * - `ownEnds`: the own line stops at the elbow (the row is the last child).
 *
 * @param {TreeRow} row
 * @returns {?{ columns: number[], ownColumn: number, ownEnds: boolean }} null for roots
 */
export function rowGuides({ depth, isLast, through }) {
    if (depth < 1) return null
    const columns = []
    through.forEach((continues, column) => { if (continues) columns.push(column) })
    return { columns, ownColumn: depth - 1, ownEnds: isLast }
}
