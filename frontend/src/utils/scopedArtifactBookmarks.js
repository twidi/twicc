// frontend/src/utils/scopedArtifactBookmarks.js
// The bookmark list of a sidebar scope, computed once for every consumer with the
// same scope (the sidebar list and the widget board are mounted together in the
// Artifacts mode). Store-free: the stores come in the inputs, and the list function
// (`computeArtifactBookmarkList`, utils/sidebarArtifactBookmarks.js) is injected.

import { sharedComputed } from './sharedComputed.js'

/** The list of a consumer disposed before it read one. Shared: frozen. */
export const NO_BOOKMARKS = Object.freeze([])

/**
 * The identity of a scope. "Show all" ignores the project and the workspace: every
 * "Show all" consumer shares one key.
 */
export function scopedBookmarkListKey({ effectiveProjectId, activeWorkspaceId, showAll }) {
    if (showAll) return '["all"]'
    return JSON.stringify([effectiveProjectId ?? null, activeWorkspaceId ?? null])
}

/** The arguments of `computeArtifactBookmarkList` for these inputs (a worktree maps to its main repository). */
export function scopedBookmarkListArgs({ dataStore, workspacesStore, effectiveProjectId, activeWorkspaceId, showAll }) {
    return {
        bookmarks: dataStore.artifactBookmarks,
        workspaces: workspacesStore,
        effectiveProjectId,
        activeWorkspaceId,
        mainProjectId: dataStore.getMainRepoProjectId(effectiveProjectId),
        showAll: !!showAll,
    }
}

/**
 * The shared scoped list, over `computeList` (see `sharedComputed`).
 * @param {(args: Object) => Array} computeList  `computeArtifactBookmarkList`.
 * @returns {(getInputs: () => {dataStore: Object, workspacesStore: Object, effectiveProjectId: string, activeWorkspaceId: ?string, showAll: boolean}) => import('vue').ComputedRef<Array>}
 */
export function createScopedArtifactBookmarks(computeList) {
    return sharedComputed(
        scopedBookmarkListKey,
        (inputs) => computeList(scopedBookmarkListArgs(inputs)),
        { initial: NO_BOOKMARKS },
    )
}
