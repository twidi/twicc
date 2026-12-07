<script setup>
// ActivityTooltip.vue - The one tooltip of the statistics (history graph and heatmap, insight
// cards): a glass surface with a row per metric (its color swatch and value), the averages
// below a separator, then a caption (the date, a weekday...). Content: tooltipContent()
// (utils/activityTooltip.js). Presentation only: the caller places it (absolute position).
defineProps({
    /** [{ key, color, text }] */
    rows: { type: Array, required: true },
    /** Lines under the separator (the averages) */
    notes: { type: Array, default: () => [] },
    /** The last line: what the values are about */
    caption: { type: String, default: '' },
})
</script>

<template>
    <div class="activity-tooltip glass-surface" role="tooltip">
        <div v-for="row in rows" :key="row.key" class="activity-tooltip-row">
            <span class="activity-tooltip-swatch" :style="{ background: row.color }"></span>
            <span>{{ row.text }}</span>
        </div>
        <template v-if="notes.length">
            <div class="activity-tooltip-separator"></div>
            <div v-for="(note, index) in notes" :key="index" class="activity-tooltip-note">{{ note }}</div>
        </template>
        <div v-if="caption" class="activity-tooltip-caption">{{ caption }}</div>
    </div>
</template>

<style scoped>
.activity-tooltip {
    position: absolute;
    pointer-events: none;
    z-index: 10;
    border-radius: var(--wa-border-radius-m);
    padding: var(--wa-space-xs) var(--wa-space-s);
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-normal);
    white-space: nowrap;
}

.activity-tooltip-row {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
}

.activity-tooltip-swatch {
    display: inline-block;
    width: 8px;
    height: 8px;
    border-radius: 50%;
}

.activity-tooltip-separator {
    border-top: 1px solid var(--wa-color-text-quiet);
    margin-block: var(--wa-space-3xs);
}

.activity-tooltip-note {
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-s);
}

.activity-tooltip-caption {
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-xs);
    margin-top: var(--wa-space-3xs);
}
</style>
