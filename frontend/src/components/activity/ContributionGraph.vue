<script setup>
import { useI18n } from 'vue-i18n'

const { t, locale } = useI18n()

// ContributionGraph.vue - Pure presentation component for a GitHub-style contribution heatmap.
// Receives pre-fetched daily activity data via props.
// Supports three modes: 'messages' (user message count), 'sessions' (session count), and 'cost' (USD cost).
// Colors come from CSS custom properties, one palette per mode (sessions blue, messages green, cost red),
// read reactively when the effective theme changes via settingsStore.
// A day's values show in the statistics tooltip (ActivityTooltip, as in the history graph), on
// hover or on a tap: every metric of the day, the averages, the date.

import { computed, ref, watch } from 'vue'
import { useResizeObserver } from '@vueuse/core'
import { CalendarHeatmap } from 'vue3-calendar-heatmap'
import 'vue3-calendar-heatmap/dist/style.css'
import { useSettingsStore } from '../../stores/settings'
import { useAnchoredTooltip } from '../../composables/useAnchoredTooltip.js'
import { dayValues, formatTooltipDay, tooltipContent } from '../../utils/activityTooltip.js'
import ActivityTooltip from './ActivityTooltip.vue'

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
    hideTooltip() // anchored on a cell that moved
    const el = scrollerRef.value
    if (!el || !maxScroll(el)) return
    const fromEnd = Math.max(maxScroll(el) - el.scrollLeft, 0)
    if (Math.abs(fromEnd - props.scrollFromEnd) > 1) emit('update:scrollFromEnd', fromEnd)
}

watch(() => props.scrollFromEnd, applyScroll)
// First render, panel resize, and a hidden tab shown again.
useResizeObserver([scrollerRef, contentRef], applyScroll)


const isCostMode = computed(() => props.mode === 'cost')
const isSessionsMode = computed(() => props.mode === 'sessions')

const settingsStore = useSettingsStore()

const isDark = computed(() => settingsStore.getEffectiveColorScheme === 'dark')

// The palette of each mode: --sparkline-<prefix>-gradient-color-1..4.
const PALETTES = { sessions: 'blue', messages: 'project', cost: 'red' }

/**
 * Read heatmap colors from CSS custom properties (the mode's --sparkline-<prefix>-gradient-color-1..4,
 * and --sparkline-project-gradient-color-0 for the empty days).
 * Returns a 6-element array for the heatmap:
 *   [0] = null days (no data)   → gradient-color-0
 *   [1] = count: 0 days         → gradient-color-0 (same, since backend never sends count=0)
 *   [2..5] = activity levels    → gradient-color-1..4
 */
function readCssColors(prefix) {
    const style = getComputedStyle(document.documentElement)
    const colors = []
    for (let i = 0; i <= 4; i++) {
        const color = style.getPropertyValue(`--sparkline-${i ? prefix : 'project'}-gradient-color-${i}`).trim()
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
    return readCssColors(PALETTES[props.mode])
})

const endDate = computed(() => new Date())

// A new language: the tooltip's caption is stale. A new mode (or theme) keeps the heatmap: its
// cells fade from their old color to the new one (the style).
watch(locale, () => hideTooltip())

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

// The tooltip of a cell. The library gives its cells no date, only their place: the week and
// the weekday (data-week-index, data-day-index). The last cell is the end date (today), and the
// cells follow each other day by day: a cell's date is its distance to the last one.
const hostRef = ref(null)
const byDate = computed(() => new Map(props.dailyActivity.map((entry) => [entry.date, entry])))
const cellIndex = (cell) => Number(cell.dataset.weekIndex) * 7 + Number(cell.dataset.dayIndex)

