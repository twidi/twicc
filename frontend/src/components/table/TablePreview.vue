<script setup>
/**
 * TablePreview - read-only table of a CSV/TSV, JSON Lines or spreadsheet file,
 * parsed by the backend. A spreadsheet is read one sheet at a time, with a tab
 * per sheet. JSON Lines whose records differ too much come back as a list of lines
 * and are shown by JsonLinesList instead.
 *
 * One scroll container: rows are virtualized vertically, the table scrolls
 * natively in both directions, the header and the row numbers stay in place.
 * Sort, filters, hidden columns and widths are never persisted.
 */
import { computed, onBeforeUnmount, ref, shallowRef, useId, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiFetch } from '../../utils/api'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import { remoteUiMessage } from '../../i18n/remoteMessages.js'
import { describeColumns, fitColumnWidths, isUrl, naturalColumnWidths, selectRows } from '../../utils/tableView'
import TabBar from '../ui/TabBar.vue'
import VirtualScroller from '../virtual-scroller/VirtualScroller.vue'
import AppTooltip from '../ui/AppTooltip.vue'
import TableRowDialog from './TableRowDialog.vue'
import JsonLinesList from './JsonLinesList.vue'

const props = defineProps({
    /** file-content URL of the file, without the `table` parameter. */
    url: { type: String, required: true },
    /** Bumped by the owner each time the file content is read again. */
    revision: { type: Number, default: 0 },
})

const ROW_HEIGHT = 32
const NUMBER_COLUMN_WIDTH = 72
const RESIZE_MIN_WIDTH = 60
// A cell never shows more than this; the row dialog has the full text.
const CELL_TEXT_LIMIT = 300

// --- Loading ----------------------------------------------------------------
const payload = shallowRef(null)
const lineList = computed(() => payload.value?.mode === 'list' ? payload.value : null)
const table = computed(() => lineList.value ? null : payload.value)
const error = ref(null)
// Spreadsheet only. Kept apart from the payload: a sheet that cannot be
// displayed still has its siblings.
const sheetNames = ref([])
const sheet = ref(0)
let requestSequence = 0

async function load() {
    const sequence = ++requestSequence
    try {
        const res = await apiFetch(`${props.url}&table=1&sheet=${sheet.value}`)
        const data = await res.json()
        if (sequence !== requestSequence) return
        sheetNames.value = data.sheets ?? []
        sheet.value = data.sheet ?? 0
        if (!res.ok || data.error) {
            error.value = remoteUiMessage(data, data.error || localUiMessage('files.errors.load'))
            payload.value = null
            return
        }
        error.value = null
        payload.value = data
        openedId.value = null
    } catch {
        if (sequence !== requestSequence) return
        error.value = localUiMessage('files.errors.loadNetwork')
        payload.value = null
    }
}

watch(() => [props.url, props.revision], load, { immediate: true })
onBeforeUnmount(() => { requestSequence++ })

// --- Columns ----------------------------------------------------------------
const { t } = useI18n()
const isJsonLines = computed(() => table.value?.format === 'jsonl')
const columns = computed(() => {
    if (!table.value) return []
    const described = describeColumns(table.value.header, table.value.rows)
    // The JSON Lines column holding the lines that are not objects has no key.
    const raw = table.value.raw_column
    if (raw !== null && raw !== undefined) described[raw] = { ...described[raw], name: t('files.table.rawLine') }
    return described
})
const hidden = ref(new Set())
const visibleColumns = computed(() => columns.value.filter(column => !hidden.value.has(column.index)))

function setColumnVisible(index, visible) {
    if (visible) hidden.value.delete(index)
    else hidden.value.add(index)
}

function showAllColumns() {
    hidden.value.clear()
}

function hideAllColumns() {
    hidden.value = new Set(columns.value.map(column => column.index))
}

// Width of the scroll container's content box.
const availableWidth = ref(0)
const bodyRef = ref(null)
const resizeObserver = new ResizeObserver(([entry]) => {
    if (entry.contentRect.width > 0) availableWidth.value = entry.contentRect.width
})
watch(bodyRef, (el) => {
    resizeObserver.disconnect()
    if (el) resizeObserver.observe(el)
})
onBeforeUnmount(() => resizeObserver.disconnect())

