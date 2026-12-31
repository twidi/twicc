<script setup>
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
// ProjectDetailPanel.vue - Detail panel shown when no session is selected.
// Delegates header display to ProjectDetailHeader, then shows tabbed content.

import { ref, computed, watch, watchEffect, onMounted, onBeforeUnmount, onActivated, onDeactivated } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ALL_PROJECTS_ID, useDataStore } from '../../stores/data'
import { useWorkspacesStore } from '../../stores/workspaces'
import { isWorkspaceProjectId, extractWorkspaceId } from '../../utils/workspaceIds'
import ProjectDetailHeader from './ProjectDetailHeader.vue'
import { apiFetch } from '../../utils/api'
import ContributionGraphs from '../activity/ContributionGraphs.vue'
import FilesPanel from '../files/FilesPanel.vue'
import GitPanel from '../git/GitPanel.vue'
import TerminalPanel from '../terminal/TerminalPanel.vue'
import TimelinePanel from '../timeline/TimelinePanel.vue'
import TabBar from '../ui/TabBar.vue'
import { useScrollMemory } from '../../composables/useScrollMemory'
import UploadTabStatus from '../files/UploadTabStatus.vue'
import { useUploadsStore } from '../../stores/uploads'
import { originKey } from '../../utils/uploads/rules'
import { deriveFileRoots, getWorktreeParent } from '../../utils/projectRoots'
import { worktreeLabel } from '../../utils/worktree'
import {
    buildFilesRouteParams,
    buildGitRouteParams,
    clearTabRouteParams,
    buildProjectBaseRouteName,
    buildTabRouteName,
    buildTerminalRouteParams,
    decodePath,
    parseRouteString,
    parseRouteTermIndex,
} from '../../utils/granularRoutes'
import { directTab, routeNameForTab, tabForRouteName, visibleProjectTabs } from '../../utils/projectTabs'
import { isProjectlessProjectId } from '../../utils/projectless'

const props = defineProps({
    /** Project ID or ALL_PROJECTS_ID for aggregate view */
    projectId: {
        type: String,
        required: true,
    },
    /** Whether this panel is currently visible (not hidden behind a session view) */
    active: {
        type: Boolean,
        default: true,
    },
    /**
     * Whether the page shows this panel (`ProjectView` hides it with `v-show` in
     * artifacts mode while `active` stays true). Only the statistics readers use it.
     */
    visible: {
        type: Boolean,
        default: true,
    },
})

const dataStore = useDataStore()
const workspacesStore = useWorkspacesStore()
const route = useRoute()
const router = useRouter()

// KeepAlive lifecycle — track whether this instance is active (not cached)
const isKeptAlive = ref(true)
onActivated(() => { isKeptAlive.value = true })
onDeactivated(() => { isKeptAlive.value = false })

// Scroll positions survive a hidden tab and the KeepAlive deactivation of the panel.
const panelEl = ref(null)
useScrollMemory(panelEl)

// Effective active state: visible AND not deactivated by KeepAlive
const isActive = computed(() => props.active && isKeptAlive.value)

// Mode detection — needed by terminal, files, and tab management sections
const isWorkspaceMode = computed(() => isWorkspaceProjectId(props.projectId))
const isAllProjectsMode = computed(() => route.name?.startsWith('projects-'))
const workspaceId = computed(() => isWorkspaceMode.value ? extractWorkspaceId(props.projectId) : null)
const workspaceProjectIds = computed(() =>
    workspaceId.value ? workspacesStore.getVisibleProjectIds(workspaceId.value) : null
)
// Stats (heatmap/sparkline) include archived projects so the history reflects
// the workspace as a whole, not just what is currently shown in lists.
const workspaceStatsProjectIds = computed(() =>
    workspaceId.value ? workspacesStore.getAllProjectIds(workspaceId.value) : null
)

