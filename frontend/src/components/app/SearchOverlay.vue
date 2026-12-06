<script setup>
import { remoteUiMessage } from '../../i18n/remoteMessages.js'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

/**
 * SearchOverlay — Full-text search dialog with filters, results, and keyboard navigation.
 *
 * Opens via:
 * - Ctrl+Shift+F (global shortcut in App.vue)
 * - Full-text search button in the icon bar (SidebarRail.vue)
 * - "Search Sessions…" command in Command Palette
 *
 * All three dispatch CustomEvent('twicc:open-search'), which this component listens for.
 * State (query, results, filters, visited) is preserved when the dialog is closed and reopened.
 */

import { ref, reactive, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useDataStore } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { useWorkspacesStore } from '../../stores/workspaces'
import { apiFetch } from '../../utils/api'
import { debounce } from '../../utils/debounce'
import { formatDate } from '../../utils/date'
import { presetToDate } from '../../utils/datePresets'
import { pendingSessionSearch } from '../../utils/pendingSearch'
import { sessionRouteLocation } from '../../utils/sessionRoute'
import { SESSION_TIME_FORMAT } from '../../constants'
import ProjectBadge from '../project/ProjectBadge.vue'
import ProjectMark from '../project/ProjectMark.vue'
import ProjectSelectOptions from '../project/ProjectSelectOptions.vue'
import AppTooltip from '../ui/AppTooltip.vue'
import { useGlideInk } from '../../composables/useGlideInk'
import { useDeferredBody } from '../../composables/useDeferredBody'

const route = useRoute()
const router = useRouter()
const store = useDataStore()
const settingsStore = useSettingsStore()
const workspacesStore = useWorkspacesStore()

// ─── Time display (follows the same setting as session list) ─────────────
const sessionTimeFormat = computed(() => settingsStore.getSessionTimeFormat)
const useRelativeTime = computed(() =>
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_SHORT ||
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_NARROW
)
const relativeTimeFormat = computed(() =>
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_SHORT ? 'short' : 'narrow'
)

/** Convert an ISO timestamp string to a Date object (for wa-relative-time) */
function isoToDate(isoStr) {
    return isoStr ? new Date(isoStr) : null
}

/** Convert an ISO timestamp string to Unix seconds (for formatDate) */
function isoToUnix(isoStr) {
    if (!isoStr) return null
    return new Date(isoStr).getTime() / 1000
}

// ─── Dialog state ──────────────────────────────────────────────────────────
const dialogRef = ref(null)
const searchInputRef = ref(null)
const isOpen = ref(false)
// The search body is built at the first idle period or at the first open(), whichever comes
// first (useDeferredBody), then stays mounted: its state survives close / reopen. Opened often
// by shortcut: it goes first in the idle queue.
const { bodyMounted, mountBody } = useDeferredBody(null, { priority: 'high' })

// The kept query (easy replacement) is selected when the field takes the focus: the
// autofocus gives it during the entrance, before a realistic keystroke, so typed keys
// replace the query instead of landing next to it. Top level: a stable listener reference.
function selectKeptQuery() {
    if (query.value) searchInputRef.value?.select()
}

function open() {
    if (dialogRef.value) {
        if (dialogRef.value.open) {
            // Already open — just re-focus
            searchInputRef.value?.focus()
            return
        }

        // Pre-select filter based on current route context:
        // workspace active → workspace filter, single-project → project filter, else → all
        const wsId = route.query.workspace
        const isAllProjectsMode = route.name?.startsWith('projects-') || !route.params.projectId
        if (wsId) {
            filters.projectId = 'workspace:' + wsId
        } else if (isAllProjectsMode) {
            filters.projectId = ''
        } else {
            // The dropdown lists main repos only (worktrees are hidden), and a
            // project filter already covers a main repo's whole worktree family,
            // so when the route is a worktree we scope to the main repository it
            // belongs to.
            const routeProjectId = route.params.projectId || ''
            filters.projectId = store.getProject(routeProjectId)?.worktree_of || routeProjectId
        }

        // Built here on a first open before the idle mount: the input exists only after the next
        // flush. listenForFocus then runs after the dialog's show update (showModal) but before
        // the entrance autofocus, which waits for the next animation frame.
        mountBody()
        const listenForFocus = () => searchInputRef.value?.addEventListener('focusin', selectKeptQuery, { once: true })
        if (searchInputRef.value) listenForFocus()
        else nextTick(listenForFocus)
        dialogRef.value.open = true
        isOpen.value = true
    }
}

function close() {
    if (dialogRef.value) {
        dialogRef.value.open = false
        isOpen.value = false
    }
}

