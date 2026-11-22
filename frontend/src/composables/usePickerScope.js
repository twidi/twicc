/**
 * usePickerScope — the projects a session or project picker offers, and the
 * current sidebar frame's workspace (peer-message review dialog, Android
 * share dialog).
 *
 * Both dialogs are global: the frame is derived from the route, exactly like
 * SessionList does.
 */
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useDataStore, ALL_PROJECTS_ID } from '../stores/data'
import { useWorkspacesStore } from '../stores/workspaces'
import { isWorkspaceProjectId, extractWorkspaceId } from '../utils/workspaceIds'

export function usePickerScope() {
    const dataStore = useDataStore()
    const workspacesStore = useWorkspacesStore()
    const route = useRoute()

    // The same wa-select + ProjectSelectOptions the other new-session flows
    // use, non-stale and non-archived. With `include-worktrees` each
    // repository's worktrees are listed under it: a worktree is a target of
    // its own.
    const selectableProjects = computed(() =>
        dataStore.getListableProjects.filter(p => !p.archived && !p.stale)
    )

    /** Is `projectId` offered by the selects — a listed repository, or one of
     *  their listed worktrees? */
    function isSelectableProject(projectId) {
        const project = dataStore.getProject(projectId)
        if (!project || project.archived || project.stale) return false
        if (!project.worktree_of) return selectableProjects.value.some(p => p.id === projectId)
        return selectableProjects.value.some(p => p.id === project.worktree_of)
    }

    const effectiveProjectId = computed(() => route.params.projectId || ALL_PROJECTS_ID)
    const activeWorkspaceId = computed(() => {
        if (isWorkspaceProjectId(effectiveProjectId.value)) return extractWorkspaceId(effectiveProjectId.value)
        return route.query.workspace || null
    })
    const activeWorkspace = computed(() =>
        activeWorkspaceId.value ? workspacesStore.getWorkspaceById(activeWorkspaceId.value) : null
    )

    return { selectableProjects, isSelectableProject, activeWorkspaceId, activeWorkspace }
}