// Project IDs aggregated for the stats panel (contribution heatmaps / graphs).
// No archived filter — reflects the whole. Workspace: all members + their
// worktrees. Single project with worktrees: the project + its worktrees. A
// plain project or All-Projects returns null, so ContributionGraphs falls back
// to its own per-project / global endpoint.
const statsProjectIds = computed(() => {
    if (isWorkspaceMode.value) return workspaceStatsProjectIds.value
    if (props.projectId === ALL_PROJECTS_ID) return null
    const scope = dataStore.getProjectScopeIds(props.projectId)
    return scope.length > 1 ? scope : null
})

const terminalContextKey = computed(() => {
    if (props.projectId === ALL_PROJECTS_ID) {
        return 'global'
    }
    if (isWorkspaceProjectId(props.projectId)) {
        return `w:${extractWorkspaceId(props.projectId)}`
    }
    return `p:${props.projectId}`
})

// For project terminals, pass the real project ID (not workspace/all-projects pseudo-IDs)
const terminalProjectId = computed(() => {
    if (props.projectId === ALL_PROJECTS_ID || isWorkspaceProjectId(props.projectId)) {
        return null
    }
    return props.projectId
})

// For workspace terminals, the working directory is the lowest common ancestor
// of all project directories (computed by the workspaces store, shared with the
// attach-parent-terminals feature).
const terminalCwd = computed(() =>
    isWorkspaceMode.value && workspaceId.value
        ? workspacesStore.getTerminalCwd(workspaceId.value)
        : null
)

const homeDir = ref(null)

watchEffect(async () => {
    if (props.projectId === ALL_PROJECTS_ID && !homeDir.value) {
        try {
            const res = await apiFetch('/api/home-directory/')
            if (res.ok) {
                const data = await res.json()
                homeDir.value = data.path
            }
        } catch { /* ignore */ }
    }
})

// For project files, pass the real project ID (not workspace/all-projects pseudo-IDs)
const filesProjectId = computed(() => {
    if (props.projectId === ALL_PROJECTS_ID || isWorkspaceProjectId(props.projectId)) return null
    return props.projectId
})

const filesApiPrefix = computed(() => {
    // Single project mode: use project-scoped endpoints (browsing restricted via validate_path)
    if (!isAllProjectsMode.value && !isWorkspaceMode.value) {
        return `/api/projects/${props.projectId}`
    }
    // All-projects and workspace modes: use standalone endpoints (restricted via ?root= param)
    return '/api'
})

const filesRootRestriction = computed(() => {
    // Project mode: restriction handled by validate_path, no need for ?root=
    if (!isAllProjectsMode.value && !isWorkspaceMode.value) return null
    // All-projects mode: no restriction (user's machine, no scope to enforce)
    if (props.projectId === ALL_PROJECTS_ID) return null
    // Workspace mode: restrict to LCA
    return terminalCwd.value
})

// Where an upload started from the Files tab belongs (upload spec §6.7). The
// project id may be the all-projects id or a workspace id: it is only a key.
const filesUploadOrigin = computed(() =>
    props.projectId ? { panel: 'files', key: `project:${props.projectId}` } : null
)
// Upload status of the Files tab (spec §6.11), shown next to its label.
const uploadsStore = useUploadsStore()
const filesUploadStatus = computed(() =>
    filesUploadOrigin.value ? uploadsStore.statusByOrigin[originKey(filesUploadOrigin.value)] || null : null
)