function handleDialogHide(e) {
    // Only handle hide events from the dialog itself, not from child components
    // (wa-select fires wa-hide when its dropdown closes, which bubbles up)
    if (e.target !== dialogRef.value) return
    isOpen.value = false
}

function handleAfterShow(e) {
    // Only react to the dialog's own after-show, not child components
    // (wa-select fires wa-after-show when its dropdown opens, and it bubbles up)
    if (e.target !== dialogRef.value) return

    // The autofocus already focused the search input during the entrance (and the
    // focusin listener selected the kept query): only focus it if the focus left it.
    nextTick(() => {
        const input = searchInputRef.value
        if (input && !input.contains(document.activeElement)) {
            input.focus()
        }
    })
}

// ─── Search state (preserved across open/close) ───────────────────────────
const query = ref('')
const results = ref([])
const totalSessions = ref(0)
const offset = ref(0)
const isLoading = ref(false)
const error = ref(null)
const selectedIndex = ref(0)
const visitedSessionIds = reactive(new Set())

// The selection glides from card to card (visual refresh step 4c). A new search or an
// appended page replaces the results array: the new list snaps it.
const resultsRef = ref(null)
const resultsInkRef = ref(null)
useGlideInk({
    container: resultsRef,
    flushTarget: resultsInkRef,
    getActive: () => resultsRef.value?.querySelector('.search-result-card.selected') ?? null,
    getItems: () => [...(resultsRef.value?.querySelectorAll('.search-result-card') ?? [])],
    sources: [selectedIndex, results],
    resetKey: () => results.value,
})

// Which pass produced the current results: 'all' (every term, same message) or
// 'any' (the backend widened because the strict pass found nothing). Pinned on
// "load more" so a page fetched later cannot come from the other pass and be
// appended to an incompatible list.
const matchMode = ref('all')

const LIMIT = 20

// ─── Filters ───────────────────────────────────────────────────────────────
const filtersExpanded = ref(false)
const filters = reactive({
    projectId: '',
    from: '',
    newerThan: '',
    olderThan: '',
    includeArchived: false,
})

/** Number of active filters (for the badge on the mobile toggle button) */
const activeFilterCount = computed(() => {
    let count = 0
    if (filters.projectId) count++
    if (filters.from) count++
    if (filters.newerThan) count++
    if (filters.olderThan) count++
    if (filters.includeArchived) count++
    return count
})

// Compute date range from the two preset bounds.
// `newerThan` -> backend `after`  (keep items younger than X)
// `olderThan` -> backend `before` (keep items older than Y)
const dateRange = computed(() => {
    const range = {}
    const after = presetToDate(filters.newerThan)
    const before = presetToDate(filters.olderThan)
    if (after) range.after = after
    if (before) range.before = before
    return range
})

// ─── Search index readiness ────────────────────────────────────────────────
const searchIndexReady = computed(() => {
    const progress = store.searchIndexProgress
    return progress?.completed === true
})

const searchIndexPercent = computed(() => {
    const p = store.searchIndexProgress
    if (!p) return 0
    if (p.completed) return 100
    if (p.total === 0) return 0
    return Math.round((p.current / p.total) * 100)
})

// ─── Projects and workspaces for filter dropdown ─────────────────────────
const projects = computed(() =>
    store.getListableProjects.filter(p => !p.archived)
)

/** Active workspace project IDs (ordered), or null when no workspace is active. */
const activeWsProjectIds = computed(() => {
    const wsId = route.query.workspace
    return wsId ? workspacesStore.getVisibleProjectIds(wsId) : null
})

const activeWs = computed(() => {
    const wsId = route.query.workspace
    return wsId ? workspacesStore.getWorkspaceById(wsId) : null
})

const activeWsLabel = computed(() => activeWs.value ? t('search.global.workspaceProjects', { workspace: activeWs.value.name }) : null)
const activeWsColor = computed(() => activeWs.value?.color || null)

/** Selectable workspaces for the filter dropdown */
const selectableWorkspaces = computed(() => workspacesStore.getSelectableWorkspaces)

/** Whether the current filter is a workspace */
const isWorkspaceFilter = computed(() => filters.projectId?.startsWith('workspace:') === true)

/** Workspace ID from the filter (if workspace is selected) */
const filterWorkspaceId = computed(() =>
    isWorkspaceFilter.value ? filters.projectId.slice('workspace:'.length) : null
)

/** Project IDs for the currently selected workspace filter */
const filterWorkspaceProjectIds = computed(() =>
    filterWorkspaceId.value ? workspacesStore.getVisibleProjectIds(filterWorkspaceId.value) : null
)