const naturalWidths = computed(() => naturalColumnWidths(columns.value, table.value?.rows ?? []))
// Widths set by dragging, by column index.
const resized = ref({})
const widths = computed(() => {
    const visible = visibleColumns.value
    // Keep a margin for the vertical scrollbar.
    const room = availableWidth.value - NUMBER_COLUMN_WIDTH - 16
        - visible.reduce((sum, column) => sum + (resized.value[column.index] ?? 0), 0)
    const free = visible.filter(column => resized.value[column.index] === undefined)
    const fitted = fitColumnWidths(free.map(column => naturalWidths.value[column.index]), room)
    const byIndex = new Map(free.map((column, i) => [column.index, fitted[i]]))
    return visible.map(column => resized.value[column.index] ?? byIndex.get(column.index))
})
const totalWidth = computed(() => widths.value.reduce((sum, width) => sum + width, NUMBER_COLUMN_WIDTH))
const rowStyle = computed(() => ({
    width: `${totalWidth.value}px`,
    gridTemplateColumns: [NUMBER_COLUMN_WIDTH, ...widths.value].map(width => `${width}px`).join(' '),
}))

let resizing = null

function startResize(event, position) {
    const column = visibleColumns.value[position]
    resizing = { index: column.index, startX: event.clientX, startWidth: widths.value[position] }
    // Freeze every visible width so that only the dragged column moves.
    resized.value = {
        ...resized.value,
        ...Object.fromEntries(visibleColumns.value.map((c, i) => [c.index, widths.value[i]])),
    }
    event.target.setPointerCapture(event.pointerId)
}

function moveResize(event) {
    if (!resizing) return
    const width = Math.max(RESIZE_MIN_WIDTH, resizing.startWidth + event.clientX - resizing.startX)
    resized.value = { ...resized.value, [resizing.index]: width }
}

function endResize() {
    resizing = null
}

// --- Sheets -----------------------------------------------------------------
function openSheet(index) {
    if (index === sheet.value) return
    sheet.value = index
    payload.value = null
    error.value = null
    openedId.value = null
    // Columns differ from one sheet to the next.
    hidden.value = new Set()
    resized.value = {}
    search.value = ''
    filters.value = {}
    showFilters.value = false
    sort.value = null
    load()
}

// --- Search, filters, sort --------------------------------------------------
const search = ref('')
const filters = ref({})
const showFilters = ref(false)
const sort = ref(null)

function toggleSort(column) {
    if (sort.value?.column !== column.index) {
        sort.value = { column: column.index, direction: 'asc', numeric: column.numeric }
    } else if (sort.value.direction === 'asc') {
        sort.value = { ...sort.value, direction: 'desc' }
    } else {
        sort.value = null
    }
}

function toggleFilters() {
    showFilters.value = !showFilters.value
    // A hidden filter must not keep filtering.
    if (!showFilters.value) filters.value = {}
}

function setFilter(index, value) {
    filters.value = { ...filters.value, [index]: value }
}

const rowIds = computed(() => selectRows(table.value?.rows ?? [], {
    search: search.value,
    searchColumns: visibleColumns.value.map(column => column.index),
    filters: filters.value,
    sort: sort.value,
}))

const scrollerRef = ref(null)
watch([search, filters, sort], () => scrollerRef.value?.setScrollTop(0))

// Faulty rows: unparsable lines in JSON Lines, wrong number of cells elsewhere.
const wrongRows = computed(() => {
    if (!table.value) return new Set()
    if (isJsonLines.value) return new Set(table.value.invalid_rows)
    const expected = table.value.header.length
    const wrong = new Set()
    table.value.rows.forEach((row, id) => { if (row.length !== expected) wrong.add(id) })
    return wrong
})

const wrongRowLabel = computed(() => isJsonLines.value ? t('files.table.invalidLine') : t('files.table.wrongColumnCount'))

function isWrong(id) {
    return wrongRows.value.has(id)
}

