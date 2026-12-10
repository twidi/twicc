<script setup>
// Home module: a widget of a bookmarked artifact (design:
// docs/plans/2026-12-09-artifact-widgets-design.md, "Widget module", "Lifecycle",
// "Widget header", "Missing pieces").
//
// The widget's HTML file runs in a pooled iframe (PersistentFrame: the page's
// FrameHost paints it over this module's placeholder), so a layout change (move,
// span, height level, resize) never reloads it. The iframe exists only while the
// page that shows the module is mounted: no cost when it is not shown.
//
// The widget runs like its artifact: same network broker, and the bookmark is the
// consent unit (`bookmark:<id>`), shared with the artifact and its other widgets.
// Its consent prompts go to the page's queue (one dialog at a time per page).
//
// The module waits for the discovery of its bookmark's widgets (stores/artifactWidgets):
// a widget file gone shows a "file missing" state, never an iframe on a 404. If the
// discovery fails, the frame loads anyway.
//
// Its height is the level's fixed height (`--home-module-max-height`, set by the grid),
// not a cap: an iframe has no natural height. In edit mode the frame keeps running but
// is hidden (it would paint over the module's edit toolbar): a neutral surface shows
// the widget's name instead.
import { computed, inject, onMounted, onUnmounted, ref, toValue, useId } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { useArtifactBroker } from '../../../composables/useArtifactBroker'
import { holdHomeModuleUntil } from '../../../composables/useHomeModuleReady'
import { useWidgetPromptQueue } from '../../../composables/useWidgetPromptQueue'
import { HOME_FRAME_CLIP, HOME_GRID_EDITING } from '../../../homes/gridColumns.js'
import { widgetFallbackName } from '../../../homes/homeConfig.js'
import { isWidgetFileMissing, showsWidgetFrame } from '../../../homes/widgetModule.js'
import { useArtifactWidgetsStore } from '../../../stores/artifactWidgets'
import { useDataStore } from '../../../stores/data'
import { apiFetch } from '../../../utils/api'
import { bookmarkLinkConsent, jsonPoster } from '../../../artifact-broker/linkConsent.js'
import { artifactBookmarkRouteLocation } from '../../../utils/artifactBookmark'
import PersistentFrame from '../../frames/PersistentFrame.vue'
import AppTooltip from '../../ui/AppTooltip.vue'
import HomeModuleHeader from '../HomeModuleHeader.vue'

const props = defineProps({
    /** The stored module: `{ key, type: 'widget', span, height?, widget: { bookmarkId, path } }`. */
    module: { type: Object, required: true },
})

const { t } = useI18n()
const router = useRouter()
const route = useRoute()
const dataStore = useDataStore()
const widgetsStore = useArtifactWidgetsStore()

const bookmarkId = computed(() => props.module.widget.bookmarkId)
const path = computed(() => props.module.widget.path)
const bookmark = computed(() => dataStore.artifactBookmarks[bookmarkId.value] ?? null)

// --- Discovery ----------------------------------------------------------------
const discoveryFailed = ref(false)
const discovered = computed(() => widgetsStore.widget(bookmarkId.value, path.value))
const known = computed(() => widgetsStore.known(bookmarkId.value))
const missing = computed(() => isWidgetFileMissing({ known: known.value, discovered: discovered.value }))
const showFrame = computed(() => showsWidgetFrame({
    known: known.value, discovered: discovered.value, discoveryFailed: discoveryFailed.value,
}))

function discover(options) {
    widgetsStore.request([bookmarkId.value], options).then(
        () => { discoveryFailed.value = false },
        () => { discoveryFailed.value = true },
    )
}

// No `force`: the page already asked for a fresh discovery of its widgets.
onMounted(() => discover())
// Registered after the request above: the module shows once its state is known.
holdHomeModuleUntil(() => known.value || discoveryFailed.value)

const name = computed(() => discovered.value?.name || widgetFallbackName(path.value, bookmark.value?.name))
const bookmarkName = computed(() => bookmark.value?.name || '')

// --- Frame --------------------------------------------------------------------
const frameId = `artifact-widget:${useId()}`
const src = computed(() => `/artifacts/${bookmarkId.value}/${path.value.split('/').map(encodeURIComponent).join('/')}`)
// Stable identity: a new object would patch the pooled frame's descriptor for nothing.
const frameAttrs = computed(() => ({
    sandbox: 'allow-scripts allow-same-origin allow-forms',
    title: t('artifacts.widgets.frameTitle', { name: name.value }),
}))
const remountKey = ref(0)

const editingSource = inject(HOME_GRID_EDITING, null)
const editing = computed(() => !!toValue(editingSource))
const clipSource = inject(HOME_FRAME_CLIP, null)
const clipEl = computed(() => toValue(clipSource) ?? null)

const persistentFrameRef = ref(null)
const frameEl = computed(() => persistentFrameRef.value?.frameEl ?? null)

function reload() {
    // A missing file or a failed discovery: look for the widget again (an agent may have created the
    // file since, or the failure was transient).
    if (missing.value || discoveryFailed.value) discover({ force: true })
    // No frame for a missing file.
    if (!missing.value) remountKey.value++
}

function open() {
    if (bookmark.value) router.push(artifactBookmarkRouteLocation(bookmark.value, route))
}

// --- Network broker -----------------------------------------------------------
// As the artifact's own preview (FilePane): "Forever" persists on the bookmark, a
// denial is recorded on it, and the hosts are read live from the data store.
async function persistBrokerAllow(url, kind) {
    const id = bookmark.value?.id
    if (id == null) return
    await apiFetch(`/api/artifact-bookmarks/${id}/allowed-hosts/`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ url, kind }),
    })
}

