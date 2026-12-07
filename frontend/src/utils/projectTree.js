// frontend/src/utils/projectTree.js
// Utility for building a hierarchical tree of projects from their directory paths,
// with path compression for intermediate single-child folders.

// =============================================================================
// Types (JSDoc)
// =============================================================================

/**
 * @typedef {Object} ProjectTreeNode
 * @property {string} segment - Display label (e.g. "dev" or "OBS/web/characters" after compression)
 * @property {string} path - Full accumulated directory path of this node (e.g. "/home/twidi/dev")
 * @property {Array<ProjectTreeNode>} children - Child nodes, sorted alphabetically by segment
 * @property {Object|null} project - The project object, or null for intermediate folder nodes
 */

/**
 * @typedef {Object} FlatProjectTreeItem
 * @property {boolean} isFolder - True for folder nodes without a project
 * @property {string} segment - Display label
 * @property {string} path - Full accumulated directory path of this node
 * @property {Object|null} project - The project object, or null for folder nodes
 * @property {number} depth - Nesting level (0 for top-level), for computing indent
 * @property {string} key - Unique key for v-for (project.id for projects, "__folder_N" for folders)
 */

// =============================================================================
// Internal: Trie construction
// =============================================================================

/**
 * Create an empty trie node.
 * @param {string} segment - Path segment for this node
 * @returns {{ segment: string, children: Map<string, Object>, project: Object|null }}
 */
function createTrieNode(segment) {
    return {
        segment,
        children: new Map(),
        project: null,
    }
}

/**
 * Split a directory path into its non-empty segments.
 * @param {string} path
 * @returns {Array<string>}
 */
function splitPath(path) {
    return path.split('/').filter(s => s !== '')
}

/**
 * Insert a project into the trie based on its directory path.
 * @param {{ segment: string, children: Map, project: Object|null }} root - Trie root
 * @param {Object} project - Project object with a `directory` string field
 * @param {Array<string>} [segments] - Path segments from the root (default: the project's directory)
 */
function insertIntoTrie(root, project, segments = splitPath(project.directory)) {
    let node = root

    for (const seg of segments) {
        if (!node.children.has(seg)) {
            node.children.set(seg, createTrieNode(seg))
        }
        node = node.children.get(seg)
    }

    node.project = project
}

// =============================================================================
// Internal: Compression
// =============================================================================

/**
 * Compress the trie in a post-order traversal: when a node is NOT a project
 * and has exactly ONE child that is also NOT a project, merge by joining
 * segments with "/". This preserves the parent folder of every project node
 * so it always appears under a visible directory label.
 *
 * @param {{ segment: string, children: Map, project: Object|null }} node - Trie node to compress
 * @returns {{ segment: string, children: Map, project: Object|null }} Compressed node
 */
function compressNode(node) {
    // First, recursively compress all children
    const compressedChildren = new Map()
    for (const [key, child] of node.children) {
        compressedChildren.set(key, compressNode(child))
    }
    node.children = compressedChildren

    // Then, merge if this node is not a project and has exactly one child
    // that is also not a project (i.e. both are intermediate folders).
    // This stops compression just before a project node, so the project
    // always appears nested under its immediate parent folder.
    if (node.project === null && node.children.size === 1) {
        const [, onlyChild] = node.children.entries().next().value
        if (onlyChild.project === null) {
            return {
                segment: node.segment ? node.segment + '/' + onlyChild.segment : onlyChild.segment,
                children: onlyChild.children,
                project: onlyChild.project,
            }
        }
    }

    return node
}

// =============================================================================
// Internal: Conversion to sorted arrays
// =============================================================================

/**
 * Convert a trie node (with Map children) into a ProjectTreeNode (with sorted array children).
 * @param {{ segment: string, children: Map, project: Object|null }} trieNode
 * @returns {ProjectTreeNode}
 */
function trieNodeToTreeNode(trieNode) {
    const children = Array.from(trieNode.children.values())
        .map(trieNodeToTreeNode)
        .sort((a, b) => a.segment.localeCompare(b.segment))

    return {
        segment: trieNode.segment,
        children,
        project: trieNode.project,
    }
}

/**
 * Assign a full accumulated `path` to every node, in place.
 *
 * Root nodes already carry a leading "/" on their segment (see buildProjectTree),
 * so a root's path is its own segment; a child's path is the parent path joined
 * with the child segment. For project leaf nodes this reproduces the project's
 * `directory`; for intermediate folder nodes it is the directory that folder
 * stands for — surfaced as a hover tooltip in tree views.
 *
 * @param {ProjectTreeNode} node
 * @param {string} parentPath - Accumulated path of the parent ("" for roots)
 */
function assignPaths(node, parentPath) {
    node.path = parentPath ? `${parentPath}/${node.segment}` : node.segment
    for (const child of node.children) {
        assignPaths(child, node.path)
    }
}

