<script setup>
// ActivityHistory.vue - The "History" card of the statistics: the activity over time, as a
// heatmap or as a graph.
// - Heatmap: one metric at a time, picked with the same chips as the graph (a single choice
//   here). A day's value shows in a tooltip (hover or tap). The heatmap scrolls horizontally
//   when the year does not fit, the latest weeks first.
// - Graph: one or more metrics, toggled with the chips (one metric: a curve with its area;
//   several: overlaid curves). "By" picks one point per day,
//   week, month or quarter. The graph always draws the year: "Range" is a zoom, the days
//   visible at once, the rest scrolls horizontally (as the heatmap). An invalid pair fixes
//   itself: a range change refines the granularity, a granularity change lengthens the range.
// Metric colors: sessions blue, message turns green, cost red (cost only when costs are shown,
// and then on by default in the graph). The heatmap's metric is a model (`v-model:metric`): the
// insight cards follow it.
// Pure presentation component: receives pre-fetched daily activity data via props.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useSettingsStore } from '../../stores/settings'
import {
    GRANULARITIES, HISTORY_RANGES, granularityFor, rangeFor,
} from '../../utils/activityPeriods.js'
import SegmentedControl from '../ui/SegmentedControl.vue'
import ContributionGraph from './ContributionGraph.vue'
import ContributionSparklines from './ContributionSparklines.vue'

const { t } = useI18n()
const settingsStore = useSettingsStore()
const showCosts = computed(() => settingsStore.areCostsShown)

defineProps({
    /** Daily activity data: array of { date, user_message_count, session_count, cost } */
    dailyActivity: { type: Array, required: true },
})

const METRICS = [
    { key: 'sessions', label: 'activity.graph.legend.sessions', color: 'var(--sparkline-blue-gradient-color-3)' },
    { key: 'messages', label: 'activity.graph.legend.turns', color: 'var(--sparkline-project-gradient-color-3)' },
    { key: 'cost', label: 'activity.graph.legend.cost', color: 'var(--sparkline-red-gradient-color-3)', cost: true },
]

const view = ref('heatmap')
/** The heatmap's metric: 'sessions', 'messages' or 'cost'. */
const metric = defineModel('metric', { type: String, default: 'sessions' })
const metrics = ref(['sessions', 'messages'])
const granularity = ref('week')
const range = ref(365)
/** The heatmap's horizontal scroll, from its right end: kept when the metric changes. */
const heatmapScrollFromEnd = ref(0)
/** The graph's horizontal scroll when zoomed in, in days from its right end. */
const graphScrollFromEnd = ref(0)

// Shown costs: the cost curve is on in the graph from the start. Hidden costs: no cost tab nor
// chip, and a cost choice falls back to the others.
watch(showCosts, (shown) => {
    if (shown) {
        if (!metrics.value.includes('cost')) metrics.value = [...metrics.value, 'cost']
        return
    }
    if (metric.value === 'cost') metric.value = 'sessions'
    const kept = metrics.value.filter((key) => key !== 'cost')
    metrics.value = kept.length ? kept : ['sessions']
}, { immediate: true })

const viewOptions = computed(() => [
    { value: 'heatmap', label: t('activity.graph.heatmap'), icon: 'table-cells' },
    { value: 'graph', label: t('activity.graph.graph'), icon: 'chart-line' },
])
const granularityOptions = computed(() => GRANULARITIES.map((value) => ({ value, label: t(`activity.ranges.${value}`) })))
const rangeOptions = computed(() => HISTORY_RANGES.map((days) => ({
    value: String(days),
    label: t(`activity.history.rangeShort.${days}`),
    title: t(`activity.history.range.${days}`),
})))

const granularityModel = computed({
    get: () => granularity.value,
    set: (value) => {
        granularity.value = value
        range.value = rangeFor(value, range.value)
    },
})
const rangeModel = computed({
    get: () => String(range.value),
    set: (value) => {
        range.value = Number(value)
        granularity.value = granularityFor(range.value, granularity.value)
    },
})

const shownMetrics = computed(() => METRICS.filter((def) => !def.cost || showCosts.value))

/** Toggle a graph metric; the last one stays (a graph always draws something). */
function toggleMetric(key) {
    if (!metrics.value.includes(key)) {
        metrics.value = [...metrics.value, key]
    } else if (metrics.value.length > 1) {
        metrics.value = metrics.value.filter((k) => k !== key)
    }
}

// Arrow keys move between the heatmap's metric chips (the radio group pattern).
function onMetricKeydown(event) {
    const keys = shownMetrics.value.map((def) => def.key)
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key]
    if (!step) return
    event.preventDefault()
    const next = keys[(keys.indexOf(metric.value) + step + keys.length) % keys.length]
    metric.value = next
    event.currentTarget.querySelector(`[data-metric="${next}"]`)?.focus()
}

