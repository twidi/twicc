/**
 * usePickerScope — the projects a session or project picker offers, and the
 * current sidebar frame's workspace (peer-message review dialog, Android
 * share dialog, peer compose dialog).
 *
 * Both dialogs are global: the frame is derived from the route, exactly like
 * SessionList does.
 */
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useDataStore, ALL_PROJECTS_ID } from '../stores/data'
import { useWorkspacesStore } from '../stores/workspaces'
import { isWorkspaceProjectId, extractWorkspaceId } from '../utils/workspaceIds'
import { isProjectlessProjectId } from '../utils/projectless.js'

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

    /** Is `projectId` offered by the selects — the projectless project (each
     *  select adds it with `include-projectless`), a listed repository, or one
     *  of their listed worktrees? */
    function isSelectableProject(projectId) {
        if (isProjectlessProjectId(projectId)) return true
        const project = dataStore.getProject(projectId)
        if (!project || project.archived || project.stale) return false
        if (!project.worktree_of) return selectableProjects.value.some(p => p.id === projectId)
        return selectableProjects.value.some(p => p.id === project.worktree_of)
    }

    // The projects a new session can go to (dialogs that create one without
    // the composer): the selectable ones, minus the read-only project at the
    // projectless root. The selects add the projectless project themselves.
    const newSessionProjects = computed(() =>
        selectableProjects.value.filter(project => dataStore.isSessionTargetProject(project))
    )

    /** Is `projectId` offered by the new-session selects? */
    function isNewSessionProject(projectId) {
        if (!isSelectableProject(projectId)) return false
        return isProjectlessProjectId(projectId) || dataStore.isSessionTargetProject(dataStore.getProject(projectId))
    }

    const effectiveProjectId = computed(() => route.params.projectId || ALL_PROJECTS_ID)
    const activeWorkspaceId = computed(() => {
        if (isWorkspaceProjectId(effectiveProjectId.value)) return extractWorkspaceId(effectiveProjectId.value)
        return route.query.workspace || null
    })
    const activeWorkspace = computed(() =>
        activeWorkspaceId.value ? workspacesStore.getWorkspaceById(activeWorkspaceId.value) : null
    )

    return {
        selectableProjects, isSelectableProject, newSessionProjects, isNewSessionProject,
        activeWorkspaceId, activeWorkspace,
    }
}
