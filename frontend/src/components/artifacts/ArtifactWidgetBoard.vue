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
import { computed, provide, ref, watch } from 'vue'
import { useResizeObserver } from '@vueuse/core'
import { useDataStore } from '../../stores/data'
import { useWorkspacesStore } from '../../stores/workspaces'
import { useSettingsStore } from '../../stores/settings'
import { useHomesStore } from '../../stores/homes'
import { useFramePoolStore } from '../../stores/framePool'
import { useArtifactWidgetsStore } from '../../stores/artifactWidgets'
import { provideWidgetPromptQueue } from '../../composables/useWidgetPromptQueue'
import { computeArtifactBookmarkList } from '../../utils/sidebarArtifactBookmarks'
import { ARTIFACT_ICON } from '../../utils/artifactBookmark'
import { cleanMaxColumns, WIDGET_MODULE_TYPE, widgetIdentity } from '../../homes/homeConfig.js'
import { ARTIFACTS_BOARD_HOME_ID } from '../../homes/officialHomes.js'
import { HOME_FRAME_CLIP } from '../../homes/gridColumns.js'
import { boardBookmarkIds, isShownBoardModule, shownWidgetBookmarkIds } from '../../homes/widgetBoard.js'
import HomeEditBar from '../home/HomeEditBar.vue'
import HomeModuleGrid from '../home/HomeModuleGrid.vue'
import HelpTextLink from '../help/HelpTextLink.vue'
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
const widgetsStore = useArtifactWidgetsStore()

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

// The previous list while the same modules are shown: a bookmark update (a host
// allowed "Forever", a rename) re-runs the filter, and must not re-place the grid.
const shownModules = computed((previous) => {
    const modules = (board.value?.modules || []).filter(isShownModule)
    const same = previous && previous.length === modules.length && modules.every((module, index) => module === previous[index])
    return same ? previous : modules
})
const hasShownWidgets = computed(() => shownModules.value.length > 0)

// --- Widgets ----------------------------------------------------------------------
// A widget frame clips to the board's scroll container: a scrolled-out widget never
// paints over the Artifacts mode's chrome.
const scrollRef = ref(null)
provide(HOME_FRAME_CLIP, scrollRef)

// One broker consent dialog at a time for all the widgets of the board.
const widgetPromptQueue = provideWidgetPromptQueue()

// Once per board show, one forced discovery of the bookmarks of its shown widgets: a
// widget file deleted or created since is seen without a tab reload. Before the
// modules mount (`pre` flush): their own (unforced) request joins this one. On a cold
// load the bookmark list arrives later: the discovery waits for the first shown widget.
let discoveryDone = false
let stopDiscovery = null
stopDiscovery = watch(() => shownWidgetBookmarkIds(shownModules.value), (ids) => {
    if (discoveryDone || !ids.length) return
    discoveryDone = true
    widgetsStore.request(ids, { force: true }).catch(() => {})
    stopDiscovery?.()
}, { immediate: true })
if (discoveryDone) stopDiscovery()

// The grid moves when the block above it (the Edit button, the edit bar, its wrapping)
// changes height: the pooled frames follow.
const boardTopRef = ref(null)
useResizeObserver(boardTopRef, () => {
    if (hasShownWidgets.value) framePool.bumpGeometry()
})

// --- Edit mode --------------------------------------------------------------------
const editing = ref(false)

// Nothing shown (every widget removed, or none in this context): the empty page,
// with its own "Add a widget" button, replaces the edit mode.
watch(hasShownWidgets, (shown) => { if (!shown) editing.value = false })

const moduleGridRef = ref(null)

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

// The board is created at its first widget. `done` tells the picker, synchronously,
// whether the board took the widget (the store refuses it for a full board, a widget
// already placed, or a bookmark deleted meanwhile).
function onWidgetAdd({ bookmarkId, path, span, height, done }) {
    const homeId = homesStore.ensureBoard()
    const grid = moduleGridRef.value
    const widgetSpan = span ?? 1
    const key = homesStore.addWidgetModule(homeId, { bookmarkId, path }, {
        span: widgetSpan,
        height: height ?? null,
        column: grid?.newModuleColumn(WIDGET_MODULE_TYPE, widgetSpan) ?? null,
        columns: grid?.shownColumns() ?? null,
    })
    done?.(key !== null)
}
</script>

<template>
    <div class="artifact-widget-board">
        <!-- Empty board: today's "select an artifact" page, plus the widget entry points. -->
        <div v-if="!hasShownWidgets" class="awb-empty panel-card">
            <wa-icon :name="ARTIFACT_ICON" class="awb-empty__icon"></wa-icon>
            <div>{{ $t('artifacts.browser.select') }}</div>
            <ArtifactsHelpButton />
            <wa-button appearance="outlined" variant="neutral" size="small" @click="openWidgetPicker">
                <wa-icon slot="start" name="plus"></wa-icon>
                {{ $t('artifacts.widgets.addTitle') }}
            </wa-button>
            <HelpTextLink help-key="artifact-widgets" :label="$t('artifacts.widgets.whatAreWidgets')" />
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
                        <wa-button size="small" appearance="outlined" variant="neutral" @click="openWidgetPicker">
                            <wa-icon slot="start" name="plus"></wa-icon>
                            {{ $t('artifacts.widgets.addTitle') }}
                        </wa-button>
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

/* Same look as the Artifacts view's other placeholders (.abv-empty). */
.awb-empty {
    flex: 1;
    min-height: 0;
    overflow: auto;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--wa-space-s);
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-m);
    padding: var(--wa-space-xl);
}

.awb-empty__icon {
    font-size: 2rem;
    opacity: 0.5;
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