// Selected project/workspace visual indicators for the closed select
const selectedProjectColor = computed(() => {
    if (!filters.projectId || isWorkspaceFilter.value) return null
    const project = store.getProject(filters.projectId)
    return project?.color || null
})

const selectedProjectIconUrl = computed(() => {
    if (!filters.projectId || isWorkspaceFilter.value) return null
    return store.resolvedProjectIcons[filters.projectId] || null
})

const selectedWorkspaceColor = computed(() => {
    if (!isWorkspaceFilter.value) return null
    const ws = workspacesStore.getWorkspaceById(filterWorkspaceId.value)
    return ws?.color || null
})

// ─── API call ──────────────────────────────────────────────────────────────
async function performSearch(resetOffset = true) {
    const q = query.value.trim()
    if (q.length < 2) {
        results.value = []
        totalSessions.value = 0
        matchMode.value = 'all'
        error.value = null
        return
    }

    if (resetOffset) {
        offset.value = 0
    }

    isLoading.value = true
    error.value = null

    try {
        const params = new URLSearchParams({ q, limit: LIMIT, offset: offset.value })
        // Pin the mode when paginating: "load more" appends to the current list,
        // so page 2 must come from the same pass as page 1 even if the index
        // changed underneath (the watcher reindexes on every JSONL append).
        if (!resetOffset) params.set('match_mode', matchMode.value)
        if (isWorkspaceFilter.value && filterWorkspaceProjectIds.value) {
            for (const pid of filterWorkspaceProjectIds.value) {
                params.append('project_ids', pid)
            }
        } else if (filters.projectId) {
            // A project filter covers the whole worktree family: the main repo
            // plus its worktrees (getProjectScopeIds), resolving to the main repo
            // first when the scope is itself a worktree. Archived worktrees are
            // included only when "show archived projects" is on; the explicitly
            // selected project is always kept. Session-level archived filtering
            // stays independent (the include_archived param below).
            const selected = filters.projectId
            const root = store.getProject(selected)?.worktree_of || selected
            const showArchived = settingsStore.isShowArchivedProjects
            const family = store.getProjectScopeIds(root).filter(
                id => id === selected || showArchived || !store.getProject(id)?.archived
            )
            if (family.length > 1) {
                for (const pid of family) params.append('project_ids', pid)
            } else {
                params.set('project_id', selected)
            }
        }
        if (filters.from) params.set('from', filters.from)
        if (filters.includeArchived) params.set('include_archived', 'true')
        if (dateRange.value.after) params.set('after', dateRange.value.after)
        if (dateRange.value.before) params.set('before', dateRange.value.before)

        const res = await apiFetch(`/api/search/?${params}`)

        if (!res.ok) {
            if (res.status === 503) {
                error.value = localUiMessage('search.global.errors.indexBuilding')
            } else if (res.status === 400) {
                const data = await res.json()
                error.value = remoteUiMessage(data, data.error || localUiMessage('search.global.errors.invalidQuery'))
            } else {
                error.value = localUiMessage('search.global.errors.failed')
            }
            matchMode.value = 'all'
            return
        }

        const data = await res.json()

        if (resetOffset) {
            results.value = data.results || []
            // Only a fresh search decides the mode; a "load more" pinned it.
            // Whitelisted: storing anything else — 'auto' above all — would pin
            // a non-answer on the next page and defeat the pinning entirely.
            matchMode.value = data.match_mode === 'any' ? 'any' : 'all'
        } else {
            // Append for "load more"
            results.value = [...results.value, ...(data.results || [])]
        }
        totalSessions.value = data.total_sessions || 0
        selectedIndex.value = 0
    } catch (e) {
        error.value = localUiMessage('search.global.errors.network')
        // This path keeps `results`, so a stale 'any' would leave the partial-match
        // banner rendered above the error message.
        matchMode.value = 'all'
    } finally {
        isLoading.value = false
    }
}

const debouncedSearch = debounce(() => performSearch(true), 300)

// Trigger search when query or filters change
watch(query, (newVal) => {
    if (newVal.trim().length === 0) {
        // Reset state when query is cleared
        results.value = []
        totalSessions.value = 0
        offset.value = 0
        matchMode.value = 'all'
        error.value = null
        visitedSessionIds.clear()
        debouncedSearch.cancel()
    } else {
        debouncedSearch()
    }
})

watch(filters, () => {
    if (query.value.trim().length >= 2) {
        debouncedSearch()
    }
})

// ─── Load more ─────────────────────────────────────────────────────────────
const hasMore = computed(() => results.value.length < totalSessions.value)

