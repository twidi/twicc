<script setup>
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

// ContributionGraphs.vue - Fetches daily activity data once and renders
// the user messages, sessions, and cost contribution graphs.
// Supports toggling between heatmap view and sparkline view.

import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { createStatisticsRefresh } from '../../composables/statisticsRefresh.js'
import { apiFetch } from '../../utils/api'
import { ALL_PROJECTS_ID } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { useStartupPolling } from '../../composables/useStartupPolling'
import { isDocumentVisible } from '../../utils/statisticsReaders.js'
import ActivityDashboard from './ActivityDashboard.vue'
import ContributionGraph from './ContributionGraph.vue'
import ContributionSparklines from './ContributionSparklines.vue'
import { getProviderOptions } from '../../providers'
import ProviderIcon from '../ui/ProviderIcon.vue'
import StickyBand from '../ui/StickyBand.vue'

const settingsStore = useSettingsStore()
const showCosts = computed(() => settingsStore.areCostsShown)

const props = defineProps({
    /** Project ID or ALL_PROJECTS_ID for global view */
    projectId: {
        type: String,
        required: true,
    },
    /** Optional list of project IDs to aggregate (e.g. workspace projects). Overrides projectId for the API call. */
    projectIds: {
        type: Array,
        default: null,
    },
    /** Whether the page shows this graph (its panel is active and visible, its tab is shown). */
    active: {
        type: Boolean,
        default: true,
    },
})

const dailyActivity = ref([])
const activityTotals = ref(null)

/**
 * Provider filter: 'all' sums across every provider (current behaviour),
 * or a specific provider key scopes the data + totals to that provider.
 * Ephemeral: resets to 'all' each time the panel mounts. All registered
 * providers are offered, even disabled ones — a provider can hold past
 * activity while being currently disabled, and an empty graph is itself
 * informative. The backend already supports the ``provider`` query param.
 */
const providerOptions = getProviderOptions()
const showProviderSelect = providerOptions.length > 1
const selectedProvider = ref('all')

function onProviderChange(e) {
    selectedProvider.value = e.target.value
}

/** View mode: 'heatmap' (default) or 'sparkline' */
const viewMode = ref('heatmap')
const isSparkline = ref(false)
const viewSwitchRef = ref(null)

/** Combined mode: show all three sparklines overlaid in a single graph */
const isCombined = ref(false)
const combinedSwitchRef = ref(null)

/** Granularity slider: group data by day, week, month, or quarter */
const granularitySteps = computed(() => [
    { key: 'day', label: t('activity.ranges.day') },
    { key: 'week', label: t('activity.ranges.week') },
    { key: 'month', label: t('activity.ranges.month') },
    { key: 'quarter', label: t('activity.ranges.quarter') },
])
const granularityStepIndex = ref(0) // default: Day
const granularity = computed(() => granularitySteps.value[granularityStepIndex.value].key)
const granularityLabel = computed(() => granularitySteps.value[granularityStepIndex.value].label)

function onGranularityChange(e) {
    granularityStepIndex.value = parseInt(e.target.value, 10)
}

/** Time range slider: discrete steps depend on the selected granularity */
const rangeStepsMap = computed(() => ({
    day: [
        { days: 7, label: t('activity.ranges.oneWeek') },
        { days: 14, label: t('activity.ranges.twoWeeks') },
        { days: 30, label: t('activity.ranges.oneMonth') },
        { days: 90, label: t('activity.ranges.threeMonths') },
        { days: 182, label: t('activity.ranges.sixMonths') },
        { days: 365, label: t('activity.ranges.oneYear') },
    ],
    week: [
        { days: 28, label: t('activity.ranges.fourWeeks') },
        { days: 84, label: t('activity.ranges.twelveWeeks') },
        { days: 168, label: t('activity.ranges.twentyFourWeeks') },
        { days: 365, label: t('activity.ranges.oneYear') },
    ],
    month: [{ days: 0, label: '' }, { days: 365, label: t('activity.ranges.oneYear') }],      // 2 steps so slider shows at right; disabled
    quarter: [{ days: 0, label: '' }, { days: 365, label: t('activity.ranges.oneYear') }],   // 2 steps so slider shows at right; disabled
}))
const rangeSteps = computed(() => rangeStepsMap.value[granularity.value])
const rangeStepIndex = ref(5) // default: last step (1Y)
const isRangeDisabled = computed(() => granularity.value === 'month' || granularity.value === 'quarter')
const displayDays = computed(() => rangeSteps.value[rangeStepIndex.value].days)
const rangeLabel = computed(() => rangeSteps.value[rangeStepIndex.value].label)

function onRangeChange(e) {
    rangeStepIndex.value = parseInt(e.target.value, 10)
}

/** Shared horizontal scroll of the heatmaps, in pixels from the right end. */
const heatmapScrollFromEnd = ref(0)