// =============================================================================
// Public API
// =============================================================================

/**
 * Build a hierarchical tree from an array of project objects.
 *
 * Algorithm:
 * 1. Build a trie by inserting each project's `directory`, split on `/`,
 *    filtering out empty segments.
 * 2. Compress: post-order traversal. If a node is NOT a project AND has
 *    exactly ONE child, merge by joining segments with `/`.
 * 3. Convert Map children to sorted arrays (alphabetically by segment).
 * 4. If the virtual root was compressed (all projects share a common prefix),
 *    return it as the sole root. Otherwise return root's children as top-level roots.
 *
 * @param {Array<Object>} projects - Array of project objects, each with a `directory` string field
 * @returns {Array<ProjectTreeNode>} Array of root tree nodes
 */
export function buildProjectTree(projects) {
    if (!projects || projects.length === 0) {
        return []
    }

    // 1. Build trie
    const root = createTrieNode('')
    for (const project of projects) {
        if (project.directory) {
            insertIntoTrie(root, project)
        }
    }

    // 2. Compress
    const compressed = compressNode(root)

    // 3. Convert to sorted arrays
    // 4. If the root itself was compressed (non-empty segment), it becomes the sole root.
    //    Otherwise, return its children as top-level roots.
    if (compressed.segment !== '') {
        // The virtual root was compressed — all projects share a common prefix.
        // Return it as the sole root node, with a leading "/" since directories are absolute paths.
        const node = trieNodeToTreeNode(compressed)
        node.segment = '/' + node.segment
        assignPaths(node, '')
        return [node]
    }

    // Root was not compressed — return its children as top-level roots.
    // Prefix each root segment with "/" since directories are absolute paths.
    const roots = Array.from(compressed.children.values())
        .map(trieNodeToTreeNode)
        .map(node => ({ ...node, segment: '/' + node.segment }))
        .sort((a, b) => a.segment.localeCompare(b.segment))
    for (const root of roots) {
        assignPaths(root, '')
    }
    return roots
}

/**
 * Flatten a project tree into a flat array suitable for `<wa-select>` dropdowns.
 *
 * Performs a depth-first traversal, producing one item per node. Each item has:
 * - `isFolder`: true for intermediate folder nodes (no project)
 * - `segment`: display label
 * - `path`: full accumulated directory path of the node
 * - `project`: the project object, or null
 * - `depth`: nesting level (0 for top-level roots)
 * - `key`: unique key for v-for (project.id for project nodes, "__folder_N" for folders)
 *
 * @param {Array<ProjectTreeNode>} roots - Tree roots from `buildProjectTree()`
 * @returns {Array<FlatProjectTreeItem>} Flat array in depth-first order
 */
export function flattenProjectTree(roots) {
    const items = []
    let folderCounter = 0

    /**
     * Recursively traverse and flatten.
     * @param {ProjectTreeNode} node
     * @param {number} depth
     */
    function walk(node, depth) {
        const isFolder = node.project === null
        items.push({
            isFolder,
            segment: node.segment,
            path: node.path,
            project: node.project,
            depth,
            key: isFolder ? `__folder_${folderCounter++}` : node.project.id,
        })

        for (const child of node.children) {
            walk(child, depth + 1)
        }
    }

    for (const root of roots) {
        walk(root, 0)
    }

    return items
}

// =============================================================================
// Home groups
// =============================================================================

/**
 * @typedef {Object} ProjectGroupNode
 * @property {string} segment - Display label (several folders joined with "/" after compression)
 * @property {string} path - Absolute directory of the node
 * @property {Object|null} project - The project at this directory, or null for a folder
 * @property {Array<ProjectGroupNode>} children - Sorted alphabetically by segment
 * @property {Array<string>} projectIds - Ids of every project of the node, its own included
 */

/**
 * @typedef {Object} ProjectGroup
 * @property {string} path - Absolute directory of the group
 * @property {string} label - Displayed path: the home directory shown as "~"
 * @property {Object|null} project - The project at the group's directory, or null
 * @property {Array<ProjectGroupNode>} children - The group's tree
 * @property {Array<string>} projectIds - Ids of every project of the group
 */

/**
 * Convert a compressed trie node into a ProjectGroupNode below `parentPath`.
 * @returns {ProjectGroupNode}
 */
function trieNodeToGroupNode(trieNode, parentPath) {
    const path = `${parentPath}/${trieNode.segment}`
    const children = Array.from(trieNode.children.values())
        .map(child => trieNodeToGroupNode(child, path))
        .sort((a, b) => a.segment.localeCompare(b.segment))
    const projectIds = trieNode.project ? [trieNode.project.id] : []
    for (const child of children) projectIds.push(...child.projectIds)
    return { segment: trieNode.segment, path, project: trieNode.project, children, projectIds }
}

