<script setup>
/**
 * TreePreview - a data file (JSON, JSONC, JSON5, YAML, TOML, XML) as a
 * collapsible tree with its comments.
 *
 * Collapsed nodes live as long as the component: they survive content refreshes
 * of the same file.
 */
import { onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import { parseDataDocument, TooComplexError } from '../../utils/dataTree'
import JsonViewer from './JsonViewer.vue'
import XmlViewer from '../xml/XmlViewer.vue'

const props = defineProps({
    source: { type: String, required: true },
    format: { type: String, required: true },
})

// null while the first parse runs; `ok` is false for an invalid document.
const result = shallowRef(null)
let parseSequence = 0

function errorMessage(error) {
    if (error instanceof TooComplexError) return localUiMessage('files.preview.documentTooComplex')
    const key = props.format.startsWith('json') ? 'files.preview.invalidJson' : 'files.preview.invalidDocument'
    return localUiMessage(key, { error: error.message })
}

watch(() => [props.source, props.format], async () => {
    const sequence = ++parseSequence
    let next
    try {
        next = { ok: true, ...await parseDataDocument(props.source, props.format) }
    } catch (error) {
        next = { ok: false, error: errorMessage(error) }
    }
    if (sequence === parseSequence) result.value = next
}, { immediate: true })

onBeforeUnmount(() => { parseSequence++ })

const collapsedPaths = ref(new Set())

function toggle(path) {
    if (!collapsedPaths.value.delete(path)) collapsedPaths.value.add(path)
}
</script>

<template>
    <div class="tree-preview">
        <wa-spinner v-if="!result"></wa-spinner>
        <wa-callout v-else-if="!result.ok" variant="danger" size="small">
            {{ resolveUiMessage(result.error) }}
        </wa-callout>
        <XmlViewer
            v-else-if="result.xml"
            :nodes="result.xml"
            :collapsed-ids="collapsedPaths"
            @toggle="toggle"
        />
        <JsonViewer
            v-else
            :data="result.data"
            :comments="result.comments"
            :collapsed-paths="collapsedPaths"
            @toggle="toggle"
        />
    </div>
</template>

<style scoped>
.tree-preview {
    position: absolute;
    inset: 0;
    overflow: auto;
    padding: var(--wa-space-m) var(--wa-space-l);
    font-family: var(--wa-font-family-code);
    font-size: var(--wa-font-size-s);
}
</style>