const { brokerPrompt, onBrokerDecision } = useArtifactBroker(
    frameEl,
    () =>
        showFrame.value
            ? {
                  documentUrl: new URL(src.value, location.href).href,
                  // The bookmark is the consent unit, shared with its artifact and its other widgets.
                  consentKey: `bookmark:${bookmarkId.value}`,
                  getBookmarkId: () => bookmark.value?.id ?? null,
                  getAllowedHosts: () => bookmark.value?.allowed_hosts ?? {},
                  getDeniedHosts: () => bookmark.value?.denied_hosts ?? {},
                  persistAllow: persistBrokerAllow,
                  // Link opening: the bookmark's own link lists (design 2026-12-10).
                  ...bookmarkLinkConsent(() => bookmark.value, jsonPoster(apiFetch)),
                  // A widget lives in its artifact's directory, under the session's artifacts root.
                  inArtifactsRoot: true,
                  // Record a prompt denial server-side (fire-and-forget).
                  onDenied: (url, kind) => {
                      const id = bookmark.value?.id
                      if (id == null) return
                      apiFetch(`/api/artifact-bookmarks/${id}/network-denials/`, {
                          method: 'POST',
                          headers: { 'content-type': 'application/json' },
                          body: JSON.stringify({ url, kind }),
                      }).catch(() => {})
                  },
              }
            : null,
    [frameEl, src, showFrame],
)

// The page shows the prompts of all its widgets, one at a time (no dialog of our own).
const promptQueue = useWidgetPromptQueue()
if (promptQueue) {
    const unregister = promptQueue.register(frameId, {
        prompt: brokerPrompt,
        // Getters: the names follow the discovery and the bookmark's renames.
        source: {
            get bookmarkName() { return bookmarkName.value },
            get widgetName() { return name.value },
        },
        decide: onBrokerDecision,
    })
    onUnmounted(unregister)
}

const reloadButtonId = useId()
const openButtonId = useId()
</script>

<template>
    <div class="artifact-widget">
        <HomeModuleHeader :label="name" :label-title="bookmarkName || null">
            <wa-button :id="reloadButtonId" variant="neutral" appearance="plain" size="small" @click="reload">
                <wa-icon name="rotate-right" :label="t('artifacts.widgets.reload')"></wa-icon>
            </wa-button>
            <AppTooltip :for="reloadButtonId">{{ t('artifacts.widgets.reload') }}</AppTooltip>
            <wa-button :id="openButtonId" variant="neutral" appearance="plain" size="small" :disabled="!bookmark" @click="open">
                <wa-icon name="arrow-up-right-from-square" :label="t('artifacts.widgets.open')"></wa-icon>
            </wa-button>
            <AppTooltip :for="openButtonId">{{ t('artifacts.widgets.open') }}</AppTooltip>
        </HomeModuleHeader>
        <div class="artifact-widget-body">
            <div v-if="missing" class="artifact-widget-missing">
                <wa-icon name="file-circle-question" class="artifact-widget-missing-icon"></wa-icon>
                <span>{{ t('artifacts.widgets.missing') }}</span>
                <wa-button size="small" appearance="outlined" variant="neutral" :disabled="!bookmark" @click="open">
                    <wa-icon slot="start" name="arrow-up-right-from-square"></wa-icon>
                    {{ t('artifacts.widgets.open') }}
                </wa-button>
            </div>
            <template v-else>
                <PersistentFrame
                    v-if="showFrame"
                    ref="persistentFrameRef"
                    class="artifact-widget-frame"
                    :frame-id="frameId"
                    :src="src"
                    :remount-key="remountKey"
                    :attrs="frameAttrs"
                    :suppressed="editing"
                    :clip-el="clipEl"
                />
                <div v-if="editing" class="artifact-widget-cover">
                    <span class="artifact-widget-cover-name">{{ name }}</span>
                </div>
            </template>
        </div>
    </div>
</template>

<style scoped>
/* The home cards' look. The level is the body's fixed height (the title is on top of it, as the
   other modules' caps). */
.artifact-widget-body {
    position: relative;
    /* Own stacking context: the edit cover's z-index stays inside the body, under the grid's edit
       toolbar (its second row, on a narrow module, lies over the body). */
    isolation: isolate;
    height: var(--home-module-max-height, 15rem);
    overflow: hidden;
    background-color: var(--block-card-bg);
    border: var(--wa-panel-border-width) var(--wa-panel-border-style) var(--block-card-border);
    border-radius: var(--wa-panel-border-radius);
}

.artifact-widget-frame {
    width: 100%;
    height: 100%;
}

.artifact-widget-missing {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--wa-space-s);
    height: 100%;
    padding: var(--wa-space-m);
    box-sizing: border-box;
    text-align: center;
    color: var(--wa-color-text-quiet);
}

.artifact-widget-missing-icon {
    font-size: var(--wa-font-size-2xl);
}

/* Edit mode: the frame is hidden; a neutral surface with the widget's name holds its place. It also
   covers an inline frame (no FrameHost on the page). */
.artifact-widget-cover {
    position: absolute;
    inset: 0;
    z-index: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: var(--wa-space-m);
    background: var(--wa-color-neutral-fill-quiet);
    color: var(--wa-color-text-quiet);
    font-weight: 600;
    text-align: center;
}

.artifact-widget-cover-name {
    overflow: hidden;
    text-overflow: ellipsis;
    overflow-wrap: anywhere;
}
</style>