function loadMore() {
    offset.value = results.value.length
    performSearch(false)
}

// ─── Navigation ────────────────────────────────────────────────────────────

// Temporarily holds the pending search data until the dialog close animation
// completes (wa-after-hide). Setting pendingSessionSearch only after the dialog
// is fully closed prevents the dialog's focus restoration from stealing focus
// from the in-session search input.
let deferredPendingSearch = null

function navigateToResult(result) {
    visitedSessionIds.add(result.session_id)

    // Defer the pending search until the dialog close animation completes
    const q = query.value.trim()
    if (q.length >= 2) {
        deferredPendingSearch = { sessionId: result.session_id, query: q }
    }

    close()

    // Destination depends on the scope the user was searching within:
    //
    // 1. Workspace filter — the user scoped to a workspace. Navigate to
    //    all-projects mode carrying the workspace query; the result's own
    //    project is canonical in the URL path.
    // 2. Specific project filter — the user scoped to one project.
    //    Navigate to single-project mode on that project; if the result's
    //    real project differs, it renders as a cross-filter session (dot
    //    badge in the sidebar, SessionView on the result's project).
    // 3. No filter — the user asked "search everywhere". Preserve the
    //    caller's current route context so clicking a result does not
    //    disrupt navigation: all-projects stays all-projects, a single-
    //    project filter stays on that project (result renders cross-filter
    //    if needed), and any existing ?workspace= query is carried along.
    let destination
    if (isWorkspaceFilter.value) {
        destination = {
            name: 'projects-session',
            params: { projectId: result.project_id, sessionId: result.session_id },
            query: { ...route.query, workspace: filterWorkspaceId.value },
        }
    } else if (filters.projectId) {
        destination = {
            name: 'session',
            params: { projectId: filters.projectId, sessionId: result.session_id },
        }
    } else {
        // No filter — "search everywhere". Preserve the caller's current frame
        // (prefix mode + current project filter + workspace) via the shared
        // helper, so clicking a result does not disrupt navigation.
        destination = sessionRouteLocation(
            { id: result.session_id, project_id: result.project_id },
            route,
        )
    }

    router.push(destination)
}

function handleAfterHide(e) {
    if (e.target !== dialogRef.value) return
    // The field never took the focus during this opening.
    searchInputRef.value?.removeEventListener('focusin', selectKeptQuery)
    if (deferredPendingSearch) {
        pendingSessionSearch.value = deferredPendingSearch
        deferredPendingSearch = null
    }
}

// ─── Keyboard navigation ───────────────────────────────────────────────────
const PAGE_SIZE = 5

function handleKeydown(e) {
    // Don't intercept modifier key combos (let App.vue handle Ctrl+Shift+F toggle)
    if (e.ctrlKey || e.metaKey) return

    if (!results.value.length) return

    switch (e.key) {
        case 'ArrowDown':
            e.preventDefault()
            selectedIndex.value = Math.min(selectedIndex.value + 1, results.value.length - 1)
            scrollSelectedIntoView()
            break
        case 'ArrowUp':
            e.preventDefault()
            selectedIndex.value = Math.max(selectedIndex.value - 1, 0)
            scrollSelectedIntoView()
            break
        case 'Enter':
            e.preventDefault()
            if (results.value[selectedIndex.value]) {
                navigateToResult(results.value[selectedIndex.value])
            }
            break
        case 'Home':
            e.preventDefault()
            selectedIndex.value = 0
            scrollSelectedIntoView()
            break
        case 'End':
            e.preventDefault()
            selectedIndex.value = results.value.length - 1
            scrollSelectedIntoView()
            break
        case 'PageDown':
            e.preventDefault()
            selectedIndex.value = Math.min(selectedIndex.value + PAGE_SIZE, results.value.length - 1)
            scrollSelectedIntoView()
            break
        case 'PageUp':
            e.preventDefault()
            selectedIndex.value = Math.max(selectedIndex.value - PAGE_SIZE, 0)
            scrollSelectedIntoView()
            break
    }
}

function scrollSelectedIntoView() {
    nextTick(() => {
        const el = document.querySelector('.search-result-card.selected')
        if (el) {
            el.scrollIntoView({ block: 'nearest' })
        }
    })
}

// ─── Event listeners ───────────────────────────────────────────────────────
function handleOpenSearch() {
    open()
}

onMounted(() => {
    window.addEventListener('twicc:open-search', handleOpenSearch)
})

onBeforeUnmount(() => {
    window.removeEventListener('twicc:open-search', handleOpenSearch)
    debouncedSearch.cancel()
})