const filesAvailableRoots = computed(() => {
    // All-projects mode
    if (props.projectId === ALL_PROJECTS_ID) {
        if (!homeDir.value) return []
        const roots = [{ key: 'home', label: t('project.fileRoots.home'), path: homeDir.value }]
        if (homeDir.value !== '/') {
            roots.push({ key: 'root', label: t('project.fileRoots.system'), path: '/' })
        }
        return roots
    }

    // Workspace mode
    if (isWorkspaceMode.value) {
        const roots = []
        const lca = terminalCwd.value  // reuse the LCA already computed for terminal
        if (!lca) return []
        roots.push({ key: 'common', label: t('project.fileRoots.common'), path: lca })

        // Add unique project directories that differ from LCA
        const seen = new Set([lca])
        const projectEntries = []
        for (const pid of workspaceProjectIds.value || []) {
            const project = dataStore.getProject(pid)
            const dir = project?.directory
            if (!dir || seen.has(dir)) continue
            seen.add(dir)
            // The root selector renders the project badge (a worktree reads as
            // "<main repo> ⎇ <folder>"); `label` is the same text, used for
            // sorting, so a worktree sorts right after its main repository.
            const ownName = project.worktree_of
                ? worktreeLabel(project) || dataStore.getProjectDisplayName(pid)
                : dataStore.getProjectDisplayName(pid)
            const parentName = project.worktree_of && dataStore.getProject(project.worktree_of)
                ? dataStore.getProjectDisplayName(project.worktree_of)
                : ''
            projectEntries.push({
                key: `p:${pid}`,
                label: parentName ? `${parentName} / ${ownName}` : ownName,
                path: dir,
                projectId: pid,
            })
        }
        projectEntries.sort((a, b) => a.label.localeCompare(b.label))
        roots.push(...projectEntries)
        return roots
    }

    // Single project mode — canonical derivation, including worktree main-repo
    // roots (utils/projectRoots.js). The project view passes these as
    // externalRoots, so FilesPanel's own worktree lookup is bypassed here.
    // No `projectlessFolder`: the projectless page has no Files tab.
    const project = dataStore.getProject(props.projectId)
    if (!project?.directory) return []
    const parent = getWorktreeParent(project, dataStore)
    return deriveFileRoots({
        projectDirectory: project.directory,
        projectGitRoot: project.git_root,
        parentDirectory: parent?.directory,
        parentGitRoot: parent?.git_root,
    })
})

// Tab management — derived from route (like SessionView)
const filesPanelRef = ref(null)
const gitPanelRef = ref(null)
const terminalPanelRef = ref(null)

const isSingleProjectMode = computed(() => !isAllProjectsMode.value && !isWorkspaceMode.value)

const hasGitRepo = computed(() => {
    if (!isSingleProjectMode.value) return false
    return !!dataStore.getProject(props.projectId)?.git_root
})

// The projectless project has no directory: only the Timeline and Stats tabs.
const isProjectless = computed(() => isSingleProjectMode.value && isProjectlessProjectId(props.projectId))

// Timeline, Stats, Files, Git (only with a git root), Terminal — see utils/projectTabs.js.
const TABS = computed(() => visibleProjectTabs({ hasGitRepo: hasGitRepo.value, projectless: isProjectless.value }))

// Active tab derived from the route name; the bare routes are the Timeline.
const activeTab = computed(() => tabForRouteName(route.name))
const filesRouteRootKey = computed(() => parseRouteString(route.params.rootKey))
const filesRouteFilePath = computed(() => {
    const decoded = decodePath(parseRouteString(route.params.filePath))
    return decoded === null ? null : decoded
})
const gitRouteRootKey = computed(() => parseRouteString(route.params.rootKey))
const gitRouteCommitRef = computed(() => parseRouteString(route.params.commitRef))
const gitRouteFilePath = computed(() => {
    const decoded = decodePath(parseRouteString(route.params.filePath))
    return decoded === null ? null : decoded
})
const terminalRouteTermIndex = computed(() => parseRouteTermIndex(route.params.termIndex))

// A files/git/terminal route on the projectless project (old link, typed URL): its Timeline instead.
watch([activeTab, isProjectless, isActive], ([tabId, projectless, active]) => {
    if (!projectless || !active) return
    if (tabId !== 'files' && tabId !== 'git' && tabId !== 'terminal') return
    router.replace({ name: buildProjectBaseRouteName(false), params: { projectId: props.projectId }, query: route.query })
}, { immediate: true })

