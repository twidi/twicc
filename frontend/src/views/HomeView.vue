<script setup>
import { computed, nextTick, provide, ref, shallowRef, watch, onMounted, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { useResizeObserver } from '@vueuse/core'
import { useRouter } from 'vue-router'
import { useNewSessionCreation } from '../composables/useNewSessionCreation'
import { useDataStore } from '../stores/data'
import { usePeersStore } from '../stores/peers'
import { usePeerSystemConfigured } from '../composables/usePeerSystemConfigured'
import { useCommandRegistry } from '../composables/useCommandRegistry'
import { useStartupPolling } from '../composables/useStartupPolling'
import { useComposerDrop } from '../composables/useComposerDrop.js'
import { HOME_COMPOSER_DROP_TARGET } from '../utils/homeComposer.js'
import ComposerDropOverlay from '../components/message/ComposerDropOverlay.vue'
import { provideHomeCardCascade } from '../composables/useHomeCardCascade'
import { useHomesStore } from '../stores/homes'
import { getHomeModuleType, HOME_MODULE_TYPES, homeModuleLabelKey } from '../homes/moduleRegistry.js'
import { cleanMaxColumns } from '../homes/homeConfig.js'
import { MAX_COLUMNS } from '../homes/masonry.js'
import HomeModuleGrid from '../components/home/HomeModuleGrid.vue'
import HomeSwitcher from '../components/home/HomeSwitcher.vue'
import HomeNameDialog from '../components/home/HomeNameDialog.vue'
import SegmentedControl from '../components/ui/SegmentedControl.vue'
import FetchErrorPanel from '../components/ui/FetchErrorPanel.vue'
import SidebarRail from '../components/sidebar/SidebarRail.vue'
import BrandLogo from '../components/ui/BrandLogo.vue'
import StartupProgressCallout from '../components/app/StartupProgressCallout.vue'
import ProjectEditDialog from '../components/project/ProjectEditDialog.vue'
import WorkspaceManageDialog from '../components/workspace/WorkspaceManageDialog.vue'

const router = useRouter()
const { t } = useI18n()
const homesStore = useHomesStore()
const handleNewSession = useNewSessionCreation()
const store = useDataStore()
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

const createDialogRef = ref(null)
const manageDialogRef = ref(null)

function handleProjectCreated(project) {
    router.push({ name: 'project', params: { projectId: project.id } })
}

// --- Homes (design: docs/plans/2026-12-06-home-modules-design.md) ---------
// The page shows one home: its modules on an adaptive grid. The modules ask
// for the project and workspace dialogs with the window events below.
const currentHome = computed(() => homesStore.currentHome)
// The home's width follows its column limit (see .home-view): a home of few columns
// keeps them at a readable width instead of stretching them over a wide screen.
const maxColumns = computed(() => cleanMaxColumns(currentHome.value?.maxColumns))

// Modules of a type this build does not know (a newer TwiCC, a removed module)
// are not shown; they stay in the stored home.
const shownModules = computed(() => (currentHome.value?.modules || []).filter((module) => getHomeModuleType(module.type)))

const editing = ref(false)
const nameDialogRef = ref(null)

// Files and text dropped anywhere on the home go to the composer module, when
// the home shows one (it registers itself here), as on a chat. Not while the
// modules are being edited.
const composerDropTarget = shallowRef(null)
provide(HOME_COMPOSER_DROP_TARGET, composerDropTarget)
const { dragOverType, onDragEnter, onDragLeave, onDragOver, onDrop } = useComposerDrop({
    sessionId: () => composerDropTarget.value?.sessionId(),
    insertText: text => composerDropTarget.value?.insertText(text),
    enabled: () => !!composerDropTarget.value?.sessionId() && !editing.value,
})

// Edit the shown home. An official home is read-only: the user edits a copy.
function startEditing() {
    if (!currentHome.value) return
    if (currentHome.value.official) {
        nameDialogRef.value?.openCopy(currentHome.value.id)
        return
    }
    editing.value = true
}

function stopEditing() {
    editing.value = false
}

// The edit bar sticks to the top: a module dragged under it is already at the
// page's top edge, for the auto-scroll.
const editBarRef = ref(null)
function editBarBottom() {
    return editBarRef.value?.getBoundingClientRect().bottom ?? 0
}

function handleHomeSaved({ id, mode }) {
    if (mode === 'rename') return
    homesStore.showHome(id)
    // After the home-change watcher below, which leaves the edit mode.
    nextTick(() => { editing.value = true })
}

function openHomeSettings() {
    window.dispatchEvent(new CustomEvent('twicc:open-settings-section', { detail: { section: 'home' } }))
}

// Another home, or the shown one deleted elsewhere: leave the edit mode.
watch(() => currentHome.value?.id, () => { editing.value = false })
watch(() => currentHome.value?.official, (official) => { if (official) editing.value = false })

// Module types the shown home does not have yet (each type appears once).
const addableModuleTypes = computed(() => {
    const present = new Set((currentHome.value?.modules || []).map((module) => module.type))
    return HOME_MODULE_TYPES.filter((entry) => !present.has(entry.type))
})

function onAddModule(event) {
    const type = event.detail?.item?.value
    if (!type || !currentHome.value) return
    const grid = moduleGridRef.value
    homesStore.addModule(currentHome.value.id, type, {
        column: grid?.newModuleColumn(type) ?? null,
        columns: grid?.shownColumns() ?? null,
    })
}

const maxColumnsOptions = computed(() => Array.from({ length: MAX_COLUMNS }, (_, index) => ({
    value: String(index + 1),
    label: String(index + 1),
    title: t('home.edit.maxColumnsOption', { count: index + 1 }, index + 1),
})))

// The grid gives the columns shown with each change (`columns`), and where a new module goes.
const moduleGridRef = ref(null)

function onModuleArrange(entries) {
    homesStore.arrangeModules(currentHome.value.id, entries)
}

function onModuleRemove(key, columns = null) {
    homesStore.removeModule(currentHome.value.id, key, columns)
}

function onModuleSpan(key, span, columns = null) {
    homesStore.setModuleSpan(currentHome.value.id, key, span, columns)
}

function onModuleHeight(key, height, columns = null) {
    homesStore.setModuleHeight(currentHome.value.id, key, height, columns)
}

// The logo and the title always share one line: the title's font shrinks when
// the line is too narrow (CSS formula in .home-header h1). The formula needs
// the title's width in em, which depends on the language and the font: it is
// measured here. Width and font size change together, so the ratio is stable.
const headerTitleRef = ref(null)
const titleEmWidth = ref(null)

useResizeObserver(headerTitleRef, () => {
    const title = headerTitleRef.value
    const fontSize = title ? parseFloat(getComputedStyle(title).fontSize) : 0
    if (fontSize > 0) titleEmWidth.value = title.scrollWidth / fontSize
})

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
    <div
        class="home-page"
        @dragenter="onDragEnter"
        @dragleave="onDragLeave"
        @dragover="onDragOver"
        @drop="onDrop"
    >
        <ComposerDropOverlay v-if="dragOverType" :kind="dragOverType" fixed />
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
        <div class="home-view" :style="{ '--home-max-columns': maxColumns }">
            <header class="home-header">
                <div
                    class="home-header-title-row"
                    :style="titleEmWidth ? { '--home-title-em-width': titleEmWidth } : null"
                >
                    <div class="home-header-brand">
                        <BrandLogo :size="36" animated />
                        <h1 ref="headerTitleRef">{{ $t('home.welcome') }}</h1>
                    </div>
                    <div class="home-header-switcher">
                        <HomeSwitcher
                            @edit="startEditing"
                            @create="nameDialogRef?.openCreate()"
                            @copy="(id) => nameDialogRef?.openCopy(id)"
                            @rename="(id) => nameDialogRef?.openRename(id)"
                            @manage="openHomeSettings"
                        />
                    </div>
                </div>
                <nav class="home-header-links">
                    <router-link v-if="totalSessionsCount > 0" :to="{ name: 'projects-all' }" class="home-header-link">
                        {{ $t('home.allSessions', { count: totalSessionsCount }, totalSessionsCount) }}<wa-icon name="arrow-right"></wa-icon>
                    </router-link>
                    <router-link :to="{ name: 'projects-artifacts' }" class="home-header-link">
                        {{ $t('navigation.artifacts') }}<wa-icon name="arrow-right"></wa-icon>
                    </router-link>
                </nav>
            </header>

            <!-- Startup progress (initial sync / background compute) -->
            <StartupProgressCallout />

            <!-- Edit mode toolbar -->
            <div v-if="editing && currentHome" ref="editBarRef" class="home-edit-bar" role="toolbar" :aria-label="$t('home.edit.toolbar')">
                <span class="home-edit-title">
                    <wa-icon name="pen"></wa-icon>
                    {{ $t('home.edit.editing', { name: currentHome.name }) }}
                </span>
                <span class="home-edit-hint">{{ $t('home.edit.hint') }}</span>
                <div class="home-edit-actions">
                    <wa-dropdown @wa-select="onAddModule">
                        <wa-button slot="trigger" size="small" appearance="outlined" variant="neutral" with-caret :disabled="!addableModuleTypes.length">
                            <wa-icon slot="start" name="plus"></wa-icon>
                            {{ $t('home.edit.addModule') }}
                        </wa-button>
                        <wa-dropdown-item v-for="entry in addableModuleTypes" :key="entry.type" :value="entry.type">
                            <wa-icon slot="icon" :name="entry.icon"></wa-icon>
                            {{ $t(homeModuleLabelKey(entry.type)) }}
                        </wa-dropdown-item>
                    </wa-dropdown>
                    <span class="home-edit-columns">
                        <span class="home-edit-columns-label" aria-hidden="true">{{ $t('home.edit.maxColumns') }}</span>
                        <SegmentedControl
                            :label="$t('home.edit.maxColumns')"
                            :model-value="String(maxColumns)"
                            :options="maxColumnsOptions"
                            @update:model-value="homesStore.setHomeMaxColumns(currentHome.id, Number($event))"
                        />
                    </span>
                    <wa-button size="small" variant="brand" @click="stopEditing">
                        <wa-icon slot="start" name="check"></wa-icon>
                        {{ $t('home.edit.done') }}
                    </wa-button>
                </div>
            </div>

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
                    <!-- Empty home -->
                    <div v-if="!shownModules.length" class="home-empty">
                        <wa-icon name="table-cells-large" class="home-empty-icon"></wa-icon>
                        <p>{{ $t('home.empty.message') }}</p>
                        <wa-button v-if="!editing" size="small" variant="brand" appearance="outlined" @click="startEditing">
                            <wa-icon slot="start" name="pen"></wa-icon>
                            {{ currentHome?.official ? $t('home.switcher.customize') : $t('home.switcher.edit') }}
                        </wa-button>
                    </div>

                    <!-- The home's modules -->
                    <HomeModuleGrid
                        v-else
                        ref="moduleGridRef"
                        :key="currentHome.id"
                        :home-id="currentHome.id"
                        :modules="shownModules"
                        :editing="editing"
                        :max-columns="maxColumns"
                        :page-inset-top="editBarBottom"
                        @arrange="onModuleArrange"
                        @remove="onModuleRemove"
                        @span="onModuleSpan"
                        @height="onModuleHeight"
                    />
                </template>
            </main>

            <ProjectEditDialog ref="createDialogRef" @saved="handleProjectCreated" />
            <WorkspaceManageDialog ref="manageDialogRef" />
            <HomeNameDialog ref="nameDialogRef" @saved="handleHomeSaved" />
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
    /* The bottom padding matches the header's bottom margin: a home shorter
       than the viewport is centred between the two (see .home-content). */
    padding: var(--wa-space-l) var(--wa-space-l) var(--wa-space-xl);
    /* As wide as its column limit allows (`--home-max-columns`, set inline):
       columns of at most 36rem, the grid's gap (2rem, HomeModuleGrid) between
       them, the side paddings; never more than a comfortable 1800px. */
    max-width: min(
        1800px,
        calc(var(--home-max-columns, 6) * 36rem + (var(--home-max-columns, 6) - 1) * 2rem + 2 * var(--wa-space-l))
    );
    box-sizing: border-box;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    min-height: 100dvh;
}