function sourceLabel(source) {
    return ['user', 'assistant', 'title'].includes(source) ? t(`search.global.sources.${source}`) : source ?? ''
}

defineExpose({ open })
</script>

<template>
    <wa-dialog
        ref="dialogRef"
        class="search-overlay motion-drop"
        without-header
        light-dismiss
        @wa-show="mountBody"
        @wa-hide="handleDialogHide"
        @wa-after-show="handleAfterShow"
        @wa-after-hide="handleAfterHide"
    >
        <div v-if="bodyMounted" class="search-container" @keydown="handleKeydown">
            <!-- Search input -->
            <div class="search-header">
                <div class="search-input-row">
                    <wa-input
                        ref="searchInputRef"
                        v-model="query"
                        :placeholder="$t('search.global.placeholder')"
                        size="medium"
                        with-clear
                        :autofocus.attr="true"
                        class="search-input"
                    >
                        <wa-icon slot="start" name="magnifying-glass"></wa-icon>
                    </wa-input>
                    <wa-button
                        class="filters-toggle"
                        variant="neutral"
                        :appearance="filtersExpanded ? 'outlined' : 'plain'"
                        size="small"
                        @click="filtersExpanded = !filtersExpanded"
                    >
                        <wa-icon name="sliders"></wa-icon>
                        <wa-badge v-if="activeFilterCount > 0" variant="brand" pill>{{ activeFilterCount }}</wa-badge>
                    </wa-button>
                </div>

                <!-- Filters row -->
                <div class="search-filters" :class="{ 'filters-expanded': filtersExpanded }">
                    <wa-select
                        v-model="filters.projectId"
                        :placeholder="$t('search.global.allProjects')"
                        size="small"
                        with-clear
                        class="filter-select glass-listbox-direct"
                    >
                        <ProjectMark
                            v-if="filters.projectId && !isWorkspaceFilter"
                            slot="start"
                            style="--project-mark-icon-size: var(--wa-space-m); --project-mark-size: 0.75em"
                            :icon-url="selectedProjectIconUrl"
                            :color="selectedProjectColor"
                        />
                        <wa-icon
                            v-if="isWorkspaceFilter"
                            slot="start"
                            name="layer-group"
                            :style="selectedWorkspaceColor ? { color: selectedWorkspaceColor } : null"
                        ></wa-icon>
                        <!-- Workspaces -->
                        <template v-if="selectableWorkspaces.length">
                            <wa-option disabled class="section-header-option">{{ $t('common.entities.workspaces') }}</wa-option>
                            <wa-option
                                v-for="ws in selectableWorkspaces"
                                :key="ws.id"
                                :value="'workspace:' + ws.id"
                                :label="ws.name"
                            >
                                <span class="workspace-option">
                                    <wa-icon name="layer-group" auto-width :style="ws.color ? { color: ws.color } : null"></wa-icon>
                                    {{ ws.name }}
                                </span>
                            </wa-option>
                            <wa-divider></wa-divider>
                            <wa-option v-if="!activeWsProjectIds" disabled class="section-header-option">{{ $t('common.entities.projects') }}</wa-option>
                        </template>
                        <!-- Projects -->
                        <ProjectSelectOptions :projects="projects" :priority-project-ids="activeWsProjectIds" :priority-label="activeWsLabel" :priority-color="activeWsColor" include-projectless />
                    </wa-select>

                    <wa-select
                        v-model="filters.from"
                        :placeholder="$t('search.global.anySource')"
                        size="small"
                        with-clear
                        class="filter-select glass-listbox-direct"
                    >
                        <wa-option value="user">{{ $t('search.global.sources.user') }}</wa-option>
                        <wa-option value="assistant">{{ $t('search.global.sources.assistant') }}</wa-option>
                        <wa-option value="title">{{ $t('search.global.sources.title') }}</wa-option>
                    </wa-select>

                    <wa-select
                        v-model="filters.newerThan"
                        :placeholder="$t('search.global.anyRecent')"
                        size="small"
                        with-clear
                        class="filter-select glass-listbox-direct"
                    >
                        <wa-option value="24h">{{ $t('search.global.newerThan.hours', { count: 24 }, 24) }}</wa-option>
                        <wa-option value="3d">{{ $t('search.global.newerThan.days', { count: 3 }, 3) }}</wa-option>
                        <wa-option value="7d">{{ $t('search.global.newerThan.days', { count: 7 }, 7) }}</wa-option>
                        <wa-option value="10d">{{ $t('search.global.newerThan.days', { count: 10 }, 10) }}</wa-option>
                        <wa-option value="20d">{{ $t('search.global.newerThan.days', { count: 20 }, 20) }}</wa-option>
                        <wa-option value="30d">{{ $t('search.global.newerThan.days', { count: 30 }, 30) }}</wa-option>
                        <wa-option value="2m">{{ $t('search.global.newerThan.months', { count: 2 }, 2) }}</wa-option>
                        <wa-option value="3m">{{ $t('search.global.newerThan.months', { count: 3 }, 3) }}</wa-option>
                        <wa-option value="6m">{{ $t('search.global.newerThan.months', { count: 6 }, 6) }}</wa-option>
                    </wa-select>

                    <wa-select
                        v-model="filters.olderThan"
                        :placeholder="$t('search.global.anyOld')"
                        size="small"
                        with-clear
                        class="filter-select glass-listbox-direct"
                    >
                        <wa-option value="24h">{{ $t('search.global.olderThan.hours', { count: 24 }, 24) }}</wa-option>
                        <wa-option value="3d">{{ $t('search.global.olderThan.days', { count: 3 }, 3) }}</wa-option>
                        <wa-option value="7d">{{ $t('search.global.olderThan.days', { count: 7 }, 7) }}</wa-option>
                        <wa-option value="10d">{{ $t('search.global.olderThan.days', { count: 10 }, 10) }}</wa-option>
                        <wa-option value="20d">{{ $t('search.global.olderThan.days', { count: 20 }, 20) }}</wa-option>
                        <wa-option value="30d">{{ $t('search.global.olderThan.days', { count: 30 }, 30) }}</wa-option>
                        <wa-option value="2m">{{ $t('search.global.olderThan.months', { count: 2 }, 2) }}</wa-option>
                        <wa-option value="3m">{{ $t('search.global.olderThan.months', { count: 3 }, 3) }}</wa-option>
                        <wa-option value="6m">{{ $t('search.global.olderThan.months', { count: 6 }, 6) }}</wa-option>
                    </wa-select>

                    <label class="filter-checkbox">
                        <input type="checkbox" v-model="filters.includeArchived" />
                        <span>{{ $t('common.status.archived') }}</span>
                    </label>
                </div>
            </div>

            <!-- Indexing in progress banner (non-blocking — shown alongside results) -->
            <div v-if="!searchIndexReady" class="search-index-banner">
                <wa-icon name="hourglass-half"></wa-icon>
                <span>{{ $t('search.global.indexing', { percent: searchIndexPercent }) }}</span>
                <wa-progress-bar :value="searchIndexPercent"></wa-progress-bar>
            </div>

            <!-- Partial-match banner: the strict pass found nothing and the backend
                 widened the query. Without it, a result missing one of the typed
                 words reads as a bug. The wrapper stays mounted and only its
                 content is conditional: role="status" makes it a polite live
                 region, and screen readers announce mutations of a region already
                 in the accessibility tree — a region inserted with its text
                 already inside is usually silent. -->
            <div class="search-partial-banner" role="status">
                <wa-callout
                    v-if="matchMode === 'any' && results.length > 0"
                    variant="neutral"
                    size="small"
                >
                    <wa-icon slot="icon" name="circle-info"></wa-icon>
                    {{ $t('search.global.partialMatches') }}
                </wa-callout>
            </div>

            <!-- Error state -->
            <div v-if="error" class="search-error">
                <wa-callout variant="danger">{{ resolveUiMessage(error) }}</wa-callout>
            </div>

            <!-- Results list -->
            <div v-else-if="results.length > 0" v-scroll-shadow ref="resultsRef" class="search-results">
                <span ref="resultsInkRef" class="glide-ink" :class="{ 'glide-ink--visited': !!results[selectedIndex] && visitedSessionIds.has(results[selectedIndex].session_id) }" aria-hidden="true"></span>
                <div
                    v-for="(result, index) in results"
                    :key="result.session_id"
                    class="search-result-card"
                    :class="{
                        selected: index === selectedIndex,
                        visited: visitedSessionIds.has(result.session_id),
                    }"
                    @click="navigateToResult(result)"
                    @pointerenter="selectedIndex = index"
                >
                    <div class="result-header">
                        <wa-icon v-if="result.archived" name="box-archive" :label="$t('common.status.archived')" class="session-state-icon session-state-icon--archived"></wa-icon>
                        <span class="result-title">{{ result.session_title || result.session_id }}</span>
                        <div class="result-meta">
                            <ProjectBadge
                                v-if="result.project_id && (!filters.projectId || isWorkspaceFilter)"
                                :id="`search-project-${result.session_id}`"
                                :projectId="result.project_id"
                                class="result-project"
                            />
                            <AppTooltip v-if="result.project_id && (!filters.projectId || isWorkspaceFilter)" :for="`search-project-${result.session_id}`">{{ store.getProject(result.project_id)?.directory || result.project_id }}</AppTooltip>
                            <span v-if="result.matches?.[0]?.timestamp" :id="`search-date-${result.session_id}`" class="result-date">
                                <wa-relative-time v-if="useRelativeTime" :date.prop="isoToDate(result.matches[0].timestamp)" :format="relativeTimeFormat" numeric="always" sync></wa-relative-time>
                                <template v-else>{{ formatDate(isoToUnix(result.matches[0].timestamp), { smart: true }) }}</template>
                            </span>
                            <AppTooltip v-if="result.matches?.[0]?.timestamp" :for="`search-date-${result.session_id}`">{{ formatDate(isoToUnix(result.matches[0].timestamp)) }}</AppTooltip>
                        </div>
                    </div>
                    <div class="result-snippets">
                        <div
                            v-for="(match, mi) in result.matches.slice(0, 3)"
                            :key="mi"
                            class="result-snippet"
                        >
                            <span :id="`search-role-${result.session_id}-${mi}`" class="snippet-role">{{ sourceLabel(match.from).slice(0, 1).toLocaleUpperCase() }}</span>
                            <AppTooltip :for="`search-role-${result.session_id}-${mi}`">{{ sourceLabel(match.from) }}</AppTooltip>
                            <span class="snippet-text" v-html="match.snippet"></span>
                        </div>
                        <div v-if="result.matches.length > 3" class="snippet-more">
                            {{ $t('search.global.moreMatches', { count: result.matches.length - 3 }, result.matches.length - 3) }}
                        </div>
                    </div>
                </div>

                <!-- Load more -->
                <div v-if="hasMore" class="search-load-more">
                    <wa-button
                        variant="neutral"
                        appearance="outlined"
                        size="small"
                        :disabled="isLoading"
                        @click="loadMore"
                    >
                        <wa-spinner v-if="isLoading" slot="start"></wa-spinner>
                        {{ $t('search.global.loadMore') }}
                    </wa-button>
                </div>
            </div>

            <!-- Loading state (initial search) -->
            <div v-else-if="isLoading" class="search-loading">
                <wa-spinner></wa-spinner>
                <span>{{ $t('search.global.searching') }}</span>
            </div>

            <!-- Empty state -->
            <div v-else-if="query.trim().length >= 2 && !isLoading" class="search-empty">
                {{ $t('search.global.noResults') }}
            </div>

            <!-- Initial state (no query) -->
            <div v-else-if="query.trim().length < 2 && query.trim().length > 0" class="search-hint">
                {{ $t('search.global.minimumCharacters') }}
            </div>

        </div>
    </wa-dialog>
