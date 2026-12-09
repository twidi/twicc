<script setup>
// The connectors of one Orchestration tree row (``OrchestrationNode`` or ``AgentTreeNode``): the vertical lines of
// the ancestors that continue through the row, the row's own line (it stops at the elbow on a last child) and the
// elbow to the card. The trees are flat rows in a virtual scroller: each row draws its own connectors from the row's
// connector information (``rowGuides``, utils/orchestrationRows.js).
//
// Placed in the card's ``.onode`` (``position: relative``), after the card. The guides span the whole row, its top
// gap included, so a child's line still touches the card above. The ``--orch-*`` variables come from ``.onode``
// (treeNode.css): column ``c`` sits at ``c × (--orch-inset + --orch-elbow-w) + --orch-inset`` and the card starts at
// ``depth × (--orch-inset + --orch-elbow-w)``. A root row (depth 0) has no guide.
import { computed } from 'vue'
import { rowGuides } from '../../utils/orchestrationRows.js'

const props = defineProps({
    // TreeRow (utils/orchestrationRows.js), read-only.
    row: { type: Object, required: true },
})

// Rows keep their identity while unchanged: this recomputes only for a new row object.
const guides = computed(() => rowGuides(props.row))
</script>

<template>
    <div v-if="guides" class="orow-guides" aria-hidden="true">
        <span
            v-for="column in guides.columns"
            :key="column"
            class="orow-line"
            :style="{ '--orow-col': column }"
        ></span>
        <span
            class="orow-line"
            :class="{ 'orow-line--ends': guides.ownEnds }"
            :style="{ '--orow-col': guides.ownColumn }"
        ></span>
        <span class="orow-elbow" :style="{ '--orow-col': guides.ownColumn }"></span>
    </div>
</template>

<style scoped>
.orow-guides {
    position: absolute;
    inset: 0;
    pointer-events: none;
}

/* A vertical line, centred on its column. */
.orow-line {
    position: absolute;
    left: calc(var(--orow-col) * (var(--orch-inset) + var(--orch-elbow-w)) + var(--orch-inset));
    top: 0;
    bottom: 0;
    width: var(--orch-line-w);
    background: var(--orch-line-c);
    transform: translateX(-50%);
}

/* The last child stops its own line at its elbow. */
.orow-line--ends {
    bottom: auto;
    height: var(--orch-elbow-y);
}

/* From the own line to the card's left edge, at the middle of the title line. */
.orow-elbow {
    position: absolute;
    left: calc(var(--orow-col) * (var(--orch-inset) + var(--orch-elbow-w)) + var(--orch-inset));
    top: var(--orch-elbow-y);
    width: var(--orch-elbow-w);
    height: var(--orch-line-w);
    background: var(--orch-line-c);
    transform: translateY(-50%);
}
</style>
