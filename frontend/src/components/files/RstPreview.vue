<script setup>
/**
 * RstPreview - rendering of a reStructuredText source. The backend converts it
 * with docutils. Sphinx syntax it does not know shows as plain content, never
 * as an error.
 */
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { apiFetch } from '../../utils/api'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import { remoteUiMessage } from '../../i18n/remoteMessages.js'
import { HEADINGS, prepareRstHtml, RST_ID_PREFIX } from '../../utils/rstHtml.js'
// The same look as a Markdown preview.
import 'github-markdown-css/github-markdown.css'
import '../../styles/github-markdown-themes.css'

const props = defineProps({
    source: { type: String, required: true },
})

const html = shallowRef(null)
const headings = shallowRef([])
const body = ref(null)
const error = ref(null)
let requestSequence = 0

async function load() {
    const sequence = ++requestSequence
    try {
        const res = await apiFetch('/api/rst-preview/', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ source: props.source }),
        })
        const data = await res.json()
        if (sequence !== requestSequence) return
        if (!res.ok || data.error) {
            error.value = remoteUiMessage(data, data.error || localUiMessage('files.errors.load'))
            html.value = null
            headings.value = []
            return
        }
        const prepared = await prepareRstHtml(data.html)
        if (sequence !== requestSequence) return
        error.value = null
        html.value = prepared.html
        headings.value = prepared.headings
    } catch {
        if (sequence !== requestSequence) return
        error.value = localUiMessage('files.errors.loadNetwork')
        html.value = null
        headings.value = []
    }
}

// The shallowest level is the baseline of the indentation, and the table only
// earns its place with two headings to jump between: as in a Markdown preview.
const tocMinLevel = computed(() => Math.min(...headings.value.map(heading => heading.level)))
const showToc = computed(() => headings.value.length >= 2)

function scrollToHeading(index) {
    body.value?.querySelectorAll(HEADINGS)[index]?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

// An anchor link scrolls the preview. Left to the browser, it would change the
// URL of the application.
function handleClick(event) {
    const href = event.target.closest?.('a[href^="#"]')?.getAttribute('href')
    if (!href) return
    event.preventDefault()
    const id = CSS.escape(RST_ID_PREFIX + href.slice(1))
    event.currentTarget.querySelector(`#${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

watch(() => props.source, load, { immediate: true })
onBeforeUnmount(() => { requestSequence++ })
</script>

<template>
    <div class="rst-preview">
        <wa-callout v-if="error" variant="danger" size="small">{{ resolveUiMessage(error) }}</wa-callout>
        <div v-else-if="html === null" class="rst-state"><wa-spinner></wa-spinner></div>
        <template v-else>
            <!-- The look and the texts of the table of contents of a Markdown preview. -->
            <wa-details v-if="showToc" class="markdown-toc" :summary="$t('markdown.toc.title')">
                <ul class="markdown-toc-list">
                    <li
                        v-for="(heading, index) in headings"
                        :key="index"
                        :style="{ paddingInlineStart: `${heading.level - tocMinLevel}rem` }"
                    >
                        <button type="button" class="markdown-toc-link" @click="scrollToHeading(index)">
                            {{ heading.text || $t('markdown.toc.untitled') }}
                        </button>
                    </li>
                </ul>
            </wa-details>
            <div ref="body" class="markdown-body" @click="handleClick" v-html="html"></div>
        </template>
    </div>
</template>

<style scoped>
.rst-state {
    display: flex;
    justify-content: center;
    padding: var(--wa-space-m);
}

/* What github-markdown-css does not cover: the blocks of docutils. */
.markdown-body :deep(:is(.admonition, aside.topic, aside.sidebar)) {
    margin-bottom: 1rem;
    padding: var(--wa-space-2xs) var(--wa-space-m);
    border-left: 0.25em solid var(--wa-color-surface-border);
}

.markdown-body :deep(:is(.admonition-title, .topic-title, .sidebar-title, .rubric)) {
    font-weight: var(--wa-font-weight-bold);
}

.markdown-body :deep(.rst-directive-body) {
    margin-left: var(--wa-space-l);
}

.markdown-body :deep(:is(.footnote, .citation) > .label) {
    float: left;
    margin-right: 0.5em;
}
</style>
