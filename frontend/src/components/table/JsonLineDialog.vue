<script setup>
/**
 * JsonLineDialog - one line of a JSON Lines file as a tree, with navigation to
 * the previous and next lines of the list.
 */
import { ref, watch } from 'vue'
import JsonViewer from '../json/JsonViewer.vue'

const props = defineProps({
    open: Boolean,
    line: { type: Number, default: null },
    /** The line as written. */
    text: { type: String, default: '' },
    /** Its parsed value, when `valid`. */
    value: { type: null, default: null },
    valid: Boolean,
    position: { type: Number, default: 0 },
    total: { type: Number, default: 0 },
})
const emit = defineEmits(['close', 'previous', 'next'])

const collapsedPaths = ref(new Set())
watch(() => props.line, () => { collapsedPaths.value = new Set() })

function toggle(path) {
    if (!collapsedPaths.value.delete(path)) collapsedPaths.value.add(path)
}

// wa-hide bubbles from nested wa-* elements (see CLAUDE.md).
function onHide(event) {
    if (event.target !== event.currentTarget) return
    emit('close')
}
</script>

<template>
    <wa-dialog
        class="json-line-dialog"
        :open="open"
        :label="$t('files.lines.title', { line: line ?? '' })"
        light-dismiss
        @wa-hide="onHide"
    >
        <template v-if="open">
            <div v-if="valid" class="tree">
                <JsonViewer
                    :key="line"
                    :data="value"
                    path="root"
                    :collapsed-paths="collapsedPaths"
                    @toggle="toggle"
                />
            </div>
            <template v-else>
                <wa-callout variant="warning" size="small">{{ $t('files.table.invalidLine') }}</wa-callout>
                <pre class="raw">{{ text }}</pre>
            </template>
        </template>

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
.json-line-dialog {
    --width: min(760px, calc(100vw - 2rem));
}

.tree {
    overflow-x: auto;
    padding-top: var(--wa-space-xs);
    font-family: var(--wa-font-family-code);
    font-size: var(--wa-font-size-s);
}

.raw {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    font-size: var(--wa-font-size-s);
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