function cellText(id, index) {
    const value = table.value.rows[id]?.[index] ?? ''
    return value.length > CELL_TEXT_LIMIT ? `${value.slice(0, CELL_TEXT_LIMIT)}…` : value
}

// --- Row dialog -------------------------------------------------------------
const openedId = ref(null)
const openedPosition = computed(() => rowIds.value.indexOf(openedId.value))

// The click that dismisses the column picker must not also open a row.
const columnsPopoverRef = ref(null)
let dismissingPopover = false

function onBodyPointerDown() {
    dismissingPopover = !!columnsPopoverRef.value?.open
}

function openRow(id) {
    if (dismissingPopover) return
    // A drag that selected text is not a click on the row.
    if (window.getSelection()?.toString()) return
    openedId.value = id
}

function step(offset) {
    const id = rowIds.value[openedPosition.value + offset]
    if (id !== undefined) openedId.value = id
}

const rowKey = id => id
const columnsButtonId = useId()
const filtersButtonId = useId()
</script>

<template>
    <div class="table-preview">
        <!-- Tabs without panels: the table below shows the active sheet. The tab
             events stay here, the surrounding tab bars must not see them. -->
        <TabBar
            v-if="sheetNames.length"
            class="sheet-tabs"
            :active="`sheet-${sheet}`"
            :aria-label="$t('files.table.sheets')"
            @wa-tab-show.stop="openSheet(Number($event.detail.name.slice('sheet-'.length)))"
            @wa-tab-hide.stop
        >
            <wa-tab v-for="(name, index) in sheetNames" :key="index" slot="nav" :panel="`sheet-${index}`">{{ name }}</wa-tab>
        </TabBar>

        <div v-if="error" class="table-state">
            <wa-callout variant="danger" size="small">{{ resolveUiMessage(error) }}</wa-callout>
        </div>
        <div v-else-if="!payload" class="table-state"><wa-spinner></wa-spinner></div>
        <div v-else-if="lineList && !lineList.entries.length" class="table-state">{{ $t('files.table.emptyFile') }}</div>
        <JsonLinesList v-else-if="lineList" :data="lineList" />
        <div v-else-if="!columns.length" class="table-state">{{ $t(sheetNames.length ? 'files.table.emptySheet' : 'files.table.emptyFile') }}</div>

        <template v-else>
            <div class="table-toolbar">
                <wa-input
                    class="table-search"
                    size="small"
                    with-clear
                    :value="search"
                    :placeholder="$t('files.table.search')"
                    @input="search = $event.target.value ?? ''"
                    @wa-clear="search = ''"
                >
                    <wa-icon slot="start" name="magnifying-glass"></wa-icon>
                </wa-input>
                <wa-button
                    :id="filtersButtonId"
                    size="small"
                    variant="neutral"
                    :appearance="showFilters ? 'filled' : 'outlined'"
                    @click="toggleFilters"
                >
                    <wa-icon name="filter" :label="$t('files.table.columnFilters')"></wa-icon>
                </wa-button>
                <AppTooltip :for="filtersButtonId">{{ $t('files.table.columnFilters') }}</AppTooltip>
                <wa-button :id="columnsButtonId" size="small" variant="neutral" appearance="outlined">
                    <wa-icon slot="start" name="table-columns"></wa-icon>
                    {{ $t('files.table.columns', { visible: visibleColumns.length, total: columns.length }) }}
                </wa-button>
                <wa-popover ref="columnsPopoverRef" :for="columnsButtonId" class="columns-popover" placement="bottom-start">
                    <div class="columns-actions">
                        <wa-button size="small" variant="neutral" appearance="outlined" @click="showAllColumns">{{ $t('files.table.showAll') }}</wa-button>
                        <wa-button size="small" variant="neutral" appearance="outlined" @click="hideAllColumns">{{ $t('files.table.hideAll') }}</wa-button>
                    </div>
                    <div class="columns-list">
                        <wa-checkbox
                            v-for="column in columns"
                            :key="column.index"
                            size="small"
                            :checked="!hidden.has(column.index)"
                            @change="setColumnVisible(column.index, $event.target.checked)"
                        >{{ column.name ?? $t('files.table.unnamedColumn', { number: column.index + 1 }) }}</wa-checkbox>
                    </div>
                </wa-popover>
                <span class="table-count">
                    {{ rowIds.length === table.rows.length
                        ? $t('files.table.rowCount', { count: table.rows.length }, table.rows.length)
                        : $t('files.table.filteredRowCount', { shown: rowIds.length, total: table.rows.length }) }}
                </span>
                <span v-if="wrongRows.size" class="table-warning">
                    <wa-icon name="triangle-exclamation"></wa-icon>
                    {{ $t(isJsonLines ? 'files.table.invalidLines' : 'files.table.wrongRows', { count: wrongRows.size }, wrongRows.size) }}
                </span>
                <span v-if="table.unterminated_quote" class="table-warning">
                    <wa-icon name="triangle-exclamation"></wa-icon>
                    {{ $t('files.table.unterminatedQuote') }}
                </span>
                <span v-if="table.truncated_columns" class="table-warning">
                    <wa-icon name="triangle-exclamation"></wa-icon>
                    {{ $t('files.table.truncatedColumns') }}
                </span>
            </div>

            <div ref="bodyRef" class="table-body" @pointerdown.capture="onBodyPointerDown">
                <VirtualScroller
                    ref="scrollerRef"
                    class="table-scroller"
                    :items="rowIds"
                    :item-key="rowKey"
                    :min-item-height="ROW_HEIGHT"
                    :follow-bottom="false"
                    prevent-auto-scroll-to-bottom
                >
                    <template #before>
                        <div class="table-head">
                            <div class="table-row table-header-row" :style="rowStyle">
                                <div class="table-cell number-cell">#</div>
                                <div
                                    v-for="(column, position) in visibleColumns"
                                    :key="column.index"
                                    class="table-cell header-cell"
                                >
                                    <button type="button" class="sort-button" :class="{ numeric: column.numeric }" @click="toggleSort(column)">
                                        <span class="header-name">{{ column.name ?? $t('files.table.unnamedColumn', { number: column.index + 1 }) }}</span>
                                        <wa-icon
                                            v-if="sort?.column === column.index"
                                            :name="sort.direction === 'asc' ? 'arrow-up' : 'arrow-down'"
                                        ></wa-icon>
                                    </button>
                                    <span
                                        class="resize-handle"
                                        @pointerdown.prevent="startResize($event, position)"
                                        @pointermove="moveResize"
                                        @pointerup="endResize"
                                        @pointercancel="endResize"
                                    ></span>
                                </div>
                            </div>
                            <div v-if="showFilters" class="table-row filter-row" :style="rowStyle">
                                <div class="table-cell number-cell"></div>
                                <div v-for="column in visibleColumns" :key="column.index" class="table-cell">
                                    <input
                                        type="search"
                                        class="filter-input"
                                        :value="filters[column.index] ?? ''"
                                        :aria-label="column.name ?? $t('files.table.unnamedColumn', { number: column.index + 1 })"
                                        :placeholder="$t('files.table.filter')"
                                        @input="setFilter(column.index, $event.target.value)"
                                    >
                                </div>
                            </div>
                        </div>
                    </template>

                    <template #default="{ item: id }">
                        <div
                            class="table-row data-row"
                            :class="{ 'wrong-row': isWrong(id) }"
                            :style="rowStyle"
                            tabindex="0"
                            @click="openRow(id)"
                            @keydown.enter.self="openedId = id"
                        >
                            <div class="table-cell number-cell" :title="isWrong(id) ? wrongRowLabel : null">
                                <wa-icon v-if="isWrong(id)" name="triangle-exclamation" :label="wrongRowLabel"></wa-icon>
                                {{ id + 1 }}
                            </div>
                            <div
                                v-for="column in visibleColumns"
                                :key="column.index"
                                class="table-cell"
                                :class="{ numeric: column.numeric }"
                            >
                                <a
                                    v-if="isUrl(cellText(id, column.index))"
                                    :href="table.rows[id][column.index].trim()"
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    @click.stop
                                >{{ cellText(id, column.index) }}</a>
                                <template v-else>{{ cellText(id, column.index) }}</template>
                            </div>
                        </div>
                    </template>
                </VirtualScroller>
                <div v-if="!rowIds.length" class="no-rows">{{ $t('files.table.noRows') }}</div>
            </div>

            <TableRowDialog
                :open="openedId !== null"
                :columns="columns"
                :cells="openedId === null ? undefined : table.rows[openedId]"
                :line="openedId === null ? null : table.lines[openedId]"
                :position="openedPosition"
                :total="rowIds.length"
                :warning="openedId !== null && isWrong(openedId) ? wrongRowLabel : null"
                @close="openedId = null"
                @previous="step(-1)"
                @next="step(1)"
            />
        </template>
    </div>
