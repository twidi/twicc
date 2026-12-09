<script setup>
// ArtifactWidgetBoard.vue — the widget board of the Artifacts mode (design:
// docs/plans/2026-12-09-artifact-widgets-design.md, "Widget board"): the page
// shown when no bookmark is open. It is the custom home's grid and edit mode on
// one reserved home (ARTIFACTS_BOARD_HOME_ID), created at the first added widget.
//
// Board filter: the board shows the widgets whose bookmark the artifacts sidebar
// lists in the current context (same scope rules, same "Show all" setting, no
// search text). One stored layout for every context: a move keeps the stored
// places of the widgets the filter hides.
//
// Lifecycle: the Artifacts view mounts the board only while it is shown (see
// ArtifactsBrowserView's `boardActive`), so the widget iframes exist only then.
// The frames are pooled: ProjectView's FrameHost paints them (no host here).
import { computed, provide, ref, useId, watch } from 'vue'
import { useDataStore } from '../../stores/data'
import { useWorkspacesStore } from '../../stores/workspaces'
import { useSettingsStore } from '../../stores/settings'
import { useHomesStore } from '../../stores/homes'
import { useFramePoolStore } from '../../stores/framePool'
import { useArtifactWidgetsStore } from '../../stores/artifactWidgets'
import { provideWidgetPromptQueue } from '../../composables/useWidgetPromptQueue'
import { useHomeWidgetPage } from '../../composables/useHomeWidgetPage'
import { computeArtifactBookmarkList } from '../../utils/sidebarArtifactBookmarks'
import { ARTIFACT_ICON } from '../../utils/artifactBookmark'
import { cleanMaxColumns, MAX_MODULES_PER_HOME, widgetIdentity } from '../../homes/homeConfig.js'
import { ARTIFACTS_BOARD_HOME_ID } from '../../homes/officialHomes.js'
import { HOME_FRAME_CLIP } from '../../homes/gridColumns.js'
import { boardBookmarkIds, isShownBoardModule } from '../../homes/widgetBoard.js'
import HomeEditBar from '../home/HomeEditBar.vue'
import HomeModuleGrid from '../home/HomeModuleGrid.vue'
import HelpTextLink from '../help/HelpTextLink.vue'
import AppTooltip from '../ui/AppTooltip.vue'
import ArtifactsHelpButton from './ArtifactsHelpButton.vue'
import ArtifactBrokerPrompt from './ArtifactBrokerPrompt.vue'
import ArtifactWidgetPickerDialog from './ArtifactWidgetPickerDialog.vue'

const props = defineProps({
    effectiveProjectId: { type: String, default: null },
    activeWorkspaceId: { type: String, default: null },
})

const dataStore = useDataStore()
const workspacesStore = useWorkspacesStore()
const settingsStore = useSettingsStore()
const homesStore = useHomesStore()
const framePool = useFramePoolStore()

// --- Board filter ---------------------------------------------------------------
// The sidebar list's inputs (ArtifactBookmarkList), without its search text.
const filteredBookmarks = computed(() => computeArtifactBookmarkList({
    bookmarks: dataStore.artifactBookmarks,
    workspaces: workspacesStore,
    effectiveProjectId: props.effectiveProjectId,
    activeWorkspaceId: props.activeWorkspaceId,
    mainProjectId: dataStore.getMainRepoProjectId(props.effectiveProjectId),
    showAll: settingsStore.isShowAllArtifacts,
}))
const filteredIds = computed(() => boardBookmarkIds(filteredBookmarks.value))

// The same predicate for the shown list and `arrangeModules`: the hidden modules keep their stored index.
function isShownModule(module) {
    return isShownBoardModule(module, filteredIds.value)
}

