<script setup>
// HomeMenuStats.vue - The stats block at the bottom of the home project and
// workspace menus: the total sessions, message turns and cost (when costs are
// shown), the weekly activity of the last 52 weeks, the last activity,
// the worktrees, the running sessions, and for a workspace its most active
// project this week. Read from the store only: no request when the menu opens.
//
// Information only: the menu's own items hold the actions (the "View
// statistics" entry follows this block).
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useDataStore } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { SESSION_TIME_FORMAT } from '../../constants'
import { aggregateWeeklyActivity, padWeeklyActivity } from '../../utils/activityAggregation'
import { formatDate } from '../../utils/date'
import { topProjectOfWeek } from '../../utils/homeMenuStats'
import ActivitySparkline from '../activity/ActivitySparkline.vue'
import CostDisplay from '../ui/CostDisplay.vue'
import ProjectBadge from '../project/ProjectBadge.vue'

const props = defineProps({
    // Projects whose last activity and running sessions are shown (the project
    // and its worktrees, or the workspace's visible projects).
    projectIds: { type: Array, required: true },
    // Projects whose sessions, turns, cost and weekly activity are summed: the
    // whole history (a project's worktrees, a workspace's projects, archived
    // ones included).
    statsProjectIds: { type: Array, required: true },
    // A workspace's projects, each with the ids of its scope (itself and its
    // worktrees), to name the most active one this week. Null for a project.
    memberProjects: { type: Array, default: null },
    worktreeCount: { type: Number, default: 0 },
    // Unique suffix of the sparkline's SVG ids.
    idSuffix: { type: String, required: true },
})

const { t, n, locale } = useI18n()
const store = useDataStore()
const settingsStore = useSettingsStore()

const showCosts = computed(() => settingsStore.areCostsShown)

// The global series ends on the current week and spans the 52-week window: its
// last date is "this week", its length the width every series is padded to.
const globalSeries = computed(() => store.weeklyActivity._global || [])
const currentWeek = computed(() => globalSeries.value.at(-1)?.date ?? null)

const series = computed(() => aggregateWeeklyActivity(props.statsProjectIds, store.weeklyActivity))
const graphSeries = computed(() => padWeeklyActivity(series.value, globalSeries.value.length))

const sessionsCount = computed(() =>
    props.statsProjectIds.reduce((sum, id) => sum + (store.getProject(id)?.sessions_count || 0), 0)
)
const turnsCount = computed(() =>
    props.statsProjectIds.reduce((sum, id) => sum + (store.projectTotalTurns[id] || 0), 0)
)
const totalCost = computed(() =>
    props.statsProjectIds.reduce((sum, id) => sum + (store.getProject(id)?.total_cost || 0), 0)
)

const lastActivity = computed(() => Math.max(0, ...props.projectIds.map(id => store.getProjectActivity(id) || 0)) || null)

// As the state indicators: the running sessions of the projects and their worktrees.
const runningCount = computed(() => {
    const scope = new Set(props.projectIds.flatMap(id => store.getProjectIndicatorScopeIds(id)))
    return store.getProjectActivitySummary(scope).processCount
})

const topProject = computed(() => {
    if (!props.memberProjects) return null
    return topProjectOfWeek(
        props.memberProjects.map(({ id, ids }) => ({ id, series: aggregateWeeklyActivity(ids, store.weeklyActivity) })),
        currentWeek.value,
    )
})

const topShare = computed(() => topProject.value
    ? new Intl.NumberFormat(locale.value, { style: 'percent', maximumFractionDigits: 0 }).format(topProject.value.share)
    : '')

const graphStart = computed(() => {
    const date = graphSeries.value[0]?.date
    if (!date) return ''
    return new Intl.DateTimeFormat(locale.value, { month: 'short', year: 'numeric', timeZone: 'UTC' })
        .format(new Date(`${date}T00:00:00Z`))
})

const sessionTimeFormat = computed(() => settingsStore.getSessionTimeFormat)
const useRelativeTime = computed(() =>
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_SHORT ||
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_NARROW
)
const relativeTimeFormat = computed(() =>
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_SHORT ? 'short' : 'narrow'
)
const lastActivityTitle = computed(() => lastActivity.value ? t('project.activityAt', { date: formatDate(lastActivity.value) }) : null)
</script>

