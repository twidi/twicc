<script setup>
/**
 * JsonLinesList - the lines of a JSON Lines file whose records differ too much
 * for a table: one virtualized row per line with its first level, a text search,
 * a filter by kind when the backend found a labelling key, and a dialog per line.
 */
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { countLabels, previewParts, selectLines, shapeOf } from '../../utils/jsonLinesView'
import VirtualScroller from '../virtual-scroller/VirtualScroller.vue'
import JsonLineDialog from './JsonLineDialog.vue'

const props = defineProps({
    /** The `mode: "list"` payload of the backend. */
    data: { type: Object, required: true },
})

const { t, locale } = useI18n()

const ROW_HEIGHT = 32
const LABEL_COLORS = 5

const invalid = computed(() => new Set(props.data.invalid_rows))
const labelCounts = computed(() => props.data.label_key === null ? [] : countLabels(props.data.labels))
const labelColors = computed(() => new Map(
    labelCounts.value.filter(([label]) => label !== null).map(([label], i) => [label, i % LABEL_COLORS]),
))

// --- Filters ----------------------------------------------------------------
const search = ref('')
const selectedLabel = ref(undefined) // undefined: all, null: without label

const lineIds = computed(() => selectLines(props.data.entries, {
    search: search.value,
    labels: props.data.labels,
    label: selectedLabel.value,
}))

const scrollerRef = ref(null)
watch([search, selectedLabel], () => scrollerRef.value?.setScrollTop(0))

function toggleLabel(label) {
    selectedLabel.value = selectedLabel.value === label ? undefined : label
}

// --- Lines ------------------------------------------------------------------
// Parsed on demand: only the rendered lines are needed.
const parsed = computed(() => {
    const cache = new Map()
    const { entries } = props.data
    return (id) => {
        if (!cache.has(id)) cache.set(id, invalid.value.has(id) ? undefined : JSON.parse(entries[id]))
        return cache.get(id)
    }
})

const SHAPE_KEYS = {
    object: 'files.lines.shapeObject',
    array: 'files.lines.shapeArray',
    text: 'files.lines.shapeText',
    number: 'files.lines.shapeNumber',
    boolean: 'files.lines.shapeBoolean',
    null: 'files.lines.shapeNull',
}

function row(id) {
    const entry = props.data.entries[id]
    if (invalid.value.has(id)) {
        return { badge: t('files.lines.shapeInvalid'), kind: 'invalid', parts: [{ key: null, text: entry.slice(0, 300) }] }
    }
    const value = parsed.value(id)
    const label = props.data.labels[id]
    if (label !== null) {
        return { badge: label, kind: `label-${labelColors.value.get(label)}`, parts: previewParts(value, props.data.label_key) }
    }
    const shape = shapeOf(value)
    return { badge: t(SHAPE_KEYS[shape.kind], { count: shape.count }), kind: 'shape', parts: previewParts(value) }
}

const encoder = new TextEncoder()
function size(id) {
    const bytes = encoder.encode(props.data.entries[id]).length
    const kilo = bytes >= 1024
    return new Intl.NumberFormat(locale.value, {
        style: 'unit', unit: kilo ? 'kilobyte' : 'byte', unitDisplay: 'short', maximumFractionDigits: 1,
    }).format(kilo ? bytes / 1024 : bytes)
}

// --- Line dialog ------------------------------------------------------------
const openedId = ref(null)
const openedPosition = computed(() => lineIds.value.indexOf(openedId.value))
watch(() => props.data, () => {
    openedId.value = null
    if (selectedLabel.value !== undefined && !props.data.labels.includes(selectedLabel.value)) {
        selectedLabel.value = undefined
    }
})

function openLine(id) {
    // A drag that selected text is not a click on the line.
    if (window.getSelection()?.toString()) return
    openedId.value = id
}

function step(offset) {
    const id = lineIds.value[openedPosition.value + offset]
    if (id !== undefined) openedId.value = id
}

const lineKey = id => id
</script>

