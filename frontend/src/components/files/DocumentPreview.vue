<script setup>
/**
 * DocumentPreview - read-only rendering of a word processing document, a
 * presentation or an e-book, converted to Markdown by the backend. Text and
 * structure only, no layout.
 */
import { onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { apiFetch } from '../../utils/api'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import { remoteUiMessage } from '../../i18n/remoteMessages.js'
import MarkdownContent from '../ui/MarkdownContent.vue'

const props = defineProps({
    /** file-content URL of the file, without the `document` parameter. */
    url: { type: String, required: true },
    /** Bumped by the owner each time the file is read again. */
    revision: { type: Number, default: 0 },
})

const markdown = shallowRef(null)
const error = ref(null)
let requestSequence = 0

async function load() {
    const sequence = ++requestSequence
    try {
        const res = await apiFetch(`${props.url}&document=1`)
        const data = await res.json()
        if (sequence !== requestSequence) return
        if (!res.ok || data.error) {
            error.value = remoteUiMessage(data, data.error || localUiMessage('files.errors.load'))
            markdown.value = null
            return
        }
        error.value = null
        markdown.value = data.markdown
    } catch {
        if (sequence !== requestSequence) return
        error.value = localUiMessage('files.errors.loadNetwork')
        markdown.value = null
    }
}

watch(() => [props.url, props.revision], load, { immediate: true })
onBeforeUnmount(() => { requestSequence++ })
</script>

<template>
    <div class="document-preview">
        <div v-if="error" class="document-state">
            <wa-callout variant="danger" size="small">{{ resolveUiMessage(error) }}</wa-callout>
        </div>
        <div v-else-if="markdown === null" class="document-state"><wa-spinner></wa-spinner></div>
        <div v-else-if="!markdown.trim()" class="document-state">{{ $t('files.preview.emptyDocument') }}</div>
        <!-- The class lets a text selection be quoted, as in a Markdown preview. -->
        <div v-else class="document-body markdown-preview-container">
            <MarkdownContent :source="markdown" :show-toolbar="false" :show-toc="true" />
        </div>
    </div>
</template>

<style scoped>
.document-preview {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    background: var(--wa-color-surface-default);
}

.document-state {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: var(--wa-space-m);
    color: var(--wa-color-text-quiet);
}

.document-body {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: var(--wa-space-m) var(--wa-space-l);
}
</style>
