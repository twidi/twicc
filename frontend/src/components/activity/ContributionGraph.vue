<script setup>
import { useI18n } from 'vue-i18n'

const { t, locale } = useI18n()

// ContributionGraph.vue - Pure presentation component for a GitHub-style contribution heatmap.
// Receives pre-fetched daily activity data via props.
// Supports three modes: 'messages' (user message count), 'sessions' (session count), and 'cost' (USD cost).
// Colors come from CSS custom properties (--sparkline-project-gradient-color-0..4),
// read reactively when the effective theme changes via settingsStore.

import { computed, ref, watch } from 'vue'
import { useResizeObserver } from '@vueuse/core'
import { CalendarHeatmap } from 'vue3-calendar-heatmap'
import 'vue3-calendar-heatmap/dist/style.css'
import { useSettingsStore } from '../../stores/settings'

const props = defineProps({
    /** Daily activity data: array of { date, user_message_count, session_count, cost } */
    dailyActivity: {
        type: Array,
        required: true,
    },
    /** Display mode: 'messages' for user message count, 'sessions' for session count, 'cost' for USD cost */
    mode: {
        type: String,
        default: 'messages',
        validator: v => ['messages', 'sessions', 'cost'].includes(v),
    },
    /** Horizontal scroll position, in pixels from the right end (0 = the latest weeks). */
    scrollFromEnd: {
        type: Number,
        default: 0,
    },
})

const emit = defineEmits(['update:scrollFromEnd'])

// The scroll position is counted from the right end: the default (0) then shows the latest
// weeks whatever the width, and the parent can share one value between the heatmaps.
const scrollerRef = ref(null)
const contentRef = ref(null)

/** Largest scrollLeft; 0 when there is nothing to scroll (also while hidden or empty). */
const maxScroll = el => Math.max(el.scrollWidth - el.clientWidth, 0)

function applyScroll() {
    const el = scrollerRef.value
    if (!el || !maxScroll(el)) return
    const left = Math.max(maxScroll(el) - props.scrollFromEnd, 0)
    // The 1px tolerance absorbs fractional scroll positions, so heatmaps never ping-pong.
    if (Math.abs(el.scrollLeft - left) > 1) el.scrollLeft = left
}

function onScroll() {
    const el = scrollerRef.value
    if (!el || !maxScroll(el)) return
    const fromEnd = Math.max(maxScroll(el) - el.scrollLeft, 0)
    if (Math.abs(fromEnd - props.scrollFromEnd) > 1) emit('update:scrollFromEnd', fromEnd)
}

watch(() => props.scrollFromEnd, applyScroll)
// First render, panel resize, and a hidden tab shown again.
useResizeObserver([scrollerRef, contentRef], applyScroll)

// vue3-calendar-heatmap creates a cell's tooltip on `mouseover`. A tap emits that event after
// `touchend`, where tippy.js sees an unknown cell: a tap outside, which closes the open tooltip
// and ignores the rest of the tap. Creating the tooltip on `touchstart` makes one tap enough.
function prepareTooltip(event) {
    if (event.target.classList.contains('vch__day__square')) {
        event.target.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }))
    }
}

const isCostMode = computed(() => props.mode === 'cost')
const isSessionsMode = computed(() => props.mode === 'sessions')

const settingsStore = useSettingsStore()

const isDark = computed(() => settingsStore.getEffectiveColorScheme === 'dark')

/**
 * Read heatmap colors from CSS custom properties (--sparkline-project-gradient-color-0..4).
 * Returns a 6-element array for the heatmap:
 *   [0] = null days (no data)   → gradient-color-0
 *   [1] = count: 0 days         → gradient-color-0 (same, since backend never sends count=0)
 *   [2..5] = activity levels    → gradient-color-1..4
 */
function readCssColors() {
    const style = getComputedStyle(document.documentElement)
    const colors = []
    for (let i = 0; i <= 4; i++) {
        const color = style.getPropertyValue(`--sparkline-project-gradient-color-${i}`).trim()
        if (color) {
            colors.push(color)
        }
    }
    if (colors.length === 5) {
        // Duplicate color-0 for both null and count=0 slots
        return [colors[0], colors[0], colors[1], colors[2], colors[3], colors[4]]
    }
    return ['#ebedf0', '#ebedf0', '#aceebb', '#4ac26b', '#2da44e', '#116329']
}

// Re-read CSS colors whenever the effective theme changes
const rangeColor = computed(() => {
    // Access isDark.value to create the reactive dependency on theme changes
    isDark.value
    return readCssColors()
})

const endDate = computed(() => new Date())

const heatmapValues = computed(() => {
    return props.dailyActivity.map(d => {
        let count
        if (isCostMode.value) {
            count = parseFloat(d.cost) || 0
        } else if (isSessionsMode.value) {
            count = d.session_count
        } else {
            count = d.user_message_count
        }
        return { date: d.date, count }
    })
})

// Custom max: 50% of peak value (instead of library default 80%).
// This widens the top color bucket, giving more contrast to lower activity days.
const heatmapMax = computed(() => {
    const counts = heatmapValues.value.map(v => v.count)
    const peak = Math.max(...counts, 0)
    return Math.ceil(peak / 2) || 1
})

