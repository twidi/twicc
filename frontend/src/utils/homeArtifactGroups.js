/**
 * The groups of the home's "Bookmarked artifacts" module (design:
 * docs/plans/2026-12-06-home-modules-design.md, "Bookmarked artifacts
 * module"). The home has no project context, so a bookmark's scope does not
 * filter: every bookmark shows, in the group its scope names.
 *
 * Each group carries the icon of its kind, shown in its separator: a workspace
 * and a project can share a name.
 *
 * - `all`: the "Everywhere" group.
 * - `workspace`: the group of the first workspace (in the user's order, archived
 *   ones left out) that holds its project. A workspace bookmark carries no
 *   workspace: it shows in every workspace that holds its project. The home
 *   lists it once. In no workspace: its project's group.
 * - `project`: its project's group. A worktree's bookmarks go to its main
 *   repository's group.
 *
 * The bookmarks of an archived project are left out. A group lists its
 * bookmarks in the given order (newest first). The "Everywhere" group comes
 * first; the other groups are ordered by their newest bookmark (a stable sort
 * on the given order). Pure: `node --test`
 * imports this file directly.
 */

/**
 * @param {object[]} bookmarks - newest first.
 * @param {object} context
 * @param {(projectId: string) => string} context.mainProjectId - a worktree's main repository, else the id.
 * @param {(projectId: string) => boolean} context.isArchivedProject
 * @param {Array<{id: string, name: string}>} context.workspaces - the non-archived workspaces, in the user's order.
 * @param {(workspaceId: string, projectId: string) => boolean} context.workspaceContainsProject
 * @param {(projectId: string) => string} context.projectName
 * @param {string} context.everywhereLabel
 * @returns {Array<{key: string, label: string, icon: string, bookmarks: object[]}>}
 */
export function groupHomeBookmarks(bookmarks, context) {
    const groups = new Map()
    for (const bookmark of bookmarks) {
        const mainId = context.mainProjectId(bookmark.project_id)
        if (context.isArchivedProject(mainId)) continue
        const { key, label, icon } = groupOf(bookmark, mainId, context)
        let group = groups.get(key)
        if (!group) {
            group = { key, label, icon, bookmarks: [] }
            groups.set(key, group)
        }
        group.bookmarks.push(bookmark)
    }
    // Insertion order is the order of each group's newest bookmark; the
    // "Everywhere" group always leads.
    const ordered = [...groups.values()]
    const everywhere = groups.get('all')
    return everywhere ? [everywhere, ...ordered.filter(g => g !== everywhere)] : ordered
}

function groupOf(bookmark, mainId, context) {
    if (bookmark.scope === 'all') return { key: 'all', label: context.everywhereLabel, icon: 'globe' }
    if (bookmark.scope === 'workspace') {
        const workspace = context.workspaces.find(ws => context.workspaceContainsProject(ws.id, bookmark.project_id))
        if (workspace) return { key: `workspace:${workspace.id}`, label: workspace.name, icon: 'layer-group' }
    }
    return { key: `project:${mainId}`, label: context.projectName(mainId), icon: 'folder' }
}
