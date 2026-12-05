// Turn the flat entry list of an archive into the node shape FileTree renders:
// { name, type, loaded, children, size }.

const ARCHIVE_PATTERN =
    /\.(?:zip|jar|war|ear|whl|egg|apk|vsix|nupkg|xpi|tar|tar\.gz|tgz|tar\.bz2|tbz2|tar\.xz|txz|tar\.zst|tzst|7z|rar)$/i

// Under this number of entries, every directory starts open.
export const OPEN_ALL_BELOW = 50
export const SEARCH_LIMIT = 500

export function isArchivePath(filePath) {
    return ARCHIVE_PATTERN.test(filePath || '')
}

function directoryNode(name) {
    return { name, type: 'directory', loaded: true, size: 0, children: [], index: new Map() }
}

// Same order as the Files tab: directories first, then case-insensitive names.
function compareNodes(a, b) {
    if (a.type !== b.type) return a.type === 'directory' ? -1 : 1
    const [left, right] = [a.name.toLowerCase(), b.name.toLowerCase()]
    return left < right ? -1 : left > right ? 1 : 0
}

function seal(node) {
    if (node.type !== 'directory') return node.size ?? 0
    node.children = [...node.index.values()].sort(compareNodes)
    delete node.index
    node.size = node.children.reduce((total, child) => total + seal(child), 0)
    return node.size
}

/**
 * @param {Array<[string, number|null, 'file'|'directory'|'link']>} entries
 * @param {string} rootName
 * @returns {{ root: object, fileCount: number, folderCount: number }}
 */
export function buildListingTree(entries, rootName) {
    const root = directoryNode(rootName)
    let fileCount = 0
    let folderCount = 0

    function childDirectory(parent, name) {
        const existing = parent.index.get(name)
        if (existing?.type === 'directory') return existing
        // A name used both as a file and as a directory stays a directory.
        if (existing) fileCount--
        const created = directoryNode(name)
        parent.index.set(name, created)
        folderCount++
        return created
    }

    for (const [path, size, kind] of entries) {
        const parts = path.split('/').filter(part => part && part !== '.')
        if (!parts.length) continue
        const name = parts.pop()
        const parent = parts.reduce(childDirectory, root)
        if (kind === 'directory') {
            childDirectory(parent, name)
            continue
        }
        const existing = parent.index.get(name)
        if (existing?.type === 'directory') continue
        // A later entry of the same name replaces the earlier one, as extraction does.
        if (!existing) fileCount++
        parent.index.set(name, { name, type: 'file', size })
    }

    seal(root)
    return { root, fileCount, folderCount }
}

/**
 * The paths of the directories to open at first when not everything is: the
 * single directory of the top level, down as long as it stays alone.
 */
export function singleChildPaths(root, rootPath) {
    const paths = new Set()
    let node = root
    let path = rootPath
    while (node.children.length === 1 && node.children[0].type === 'directory') {
        node = node.children[0]
        path = `${path}/${node.name}`
        paths.add(path)
    }
    return paths
}

/**
 * Keep the entries whose name contains the query, with their ancestors. A
 * matching directory keeps its content. At most `limit` entries are kept
 * (ancestors not counted), so that a broad query stays fast to render.
 * Directory sizes are unchanged.
 *
 * @returns {{ root: object|null, truncated: boolean }} `root` is null without a match.
 */
export function filterListingTree(root, query, limit = SEARCH_LIMIT) {
    const needle = query.toLowerCase()
    let room = limit
    let truncated = false

    function collect(nodes, visit) {
        const kept = []
        for (const node of nodes) {
            if (room <= 0) {
                // Whether something else would have matched is not worth a full walk.
                truncated = true
                break
            }
            const result = visit(node)
            if (result) kept.push(result)
        }
        return kept
    }

    function take(node) {
        room--
        return node.type === 'directory' ? { ...node, children: collect(node.children, take) } : node
    }

    function visit(node) {
        if (node.name.toLowerCase().includes(needle)) return take(node)
        if (node.type !== 'directory') return null
        const children = collect(node.children, visit)
        return children.length ? { ...node, children } : null
    }

    const children = collect(root.children, visit)
    return { root: children.length ? { ...root, children } : null, truncated }
}