</template>

<style scoped>
.table-preview {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    background: var(--wa-color-surface-default);
    font-size: var(--wa-font-size-s);
}

.table-state {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: var(--wa-space-m);
    color: var(--wa-color-text-quiet);
}

.sheet-tabs {
    flex-shrink: 0;
}

.table-toolbar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-xs);
    padding: var(--wa-space-xs);
    border-bottom: 1px solid var(--wa-color-surface-border);
}

.table-search {
    width: min(16rem, 100%);
}

.table-count {
    color: var(--wa-color-text-quiet);
}

.table-warning {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-3xs);
    color: var(--wa-color-warning-on-quiet);
}

.columns-actions {
    display: flex;
    gap: var(--wa-space-xs);
    margin-bottom: var(--wa-space-xs);
}

.columns-list {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-2xs);
    max-height: min(20rem, 50dvh);
    overflow-y: auto;
}

.table-body {
    flex: 1;
    min-height: 0;
    position: relative;
}

.table-scroller {
    overflow-x: auto;
}

.table-head {
    position: sticky;
    top: 0;
    z-index: 2;
    flex-shrink: 0;
    width: max-content;
}

.table-row {
    display: grid;
}

.table-cell {
    height: v-bind('`${ROW_HEIGHT}px`');
    line-height: v-bind('`${ROW_HEIGHT - 1}px`');
    padding: 0 var(--wa-space-xs);
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    border-right: 1px solid var(--wa-color-surface-border);
    border-bottom: 1px solid var(--wa-color-surface-border);
}