.home-header {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-xs);
    margin-bottom: var(--wa-space-xl);
    flex-shrink: 0;
}

.home-header-title-row {
    /* The title's font size reads the row's width (cqi). */
    container-type: inline-size;
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--wa-space-xs) var(--wa-space-s);
}

/* Logo and title: never split, the title shrinks instead. */
.home-header-brand {
    display: flex;
    align-items: center;
    gap: var(--wa-space-s);
    min-width: 0;
}

/* At the right end of the title's line; when it does not fit there, at the
   right end of the next line. */
.home-header-switcher {
    margin-inline-start: auto;
}

.home-header-links {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-2xs) var(--wa-space-l);
}

.home-header-link {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    color: var(--wa-color-text-link);
    text-decoration: underline;
    text-decoration-color: color-mix(in oklab, currentColor 40%, transparent);
    text-underline-offset: 0.2em;
}

.home-header-link:hover {
    text-decoration-color: currentColor;
}

.home-header-link wa-icon {
    font-size: 0.85em;
}

.home-header h1 {
    margin: 0;
    white-space: nowrap;
    /* At most 2xl; less when the row cannot hold the logo (36px), the gap and
       the whole title: the room left, divided by the title's width in em
       (measured, see titleEmWidth). 1px of slack absorbs the rounding. Before
       the first measure, the tiny fallback ratio keeps 2xl. */
    font-size: min(
        var(--wa-font-size-2xl),
        (100cqi - 36px - var(--wa-space-s) - 1px) / var(--home-title-em-width, 0.01)
    );
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--wa-color-text-normal);
}


