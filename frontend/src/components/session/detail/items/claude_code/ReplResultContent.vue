<script setup>
/**
 * Claude Code "Code Mode" ``REPL`` result renderer.
 *
 * ``result`` is the tool_result block the backend built from the script's
 * outcome (``providers/claude_code/compute.py``, design doc
 * ``docs/plans/2026-11-28-claude-code-mode-display-design.md`` §5.4): its
 * ``twiccRepl`` carries the script's logs, its returned value or its error;
 * its ``content`` list may carry the images the script read.
 */
import { computed } from 'vue'
import MarkdownContent from '../../../../ui/MarkdownContent.vue'
import ViewImageResult from '../codex/ViewImageResult.vue'

const props = defineProps({
    result: { type: Object, required: true },
})

const repl = computed(() => (props.result?.twiccRepl && typeof props.result.twiccRepl === 'object'
    ? props.result.twiccRepl
    : {}))

function codeBlock(text) {
    // A fence longer than any backtick run inside keeps the block closed.
    const runs = String(text).match(/`+/g) || []
    const fence = '`'.repeat(Math.max(3, ...runs.map((run) => run.length + 1)))
    return `${fence}\n${text}\n${fence}`
}

const logs = computed(() => (Array.isArray(repl.value.logs) ? repl.value.logs.filter((log) => typeof log === 'string') : []))
const value = computed(() => (typeof repl.value.result === 'string' && repl.value.result !== '' ? repl.value.result : null))
const error = computed(() => (typeof repl.value.error === 'string' && repl.value.error !== '' ? repl.value.error : null))

const images = computed(() => {
    const content = props.result?.content
    if (!Array.isArray(content)) return []
    return content
        .filter((part) => part?.type === 'image' && part.source?.type === 'base64' && part.source.data)
        .map((part) => `data:${part.source.media_type || 'image/png'};base64,${part.source.data}`)
})
</script>

<template>
    <div class="repl-result">
        <section v-if="logs.length" class="repl-result__section">
            <div class="repl-result__label">{{ $t('session.tools.repl.logs') }}</div>
            <MarkdownContent :source="codeBlock(logs.join('\n'))" :show-toolbar="false" />
        </section>
        <section v-if="error" class="repl-result__section">
            <div class="repl-result__label repl-result__label--error">{{ $t('session.tools.repl.error') }}</div>
            <MarkdownContent :source="codeBlock(error)" :show-toolbar="false" />
        </section>
        <section v-else-if="value !== null" class="repl-result__section">
            <div v-if="logs.length" class="repl-result__label">{{ $t('session.tools.repl.value') }}</div>
            <MarkdownContent :source="codeBlock(value)" :show-toolbar="false" />
        </section>
        <ViewImageResult v-if="images.length" :images="images" />
    </div>
</template>

<style scoped>
.repl-result {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-xs);
}

.repl-result__label {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}

.repl-result__label--error {
    color: var(--wa-color-danger-on-quiet);
}
</style>