</template>

<style scoped>
/* ─── Dialog chrome — matches CommandPalette styling ────────────────────── */
.search-overlay {
    --width: min(60rem, calc(100vw - 1rem));
    overflow: hidden;
}

.search-overlay::part(body) {
    padding: 0;
}

/* ─── Layout ────────────────────────────────────────────────────────────── */
.search-container {
    display: flex;
    flex-direction: column;
    max-height: 70dvh;
}

.search-header {
    padding: var(--wa-space-s) var(--wa-space-m);
    border-bottom: 1px solid var(--wa-color-surface-border);
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
}

.search-input-row {
    display: flex;
    gap: var(--wa-space-xs);
    align-items: stretch;
}

.search-input {
    flex: 1;
    min-width: 0;
}

.filters-toggle {
    display: none;
    flex-shrink: 0;
    position: relative;
    &::part(base) {
        height: auto;
    }
}

.filters-toggle wa-badge {
    position: absolute;
    top: 0;
    right: 0;
    font-size: var(--wa-font-size-xs);
    border-radius: 100%;
}


.workspace-option {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
}

.section-header-option {
    font-size: var(--wa-font-size-xs);
    font-weight: var(--wa-font-weight-semibold);
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--wa-color-text-quiet);
}

.filter-select wa-divider {
    --width: var(--divider-size);
    --spacing: 4px;
}

