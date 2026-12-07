<script setup>
// HomeProjectTreeGroup.vue - One card of the home project tree: a top-level
// folder (or a project at that folder) and its tree. It enters with the other
// home cards.
import { ref } from 'vue'
import { useHomeCardEntrance } from '../../composables/useHomeCardCascade'
import HomeProjectTreeNode from './HomeProjectTreeNode.vue'

defineProps({
    // A group of buildProjectGroups.
    group: { type: Object, required: true },
})

const cardRef = ref(null)
useHomeCardEntrance(cardRef)
</script>

<template>
    <div ref="cardRef" class="home-project-group">
        <HomeProjectTreeNode :node="group" :label="group.label" :depth="0" />
    </div>
</template>

<style scoped>
/* The look of the home cards (block-card colours, wa-card border and radius). */
.home-project-group {
    break-inside: avoid;
    margin-bottom: var(--wa-space-s);
    padding: var(--wa-space-2xs);
    background-color: var(--block-card-bg);
    border: var(--wa-panel-border-width) var(--wa-panel-border-style) var(--block-card-border);
    border-radius: var(--wa-panel-border-radius);
}
</style>
