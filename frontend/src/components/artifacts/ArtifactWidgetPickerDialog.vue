<script setup>
// ArtifactWidgetPickerDialog.vue — "Add a widget" (design 2026-12-09).
// Lists the widgets of the bookmarks the page passes to open(), and emits `add`
// for the chosen one. Discovery is forced at each open. The dialog stays open
// after an add (the row turns "Added") so the user can add several widgets;
// the page may still close it. The page answers each `add` through its `done`
// callback: the row turns "Added" only when the page accepted the widget, else
// the dialog says it could not be added (scrolled into view: the list can be long).
// One add at a time: a click while the page has not answered yet does nothing.
import { ref, computed, nextTick, onBeforeUnmount } from 'vue'
import { useArtifactWidgetsStore } from '../../stores/artifactWidgets'
import { widgetPickerBookmarks, widgetPickerGroups } from '../../homes/widgetPicker.js'
import HelpTextLink from '../help/HelpTextLink.vue'

const emit = defineEmits(['add'])

const widgetsStore = useArtifactWidgetsStore()

const dialogRef = ref(null)
// 'loading' | 'ready' | 'error'
const status = ref('loading')
const bookmarks = ref([])
// Widget identities already on the page, plus the ones added since open().
const placed = ref(new Set())
// True after the page refused the last add (a full home, a bookmark deleted meanwhile).
const addRefused = ref(false)
// The refusal callout (scrolled into view when a refusal shows).
const refusedRef = ref(null)
// True while the page has not answered the last add. Reset at each open and hide: the
// answer of an older open is ignored, so it never frees the guard.
let addInFlight = false

// Bumped at each open and hide: a discovery answer for an older open is ignored.
let opening = 0
onBeforeUnmount(() => { opening++ })

const groups = computed(() => (status.value === 'ready'
    ? widgetPickerGroups(bookmarks.value, widgetsStore.byBookmark, placed.value)
    : []))

/**
 * Open the dialog.
 * @param {{ bookmarks: Array<Object>, placed: Set<string> }} options
 */
function open({ bookmarks: pageBookmarks = [], placed: pagePlaced = new Set() } = {}) {
    bookmarks.value = widgetPickerBookmarks(pageBookmarks)
    placed.value = new Set(pagePlaced)
    addRefused.value = false
    addInFlight = false
    load()
    if (dialogRef.value) dialogRef.value.open = true
}

/** Ask discovery for the current bookmarks. Open and Retry both start a new token. */
function load() {
    const token = ++opening
    status.value = 'loading'
    widgetsStore.request(bookmarks.value.map((bookmark) => bookmark.id), { force: true }).then(
        () => { if (token === opening) status.value = 'ready' },
        () => { if (token === opening) status.value = 'error' },
    )
}

function close() {
    if (dialogRef.value) dialogRef.value.open = false
}

function handleDialogHide(event) {
    // Custom events of nested wa-* elements bubble: only the dialog's own hide counts.
    if (event.target !== event.currentTarget) return
    opening++
    addInFlight = false
}

function addWidget(group, widget) {
    if (addInFlight || placed.value.has(widget.identity)) return
    addInFlight = true
    addRefused.value = false
    // An answer for an older open (the dialog closed or opened again since) is ignored.
    const token = opening
    const done = (accepted) => {
        if (token !== opening) return
        addInFlight = false
        if (accepted) {
            placed.value.add(widget.identity)
            return
        }
        addRefused.value = true
        nextTick(() => refusedRef.value?.scrollIntoView({ block: 'nearest' }))
    }
    emit('add', { bookmarkId: group.bookmarkId, path: widget.path, span: widget.span, height: widget.height, done })
}

defineExpose({ open, close })
</script>

<template>
    <wa-dialog ref="dialogRef" :label="$t('artifacts.widgets.addTitle')" class="widget-picker-dialog" @wa-hide="handleDialogHide">
        <div class="picker-content">
            <div v-if="status === 'loading'" class="picker-loading">
                <wa-spinner></wa-spinner>
            </div>

            <div v-else-if="status === 'error'" class="picker-error">
                <wa-callout variant="danger" size="small">
                    {{ $t('artifacts.widgets.loadError') }}
                </wa-callout>
                <wa-button size="small" variant="neutral" appearance="outlined" @click="load">
                    <wa-icon slot="start" name="rotate-right"></wa-icon>
                    {{ $t('artifacts.widgets.retry') }}
                </wa-button>
            </div>

            <div v-else-if="!groups.length" class="picker-empty">
                <p>{{ $t('artifacts.widgets.none') }}</p>
                <HelpTextLink help-key="artifact-widgets" :label="$t('artifacts.widgets.noneHelp')" />
            </div>

            <template v-else>
                <wa-callout v-if="addRefused" ref="refusedRef" variant="danger" size="small">
                    {{ $t('artifacts.widgets.addRefused') }}
                </wa-callout>
                <section v-for="group in groups" :key="group.bookmarkId" class="picker-group">
                    <h3 class="group-name">{{ group.name }}</h3>
                    <ul class="widget-list">
                        <li v-for="widget in group.widgets" :key="widget.identity" class="widget-row">
                            <div class="widget-text">
                                <span class="widget-name">{{ widget.name }}</span>
                                <code class="widget-path">{{ widget.path }}</code>
                            </div>
                            <wa-badge v-if="widget.placed" variant="success" pill>{{ $t('artifacts.widgets.added') }}</wa-badge>
                            <wa-button
                                size="small"
                                variant="brand"
                                appearance="outlined"
                                :disabled="widget.placed"
                                @click="addWidget(group, widget)"
                            >
                                <wa-icon slot="start" name="plus"></wa-icon>
                                {{ $t('artifacts.widgets.add') }}
                            </wa-button>
                        </li>
                    </ul>
                </section>
            </template>
        </div>

        <div slot="footer" class="dialog-footer">
            <wa-button variant="neutral" appearance="outlined" @click="close">
                {{ $t('common.actions.close') }}
            </wa-button>
        </div>
    </wa-dialog>
</template>

<style scoped>
.widget-picker-dialog {
    --width: min(40rem, calc(100vw - 2rem));
}

.picker-content {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-m);
}

.picker-loading {
    display: flex;
    justify-content: center;
    padding: var(--wa-space-l) 0;
    font-size: var(--wa-font-size-xl);
}

.picker-error {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: var(--wa-space-s);
}

.picker-empty p {
    margin: 0 0 var(--wa-space-xs);
}

.group-name {
    margin: 0 0 var(--wa-space-xs);
    font-size: var(--wa-font-size-s);
    font-weight: var(--wa-font-weight-semibold);
    overflow-wrap: anywhere;
}

.widget-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-2xs);
}

.widget-row {
    display: flex;
    align-items: center;
    gap: var(--wa-space-s);
    padding: var(--wa-space-2xs) 0;
}

.widget-text {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
}

.widget-name {
    overflow-wrap: anywhere;
}

.widget-path {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
    overflow-wrap: anywhere;
}

.dialog-footer {
    display: flex;
    justify-content: flex-end;
}
</style>
