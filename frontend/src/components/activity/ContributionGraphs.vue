<script setup>
// ContributionGraphs.vue - The statistics of a scope (Stats tab, home statistics module):
// fetches the daily activity once and lays out its cards, top to bottom:
// - the overview (ActivityDashboard): period selector, sessions per provider (also the
//   provider filter of every card), KPI tiles;
// - the history (ActivityHistory): heatmap or graph;
// - the insights (ActivityInsights): busiest weekday, record day, streak; the first two on the
//   heatmap's metric.
// It owns the data reads (gating, events, startup polling), the provider filter and the
// heatmap's metric.

import { ref, watch, onMounted, onUnmounted } from 'vue'
import { createStatisticsRefresh } from '../../composables/statisticsRefresh.js'
import { apiFetch } from '../../utils/api'
import { ALL_PROJECTS_ID } from '../../stores/data'
import { getProviderOptions } from '../../providers'
import { useStartupPolling } from '../../composables/useStartupPolling'
import { isDocumentVisible } from '../../utils/statisticsReaders.js'
import ActivityDashboard from './ActivityDashboard.vue'
import ActivityHistory from './ActivityHistory.vue'
import ActivityInsights from './ActivityInsights.vue'
import { holdHomeModuleUntil } from '../../composables/useHomeModuleReady'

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
    /** Show the overview's period selector (false: the caller shows ActivityPeriodSelect itself). */
    showPeriodSelect: {
        type: Boolean,
        default: true,
    },
})

const dailyActivity = ref([])
const activityTotals = ref(null)
/** Sessions per provider, whatever the provider filter (the `providers` split of the API). */
const providerActivity = ref({})
/** The first read has ended (data or error). */
const firstReadDone = ref(false)

/**
 * Provider filter: the providers whose activity is summed in every card, each one by default
 * (then no filter is sent). Ephemeral: back to every provider each time the panel mounts. Set
 * through the provider split of the overview.
 */
const allProviders = () => getProviderOptions().map((option) => option.value)
const selectedProviders = ref(allProviders())

/** The heatmap's metric, also the one of the busiest weekday and record day cards. */
const heatmapMetric = ref('sessions')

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
        if (allProviders().some((provider) => !selectedProviders.value.includes(provider))) {
            params.push(`provider=${selectedProviders.value.map(encodeURIComponent).join(',')}`)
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
            const newProviders = data.providers || {}
            if (JSON.stringify(newProviders) !== JSON.stringify(providerActivity.value)) {
                providerActivity.value = newProviders
            }
        }
    } catch (error) {
        console.error('Failed to load daily activity:', error)
    } finally {
        firstReadDone.value = true
    }
}

// In a home module, the home shows it once the first read has ended: see useHomeModuleReady.
holdHomeModuleUntil(() => firstReadDone.value)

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
watch(selectedProviders, refreshDailyActivity)

// Poll daily activity during startup so charts update as sessions are indexed
useStartupPolling(requestRead)
</script>

<template>
    <div class="activity-stats">
        <ActivityDashboard
            v-model:selected-providers="selectedProviders"
            :daily-activity="dailyActivity"
            :totals="activityTotals"
            :providers="providerActivity"
            :show-period-select="showPeriodSelect"
        />
        <template v-if="dailyActivity.length > 0">
            <ActivityHistory v-model:metric="heatmapMetric" :daily-activity="dailyActivity" />
            <ActivityInsights :daily-activity="dailyActivity" :metric="heatmapMetric" />
        </template>
        <!-- The totals arrive with every read: without them, nothing is read yet. -->
        <wa-card v-else-if="activityTotals" class="activity-empty">{{ $t('activity.noData') }}</wa-card>
    </div>
</template>

<style scoped>
.activity-stats {
    box-sizing: border-box;
    width: 100%;
    max-width: 85rem;
    margin: var(--wa-space-l) auto;
    padding-inline: var(--wa-space-m);
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
}

.activity-empty {
    --spacing: var(--wa-space-l);
    text-align: center;
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}
</style>
