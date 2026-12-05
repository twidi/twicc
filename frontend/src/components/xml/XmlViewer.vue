<script setup>
/** XmlViewer - a parsed XML document (see utils/xmlTree.js) as a collapsible tree. */
import { computed, ref, useId } from 'vue'
import AppTooltip from '../ui/AppTooltip.vue'
import XmlNode from './XmlNode.vue'

const props = defineProps({
    nodes: { type: Array, required: true },
    /** Ids of the collapsed elements. */
    collapsedIds: { type: Set, required: true },
})

const emit = defineEmits(['toggle'])

const wrap = ref(false)
const wrapToggleId = useId()

// Comments are shown by default.
const showComments = ref(true)
const commentsToggleId = useId()
const hasComments = computed(() => {
    const search = nodes => nodes.some(node => node.type === 'comment' || search(node.children ?? []))
    return search(props.nodes)
})
</script>

<template>
    <div class="xml-viewer" :class="{ 'xml-viewer--wrap': wrap }">
        <wa-button
            :id="wrapToggleId"
            class="xml-viewer-toggle"
            variant="neutral"
            size="small"
            @click="wrap = !wrap"
        >
            <wa-icon :name="wrap ? 'align-justify' : 'align-left'"></wa-icon>
        </wa-button>
        <AppTooltip :for="wrapToggleId">{{ wrap ? $t('json.viewer.disableWrap') : $t('json.viewer.enableWrap') }}</AppTooltip>
        <template v-if="hasComments">
            <wa-button
                :id="commentsToggleId"
                class="xml-viewer-toggle xml-viewer-comments-toggle"
                variant="neutral"
                size="small"
                :appearance="showComments ? 'accent' : 'outlined'"
                @click="showComments = !showComments"
            >
                <wa-icon name="comment" :label="$t('json.viewer.toggleComments')"></wa-icon>
            </wa-button>
            <AppTooltip :for="commentsToggleId">{{ showComments ? $t('json.viewer.hideComments') : $t('json.viewer.showComments') }}</AppTooltip>
        </template>
        <XmlNode
            v-for="node in nodes"
            :key="node.id"
            :node="node"
            :collapsed-ids="collapsedIds"
            :show-comments="showComments"
            @toggle="emit('toggle', $event)"
        />
    </div>
</template>

<style scoped>
.xml-viewer {
    position: relative;
    font-size: var(--wa-font-size-m);
}

.xml-viewer-toggle {
    position: absolute;
    top: -.75em;
    right: 0;
    opacity: 0.3;
    transition: opacity 0.2s;
    z-index: 1;
    transform-origin: top center;
    scale: 0.5;
    &::part(label) {
        scale: 1.5;
    }
}

.xml-viewer-comments-toggle {
    right: 2.5rem;
}

.xml-viewer-toggle:hover {
    opacity: 1;
}
</style>
