<script setup>
/**
 * XmlNode - one node of an XML document, shown without its syntax: an element
 * is a `name: value` line, its attributes are chips, and indentation replaces
 * the closing tag.
 */
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { isLineClick } from '../../utils/isLineClick.js'

const props = defineProps({
    node: { type: Object, required: true },
    collapsedIds: { type: Set, required: true },
    showComments: { type: Boolean, default: true },
})

const emit = defineEmits(['toggle'])
const { t } = useI18n()

const isElement = computed(() => props.node.type === 'element')
const hasChildren = computed(() => isElement.value && props.node.children.length > 0)
const isCollapsed = computed(() => props.collapsedIds.has(props.node.id))
const hasValue = computed(() => isElement.value && (props.node.value !== null || props.node.segments !== null))

function handleLineClick(event) {
    if (hasChildren.value && isLineClick(event)) emit('toggle', props.node.id)
}

// The piece of mixed content whose tag is written out (touch screens cannot
// hover to read it).
const openedSegment = ref(null)

function toggleSegment(index) {
    openedSegment.value = openedSegment.value === index ? null : index
}
</script>

<template>
    <div v-if="node.type !== 'comment' || showComments" class="xml-node">
        <!-- Every piece of a line is its own element: no stray whitespace between them. -->
        <div class="xml-line" :class="{ 'xml-line--toggles': hasChildren }" @click="handleLineClick">
            <span
                v-if="hasChildren"
                class="xml-toggle"
                role="button"
                :aria-expanded="!isCollapsed"
            >{{ isCollapsed ? '+' : '-' }}</span>
            <span v-else class="xml-gutter"></span>

            <template v-if="isElement">
                <span class="xml-name">{{ node.name }}</span>
                <span v-for="[name, value] in node.attributes" :key="name" class="xml-chip" :title="`${name}: ${value}`">
                    <span class="xml-chip-name">{{ name }}</span>
                    <span class="xml-chip-value">{{ value }}</span>
                </span>
                <template v-if="hasValue">
                    <span class="xml-colon">: </span>
                    <!-- eslint-disable-next-line @intlify/vue-i18n/no-raw-text -- CDATA is XML syntax. -->
                    <span v-if="node.isCdata" class="xml-chip xml-chip-name">CDATA</span>
                    <span v-if="node.value !== null" class="xml-value">{{ node.value }}</span>
                    <span v-else class="xml-value">
                        <template v-for="(segment, i) in node.segments" :key="i">
                            <span
                                v-if="segment.tag"
                                class="xml-tagged"
                                :title="segment.tag"
                                @click.stop="toggleSegment(i)"
                            >{{ segment.text || '⏎' }}</span>
                            <span v-else>{{ segment.text }}</span>
                            <span v-if="openedSegment === i" class="xml-chip xml-chip-name">{{ segment.tag }}</span>
                        </template>
                    </span>
                </template>
                <span v-if="hasChildren && isCollapsed" class="xml-preview">{{ t('json.node.items', { count: node.children.length }, node.children.length) }}</span>
            </template>
            <span v-else :class="`xml-${node.type}`">{{ node.text }}</span>
        </div>

        <div v-if="hasChildren && !isCollapsed" class="xml-children">
            <XmlNode
                v-for="child in node.children"
                :key="child.id"
                :node="child"
                :collapsed-ids="collapsedIds"
                :show-comments="showComments"
                @toggle="emit('toggle', $event)"
            />
        </div>
    </div>
</template>

<style scoped>
.xml-line {
    white-space: pre;
}

/* Set by XmlViewer. */
.xml-viewer--wrap .xml-line {
    white-space: pre-wrap;
    word-break: break-all;
}

.xml-toggle,
.xml-gutter {
    display: inline-block;
    width: 16px;
    text-align: center;
    color: var(--wa-color-text-quiet);
}

.xml-toggle {
    font-weight: bold;
    user-select: none;
}

.xml-line--toggles {
    cursor: pointer;
}

.xml-line--toggles:hover {
    background: color-mix(in oklab, var(--wa-color-text-normal) 6%, transparent);
}

.xml-line--toggles:hover .xml-toggle {
    color: var(--wa-color-brand);
}

.xml-name,
.xml-colon {
    color: var(--wa-color-brand);
    font-weight: 500;
}

/* Light theme only. The brand color is too pale for small text on white. */
:root:not(.wa-dark) .xml-name,
:root:not(.wa-dark) .xml-colon {
    color: var(--wa-color-text-link);
}

.xml-chip {
    display: inline-block;
    margin-left: 1ch;
    padding: 0 0.6em;
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-pill);
    background: color-mix(in oklab, var(--wa-color-text-normal) 5%, transparent);
    line-height: 1.4;
    vertical-align: baseline;
}

.xml-colon + .xml-chip {
    margin: 0 1ch 0 0;
}

.xml-chip-name {
    color: var(--wa-color-text-quiet);
}

.xml-chip .xml-chip-name {
    margin-right: 0.8ch;
}

/* Light theme only, as for the session annotations: the neutral tokens are not
   symmetric, so the name fades out and the value gets heavier. */
:root:not(.wa-dark) .xml-chip-name {
    color: var(--wa-color-neutral-50);
}

:root:not(.wa-dark) .xml-chip-value {
    font-weight: 600;
}

/* A long value (a namespace) is cut; the title and the wrap mode show it all. */
.xml-chip-value {
    display: inline-block;
    max-width: 32ch;
    overflow: hidden;
    text-overflow: ellipsis;
    vertical-align: bottom;
}

.xml-viewer--wrap .xml-chip-value {
    max-width: none;
    overflow: visible;
}

.xml-tagged {
    border-bottom: 2px dotted var(--wa-color-brand);
    cursor: help;
}

.xml-markup {
    color: var(--wa-color-text-quiet);
}

.xml-comment,
.xml-preview {
    color: var(--wa-color-text-quiet);
    font-style: italic;
}

.xml-preview {
    margin-left: 1ch;
}

/* A multi-line text keeps its own lines aligned after the gutter. */
.xml-text,
.xml-cdata,
.xml-comment {
    display: inline-block;
    vertical-align: top;
}

.xml-children {
    padding-left: 2ch;
}
</style>