.table-cell.numeric {
    text-align: right;
    font-variant-numeric: tabular-nums;
}

.table-header-row .table-cell,
.filter-row .table-cell {
    background: var(--wa-color-surface-lowered);
}

.header-cell {
    position: relative;
    padding: 0;
    font-weight: 600;
}

.sort-button {
    all: unset;
    box-sizing: border-box;
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    width: 100%;
    height: 100%;
    padding: 0 var(--wa-space-xs);
    cursor: pointer;
}

.sort-button.numeric {
    justify-content: flex-end;
}

.sort-button:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: -3px;
}

.header-name {
    overflow: hidden;
    text-overflow: ellipsis;
}

.resize-handle {
    position: absolute;
    top: 0;
    bottom: 0;
    right: 0;
    width: 7px;
    cursor: col-resize;
    touch-action: none;
}

.resize-handle:hover {
    background: var(--wa-color-brand-fill-loud);
}

.filter-input {
    width: 100%;
    min-width: 0;
    font: inherit;
    line-height: normal;
    color: inherit;
    background: var(--wa-color-surface-default);
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-s);
}

/* Row numbers stay visible while scrolling horizontally. */
.number-cell {
    position: sticky;
    left: 0;
    z-index: 1;
    text-align: right;
    color: var(--wa-color-text-quiet);
    background: var(--wa-color-surface-lowered);
    font-variant-numeric: tabular-nums;
}

.data-row {
    cursor: pointer;
}

.data-row:hover .table-cell:not(.number-cell) {
    background: var(--wa-color-neutral-fill-quiet);
}

.data-row:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: -3px;
}

.wrong-row .table-cell {
    background: var(--wa-color-warning-fill-quiet);
}

.wrong-row .number-cell {
    color: var(--wa-color-warning-on-quiet);
}

.no-rows {
    position: absolute;
    inset: 50% 0 auto;
    text-align: center;
    color: var(--wa-color-text-quiet);
    pointer-events: none;
}
</style>