<template>
    <div class="home-menu-stats">
        <div class="home-menu-stats-figures">
            <div class="home-menu-stats-figure">
                <span class="home-menu-stats-value">{{ n(sessionsCount) }}</span>
                <span class="home-menu-stats-label">{{ $t('home.menuStats.sessions', sessionsCount) }}</span>
            </div>
            <div class="home-menu-stats-figure">
                <span class="home-menu-stats-value">{{ n(turnsCount) }}</span>
                <span class="home-menu-stats-label">{{ $t('home.menuStats.turns', turnsCount) }}</span>
            </div>
            <div v-if="showCosts" class="home-menu-stats-figure">
                <CostDisplay :cost="totalCost" whole class="home-menu-stats-value home-menu-stats-cost" />
                <span class="home-menu-stats-label">{{ $t('home.menuStats.totalCost') }}</span>
            </div>
        </div>

        <div v-if="graphSeries.length > 1" class="home-menu-stats-graph">
            <div class="home-menu-stats-sparkline" :title="$t('home.menuStats.graphTooltip')">
                <ActivitySparkline stretch :id-suffix="`menu-${idSuffix}`" :data="graphSeries" />
            </div>
            <div class="home-menu-stats-axis">
                <span>{{ graphStart }}</span>
                <span>{{ $t('home.menuStats.thisWeek') }}</span>
            </div>
        </div>

        <div v-if="topProject" class="home-menu-stats-top">
            <span>{{ $t('home.menuStats.mostActive') }}</span>
            <ProjectBadge :project-id="topProject.id" class="home-menu-stats-top-name" />
            <span>{{ topShare }}</span>
        </div>

        <div class="home-menu-stats-meta">
            <span v-if="lastActivity" :title="lastActivityTitle">
                <wa-icon name="clock" variant="regular" auto-width></wa-icon>
                <wa-relative-time v-if="useRelativeTime" :date.prop="new Date(lastActivity * 1000)" :format="relativeTimeFormat" numeric="always" sync></wa-relative-time>
                <template v-else>{{ formatDate(lastActivity) }}</template>
            </span>
            <span v-if="worktreeCount">
                <wa-icon name="code-branch" auto-width></wa-icon>
                {{ $t('home.menuStats.worktrees', { count: n(worktreeCount) }, worktreeCount) }}
            </span>
            <span v-if="runningCount">
                <wa-icon name="circle-play" variant="regular" auto-width></wa-icon>
                {{ $t('home.menuStats.running', { count: n(runningCount) }, runningCount) }}
            </span>
        </div>
    </div>
</template>

<style scoped>
.home-menu-stats {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
    width: 17rem;
    max-width: 100%;
    padding: var(--wa-space-xs) var(--wa-space-m) var(--wa-space-s);
    cursor: default;
}

.home-menu-stats-figures {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(0, 1fr));
    gap: var(--wa-space-xs);
}

.home-menu-stats-figure {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-3xs);
    min-width: 0;
}

.home-menu-stats-value {
    font-size: var(--wa-font-size-l);
    font-weight: 700;
    line-height: 1.1;
    font-variant-numeric: tabular-nums;
}

.home-menu-stats-label {
    font-size: var(--wa-font-size-2xs);
    color: var(--wa-color-text-quiet);
}

.home-menu-stats-graph {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-3xs);
}

.home-menu-stats-sparkline {
    height: 3.5rem;
}

.home-menu-stats-axis {
    display: flex;
    justify-content: space-between;
    font-size: var(--wa-font-size-2xs);
    color: var(--wa-color-text-quiet);
}

.home-menu-stats-top {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-2xs) var(--wa-space-xs);
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
}

.home-menu-stats-top-name {
    color: var(--wa-color-text-normal);
    font-weight: 600;
}

.home-menu-stats-meta {
    display: flex;
    flex-wrap: wrap;
    gap: var(--wa-space-2xs) var(--wa-space-s);
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);

    span {
        display: inline-flex;
        align-items: center;
        gap: var(--wa-space-2xs);
    }
}
</style>
