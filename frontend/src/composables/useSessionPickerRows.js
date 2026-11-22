/**
 * useSessionPickerRows — the rows, loading and pagination of a session picker
 * (`SessionPicker.vue`). The caller owns the state (scope, filter, selection)
 * and this composable; the picker component only renders.
 *
 * Rows: the sidebar's natural block for the scope, with the same ordering,
 * section labels and text matching (`buildSessionPickerRows`). A hydrated
 * `recoveryTarget` is inserted only when the current page bound is the reason
 * the normal rows omitted it.
 *
 * Loading: the rows read the store, which only holds what the sidebar loaded
 * for its own frame, so a scope the owner never opened would show nothing.
 * The picker loads its scope's first page itself, then the next ones on
 * demand (`loadNextPage`: scroll to the end, or the "Load more" button) —
 * the same paginated `loadSessions` the sidebar uses, so both share one
 * cursor. Nothing loads and `rows` stays empty while `enabled` is false.
 */
import { computed, ref, toValue, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useDataStore, ALL_PROJECTS_ID, sessionSortComparator } from '../stores/data'
import { useWorkspacesStore } from '../stores/workspaces'
import { computeSidebarSessionBlocks } from '../utils/sidebarSessions'
import { isSessionPickerRowEligible } from '../utils/peerReplyTarget'
import { buildSessionPickerRows } from '../utils/sessionPickerRows'
import { isWorkspaceProjectId, extractWorkspaceId } from '../utils/workspaceIds'

/**
 * @param {object} options - refs, getters or plain values.
 * @param {*} options.scopeId - the picker scope (project, `workspace:<id>`, or all).
 * @param {*} options.filter - the filter text.
 * @param {*} [options.recoveryTarget] - optional hydrated session to keep listed.
 * @param {*} options.enabled - false until the picker is mounted.
 * @param {*} options.activeWorkspaceId - the current sidebar frame's workspace.
 * @param {Function} [options.isRowEligible] - the row rule (default: drafts
 *   included, `isSessionPickerRowEligible`).
 */
export function useSessionPickerRows({
    scopeId,
    filter,
    recoveryTarget = null,
    enabled,
    activeWorkspaceId,
    isRowEligible = isSessionPickerRowEligible,
}) {
    const { t } = useI18n()
    const dataStore = useDataStore()
    const workspacesStore = useWorkspacesStore()

    // `computeSidebarSessionBlocks` already applies these project exclusions to
    // normal rows. The same set lets a hydrated page-omitted row use the exact
    // non-pagination rule instead of an eligibility override.
    const archivedProjectIds = computed(() => dataStore.archivedProjectIds)

    /** Whether a hydrated row belongs to the supplied picker scope before any
     *  pagination bound. This checks scope only; eligibility stays in the
     *  shared pure predicate. */
    function sessionBelongsToScope(session, projectScopeId) {
        if (!session) return false
        if (projectScopeId === ALL_PROJECTS_ID) return true
        if (isWorkspaceProjectId(projectScopeId)) {
            const workspaceId = extractWorkspaceId(projectScopeId)
            return workspacesStore.getVisibleProjectIds(workspaceId).includes(session.project_id)
        }
        return dataStore.getProjectScopeIds(projectScopeId).includes(session.project_id)
    }

    /** Build the rows from explicit inputs. Reply-target seeding uses the
     *  target's project and an empty filter without mutating live picker state. */
    function buildRows(projectScopeId, textFilter, paginationTarget = null) {
        const blocks = computeSidebarSessionBlocks({
            data: dataStore,
            workspaces: workspacesStore,
            effectiveProjectId: projectScopeId,
            activeWorkspaceId: toValue(activeWorkspaceId),
            sessionId: null,
            showArchived: false,
            showArchivedProjects: false,
            showActiveAcrossFilters: false,
        })
        const processStates = dataStore.processStates
        return buildSessionPickerRows({
            blocks,
            processStates,
            compareSessions: sessionSortComparator(processStates),
            isRowEligible,
            archivedProjectIds: archivedProjectIds.value,
            recoveryTarget: paginationTarget,
            inScope: session => sessionBelongsToScope(session, projectScopeId),
            textFilter,
            labels: { pinned: t('session.picker.pinned'), active: t('session.picker.active') },
            nowMs: Date.now(),
        })
    }

    const rows = computed(() => {
        if (!toValue(enabled)) return []
        return buildRows(toValue(scopeId), toValue(filter), toValue(recoveryTarget) ?? null)
    })

    const loadError = ref(false)
    const loading = computed(() => dataStore.areSessionsLoading(toValue(scopeId)))
    const hasMore = computed(() => {
        const id = toValue(scopeId)
        return !dataStore.areProjectSessionsFetched(id) || dataStore.hasMoreSessions(id)
    })

    async function loadScopeSessions({ nextPage = false } = {}) {
        const id = toValue(scopeId)
        if (dataStore.areSessionsLoading(id)) return
        // `loadSessions` on a fetched scope loads its NEXT page: only an
        // explicit "more" asks for that.
        if (dataStore.areProjectSessionsFetched(id) && (!nextPage || !dataStore.hasMoreSessions(id))) return
        loadError.value = false
        try {
            await dataStore.loadSessions(id)
        } catch {
            if (toValue(scopeId) === id) loadError.value = true
        }
    }

    function loadNextPage() {
        return loadScopeSessions({ nextPage: true })
    }

    watch([() => toValue(scopeId), () => toValue(enabled)], ([, on]) => {
        loadError.value = false
        if (on) void loadScopeSessions()
    })

    return { rows, loading, loadError, hasMore, loadNextPage, buildRows }
}