watch([activeTab, hasGitRepo], ([tabId, hasGit]) => {
    if (tabId === 'git' && !hasGit) {
        if (!isActive.value) return
        if (!dataStore.getProject(props.projectId)) return
        // No git root, no Git tab: leave for the scope's home, which is now the Timeline (it used to be Stats).
        router.replace({
            name: buildProjectBaseRouteName(isAllProjectsMode.value),
            params: isAllProjectsMode.value ? {} : { projectId: props.projectId },
            query: route.query,
        })
    }
}, { immediate: true })

function navigateInTab(tabId, params = {}, method = 'push') {
    router[method]({
        name: buildTabRouteName({
            isAllProjectsMode: isAllProjectsMode.value,
            isSessionRoute: false,
            tab: tabId,
        }),
        params: clearTabRouteParams(tabId, isAllProjectsMode.value ? params : { projectId: props.projectId, ...params }),
        query: route.query,
    })
}

function onFilesNavigate({ rootKey, filePath, replace }) {
    const params = buildFilesRouteParams({ rootKey, filePath })
    rememberToolTabRoute('files', params)
    navigateInTab('files', params, replace ? 'replace' : 'push')
}

function onGitNavigate({ rootKey, commitRef, filePath, replace }) {
    const params = buildGitRouteParams({ rootKey, commitRef, filePath })
    rememberToolTabRoute('git', params)
    navigateInTab('git', params, replace ? 'replace' : 'push')
}

function onTerminalNavigate({ termIndex, replace }) {
    const params = buildTerminalRouteParams({ termIndex })
    rememberToolTabRoute('terminal', params)
    navigateInTab('terminal', params, replace ? 'replace' : 'push')
}

const TOOL_TAB_IDS = ['files', 'git', 'terminal']

// Each tool tab remembers its last granular route so coming back to it restores
// the same panel state instead of resetting to /files, /git, or /terminal.
const rememberedToolTabRoutes = {
    files: null,
    git: null,
    terminal: null,
}

function getCurrentToolTabRouteParams(tabId) {
    if (tabId === 'files') {
        return buildFilesRouteParams({
            rootKey: filesRouteRootKey.value,
            filePath: filesRouteFilePath.value,
        })
    }

    if (tabId === 'git') {
        return buildGitRouteParams({
            rootKey: gitRouteRootKey.value,
            commitRef: gitRouteCommitRef.value,
            filePath: gitRouteFilePath.value,
        })
    }

    if (tabId === 'terminal') {
        return buildTerminalRouteParams({
            termIndex: terminalRouteTermIndex.value,
        })
    }

    return null
}

function rememberToolTabRoute(tabId, params = getCurrentToolTabRouteParams(tabId)) {
    if (!TOOL_TAB_IDS.includes(tabId)) return
    rememberedToolTabRoutes[tabId] = params ?? {}
}

watch(
    [
        isActive,
        activeTab,
        filesRouteRootKey,
        filesRouteFilePath,
        gitRouteRootKey,
        gitRouteCommitRef,
        gitRouteFilePath,
        terminalRouteTermIndex,
    ],
    ([active, tabId]) => {
        if (!active) return
        if (!TOOL_TAB_IDS.includes(tabId)) return
        rememberToolTabRoute(tabId)
    },
    { immediate: true }
)

// Note: TABS already has { id, label, icon } — pass directly to header for the compact dropdown

function switchToTab(tabId) {
    if (tabId === activeTab.value) return
    if (TOOL_TAB_IDS.includes(tabId)) {
        navigateInTab(tabId, rememberedToolTabRoutes[tabId] ?? {})
    } else {
        // Timeline = the bare route of the scope, Stats = its /stats route.
        router.push({
            name: routeNameForTab(tabId, { isAllProjectsMode: isAllProjectsMode.value }),
            params: isAllProjectsMode.value ? {} : { projectId: props.projectId },
            query: route.query,
        })
    }
}

function onTabShow(event) {
    const panel = event.detail?.name
    // Only handle events from our own tabs (not from nested tab-groups like TerminalPanel's)
    if (panel && TABS.value.some(t => t.id === panel)) switchToTab(panel)
}

