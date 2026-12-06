<script setup>
// Home module: the timeline of every project (the same panel as the
// "All projects" Timeline tab), in a box of fixed height that scrolls. The
// panel shows its own title: the module adds no header.
import { ALL_PROJECTS_ID } from '../../../constants'
import TimelinePanel from '../../timeline/TimelinePanel.vue'
</script>

<template>
    <div class="timeline-module">
        <div class="timeline-module-panel">
            <TimelinePanel :project-id="ALL_PROJECTS_ID" />
        </div>
    </div>
</template>

<style scoped>
.timeline-module-panel {
    height: 600px;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-l);
}
</style>