</script>

<template>
    <wa-card class="activity-history">
        <div class="history-body">
            <div class="history-head">
                <h3 class="history-title">{{ $t('activity.history.title') }}</h3>
                <SegmentedControl v-model="view" class="history-view" dense :options="viewOptions" :label="$t('activity.history.view')" />
            </div>

            <template v-if="view === 'heatmap'">
                <div class="history-chips" role="radiogroup" :aria-label="$t('activity.history.metric')" @keydown="onMetricKeydown">
                    <button
                        v-for="def in shownMetrics"
                        :key="def.key"
                        type="button"
                        role="radio"
                        class="history-chip"
                        :class="{ 'is-on': metric === def.key }"
                        :aria-checked="metric === def.key"
                        :tabindex="metric === def.key ? 0 : -1"
                        :data-metric="def.key"
                        :style="{ '--metric-color': def.color }"
                        @click="metric = def.key"
                    >
                        <span class="metric-dot"></span>{{ $t(def.label) }}
                    </button>
                </div>
                <ContributionGraph
                    v-model:scroll-from-end="heatmapScrollFromEnd"
                    :daily-activity="dailyActivity"
                    :mode="metric"
                />
            </template>

            <template v-else>
                <div class="history-chips">
                    <button
                        v-for="chip in shownMetrics"
                        :key="chip.key"
                        type="button"
                        class="history-chip"
                        :class="{ 'is-on': metrics.includes(chip.key) }"
                        :aria-pressed="metrics.includes(chip.key)"
                        :style="{ '--metric-color': chip.color }"
                        @click="toggleMetric(chip.key)"
                    >
                        <span class="metric-dot"></span>{{ $t(chip.label) }}
                    </button>
                </div>
                <div class="history-controls">
                    <div class="history-control">
                        <div class="history-control-input">
                            <SegmentedControl v-model="granularityModel" fit dense :options="granularityOptions" :label="$t('activity.history.granularity')" />
                        </div>
                    </div>
                    <div class="history-control">
                        <div class="history-control-input">
                            <SegmentedControl v-model="rangeModel" fit dense :options="rangeOptions" :label="$t('activity.history.rangeLabel')" />
                        </div>
                    </div>
                </div>
                <ContributionSparklines
                    v-model:scroll-from-end="graphScrollFromEnd"
                    :daily-activity="dailyActivity"
                    :metrics="metrics"
                    :days="range"
                    :granularity="granularity"
                />
            </template>
        </div>
    </wa-card>
</template>

<style scoped>
.activity-history {
    --spacing: var(--wa-space-m);
    min-width: 0;
}

/* One height for both views, whatever the width. The heatmap SVG keeps the ratio of its viewBox
   (663 × 99 for 53 weeks): at a fixed width it has a fixed height, which the graph takes too. */
.history-body {
    --history-heatmap-width: 52rem;
    --history-chart-height: calc(var(--history-heatmap-width) * 99 / 663);
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
    min-width: 0;
}

.history-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: var(--wa-space-s);
}

.history-title {
    margin: 0;
    font-size: var(--wa-font-size-l);
}

/* Right-aligned, on the title's line when it fits, on its own line otherwise. */
.history-view {
    margin-inline-start: auto;
}

.metric-dot {
    flex: none;
    display: inline-block;
    width: 0.55rem;
    height: 0.55rem;
    border-radius: 50%;
    background: var(--metric-color);
}

/* The metric chips: one choice for the heatmap, several for the graph. */
.history-chips {
    display: flex;
    flex-wrap: wrap;
    gap: var(--wa-space-2xs);
}

.history-chip {
    all: unset;
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
    padding: 0.22rem 0.7rem;
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-pill);
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
    cursor: pointer;
    transition: border-color var(--wa-transition-fast), background var(--wa-transition-fast), color var(--wa-transition-fast);
    &:focus-visible {
        outline: var(--wa-focus-ring);
    }
}

.history-chip.is-on {
    border-color: var(--metric-color);
    background: color-mix(in oklab, var(--metric-color) 12%, transparent);
    color: var(--wa-color-text-normal);
}

.history-chip:not(.is-on) .metric-dot {
    background: transparent;
    box-shadow: inset 0 0 0 1.5px var(--metric-color);
}

.history-controls {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-xs) var(--wa-space-m);
}

.history-control {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    min-width: 0;
}

/* The room of the segmented control: what its `fit` mode measures. */
.history-control-input {
    flex: 1 1 auto;
    min-width: 0;
}
</style>