// ═══════════════════════════════════════════════════════════════════════════
// Keyboard shortcuts: tab navigation (Alt+Shift+1-5, ←/→, ↑)
// Events dispatched by App.vue, handled here by the active instance only.
// ═══════════════════════════════════════════════════════════════════════════

// Ordered list of all visible tabs (for sequential ←/→ navigation).
const orderedTabs = computed(() => TABS.value.map(t => t.id))

// Tab visit history for Alt+Shift+↑ (last-visited, Alt+Tab-like behavior).
const tabHistory = []
const MAX_TAB_HISTORY = 50

function pushTabHistory(tabId) {
    if (tabHistory.length > 0 && tabHistory[tabHistory.length - 1] === tabId) return
    tabHistory.push(tabId)
    if (tabHistory.length > MAX_TAB_HISTORY) tabHistory.shift()
}

watch(activeTab, (newTabId, oldTabId) => {
    if (!isActive.value) return
    if (oldTabId) pushTabHistory(oldTabId)
})

function handleTabShortcut(event) {
    if (!isActive.value) return

    const { type, index } = event.detail
    let targetTab = null

    if (type === 'direct') {
        // Alt+Shift+{1..5} → fixed tabs; 4 (Git) does nothing without a git root, 5 stays the Terminal.
        targetTab = directTab(index, { hasGitRepo: hasGitRepo.value, projectless: isProjectless.value })
        if (!targetTab) return
    } else if (type === 'prev' || type === 'next') {
        const tabs = orderedTabs.value
        const currentIndex = tabs.indexOf(activeTab.value)
        if (currentIndex === -1) return
        const newIndex = type === 'next'
            ? (currentIndex + 1) % tabs.length
            : (currentIndex - 1 + tabs.length) % tabs.length
        targetTab = tabs[newIndex]
    } else if (type === 'last-visited') {
        const tabs = orderedTabs.value
        for (let i = tabHistory.length - 1; i >= 0; i--) {
            const tabId = tabHistory[i]
            if (tabId !== activeTab.value && tabs.includes(tabId)) {
                targetTab = tabId
                break
            }
        }
    }

    if (!targetTab) return
    switchToTab(targetTab)
}

// The panel is a weekly activity reader while it is active and visible (design
// 2026-11-28-statistics-refresh-traffic §6). It mounts already active: `immediate`.
let unregisterWeeklyReader = null
function setWeeklyReader(on) {
    if (on && !unregisterWeeklyReader) {
        unregisterWeeklyReader = dataStore.registerWeeklyReader()
    } else if (!on && unregisterWeeklyReader) {
        unregisterWeeklyReader()
        unregisterWeeklyReader = null
    }
}
watch(() => isActive.value && props.visible, setWeeklyReader, { immediate: true })
onBeforeUnmount(() => setWeeklyReader(false))

onMounted(() => {
    window.addEventListener('twicc:tab-shortcut', handleTabShortcut)
})
onBeforeUnmount(() => {
    window.removeEventListener('twicc:tab-shortcut', handleTabShortcut)
})
</script>