const board = computed(() => homesStore.board)
const maxColumns = computed(() => cleanMaxColumns(board.value?.maxColumns))
// A full board takes no more widget (as a custom home): the add buttons are disabled,
// their tooltip says why.
const boardFull = computed(() => (board.value?.modules.length ?? 0) >= MAX_MODULES_PER_HOME)
const addButtonId = `awb-add-${useId()}`
// Before the bookmark list is loaded, no widget passes the filter: the page does not
// offer to add one yet (the board may already hold widgets).
const bookmarksLoaded = computed(() => !!dataStore.artifactBookmarksLoaded)

// --- Widgets ----------------------------------------------------------------------
// A widget frame clips to the board's scroll container: a scrolled-out widget never
// paints over the Artifacts mode's chrome.
const scrollRef = ref(null)
provide(HOME_FRAME_CLIP, scrollRef)

// One broker consent dialog at a time for all the widgets of the board.
const widgetPromptQueue = provideWidgetPromptQueue()

const moduleGridRef = ref(null)
// The block above the grid (the Edit button, the edit bar, its wrapping).
const boardTopRef = ref(null)

// The shown modules (stable while the same), the widgets' discovery, the frames' moves
// and the picker's adds: shared with the custom home. The board is created with its
// first widget, by the store, in the same write.
const { shownModules, hasShownWidgets, discoverShownWidgets, onWidgetAdd } = useHomeWidgetPage({
    modules: () => board.value?.modules,
    isShown: isShownModule,
    homeId: () => ARTIFACTS_BOARD_HOME_ID,
    gridRef: moduleGridRef,
    topRef: boardTopRef,
    homesStore,
    framePool,
    widgetsStore: useArtifactWidgetsStore(),
})

// Once per board show, one forced discovery of its shown widgets. On a cold load the
// bookmark list arrives later: the discovery waits for the first shown widget.
let discovered = false
let stopDiscovery = null
stopDiscovery = watch(hasShownWidgets, (shown) => {
    if (discovered || !shown) return
    discovered = discoverShownWidgets()
    stopDiscovery?.()
}, { immediate: true })
if (discovered) stopDiscovery()

// --- Edit mode --------------------------------------------------------------------
const editing = ref(false)

// Nothing shown (every widget removed, or none in this context): the empty page,
// with its own "Add a widget" button, replaces the edit mode.
watch(hasShownWidgets, (shown) => { if (!shown) editing.value = false })

function onModuleArrange(entries) {
    homesStore.arrangeModules(ARTIFACTS_BOARD_HOME_ID, entries, isShownModule)
}

function onModuleRemove(key, columns = null) {
    homesStore.removeModule(ARTIFACTS_BOARD_HOME_ID, key, columns)
}

function onModuleSpan(key, span, columns = null) {
    homesStore.setModuleSpan(ARTIFACTS_BOARD_HOME_ID, key, span, columns)
}

function onModuleHeight(key, height, columns = null) {
    homesStore.setModuleHeight(ARTIFACTS_BOARD_HOME_ID, key, height, columns)
}

function onMaxColumns(value) {
    homesStore.setHomeMaxColumns(ARTIFACTS_BOARD_HOME_ID, value)
}

// --- Add a widget -------------------------------------------------------------------
const widgetPickerRef = ref(null)

// The picker lists the bookmarks of the board filter only.
function openWidgetPicker() {
    widgetPickerRef.value?.open({
        bookmarks: filteredBookmarks.value,
        placed: new Set((board.value?.modules || []).map(widgetIdentity).filter(Boolean)),
    })
}
</script>