.home-edit-bar {
    position: sticky;
    top: 0;
    z-index: 3;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-s) var(--wa-space-m);
    margin-bottom: var(--wa-space-l);
    padding: var(--wa-space-s) var(--wa-space-m);
    border: 1px solid var(--wa-color-brand-border-normal, var(--wa-color-brand));
    border-radius: var(--wa-border-radius-l);
    background: var(--wa-color-surface-raised, var(--wa-color-surface-default));
    box-shadow: var(--wa-shadow-s);
}

.home-edit-title {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-xs);
    font-weight: 600;
}

.home-edit-hint {
    flex: 1;
    min-width: 12rem;
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}

.home-edit-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-s);
}

.home-edit-columns {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-xs);
}

.home-edit-columns-label {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
    white-space: nowrap;
}

.home-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--wa-space-s);
    min-height: 30dvh;
    padding: var(--wa-space-xl);
    border: 1px dashed var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-l);
    color: var(--wa-color-text-quiet);
    text-align: center;
}

.home-empty p {
    margin: 0;
}

.home-empty-icon {
    font-size: var(--wa-font-size-2xl);
}

.home-content {
    flex: 1;
    display: flex;
    flex-direction: column;
    /* Modules that fit in the room under the header are centred in it.
       Taller ones fill it from its top, as usual (`safe`). */
    justify-content: safe center;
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
