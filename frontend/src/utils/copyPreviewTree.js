/**
 * Pure helpers for the copy preview of a projectless session move.
 *
 * The server sends a flat list of entries `{ path, kind, status, reason }`:
 * paths relative to the session folder with "/" separators, depth first,
 * directories before their children. `status` is `new`, `conflict` or
 * `excluded`; `reason` is set for `excluded` only (`symlink`, `vcs`,
 * `type_clash`). An excluded directory is never walked: it has no children.
 */

const byKindThenName = (a, b) => {
    if (a.kind !== b.kind) return a.kind === 'directory' ? -1 : 1
    const left = a.name.toLowerCase()
    const right = b.name.toLowerCase()
    if (left !== right) return left < right ? -1 : 1
    return a.name < b.name ? -1 : a.name > b.name ? 1 : 0
}

function sortNodes(nodes) {
    nodes.sort(byKindThenName)
    for (const node of nodes) if (node.children) sortNodes(node.children)
}

/**
 * Build the nested tree of a copy preview.
 *
 * Nodes are `{ name, path, kind, status, reason, children }`. `children` is an
 * array for a walked directory and `null` for a file or an excluded directory.
 * Siblings are sorted like the Files tab: directories first, then names
 * without case. An entry whose parent is missing hangs at the top level.
 *
 * @param {Array<{path: string, kind: string, status: string, reason: string|null}>} entries
 * @returns {Array<object>} the top-level nodes
 */
export function buildCopyTree(entries) {
    const roots = []
    const directories = new Map()
    for (const entry of entries || []) {
        const cut = entry.path.lastIndexOf('/')
        const node = {
            name: entry.path.slice(cut + 1),
            path: entry.path,
            kind: entry.kind,
            status: entry.status,
            reason: entry.reason ?? null,
            children: entry.kind === 'directory' && entry.status !== 'excluded' ? [] : null,
        }
        if (node.children) directories.set(node.path, node)
        const parent = cut > 0 ? directories.get(entry.path.slice(0, cut)) : null
        ;(parent ? parent.children : roots).push(node)
    }
    sortNodes(roots)
    return roots
}

/**
 * Paths of the conflicting files, in the order of the entries.
 *
 * @param {Array<{path: string, status: string}>} entries
 * @returns {string[]}
 */
export function conflictPaths(entries) {
    const paths = []
    for (const entry of entries || []) if (entry.status === 'conflict') paths.push(entry.path)
    return paths
}

/**
 * Directories to open so that the given paths are visible.
 *
 * @param {string[]} paths
 * @returns {Set<string>}
 */
export function ancestorPaths(paths) {
    const ancestors = new Set()
    for (const path of paths) {
        let cut = path.lastIndexOf('/')
        while (cut > 0) {
            const parent = path.slice(0, cut)
            if (ancestors.has(parent)) break
            ancestors.add(parent)
            cut = parent.lastIndexOf('/')
        }
    }
    return ancestors
}

/**
 * The rows to display: every top-level node, and the children of each open
 * directory, depth first.
 *
 * @param {Array<object>} roots - nodes from {@link buildCopyTree}
 * @param {Set<string>} open - paths of the open directories
 * @returns {Array<{node: object, depth: number}>}
 */
export function visibleCopyRows(roots, open) {
    const rows = []
    const walk = (nodes, depth) => {
        for (const node of nodes) {
            rows.push({ node, depth })
            if (node.children && open.has(node.path)) walk(node.children, depth + 1)
        }
    }
    walk(roots, 0)
    return rows
}