<template>
    <div class="artifact-widget-board">
        <!-- Empty board: today's "select an artifact" page (styled by ArtifactsBrowserView's
             .abv-empty), plus the widget entry points once the bookmark list is loaded. -->
        <div v-if="!hasShownWidgets" class="abv-empty panel-card">
            <wa-icon :name="ARTIFACT_ICON" class="abv-empty__icon"></wa-icon>
            <div>{{ $t('artifacts.browser.select') }}</div>
            <ArtifactsHelpButton />
            <template v-if="bookmarksLoaded">
                <wa-button :id="addButtonId" appearance="outlined" variant="neutral" size="small" :disabled="boardFull" @click="openWidgetPicker">
                    <wa-icon slot="start" name="plus"></wa-icon>
                    {{ $t('artifacts.widgets.addButton') }}
                </wa-button>
                <AppTooltip v-if="boardFull" :for="addButtonId">
                    {{ $t('artifacts.widgets.boardFull', { count: MAX_MODULES_PER_HOME }) }}
                </AppTooltip>
                <HelpTextLink help-key="artifact-widgets" :label="$t('artifacts.widgets.whatAreWidgets')" />
            </template>
        </div>

        <template v-else>
            <div ref="boardTopRef" class="awb-top" :style="{ '--home-max-columns': maxColumns }">
                <HomeEditBar
                    v-if="editing"
                    :title="$t('artifacts.widgets.boardTitle')"
                    :max-columns="maxColumns"
                    @update:max-columns="onMaxColumns"
                    @done="editing = false"
                >
                    <template #add>
                        <wa-button :id="addButtonId" size="small" appearance="outlined" variant="neutral" :disabled="boardFull" @click="openWidgetPicker">
                            <wa-icon slot="start" name="plus"></wa-icon>
                            {{ $t('artifacts.widgets.addButton') }}
                        </wa-button>
                        <AppTooltip v-if="boardFull" :for="addButtonId">
                            {{ $t('artifacts.widgets.boardFull', { count: MAX_MODULES_PER_HOME }) }}
                        </AppTooltip>
                    </template>
                </HomeEditBar>
                <div v-else class="awb-toolbar">
                    <wa-button size="small" appearance="plain" variant="neutral" @click="editing = true">
                        <wa-icon slot="start" name="pen"></wa-icon>
                        {{ $t('artifacts.widgets.editBoard') }}
                    </wa-button>
                </div>
            </div>

            <!-- The board's own scroll container (the Artifacts mode does not scroll the window). -->
            <div ref="scrollRef" class="awb-scroll">
                <div class="awb-view" :style="{ '--home-max-columns': maxColumns }">
                    <HomeModuleGrid
                        ref="moduleGridRef"
                        :home-id="ARTIFACTS_BOARD_HOME_ID"
                        :modules="shownModules"
                        :editing="editing"
                        :max-columns="maxColumns"
                        @arrange="onModuleArrange"
                        @remove="onModuleRemove"
                        @span="onModuleSpan"
                        @height="onModuleHeight"
                    />
                </div>
            </div>
        </template>

        <ArtifactWidgetPickerDialog ref="widgetPickerRef" @add="onWidgetAdd" />
        <ArtifactBrokerPrompt
            v-if="hasShownWidgets"
            :prompt="widgetPromptQueue.current.value?.prompt ?? null"
            :source="widgetPromptQueue.current.value?.source ?? null"
            @decision="widgetPromptQueue.current.value?.decide($event)"
        />
    </div>
</template>

<style scoped>
.artifact-widget-board {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
}

/* The Edit button or the edit bar, above the scroll container: the grid's drag
   auto-scroll zone starts below them. As wide as the grid (see .awb-view). */
.awb-top,
.awb-view {
    width: 100%;
    max-width: min(
        1800px,
        calc(var(--home-max-columns, 6) * 36rem + (var(--home-max-columns, 6) - 1) * 2rem + 2 * var(--wa-space-m))
    );
    box-sizing: border-box;
    margin-inline: auto;
    padding-inline: var(--wa-space-m);
}

.awb-top {
    flex-shrink: 0;
}

.awb-toolbar {
    display: flex;
    justify-content: flex-end;
    padding-bottom: var(--wa-space-xs);
}

.awb-scroll {
    flex: 1;
    min-height: 0;
    overflow: auto;
}

.awb-view {
    padding-block: var(--wa-space-xs) var(--wa-space-l);
}
</style>