// Order of the groups: the home directory's folders, then its hidden ones, then the others.
function groupRank(label) {
    if (label === '~' || (label.startsWith('~/') && !label.startsWith('~/.'))) return 0
    if (label.startsWith('~/.')) return 1
    return 2
}

/**
 * Split projects into groups, one per top-level folder, each holding a tree of
 * its projects.
 *
 * - Under the home directory, a group is a folder of the home directory
 *   ("~/dev", "~/.config"); a project at the home directory itself is the "~"
 *   group. Elsewhere, a group is a folder of the root ("/srv", "/tmp").
 * - Inside a group, the tree is compressed as `buildProjectTree` does: chains
 *   of folders merge, and the merge stops before a project.
 * - A group without a project of its own whose tree is one folder takes that
 *   folder into its label ("/srv" + "infra" -> "/srv/infra").
 * - Groups are ordered "~" folders first, then "~/." folders, then the others,
 *   alphabetically in each. Projects without a directory are left out.
 *
 * @param {Array<Object>} projects - Project objects with a `directory` field
 * @param {string|null} homeDir - The home directory, or null when unknown
 * @returns {Array<ProjectGroup>}
 */
export function buildProjectGroups(projects, homeDir) {
    const homeSegments = homeDir ? splitPath(homeDir) : null
    const groups = new Map()

    for (const project of projects || []) {
        if (!project.directory) continue
        const segments = splitPath(project.directory)
        const inHome = !!homeSegments?.length
            && segments.length >= homeSegments.length
            && homeSegments.every((segment, index) => segments[index] === segment)
        const base = inHome ? homeSegments.length : 0
        // A project at the home directory is the "~" group; at the root, the "/" group.
        const groupLength = segments.length > base ? base + 1 : base
        const groupSegments = segments.slice(0, groupLength)
        const key = '/' + groupSegments.join('/')
        if (!groups.has(key)) {
            const label = inHome
                ? ['~', ...groupSegments.slice(base)].join('/')
                : key
            groups.set(key, { path: key === '/' ? '' : key, label, root: createTrieNode('') })
        }
        insertIntoTrie(groups.get(key).root, project, segments.slice(groupLength))
    }

    const result = []
    for (const { path: groupPath, label: groupLabel, root } of groups.values()) {
        let path = groupPath
        let label = groupLabel
        let children = Array.from(root.children.values())
            .map(child => trieNodeToGroupNode(compressNode(child), path))
            .sort((a, b) => a.segment.localeCompare(b.segment))
        // A group made of one folder only: the folder joins the group's label.
        while (!root.project && children.length === 1 && !children[0].project) {
            const [only] = children
            path = only.path
            label = `${label}/${only.segment}`
            children = only.children
        }
        const projectIds = root.project ? [root.project.id] : []
        for (const child of children) projectIds.push(...child.projectIds)
        result.push({ path: path || '/', label, project: root.project, children, projectIds })
    }

    return result.sort((a, b) => groupRank(a.label) - groupRank(b.label) || a.label.localeCompare(b.label))
}

/**
 * Flatten project groups into a flat array for menus and `<wa-select>`
 * dropdowns, with the same item shape as `flattenProjectTree`.
 *
 * Each group is a depth-0 item whose `segment` is the group's label ("~/dev",
 * "/srv/infra"); its tree follows, depth-first, one level deeper. Items also
 * carry `label`: the group's label for a project heading its group (to show in
 * place of the project's name), else null.
 *
 * @param {Array<ProjectGroup>} groups - Groups from `buildProjectGroups()`
 * @returns {Array<FlatProjectTreeItem>} Flat array in display order
 */
export function flattenProjectGroups(groups) {
    const items = []

    function walk(node, segment, depth) {
        const isFolder = node.project === null
        items.push({
            isFolder,
            segment,
            path: node.path,
            project: node.project,
            depth,
            key: isFolder ? `__folder:${node.path}` : node.project.id,
            // A project heading its group is named by the group's label ("~/dev").
            label: !isFolder && depth === 0 ? segment : null,
        })
        for (const child of node.children) {
            walk(child, child.segment, depth + 1)
        }
    }

    for (const group of groups) {
        walk(group, group.label, 0)
    }

    return items
}

/**
 * The projects as flat groups (`buildProjectGroups` then `flattenProjectGroups`):
 * the shape every project menu and dropdown renders.
 *
 * @param {Array<Object>} projects - Project objects with a `directory` field
 * @param {string|null} homeDir - The home directory, or null when unknown
 * @returns {Array<FlatProjectTreeItem>}
 */
export function flatProjectGroups(projects, homeDir) {
    return flattenProjectGroups(buildProjectGroups(projects, homeDir))
}
