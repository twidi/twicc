<script setup>
import { computed, ref, useId } from 'vue'
import AppTooltip from '../ui/AppTooltip.vue'
import JsonNode from './JsonNode.vue'
import { ROOT_PATH } from '../../utils/jsonPath.js'

const props = defineProps({
    data: { required: true },
    path: { type: String, default: ROOT_PATH },
    collapsedPaths: { type: Set, required: true },
    comments: { type: Map, default: null }
})

const emit = defineEmits(['toggle'])

// Unique id for tooltip
const wrapToggleId = useId()

// Wrap state (default: no wrap, scrollable)
const wrap = ref(false)

// Comments are shown by default.
const showComments = ref(true)
const commentsToggleId = useId()
const hasComments = computed(() => !!props.comments?.size)

function forwardToggle(path) {
    emit('toggle', path)
}
</script>

<template>
    <div class="json-viewer" :class="{ 'json-viewer--wrap': wrap }">
        <wa-button
            :id="wrapToggleId"
            class="json-viewer-wrap-toggle"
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
                class="json-viewer-wrap-toggle json-viewer-comments-toggle"
                variant="neutral"
                size="small"
                :appearance="showComments ? 'accent' : 'outlined'"
                @click="showComments = !showComments"
            >
                <wa-icon name="comment" :label="$t('json.viewer.toggleComments')"></wa-icon>
            </wa-button>
            <AppTooltip :for="commentsToggleId">{{ showComments ? $t('json.viewer.hideComments') : $t('json.viewer.showComments') }}</AppTooltip>
        </template>
        <JsonNode
            :data="data"
            :path="path"
            :collapsed-paths="collapsedPaths"
            :comments="showComments ? comments : null"
            @toggle="forwardToggle"
        />
    </div>
</template>

<style scoped>
.json-viewer {
    position: relative;
    white-space: pre;
    /* Set here, whatever the surrounding text size. */
    font-size: var(--wa-font-size-m);
}

.json-viewer--wrap {
    white-space: pre-wrap;
    word-break: break-all;
}

.json-viewer-wrap-toggle {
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

.json-viewer-comments-toggle {
    right: 2.5rem;
}

.json-viewer-wrap-toggle:hover {
    opacity: 1;
}
</style>