function cellDate(cell) {
    const cells = contentRef.value?.querySelectorAll('.vch__day__square')
    if (!cells?.length) return null
    const date = new Date(endDate.value)
    date.setDate(date.getDate() + cellIndex(cell) - cellIndex(cells[cells.length - 1]))
    return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

const { tooltip, hide: hideTooltip, listeners: tooltipListeners } = useAnchoredTooltip(hostRef, '.vch__day__square', (cell) => {
    const date = cellDate(cell)
    if (!date) return null
    return tooltipContent({
        t,
        locale: locale.value,
        values: dayValues(byDate.value.get(date)),
        metrics: settingsStore.areCostsShown ? ['sessions', 'messages', 'cost'] : ['sessions', 'messages'],
        showCosts: settingsStore.areCostsShown,
        caption: formatTooltipDay(locale.value, date),
    })
})

const heatmapLocale = computed(() => ({
    months: Array.from({ length: 12 }, (_, month) => new Intl.DateTimeFormat(locale.value, { month: 'short' }).format(new Date(2026, month, 1))),
    days: Array.from({ length: 7 }, (_, day) => new Intl.DateTimeFormat(locale.value, { weekday: 'short' }).format(new Date(2026, 0, 4 + day))),
    less: t('activity.heatmap.less'),
    more: t('activity.heatmap.more'),
}))
</script>

<template>
    <div ref="hostRef" class="contribution-graph" v-on="tooltipListeners">
        <div
            v-if="heatmapValues.length > 0 && rangeColor.length === 6"
            ref="scrollerRef"
            class="heatmap-scroll"
            @scroll.passive="onScroll"
        >
            <div ref="contentRef" class="heatmap-content">
                <CalendarHeatmap
                    :values="heatmapValues"
                    :end-date="endDate"
                    :max="heatmapMax"
                    :range-color="rangeColor"
                    :round="2"
                    :tooltip="false"
                    :locale="heatmapLocale"
                    :dark-mode="isDark"
                />
            </div>
        </div>
        <ActivityTooltip v-if="tooltip" v-bind="tooltip.data" :style="tooltip.style" />
        <div v-else-if="dailyActivity.length === 0" class="no-data">
            {{ $t('activity.noData') }}
        </div>
    </div>
</template>

<style scoped>
.contribution-graph {
    position: relative; /* the tooltip's reference */
    display: flex;
    flex-direction: column;
    justify-content: center;
    align-items: center;
}

.heatmap-scroll {
    width: 100%;
    overflow-x: auto;
}

/* One size everywhere: the SVG keeps its ratio, so this fixed width (set by ActivityHistory.vue,
   which gives the graph view the resulting height) is also a fixed height. Centered when there
   is more room, scrolled horizontally when there is less (auto margins are 0 then). */
.heatmap-content {
    width: var(--history-heatmap-width, 52rem);
    margin-inline: auto;
}

.contribution-graph :deep(.vch__container) {
    width: 100%;
}

/* The cells (visual refresh step 7a, stats motion design §5.2), all together: they fade in from
   transparent on the first display, then from their old color to the new one (a new mode, new
   data, a new theme: the heatmap stays, the library sets each cell's new fill). Opacity and
   fill only: the cell's own SVG transform attribute places it, a CSS transform would override it. */
.contribution-graph :deep(.vch__day__square) {
    animation: heatmap-cell-in 360ms ease-in-out backwards;
    transition: fill 360ms ease-in-out;
}
@keyframes heatmap-cell-in { from { opacity: 0; } }
/* Reduced motion: no fade, the cells and their colors are simply there. */
:root.reduce-motion .contribution-graph :deep(.vch__day__square) {
    animation: none;
    transition: none;
}

/* The cell under the tooltip (the motion rules own `.contribution-graph :deep(.vch__day__square)`). */
.heatmap-content :deep(.vch__day__square.is-tooltip-target) {
    stroke: var(--wa-color-text-normal);
    stroke-width: 1.5;
}

/* Override vue3-calendar-heatmap styles for theme integration */
.contribution-graph :deep(svg.vch__wrapper) {
    display: block; /* no inline baseline gap under it: the content is the SVG's height */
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


.no-data {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
    text-align: center;
    padding: var(--wa-space-m);
}
</style>
