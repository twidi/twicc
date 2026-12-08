<script setup>
/**
 * TableRowDialog - every field of one table row, stacked vertically. Long texts
 * are shown in full, URLs are links and JSON cells are rendered as a tree.
 */
import { computed, ref, watch } from 'vue'
import JsonViewer from '../json/JsonViewer.vue'
import { isUrl, parseCellJson } from '../../utils/tableView'

const props = defineProps({
    open: Boolean,
    columns: { type: Array, required: true },
    cells: { type: Array, default: () => [] },
    line: { type: Number, default: null },
    position: { type: Number, default: 0 },
    total: { type: Number, default: 0 },
    /** Why the row is faulty, or null. */
    warning: { type: String, default: null },
})
const emit = defineEmits(['close', 'previous', 'next'])

const fields = computed(() => props.columns.map((column) => {
    const cell = props.cells[column.index]
    const value = cell ?? ''
    return {
        ...column,
        value,
        // Past the end of a short CSV row, or a key a JSON line does not have.
        missing: cell === undefined || cell === null,
        url: isUrl(value),
        json: parseCellJson(value),
    }
}))

// Collapsed tree nodes, one set per JSON field of the shown row.
const collapsed = ref(new Map())
watch(() => props.cells, () => { collapsed.value = new Map() })

function collapsedPaths(index) {
    if (!collapsed.value.has(index)) collapsed.value.set(index, new Set())
    return collapsed.value.get(index)
}

function toggle(index, path) {
    const paths = collapsedPaths(index)
    if (!paths.delete(path)) paths.add(path)
}

// wa-hide bubbles from nested wa-* elements (see CLAUDE.md).
function onHide(event) {
    if (event.target !== event.currentTarget) return
    emit('close')
}
</script>

<template>
    <wa-dialog
        class="table-row-dialog"
        :open="open"
        :label="$t('files.table.rowTitle', { line: line ?? '' })"
        light-dismiss
        @wa-hide="onHide"
    >
        <wa-callout v-if="warning" variant="warning" size="small">
            {{ warning }}
        </wa-callout>
        <div v-if="open" class="fields-container">
            <dl class="fields">
                <div v-for="field in fields" :key="field.index" class="field">
                    <dt>{{ field.name ?? $t('files.table.unnamedColumn', { number: field.index + 1 }) }}</dt>
                    <dd>
                        <span v-if="field.missing" class="placeholder">{{ $t('files.table.missingCell') }}</span>
                        <span v-else-if="field.value === ''" class="placeholder">{{ $t('files.table.emptyCell') }}</span>
                        <a v-else-if="field.url" :href="field.value.trim()" target="_blank" rel="noopener noreferrer">{{ field.value }}</a>
                        <div v-else-if="field.json" class="json">
                            <JsonViewer
                                :data="field.json"
                                path="root"
                                :collapsed-paths="collapsedPaths(field.index)"
                                @toggle="toggle(field.index, $event)"
                            />
                        </div>
                        <span v-else class="text">{{ field.value }}</span>
                    </dd>
                </div>
            </dl>
        </div>

        <div slot="footer" class="footer">
            <wa-button size="small" variant="neutral" appearance="outlined" :disabled="position <= 0" @click="emit('previous')">
                <wa-icon slot="start" name="chevron-left"></wa-icon>
                {{ $t('files.table.previousRow') }}
            </wa-button>
            <span class="position">{{ position + 1 }} / {{ total }}</span>
            <wa-button size="small" variant="neutral" appearance="outlined" :disabled="position >= total - 1" @click="emit('next')">
                <wa-icon slot="end" name="chevron-right"></wa-icon>
                {{ $t('files.table.nextRow') }}
            </wa-button>
        </div>
    </wa-dialog>
</template>

<style scoped>
.table-row-dialog {
    --width: min(50rem, calc(100vw - 2rem));
}

/* The query container of the two-column layout: the width the dialog really has. */
.fields-container {
    container-type: inline-size;
}

.fields {
    margin: 0;
}

.field {
    padding-block: var(--wa-space-xs);
    border-bottom: 1px solid var(--wa-color-surface-border);
}

.field dt {
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-s);
    overflow-wrap: anywhere;
}

.field dd {
    margin: var(--wa-space-3xs) 0 0;
    overflow-wrap: anywhere;
}

.text {
    white-space: pre-wrap;
}

.placeholder {
    color: var(--wa-color-text-quiet);
    font-style: italic;
}

.json {
    overflow-x: auto;
    font-family: var(--wa-font-family-code);
    font-size: var(--wa-font-size-s);
    padding-top: var(--wa-space-2xs);
}

/* With enough room, a two-column table: field name, value. Narrow widths (phones)
   keep the stacked layout above. */
@container (min-width: 34rem) {
    .fields {
        display: grid;
        grid-template-columns: fit-content(14rem) minmax(0, 1fr);
    }

    .field {
        display: grid;
        grid-column: 1 / -1;
        grid-template-columns: subgrid;
        column-gap: var(--wa-space-m);
    }

    .field dd {
        margin: 0;
    }

    .json {
        padding-top: 0;
    }
}

.footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--wa-space-s);
    width: 100%;
}

.position {
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-s);
}
</style>