/**
 * Custom tooltip formatter.
 * Messages mode: "N messages on Jan 1, 2026"
 * Sessions mode: "N sessions on Jan 1, 2026"
 * Cost mode: "$1.23 on Jan 1, 2026"
 */
function tooltipFormatter(item) {
    const date = item.date
    const dateStr = date.toLocaleDateString(locale.value, {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
    })
    const count = item.count || 0
    if (isCostMode.value) {
        return count === 0
            ? t('activity.heatmap.noCostOn', { date: dateStr })
            : t('activity.heatmap.costOn', { cost: new Intl.NumberFormat(locale.value, { style: 'currency', currency: 'USD' }).format(count), date: dateStr })
    }
    return t(isSessionsMode.value ? 'activity.heatmap.sessionsOn' : 'activity.heatmap.turnsOn', { count, date: dateStr }, count)
}

const heatmapLocale = computed(() => ({
    months: Array.from({ length: 12 }, (_, month) => new Intl.DateTimeFormat(locale.value, { month: 'short' }).format(new Date(2026, month, 1))),
    days: Array.from({ length: 7 }, (_, day) => new Intl.DateTimeFormat(locale.value, { weekday: 'short' }).format(new Date(2026, 0, 4 + day))),
    on: t('activity.heatmap.on'),
    less: t('activity.heatmap.less'),
    more: t('activity.heatmap.more'),
}))
</script>

<template>
    <div class="contribution-graph">
        <h3 class="contribution-graph-title">{{ isCostMode ? $t('activity.graph.costPerDay') : isSessionsMode ? $t('activity.graph.sessionsPerDay') : $t('activity.graph.messageTurnsPerDay') }}</h3>
        <div
            v-if="heatmapValues.length > 0 && rangeColor.length === 6"
            ref="scrollerRef"
            class="heatmap-scroll"
            @scroll.passive="onScroll"
        >
            <div ref="contentRef" class="heatmap-content" @touchstart.passive="prepareTooltip">
                <CalendarHeatmap
                    :key="`${rangeColor.join(',')}-${mode}-${locale}`"
                    :values="heatmapValues"
                    :end-date="endDate"
                    :max="heatmapMax"
                    :range-color="rangeColor"
                    :round="2"
                    :tooltip="true"
                    :locale="heatmapLocale"
                    :no-data-text="$t('activity.heatmap.noActivity')"
                    :tooltip-formatter="tooltipFormatter"
                    :dark-mode="isDark"
                />
            </div>
        </div>
        <div v-else-if="dailyActivity.length === 0" class="no-data">
            {{ $t('activity.noData') }}
        </div>
    </div>
</template>

<style scoped>
.contribution-graph {
    margin-top: var(--wa-space-l);
    display: flex;
    flex-direction: column;
    justify-content: center;
    align-items: center;
    padding-inline: var(--wa-space-m);
}

.heatmap-scroll {
    width: 100%;
    max-width: 80rem;
    overflow-x: auto;
}

/* The SVG keeps its ratio, so this minimum width is its minimum height (about 8rem). Below
   it, the heatmap scrolls horizontally. */
.heatmap-content {
    min-width: 52rem;
}

.contribution-graph :deep(.vch__container) {
    width: 100%;
}

/* The wave (visual refresh step 7a, stats motion design §5.2): the cells fade in week by
   week, then day by day. Opacity only: the cell's own SVG transform attribute places it, a
   CSS transform would override it. --heat-week-delay is registered in motion.css, so it
   computes sibling-index() on the week group and its cells inherit the resulting time.
   Without sibling-index() every cell fades together. */
.contribution-graph :deep(.vch__day__square) {
    animation: heatmap-cell-in 360ms ease-in-out backwards;
}
@supports (animation-delay: calc(sibling-index() * 1ms)) {
    .contribution-graph :deep(.vch__month__wrapper) {
        --heat-week-delay: calc(sibling-index() * 14ms);
    }
    .contribution-graph :deep(.vch__day__square) {
        animation-delay: calc(var(--heat-week-delay) + sibling-index() * 10ms);
    }
}
@keyframes heatmap-cell-in { from { opacity: 0; } }
/* Reduced motion: no wave (a stagger is movement), the cells are simply there. */
:root.reduce-motion .contribution-graph :deep(.vch__day__square) {
    animation: none;
}

/* Override vue3-calendar-heatmap styles for theme integration */
.contribution-graph :deep(svg.vch__wrapper) {
    width: 100%;
    height: auto;
}

.contribution-graph :deep(.vch__months__labels__wrapper text.vch__month__label) {
    fill: var(--wa-color-text-quiet);
}

.contribution-graph :deep(.vch__days__labels__wrapper text.vch__day__label) {
    fill: var(--wa-color-text-quiet);
}

.contribution-graph :deep(.vch__legend__wrapper), .contribution-graph :deep(.vch__legend) {
    display: none;
}

.contribution-graph-title {
    margin-block: var(--wa-space-l);
    padding-inline: var(--wa-space-m);
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-l);
}

.no-data {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
    text-align: center;
    padding: var(--wa-space-m);
}
</style>