<template>
    <div ref="panelEl" class="project-detail-panel">
        <ProjectDetailHeader :project-id="projectId" />

        <wa-divider></wa-divider>

        <TabBar
            :active="activeTab"
            class="detail-tabs panel-card"
            @wa-tab-show="onTabShow"
        >
            <wa-tab v-for="tab in TABS" :key="tab.id" slot="nav" :panel="tab.id">
                <wa-icon :name="tab.icon"></wa-icon>
                {{ tab.label }}
                <UploadTabStatus v-if="tab.id === 'files'" :status="filesUploadStatus" />
            </wa-tab>

            <wa-tab-panel name="timeline">
                <TimelinePanel :project-id="projectId" :active="isActive && activeTab === 'timeline'" />
            </wa-tab-panel>

            <wa-tab-panel name="stats">
                <ContributionGraphs
                    :project-id="projectId"
                    :project-ids="statsProjectIds"
                    :active="isActive && visible && activeTab === 'stats'"
                />
            </wa-tab-panel>

            <wa-tab-panel v-if="!isProjectless" name="files">
                <FilesPanel
                    ref="filesPanelRef"
                    :api-prefix="filesApiPrefix"
                    :project-id="filesProjectId"
                    :root-restriction="filesRootRestriction"
                    :external-roots="filesAvailableRoots"
                    :route-root-key="activeTab === 'files' ? filesRouteRootKey : undefined"
                    :route-file-path="activeTab === 'files' ? filesRouteFilePath : undefined"
                    :active="isActive && activeTab === 'files'"
                    :upload-origin="filesUploadOrigin"
                    :can-set-project-icon="isSingleProjectMode"
                    @navigate="onFilesNavigate"
                />
            </wa-tab-panel>

            <wa-tab-panel v-if="hasGitRepo" name="git">
                <GitPanel
                    ref="gitPanelRef"
                    :project-id="projectId"
                    :session-id="projectId"
                    :project-git-root="dataStore.getProject(projectId)?.git_root"
                    :route-root-key="activeTab === 'git' ? gitRouteRootKey : undefined"
                    :route-commit-ref="activeTab === 'git' ? gitRouteCommitRef : undefined"
                    :route-file-path="activeTab === 'git' ? gitRouteFilePath : undefined"
                    :is-draft="true"
                    :active="isActive && activeTab === 'git'"
                    @navigate="onGitNavigate"
                />
            </wa-tab-panel>

            <wa-tab-panel v-if="!isProjectless" name="terminal">
                <TerminalPanel
                    ref="terminalPanelRef"
                    :context-key="terminalContextKey"
                    :project-id="terminalProjectId"
                    :cwd="terminalCwd"
                    :route-term-index="activeTab === 'terminal' ? terminalRouteTermIndex : undefined"
                    :active="isActive && activeTab === 'terminal'"
                    @navigate="onTerminalNavigate"
                />
            </wa-tab-panel>
        </TabBar>
    </div>
</template>

<style scoped>
.project-detail-panel {
    container: project-detail / inline-size;
    display: flex;
    flex-direction: column;
    height: 100%;
    padding-top: 0;
    width: 100%;
    /* clip with a gap-sized margin: the card's shadow paints into .main-content's padding. */
    overflow: clip;
    overflow-clip-margin: var(--panel-gap);
}

wa-divider {
    --spacing: 0;
    --width: var(--divider-size);
}

/* The header sits on the canvas, above the card (like the session view's): its separator would draw a
   hairline just above the card. Invisible but still taking its space. */
.project-detail-panel > wa-divider {
    visibility: hidden;
}
:where(html.compact-height) .project-detail-panel > .detail-header.compact-collapsed {
    border-bottom-color: transparent;
}

.detail-tabs {
    flex: 1;
    min-height: 0;
    overflow: hidden;
}

.detail-tabs::part(base) {
    height: 100%;
    overflow: hidden;
}

.detail-tabs::part(body) {
    flex: 1;
    min-height: 0;
    overflow: hidden;
    display: flex;
    flex-direction: column;
}

.detail-tabs :deep(wa-tab-panel::part(base)) {
    padding: 0;
}

.detail-tabs :deep(wa-tab-panel[active]) {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
}

.detail-tabs :deep(wa-tab-panel[active])::part(base) {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    overflow-y: auto;
}

.detail-tabs :deep(wa-tab-panel[name="timeline"])::part(base),
.detail-tabs :deep(wa-tab-panel[name="files"])::part(base),
.detail-tabs :deep(wa-tab-panel[name="git"])::part(base),
.detail-tabs :deep(wa-tab-panel[name="terminal"])::part(base) {
    overflow-y: hidden;
    padding-bottom: 0;
}

/* compact height: see utils/compactHeight.js */
:where(html.compact-height) .project-detail-panel {
    padding-top: 0;
}

/* Hide the divider (the tab bar now stays inline in the content) */
:where(html.compact-height) wa-divider {
    display: none;
}
</style>