function onViewModeChange(e) {
    isSparkline.value = e.target.checked
    viewMode.value = isSparkline.value ? 'sparkline' : 'heatmap'
}

/** Click on the left "Heatmap" label toggles the switch back to heatmap mode */
function onHeatmapLabelClick() {
    if (isSparkline.value && viewSwitchRef.value) {
        viewSwitchRef.value.click()
    }
}

function onCombinedModeChange(e) {
    isCombined.value = e.target.checked
}

// When granularity changes, find the closest range step >= the previous duration.
// E.g. switching from quarter (365 days) to week should land on "1 year", not "4 weeks".
// E.g. switching from week/24 weeks (168 days) to day should land on "6 months" (182 days).
watch(granularity, (_, oldGranularity) => {
    const oldSteps = rangeStepsMap.value[oldGranularity]
    const prevDays = oldSteps[Math.min(rangeStepIndex.value, oldSteps.length - 1)].days

    const newSteps = rangeSteps.value
    // Find first step with days >= prevDays, fall back to last step
    const idx = newSteps.findIndex(s => s.days >= prevDays)
    rangeStepIndex.value = idx !== -1 ? idx : newSteps.length - 1
})


/** Click on the left "Separate" label toggles the switch back to separate mode */
function onSeparateLabelClick() {
    if (isCombined.value && combinedSwitchRef.value) {
        combinedSwitchRef.value.click()
    }
}

const refreshDailyActivity = createStatisticsRefresh(fetchDailyActivity)

async function fetchDailyActivity() {
    try {
        let url
        const params = []
        if (props.projectIds) {
            url = '/api/daily-activity/'
            params.push(`project_ids=${props.projectIds.map(encodeURIComponent).join(',')}`)
        } else if (props.projectId === ALL_PROJECTS_ID) {
            url = '/api/daily-activity/'
        } else {
            url = `/api/projects/${encodeURIComponent(props.projectId)}/daily-activity/`
        }
        if (selectedProvider.value !== 'all') {
            params.push(`provider=${encodeURIComponent(selectedProvider.value)}`)
        }
        if (params.length) {
            url += `?${params.join('&')}`
        }

        const res = await apiFetch(url)
        if (res.ok) {
            const data = await res.json()
            // Compare before updating to avoid unnecessary re-renders of charts
            const newActivity = data.daily_activity || []
            if (JSON.stringify(newActivity) !== JSON.stringify(dailyActivity.value)) {
                dailyActivity.value = newActivity
            }
            const newTotals = data.totals || null
            if (JSON.stringify(newTotals) !== JSON.stringify(activityTotals.value)) {
                activityTotals.value = newTotals
            }
        }
    } catch (error) {
        console.error('Failed to load daily activity:', error)
    }
}

// The graph reads only while displayed: `active` and the document is visible
// (design 2026-11-28-statistics-refresh-traffic §8). Every read trigger but a
// user action and a `projectId` change goes through `requestRead`: a hidden
// graph marks itself stale and reads once when it becomes displayed.
const isDisplayed = () => props.active && isDocumentVisible()
let stale = false

function requestRead() {
    if (isDisplayed()) {
        refreshDailyActivity()
    } else {
        stale = true
    }
}

watch(isDisplayed, displayed => {
    if (!displayed || !stale) return
    stale = false
    refreshDailyActivity()
})

// `detail.projectIds`: the projects of the batch's daily keys. Every daily
// change comes with its global key, so the global graph is concerned as soon as
// one project is listed. An event without `detail` is concerned.
function isConcerned(event) {
    const changed = event.detail?.projectIds
    if (!changed) return true
    if (!props.projectIds && props.projectId === ALL_PROJECTS_ID) return changed.length > 0
    const own = props.projectIds ?? [props.projectId]
    return changed.some(id => own.includes(id))
}

function onActivityUpdated(event) {
    if (isConcerned(event)) requestRead()
}

onMounted(() => {
    window.addEventListener('twicc:activity-updated', onActivityUpdated)
    window.addEventListener('twicc:statistics-stale', requestRead)
    requestRead()
})
onUnmounted(() => {
    window.removeEventListener('twicc:activity-updated', onActivityUpdated)
    window.removeEventListener('twicc:statistics-stale', requestRead)
})
// A hidden graph never changes project (the panel is keyed by project) and the
// provider filter is a user action on a displayed graph: both read directly.
watch(() => props.projectId, refreshDailyActivity)
watch(() => props.projectIds, requestRead)
watch(selectedProvider, refreshDailyActivity)

// Poll daily activity during startup so charts update as sessions are indexed
useStartupPolling(requestRead)
</script>

