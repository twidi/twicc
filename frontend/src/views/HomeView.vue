<script setup>
import { computed, ref, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { useNewSessionCreation } from '../composables/useNewSessionCreation'
import { useDataStore } from '../stores/data'
import { useWorkspacesStore } from '../stores/workspaces'
import { usePeersStore } from '../stores/peers'
import { usePeerSystemConfigured } from '../composables/usePeerSystemConfigured'
import { useCommandRegistry } from '../composables/useCommandRegistry'
import { useStartupPolling } from '../composables/useStartupPolling'
import { provideHomeCardCascade } from '../composables/useHomeCardCascade'
import ProjectList from '../components/project/ProjectList.vue'
import ProjectlessHomeSection from '../components/project/ProjectlessHomeSection.vue'
import WorkspaceList from '../components/workspace/WorkspaceList.vue'
import FetchErrorPanel from '../components/ui/FetchErrorPanel.vue'
import SidebarRail from '../components/sidebar/SidebarRail.vue'
import ActivitySparkline from '../components/activity/ActivitySparkline.vue'
import AppTooltip from '../components/ui/AppTooltip.vue'
import BrandLogo from '../components/ui/BrandLogo.vue'
import StartupProgressCallout from '../components/app/StartupProgressCallout.vue'
import ProjectEditDialog from '../components/project/ProjectEditDialog.vue'
import WorkspaceManageDialog from '../components/workspace/WorkspaceManageDialog.vue'
import { ARTIFACT_ICON } from '../utils/artifactBookmark'

const router = useRouter()
const handleNewSession = useNewSessionCreation()
const store = useDataStore()
const workspacesStore = useWorkspacesStore()
const peersStore = usePeersStore()
const peerSystemConfigured = usePeerSystemConfigured()
const { openPalette } = useCommandRegistry()

function handleRailSelectMode(mode) {
    router.push({ name: mode === 'artifacts' ? 'projects-artifacts' : 'projects-all' })
}

function openPeerInbox() {
    window.dispatchEvent(new CustomEvent('twicc:open-peer-inbox'))
}

// Home card cascade (step 7b): the workspace and project cards enter top to bottom.
provideHomeCardCascade()

// Poll home data during startup so sparklines and project stats update
// as sessions are indexed by background compute.
useStartupPolling(() => store.loadHomeData())

// Total sessions count (sum of all projects)
const totalSessionsCount = computed(() =>
    store.getProjects.reduce((sum, p) => sum + (p.sessions_count || 0), 0)
)

// Loading and error states
// Also loading until the first home fetch has ended while nothing is shown yet: the store raises its
// flag only once that fetch starts (after the first render). Rendering the content in that gap mounts
// every card, then tears it all down for the spinner and mounts it again.
const isLoading = computed(() =>
    store.isProjectsListLoading || (!store.projectsLoaded && !store.getProjects.length)
)
const hasError = computed(() => store.didProjectsListFailToLoad)

function handleProjectSelect(project) {
    router.push({ name: 'project', params: { projectId: project.id } })
}

const createDialogRef = ref(null)
const manageDialogRef = ref(null)

function openCreateDialog() {
    createDialogRef.value?.open()
}

function handleProjectCreated(project) {
    router.push({ name: 'project', params: { projectId: project.id } })
}

// Workspaces
function handleWorkspaceSelect(workspace) {
    router.push({ name: 'projects-all', query: { workspace: workspace.id } })
}

function handleWorkspaceMenuSelect(event, workspace) {
    const item = event.detail?.item
    if (!item) return
    if (item.value === 'manage') {
        manageDialogRef.value?.openForWorkspace(workspace.id)
    } else if (item.value === 'archive') {
        workspacesStore.updateWorkspace(workspace.id, { archived: true })
    } else if (item.value === 'unarchive') {
        workspacesStore.updateWorkspace(workspace.id, { archived: false })
    } else if (item.value === 'delete') {
        workspacesStore.deleteWorkspace(workspace.id)
    }
}

// Global weekly activity from the store
const globalWeeklyActivity = computed(() => store.weeklyActivity._global || [])

async function handleRetry() {
    await store.loadHomeData()
}

// Open dialogs (triggered by command palette custom events)
function openNewProjectDialog() {
    createDialogRef.value?.open()
}
function openNewWorkspaceDialog() {
    manageDialogRef.value?.openNew()
}
function openManageWorkspacesDialog() {
    manageDialogRef.value?.open()
}
function openEditWorkspaceDialog(e) {
    manageDialogRef.value?.openForWorkspace(e.detail?.workspaceId)
}

// The home page is a weekly activity reader (design 2026-11-28-statistics-refresh-traffic §6):
// `activity_updated` reads `/api/home/` only while a reader is displayed.
let unregisterWeeklyReader = null

onMounted(() => {
    unregisterWeeklyReader = store.registerWeeklyReader()
    window.addEventListener('twicc:open-new-project-dialog', openNewProjectDialog)
    window.addEventListener('twicc:open-new-workspace-dialog', openNewWorkspaceDialog)
    window.addEventListener('twicc:open-manage-workspaces-dialog', openManageWorkspacesDialog)
    window.addEventListener('twicc:open-edit-workspace-dialog', openEditWorkspaceDialog)
})
onBeforeUnmount(() => {
    unregisterWeeklyReader?.()
    unregisterWeeklyReader = null
    window.removeEventListener('twicc:open-new-project-dialog', openNewProjectDialog)
    window.removeEventListener('twicc:open-new-workspace-dialog', openNewWorkspaceDialog)
    window.removeEventListener('twicc:open-manage-workspaces-dialog', openManageWorkspacesDialog)
    window.removeEventListener('twicc:open-edit-workspace-dialog', openEditWorkspaceDialog)
})
</script>

<template>
    <div class="home-page">
        <SidebarRail
            class="home-rail"
            mode="home"
            :peer-configured="peerSystemConfigured"
            :inbox-count="peersStore.inboxCount"
            @new-session="handleNewSession"
            @select-mode="handleRailSelectMode"
            @palette="openPalette"
            @inbox="openPeerInbox"
        />
        <div class="home-view">
            <header class="home-header">
                <BrandLogo :size="36" animated />
                <h1>{{ $t('home.welcome') }}</h1>
                <span id="home-global-sparkline" class="global-sparkline">
                    <ActivitySparkline reveal :data="globalWeeklyActivity" />
                </span>
                <AppTooltip for="home-global-sparkline">{{ $t('home.activity.tooltip') }}</AppTooltip>
                <div class="home-header-actions">
                    <wa-button v-if="totalSessionsCount > 0" variant="brand" appearance="filled-outlined" size="small" @click="router.push({ name: 'projects-all' })">
                        {{ $t('home.allSessions', { count: totalSessionsCount }, totalSessionsCount) }} <wa-icon slot="end" name="arrow-right"></wa-icon>
                    </wa-button>
                    <wa-button variant="brand" appearance="filled-outlined" size="small" @click="router.push({ name: 'projects-artifacts' })">
                        <wa-icon slot="start" :name="ARTIFACT_ICON"></wa-icon>
                        {{ $t('navigation.artifacts') }} <wa-icon slot="end" name="arrow-right"></wa-icon>
                    </wa-button>
                </div>
            </header>

            <!-- Startup progress (initial sync / background compute) -->
            <StartupProgressCallout />

            <main class="home-content">
                <!-- Error state -->
                <FetchErrorPanel
                    v-if="hasError"
                    :loading="isLoading"
                    @retry="handleRetry"
                >
                    {{ $t('home.projects.loadError') }}
                </FetchErrorPanel>

                <!-- Loading state -->
                <div v-else-if="isLoading" class="loading-state">
                    <wa-spinner></wa-spinner>
                    <span>{{ $t('home.projects.loading') }}</span>
                </div>

                <!-- Normal content -->
                <template v-else>
                    <!-- Projectless sessions: their own block, before the workspaces,
                         once the projectless project holds a session -->
                    <ProjectlessHomeSection @select="handleProjectSelect" />

                    <!-- Workspaces section -->
                    <WorkspaceList
                        @select="handleWorkspaceSelect"
                        @menu-select="handleWorkspaceMenuSelect"
                        @manage="manageDialogRef?.open()"
                        @create="manageDialogRef?.openNew()"
                    />

                    <ProjectList @select="handleProjectSelect" @create="openCreateDialog" />
                </template>
            </main>

            <ProjectEditDialog ref="createDialogRef" @saved="handleProjectCreated" />
            <WorkspaceManageDialog ref="manageDialogRef" />
        </div>
    </div>
</template>

<style scoped>
.home-page {
    padding-inline-start: var(--rail-width);
    min-height: 100dvh;
}

.home-page > .home-rail {
    position: fixed;
    inset-block: 0;
    inset-inline-start: 0;
    height: 100dvh;
}

.home-view {
    padding: var(--wa-space-l);
    max-width: 900px;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    min-height: 100dvh;
}

.home-header {
    display: flex;
    justify-content: start;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--wa-space-s);
    margin-bottom: var(--wa-space-xl);
    flex-shrink: 0;
}

.home-header h1 {
    margin: 0;
    font-size: var(--wa-font-size-2xl);
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--wa-color-text-normal);
}

.home-header-actions {
    margin-left: auto;
    display: flex;
    align-items: center;
    gap: var(--wa-space-s);
    flex-wrap: wrap;
}

.global-sparkline {
    flex-shrink: 0;
}

.home-content {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-l);
    min-height: 0;
}

.loading-state {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--wa-space-s);
    min-height: 50dvh;
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-m);
}

</style>