/* ─── Filters ────────────────────────────────────────────────────────────── */
.search-filters {
    display: flex;
    gap: var(--wa-space-xs);
    flex-wrap: wrap;
    align-items: center;
}

.filter-select {
    flex: 1;
    min-width: 8rem;
    &::part(listbox) {
        overflow: visible;
        overflow-y: auto;
        max-height: 50dvh;
        width: max-content;
        max-width: calc(100vw - 4rem);
        min-width: 100%;
    }
}

.filter-checkbox {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
    cursor: pointer;
    white-space: nowrap;
    padding: 0 var(--wa-space-xs);
}

.filter-checkbox input {
    cursor: pointer;
}

/* ─── Results list ──────────────────────────────────────────────────────── */
.search-results {
    overflow-y: auto;
    padding: var(--wa-space-xs) 0;
    max-height: 60dvh;
    /* The gliding selection (motion.css .glide-ink). */
    position: relative;
    --glide-ink-bg: var(--glass-item-highlight);
    --glide-ink-radius: var(--wa-border-radius-s);
}

/* ─── Result card — matches CommandPalette .command-item pattern ─────────── */
.search-result-card {
    padding: var(--wa-space-xs) var(--wa-space-m);
    border-radius: var(--wa-border-radius-s);
    margin: 1px var(--wa-space-xs);
    cursor: pointer;
    position: relative;
    user-select: none;
}