<template>
    <div class="json-lines">
        <div class="lines-toolbar">
            <wa-input
                class="lines-search"
                size="small"
                with-clear
                :value="search"
                :placeholder="$t('files.table.search')"
                @input="search = $event.target.value ?? ''"
                @wa-clear="search = ''"
            >
                <wa-icon slot="start" name="magnifying-glass"></wa-icon>
            </wa-input>
            <span class="quiet">
                {{ lineIds.length === data.entries.length
                    ? $t('files.lines.count', { count: data.entries.length }, data.entries.length)
                    : $t('files.lines.filteredCount', { shown: lineIds.length, total: data.entries.length }) }}
            </span>
            <span v-if="invalid.size" class="lines-warning">
                <wa-icon name="triangle-exclamation"></wa-icon>
                {{ $t('files.table.invalidLines', { count: invalid.size }, invalid.size) }}
            </span>
        </div>

        <div v-if="labelCounts.length" class="label-filter">
            <span class="quiet">{{ data.label_key }}</span>
            <button
                v-for="[label, count] in labelCounts"
                :key="label ?? ''"
                type="button"
                class="label-chip"
                :aria-pressed="selectedLabel === label"
                @click="toggleLabel(label)"
            >
                {{ label ?? $t('files.lines.withoutLabel') }} <span class="quiet">{{ count }}</span>
            </button>
        </div>

        <div class="lines-body">
            <VirtualScroller
                ref="scrollerRef"
                :items="lineIds"
                :item-key="lineKey"
                :min-item-height="ROW_HEIGHT"
                :follow-bottom="false"
                prevent-auto-scroll-to-bottom
            >
                <template #default="{ item: id }">
                    <div
                        v-for="line in [row(id)]"
                        :key="id"
                        class="line"
                        tabindex="0"
                        @click="openLine(id)"
                        @keydown.enter="openedId = id"
                    >
                        <span class="line-number">{{ data.lines[id] }}</span>
                        <span class="badge" :class="line.kind">{{ line.badge }}</span>
                        <span class="preview">
                            <span v-for="(part, i) in line.parts" :key="i" class="part">
                                <span v-if="part.key !== null" class="part-key quiet">{{ part.key }}</span>{{ part.text }}
                            </span>
                        </span>
                        <span class="line-size quiet">{{ size(id) }}</span>
                    </div>
                </template>
            </VirtualScroller>
            <div v-if="!lineIds.length" class="no-lines quiet">{{ $t('files.table.noRows') }}</div>
        </div>

        <JsonLineDialog
            :open="openedId !== null"
            :line="openedId === null ? null : data.lines[openedId]"
            :text="openedId === null ? '' : data.entries[openedId]"
            :value="openedId === null ? null : parsed(openedId)"
            :valid="openedId !== null && !invalid.has(openedId)"
            :position="openedPosition"
            :total="lineIds.length"
            @close="openedId = null"
            @previous="step(-1)"
            @next="step(1)"
        />
    </div>
</template>

<style scoped>
.json-lines {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
}

.quiet {
    color: var(--wa-color-text-quiet);
}

.lines-toolbar,
.label-filter {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-xs);
    padding: var(--wa-space-xs);
    border-bottom: 1px solid var(--wa-color-surface-border);
}

.label-filter {
    gap: var(--wa-space-2xs);
    max-height: 5.5rem;
    overflow-y: auto;
}

.lines-search {
    width: min(16rem, 100%);
}

.lines-warning {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-3xs);
    color: var(--wa-color-warning-on-quiet);
}

.label-chip {
    all: unset;
    cursor: pointer;
    padding: 0 var(--wa-space-xs);
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-pill);
}

.label-chip[aria-pressed="true"] {
    border-color: var(--wa-color-brand-border-loud);
    background: var(--wa-color-brand-fill-quiet);
}

.label-chip:focus-visible,
.line:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: -3px;
}

.lines-body {
    flex: 1;
    min-height: 0;
    position: relative;
}

.line {
    display: flex;
    align-items: center;
    gap: var(--wa-space-s);
    height: v-bind('`${ROW_HEIGHT}px`');
    padding: 0 var(--wa-space-xs);
    border-bottom: 1px solid var(--wa-color-surface-border);
    white-space: nowrap;
    cursor: pointer;
}

.line:hover {
    background: var(--wa-color-neutral-fill-quiet);
}

.line-number {
    flex: none;
    min-width: 3rem;
    text-align: right;
    color: var(--wa-color-text-quiet);
    font-variant-numeric: tabular-nums;
}

.badge {
    flex: none;
    width: 8rem;
    overflow: hidden;
    text-overflow: ellipsis;
    text-align: center;
    border-radius: var(--wa-border-radius-pill);
    font-size: var(--wa-font-size-xs);
    line-height: 1.6;
}

.badge.shape {
    background: var(--wa-color-neutral-fill-quiet);
    color: var(--wa-color-neutral-on-quiet);
}

.badge.invalid {
    background: var(--wa-color-danger-fill-quiet);
    color: var(--wa-color-danger-on-quiet);
}

.badge.label-0 {
    background: var(--wa-color-brand-fill-quiet);
    color: var(--wa-color-brand-on-quiet);
}

.badge.label-1 {
    background: var(--wa-color-success-fill-quiet);
    color: var(--wa-color-success-on-quiet);
}

.badge.label-2 {
    background: var(--wa-color-warning-fill-quiet);
    color: var(--wa-color-warning-on-quiet);
}

.badge.label-3 {
    background: var(--wa-color-brand-fill-normal);
    color: var(--wa-color-brand-on-normal);
}

.badge.label-4 {
    background: var(--wa-color-success-fill-normal);
    color: var(--wa-color-success-on-normal);
}

.preview {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
}

.part-key {
    margin-right: 0.4em;
}

.part + .part::before {
    content: ' · ';
    color: var(--wa-color-text-quiet);
}

.line-size {
    flex: none;
    font-size: var(--wa-font-size-xs);
}

.no-lines {
    position: absolute;
    inset: 50% 0 auto;
    text-align: center;
    pointer-events: none;
}

/* Narrow panes keep the room for the content. */
@container (max-width: 34rem) {
    .badge {
        width: 5rem;
    }

    .line-size {
        display: none;
    }
}

.lines-body {
    container-type: inline-size;
}
</style>
