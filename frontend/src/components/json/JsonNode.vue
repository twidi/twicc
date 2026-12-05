<script setup>
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
import { computed } from 'vue'
import { childPath } from '../../utils/jsonPath.js'
import { isLineClick } from '../../utils/isLineClick.js'

const props = defineProps({
    data: { required: true },
    path: { type: String, required: true },
    keyName: { type: String, default: null },
    collapsedPaths: { type: Set, required: true },
    /** Node path → { before, inline, after } comment lists, see utils/dataTree.js. */
    comments: { type: Map, default: null }
})

const emit = defineEmits(['toggle'])

const valueType = computed(() => {
    if (props.data === null) return 'null'
    if (typeof props.data === 'boolean') return 'boolean'
    if (typeof props.data === 'number') return 'number'
    if (typeof props.data === 'string') return 'string'
    if (Array.isArray(props.data)) return 'array'
    if (typeof props.data === 'object') return 'object'
    return 'unknown'
})

const isPrimitive = computed(() => {
    return props.data === null || typeof props.data !== 'object'
})

const nodeComments = computed(() => props.comments?.get(props.path) ?? null)

const isCollapsed = computed(() => {
    return props.collapsedPaths.has(props.path)
})

const displayValue = computed(() => {
    if (props.data === null) return 'null'
    if (typeof props.data === 'boolean') return props.data.toString()
    if (typeof props.data === 'number') return props.data.toString()
    if (typeof props.data === 'string') return `"${props.data}"`
    return ''
})

const entries = computed(() => {
    if (Array.isArray(props.data)) {
        return props.data.map((val, idx) => ({
            key: idx.toString(),
            value: val,
            isArrayIndex: true
        }))
    }
    if (typeof props.data === 'object' && props.data !== null) {
        return Object.entries(props.data).map(([key, val]) => ({
            key,
            value: val,
            isArrayIndex: false
        }))
    }
    return []
})

const collapsedPreview = computed(() => {
    if (Array.isArray(props.data)) {
        return t('json.node.items', { count: props.data.length }, props.data.length)
    }
    const keys = Object.keys(props.data)
    return t('json.node.keys', { count: keys.length }, keys.length)
})

function handleLineClick(event) {
    if (isLineClick(event)) emit('toggle', props.path)
}

function forwardToggle(path) {
    emit('toggle', path)
}
</script>

<template>
    <div class="json-node">
        <div v-for="(comment, i) in nodeComments?.before" :key="i" class="json-comment">{{ comment }}</div>
        <template v-if="isPrimitive">
            <span v-if="keyName !== null" class="json-key">{{ keyName }}: </span>
            <span :class="['json-value', 'json-value--' + valueType]">{{ displayValue }}</span>
            <span v-if="nodeComments?.inline.length" class="json-comment json-comment--inline">{{ nodeComments.inline.join(' ') }}</span>
        </template>
        <template v-else>
            <!-- The whole opening line toggles the node. -->
            <div class="json-line" @click="handleLineClick">
                <span class="json-toggle" :class="{ 'json-toggle--collapsed': isCollapsed }">
                    {{ isCollapsed ? '+' : '-' }}
                </span>
                <span v-if="keyName !== null" class="json-key">{{ keyName }}: </span>
                <span class="json-bracket">{{ valueType === 'array' ? '[' : '{' }}</span>
                <template v-if="isCollapsed">
                    <span class="json-preview">{{ collapsedPreview }}</span>
                    <span class="json-bracket">{{ valueType === 'array' ? ']' : '}' }}</span>
                </template>
                <span v-if="nodeComments?.inline.length" class="json-comment json-comment--inline">{{ nodeComments.inline.join(' ') }}</span>
            </div>
            <template v-if="!isCollapsed">
                <div class="json-children">
                    <JsonNode
                        v-for="entry in entries"
                        :key="entry.key"
                        :data="entry.value"
                        :path="childPath(path, entry.key)"
                        :key-name="entry.key"
                        :collapsed-paths="collapsedPaths"
                        :comments="comments"
                        @toggle="forwardToggle"
                    />
                    <div v-for="(comment, i) in nodeComments?.after" :key="i" class="json-comment">{{ comment }}</div>
                </div>
                <span class="json-bracket">{{ valueType === 'array' ? ']' : '}' }}</span>
            </template>
        </template>
    </div>
</template>

<style scoped>
.json-node {
    white-space: inherit;
}

.json-key {
    color: var(--wa-color-brand);
    font-weight: 500;
}

/* Light theme only: the brand color is too pale for small text on white. */
:root:not(.wa-dark) .json-key {
    color: var(--wa-color-text-link);
}

.json-value--string {
    color: #22863a;
}

.json-value--number {
    color: #005cc5;
}

.json-value--boolean {
    color: #d73a49;
}

.json-value--null {
    color: #6a737d;
    font-style: italic;
}

.json-comment {
    color: var(--wa-color-text-quiet);
    font-style: italic;
}

.json-comment--inline {
    margin-left: 2ch;
}

.json-bracket {
    color: var(--wa-color-text-quiet);
}

.json-line {
    cursor: pointer;
}

.json-line:hover {
    background: color-mix(in oklab, var(--wa-color-text-normal) 6%, transparent);
}

.json-toggle {
    display: inline-block;
    width: 16px;
    height: 16px;
    text-align: center;
    color: var(--wa-color-text-quiet);
    font-weight: bold;
    user-select: none;
}

.json-line:hover .json-toggle {
    color: var(--wa-color-brand);
}

.json-preview {
    color: var(--wa-color-text-quiet);
    font-style: italic;
    margin: 0 var(--wa-space-2xs);
}

.json-children {
    padding-left: 2ch;
}
</style>