<template>
    <!-- Provider filter — drives every widget below (overviews + heatmaps/graphs).
         Always rendered (not gated on dailyActivity) so a provider with no data
         can still be switched back to "All providers". -->
    <StickyBand v-if="showProviderSelect" class="provider-filter">
        <wa-select
            class="provider-filter-select"
            size="small"
            :value.prop="selectedProvider"
            @change="onProviderChange"
        >
            <ProviderIcon
                v-if="selectedProvider !== 'all'"
                slot="start"
                :provider="selectedProvider"
            />
            <wa-option value="all" :label="$t('activity.providers.all')">{{ $t('activity.providers.all') }}</wa-option>
            <wa-option
                v-for="option in providerOptions"
                :key="option.value"
                :value="option.value"
                :label="option.label"
            >
                <ProviderIcon :provider="option.value" class="provider-option-icon" />
                {{ option.label }}
            </wa-option>
        </wa-select>
    </StickyBand>

    <ActivityDashboard :daily-activity="dailyActivity" :totals="activityTotals" mode="sessions" />
    <ActivityDashboard :daily-activity="dailyActivity" :totals="activityTotals" mode="messages" />

    <!-- Toggle switches -->
    <div v-if="dailyActivity.length > 0" class="view-toggles">
        <!-- Heatmap / Graph switch -->
        <div class="view-toggle">
            <span
                class="view-toggle-label"
                :class="{ active: !isSparkline }"
                @click="onHeatmapLabelClick"
            >{{ $t('activity.graph.heatmap') }}</span>
            <wa-switch
                ref="viewSwitchRef"
                size="small"
                :checked="isSparkline"
                @change="onViewModeChange"
            ><span class="view-toggle-label" :class="{ active: isSparkline }">{{ $t('activity.graph.graph') }}</span></wa-switch>
        </div>

        <!-- Separate / Combined switch (only visible in graph mode) -->
        <div v-if="isSparkline" class="view-toggle">
            <span
                class="view-toggle-label"
                :class="{ active: !isCombined }"
                @click="onSeparateLabelClick"
            >{{ $t('activity.graph.separate') }}</span>
            <wa-switch
                ref="combinedSwitchRef"
                size="small"
                :checked="isCombined"
                @change="onCombinedModeChange"
            ><span class="view-toggle-label" :class="{ active: isCombined }">{{ $t('activity.graph.combined') }}</span></wa-switch>
        </div>

        <!-- Granularity slider (only visible in graph mode) -->
        <div v-if="isSparkline" class="range-control">
            <span class="range-label">{{ granularityLabel }}</span>
            <wa-slider
                :min.prop="0"
                :max.prop="granularitySteps.length - 1"
                :step.prop="1"
                :value.prop="granularityStepIndex"
                @input="onGranularityChange"
                size="small"
                class="range-slider"
            ></wa-slider>
        </div>

        <!-- Time range slider (only visible in graph mode, disabled for month/quarter) -->
        <div v-if="isSparkline" class="range-control">
            <span class="range-label" :class="{ disabled: isRangeDisabled }">{{ rangeLabel }}</span>
            <wa-slider
                :min.prop="0"
                :max.prop="rangeSteps.length - 1"
                :step.prop="1"
                :value.prop="rangeStepIndex"
                :disabled="isRangeDisabled"
                @input="onRangeChange"
                size="small"
                class="range-slider"
            ></wa-slider>
        </div>
    </div>

    <!-- Heatmap view (default) -->
    <template v-if="viewMode === 'heatmap'">
        <ContributionGraph v-model:scroll-from-end="heatmapScrollFromEnd" :daily-activity="dailyActivity" mode="sessions" />
        <ContributionGraph v-model:scroll-from-end="heatmapScrollFromEnd" :daily-activity="dailyActivity" mode="messages" />
        <ContributionGraph v-if="showCosts" v-model:scroll-from-end="heatmapScrollFromEnd" :daily-activity="dailyActivity" mode="cost" />
    </template>

    <!-- Sparkline view -->
    <template v-else>
        <ContributionSparklines :daily-activity="dailyActivity" :combined="isCombined" :days="displayDays" :granularity="granularity" />
    </template>
</template>

<style scoped>
.provider-filter-select {
    min-width: 12rem;
}

.provider-option-icon {
    margin-right: 0.5em;
}

.view-toggles {
    display: flex;
    align-items: center;
    justify-content: center;
    flex-wrap: wrap;
    gap: var(--wa-space-xl);
    margin-top: var(--wa-space-l);
}

.view-toggle {
    display: flex;
    align-items: center;
    gap: var(--wa-space-s);
}

.view-toggle-label {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
    cursor: pointer;
    user-select: none;
    transition: color 0.2s;
}

.view-toggle-label.active {
    color: var(--wa-color-text-normal);
}

.range-control {
    display: flex;
    align-items: center;
    gap: var(--wa-space-s);
}

.range-label {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-normal);
    font-weight: 600;
    min-width: 5.5em;
    text-align: center;
}

.range-label.disabled {
    color: var(--wa-color-text-quiet);
}

.range-slider {
    width: 8rem;
}
</style>