.search-result-card.selected {
    background: var(--glass-item-highlight);
}

.search-result-card.visited {
    opacity: 0.5;
}

/* The ink marks the selected card once placed. */
.search-results[data-glide-ready] > .search-result-card.selected {
    background: transparent;
}

/* A visited card is dimmed with its selected background: the ink sits behind the card,
   so it is dimmed by its own rule (beats the ready rule's opacity). The ink's class mirrors the
   selected card's `visited` class; repeated to keep the former rule's specificity. */
.search-results[data-glide-ready] > .glide-ink.glide-ink--visited.glide-ink--visited.glide-ink--visited {
    opacity: 0.5;
}

/* ─── Result card internals ─────────────────────────────────────────────── */
.result-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: var(--wa-space-s);
    margin-bottom: var(--wa-space-2xs);
}

.result-title {
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    flex: 1;
    min-width: 0;
}

.result-meta {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    flex-shrink: 0;
    font-size: var(--wa-font-size-s);
}

.result-project {
}

.result-date {
    color: var(--wa-color-text-quiet);
}

/* ─── Snippets ──────────────────────────────────────────────────────────── */
.result-snippets {
    display: flex;
    flex-direction: column;
    gap: 2px;
}

.result-snippet {
    display: flex;
    gap: var(--wa-space-xs);
    align-items: baseline;
    color: var(--wa-color-text-quiet);
    line-height: 1.5;
}

.snippet-role {
    font-size: var(--wa-font-size-3xs);
    padding: 0 var(--wa-space-2xs);
    background: var(--wa-color-neutral-fill-quiet);
    border-radius: var(--wa-border-radius-s);
    color: var(--wa-color-text-muted);
    flex-shrink: 0;
    font-weight: 700;
}

.snippet-text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.snippet-text :deep(b) {
    color: var(--wa-color-success-60);
    font-weight: 700;
}

.snippet-more {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-muted);
    padding-left: var(--wa-space-l);
}

/* ─── State panels ──────────────────────────────────────────────────────── */
.search-loading,
.search-empty,
.search-hint {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--wa-space-s);
    padding: var(--wa-space-xl) var(--wa-space-m);
    color: var(--wa-color-text-muted);
    font-size: var(--wa-font-size-s);
}

.search-index-banner {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    padding: var(--wa-space-xs) var(--wa-space-m);
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-muted);
    border-bottom: 1px solid var(--wa-color-surface-border);
}

.search-index-banner wa-progress-bar {
    flex: 1;
    min-width: 60px;
    max-width: 120px;
}

/* The wrapper is always mounted (it is the live region), so the spacing lives
   on the callout: an empty banner must take no room. Never set `display` here —
   wa-callout's host is a flex row, and overriding it drops the icon onto its
   own line. A flex host is already block-level, so the margin applies. */
.search-partial-banner wa-callout {
    margin: var(--wa-space-xs) var(--wa-space-m);
    font-size: var(--wa-font-size-xs);
}

.search-error {
    padding: var(--wa-space-m);
}

.search-load-more {
    display: flex;
    justify-content: center;
    padding: var(--wa-space-s);
}

/* ─── Mobile: full-screen ───────────────────────────────────────────────── */
@media (width < 640px) {
    .search-overlay::part(panel) {
        --width: 100vw;
        margin-top: 0;
        height: 90dvh;
        max-height: 90dvh;
        border-radius: 0;
    }
    .search-container {
        max-height: 90dvh;
    }
    .search-results {
        max-height: none;
        flex: 1;
    }
    .filters-toggle {
        display: inline-flex;
    }
    .search-filters {
        display: none;
        flex-direction: column;
    }
    .search-filters.filters-expanded {
        display: flex;
    }
    .filter-select {
        width: 100%;
    }
}
</style>
