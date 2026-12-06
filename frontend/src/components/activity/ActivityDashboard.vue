<script setup>
import { useI18n } from 'vue-i18n'

const { t, locale } = useI18n()

// ActivityDashboard.vue - KPI cards for daily/weekly/monthly periods + all-time total,
// with trend badges comparing to the previous period (except total which has no comparison).
// Supports two modes:
//   - 'messages': main metric = user message count, sub-metrics = total cost + cost per message
//   - 'sessions': main metric = session count, sub-metrics = avg messages/session + avg cost/session
// Cost-related sub-metrics are hidden when the "show costs" setting is disabled.
// Pure presentation component: receives pre-fetched daily activity data via props.

import { computed } from 'vue'
import { useSettingsStore } from '../../stores/settings'
import AnimatedNumber from '../ui/AnimatedNumber.vue'
import AppTooltip from '../ui/AppTooltip.vue'
import CostDisplay from '../ui/CostDisplay.vue'
import { formatAvg } from '../../utils/countUp.js'

const settingsStore = useSettingsStore()
const showCosts = computed(() => settingsStore.areCostsShown)

const props = defineProps({
    /** Daily activity data: array of { date: "YYYY-MM-DD", user_message_count: N, session_count: N, cost: "X.XX" } */
    dailyActivity: {
        type: Array,
        required: true,
    },
    /** All-time totals from API: { user_message_count: N, session_count: N, cost: "X.XX" } */
    totals: {
        type: Object,
        default: null,
    },
    /** Display mode: 'messages' or 'sessions' */
    mode: {
        type: String,
        default: 'messages',
        validator: v => ['messages', 'sessions'].includes(v),
    },
})

const isSessionsMode = computed(() => props.mode === 'sessions')

/**
 * Aggregate daily activity data for a date range [startDate, endDate).
 * Returns { userMessageCount, sessionCount, cost } totals.
 */
function aggregatePeriod(data, startDate, endDate) {
    let userMessageCount = 0
    let sessionCount = 0
    let cost = 0
    for (const d of data) {
        if (d.date >= startDate && d.date < endDate) {
            userMessageCount += d.user_message_count || 0
            sessionCount += d.session_count || 0
            cost += parseFloat(d.cost) || 0
        }
    }
    return { userMessageCount, sessionCount, cost }
}

/**
 * Format a date as YYYY-MM-DD string in local timezone (for comparison with API data).
 */
function toDateStr(date) {
    const y = date.getFullYear()
    const m = String(date.getMonth() + 1).padStart(2, '0')
    const d = String(date.getDate()).padStart(2, '0')
    return `${y}-${m}-${d}`
}

/**
 * Get a date offset by N days from the given date.
 */
function addDays(date, days) {
    const d = new Date(date)
    d.setDate(d.getDate() + days)
    return d
}

/**
 * Compute a trend badge object from current and previous values.
 * @param {number|null} cur - Current period value
 * @param {number|null} prev - Previous period value
 * @param {boolean} upIsGood - If true, increase = success; if false, increase = danger
 * @returns {object|null} { value, direction, variant } or null if N/A
 */
function computeTrend(cur, prev, upIsGood) {
    if (cur === null || prev === null || prev === 0) return null
    const pctChange = ((cur - prev) / prev) * 100
    const direction = pctChange >= 0 ? 'up' : 'down'
    const isPositive = pctChange >= 0
    return {
        value: new Intl.NumberFormat(locale.value, { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(Math.abs(pctChange) / 100),
        direction,
        variant: (isPositive === upIsGood) ? 'success' : 'danger',
    }
}

const periodDefs = computed(() => [
    {
        key: 'daily',
        label: t('activity.periods.daily'),
        sublabel: t('activity.periods.currentDay'),
        icon: 'calendar-day',
        previousLabel: t('activity.periods.yesterday'),
        offsetCurrent: 0,
        offsetPrevious: -1,
        days: 1,
    },
    {
        key: 'weekly',
        label: t('activity.periods.weekly'),
        sublabel: t('activity.periods.rollingWeek'),
        icon: 'calendar-week',
        previousLabel: t('activity.periods.previousWeek'),
        offsetCurrent: -6,
        offsetPrevious: -13,
        days: 7,
    },
    {
        key: 'monthly',
        label: t('activity.periods.monthly'),
        sublabel: t('activity.periods.rollingMonth'),
        icon: 'calendar-days',
        previousLabel: t('activity.periods.previousMonth'),
        offsetCurrent: -29,
        offsetPrevious: -59,
        days: 30,
    },
])

const periods = computed(() => {
    const data = props.dailyActivity
    if (!data.length) return []

    const today = new Date()
    today.setHours(0, 0, 0, 0)
    const tomorrow = addDays(today, 1)

    const rollingPeriods = periodDefs.value.map(({ key, label, sublabel, icon, previousLabel, offsetCurrent, offsetPrevious, days }) => {
        const currentStart = addDays(today, offsetCurrent)
        const previousStart = addDays(today, offsetPrevious)
        const previousEnd = addDays(previousStart, days)

        const cur = aggregatePeriod(data, toDateStr(currentStart), toDateStr(tomorrow))
        const prev = aggregatePeriod(data, toDateStr(previousStart), toDateStr(previousEnd))

        // Main metric
        const mainValue = isSessionsMode.value ? cur.sessionCount : cur.userMessageCount
        const prevMainValue = isSessionsMode.value ? prev.sessionCount : prev.userMessageCount
        const mainTrend = computeTrend(mainValue, prevMainValue, true)

        // Sub metric 1
        let sub1Value, prevSub1Value, sub1Trend
        if (isSessionsMode.value) {
            // avg messages per session
            sub1Value = cur.sessionCount > 0 ? cur.userMessageCount / cur.sessionCount : null
            prevSub1Value = prev.sessionCount > 0 ? prev.userMessageCount / prev.sessionCount : null
            sub1Trend = computeTrend(sub1Value, prevSub1Value, true)
        } else {
            // total cost
            sub1Value = cur.cost
            prevSub1Value = prev.cost
            sub1Trend = computeTrend(sub1Value, prevSub1Value, false)
        }

        // Sub metric 2
        let sub2Value, prevSub2Value, sub2Trend
        if (isSessionsMode.value) {
            // avg cost per session
            sub2Value = cur.sessionCount > 0 ? cur.cost / cur.sessionCount : null
            prevSub2Value = prev.sessionCount > 0 ? prev.cost / prev.sessionCount : null
        } else {
            // cost per message
            sub2Value = cur.userMessageCount > 0 ? cur.cost / cur.userMessageCount : null
            prevSub2Value = prev.userMessageCount > 0 ? prev.cost / prev.userMessageCount : null
        }
        sub2Trend = computeTrend(sub2Value, prevSub2Value, false)

        return {
            key, label, sublabel, icon, previousLabel,
            mainValue, prevMainValue, mainTrend,
            sub1Value, prevSub1Value, sub1Trend,
            sub2Value, prevSub2Value, sub2Trend,
        }
    })

    // All-time total column (no trend, no previous value)
    if (props.totals) {
        const totals = props.totals
        const userMessageCount = totals.user_message_count || 0
        const sessionCount = totals.session_count || 0
        const cost = parseFloat(totals.cost) || 0

        const mainValue = isSessionsMode.value ? sessionCount : userMessageCount

        let sub1Value
        if (isSessionsMode.value) {
            sub1Value = sessionCount > 0 ? userMessageCount / sessionCount : null
        } else {
            sub1Value = cost
        }

        let sub2Value
        if (isSessionsMode.value) {
            sub2Value = sessionCount > 0 ? cost / sessionCount : null
        } else {
            sub2Value = userMessageCount > 0 ? cost / userMessageCount : null
        }

        rollingPeriods.push({
            key: 'total',
            label: t('activity.periods.total'),
            sublabel: t('activity.periods.allTime'),
            icon: 'calendar',
            isTotal: true,
            mainValue,
            sub1Value,
            sub2Value,
        })
    }

    return rollingPeriods
})
</script>

<template>
    <div v-if="periods.length > 0" class="activity-dashboard">
        <h3 class="dashboard-title">{{ isSessionsMode ? $t('activity.overview.sessions') : $t('activity.overview.messageTurns') }}</h3>
        <div class="dashboard-grid">
            <wa-card v-for="period in periods" :key="period.key">
                <div class="wa-flank wa-align-items-start">
                    <div class="wa-stack wa-gap-l">
                        <h3 class="wa-caption-m wa-cluster wa-gap-s">
                            <wa-icon :name="period.icon"></wa-icon>
                            <span class="wa-cluster wa-gap-s wa-stack-wrap">
                                {{ period.label }} <span v-if="period.sublabel" class="wa-caption-2xs period-sublabel">({{ period.sublabel }})</span>
                            </span>
                        </h3>

                        <!-- Main metric -->
                        <div class="wa-stack wa-gap-xs">
                            <div class="wa-cluster wa-gap-m">
                                <div class="wa-stack wa-gap-3xs wa-align-items-center">
                                    <span v-if="period.mainTrend && period.mainTrend.direction !== 'up'" class="wa-caption-xs prev-value">{{ new Intl.NumberFormat(locale).format(period.prevMainValue) }}</span>
                                    <AnimatedNumber :value="period.mainValue" format="integer" class="wa-heading-2xl stat-number" />
                                    <span v-if="period.mainTrend && period.mainTrend.direction === 'up'" class="wa-caption-xs prev-value">{{ new Intl.NumberFormat(locale).format(period.prevMainValue) }}</span>
                                </div>
                                <wa-tag
                                    v-if="period.mainTrend"
                                    :variant="period.mainTrend.variant" pill
                                >
                                    <wa-icon
                                        :name="period.mainTrend.direction === 'up' ? 'arrow-up' : 'arrow-down'"
                                        :label="period.mainTrend.direction === 'up' ? $t('activity.trend.up') : $t('activity.trend.down')"
                                    ></wa-icon>
                                    {{ period.mainTrend.value }}
                                </wa-tag>
                                <template v-if="!period.isTotal">
                                    <wa-tag v-if="!period.mainTrend" :id="`na-main-${mode}-${period.key}`" variant="neutral" pill>{{ $t('activity.overview.notAvailable') }}</wa-tag>
                                    <AppTooltip v-if="!period.mainTrend" :for="`na-main-${mode}-${period.key}`">{{ $t('activity.overview.noDataFor', { period: period.previousLabel }) }}</AppTooltip>
                                </template>
                            </div>
                            <span class="wa-caption-s kpi-label">{{ isSessionsMode ? $t('activity.overview.sessionsCreated') : $t('activity.overview.messageTurnsLabel') }}</span>
                        </div>

                        <!-- Sub metric 1: total cost (messages mode) or avg turns/session (sessions mode) -->
                        <template v-if="isSessionsMode || showCosts">
                            <wa-divider></wa-divider>

                            <div class="wa-stack wa-gap-xs">
                                <div class="wa-cluster wa-gap-m sub-metric">
                                    <!-- Cost display for messages mode, plain number for sessions mode -->
                                    <div class="wa-stack wa-gap-2xs wa-align-items-center">
                                        <template v-if="isSessionsMode">
                                            <span v-if="period.sub1Trend && period.sub1Trend.direction !== 'up'" class="wa-caption-xs prev-value">{{ formatAvg(period.prevSub1Value) }}</span>
                                            <AnimatedNumber :value="period.sub1Value" format="average" class="wa-heading-l stat-number" />
                                            <span v-if="period.sub1Trend && period.sub1Trend.direction === 'up'" class="wa-caption-xs prev-value">{{ formatAvg(period.prevSub1Value) }}</span>
                                        </template>
                                        <template v-else>
                                            <CostDisplay v-if="period.sub1Trend && period.sub1Trend.direction !== 'up'" :cost="period.prevSub1Value" :icon="false" class="wa-caption-s prev-value" />
                                            <AnimatedNumber :value="period.sub1Value" format="cost" class="wa-heading-l stat-number" />
                                            <CostDisplay v-if="period.sub1Trend && period.sub1Trend.direction === 'up'" :cost="period.prevSub1Value" :icon="false" class="wa-caption-xs prev-value" />
                                        </template>
                                    </div>
                                    <wa-tag
                                        v-if="period.sub1Trend"
                                        :variant="period.sub1Trend.variant" pill
                                        size="small"
                                    >
                                        <wa-icon
                                            :name="period.sub1Trend.direction === 'up' ? 'arrow-up' : 'arrow-down'"
                                            :label="period.sub1Trend.direction === 'up' ? $t('activity.trend.up') : $t('activity.trend.down')"
                                        ></wa-icon>
                                        {{ period.sub1Trend.value }}
                                    </wa-tag>
                                    <template v-if="!period.isTotal">
                                        <wa-tag v-if="!period.sub1Trend" :id="`na-sub1-${mode}-${period.key}`" variant="neutral" pill size="small">{{ $t('activity.overview.notAvailable') }}</wa-tag>
                                        <AppTooltip v-if="!period.sub1Trend" :for="`na-sub1-${mode}-${period.key}`">{{ $t('activity.overview.noDataFor', { period: period.previousLabel }) }}</AppTooltip>
                                    </template>
                                </div>
                                <span class="wa-caption-xs kpi-label">{{ isSessionsMode ? $t('activity.overview.averageTurnsPerSession') : $t('activity.overview.totalCost') }}</span>
                            </div>
                        </template>

                        <!-- Sub metric 2: always cost-related (avg cost/session or avg cost/turn) -->
                        <template v-if="showCosts">
                            <wa-divider></wa-divider>

                            <div class="wa-stack wa-gap-xs">
                                <div class="wa-cluster wa-gap-m sub-metric">
                                    <div class="wa-stack wa-gap-2xs wa-align-items-center">
                                        <CostDisplay v-if="period.sub2Trend && period.sub2Trend.direction !== 'up'" :cost="period.prevSub2Value" :icon="false" class="wa-caption-xs prev-value" />
                                        <AnimatedNumber :value="period.sub2Value" format="cost" class="wa-heading-l stat-number" />
                                        <CostDisplay v-if="period.sub2Trend && period.sub2Trend.direction === 'up'" :cost="period.prevSub2Value" :icon="false" class="wa-caption-xs prev-value" />
                                    </div>
                                    <wa-tag
                                        v-if="period.sub2Trend"
                                        :variant="period.sub2Trend.variant" pill
                                        size="small"
                                    >
                                        <wa-icon
                                            :name="period.sub2Trend.direction === 'up' ? 'arrow-up' : 'arrow-down'"
                                            :label="period.sub2Trend.direction === 'up' ? $t('activity.trend.up') : $t('activity.trend.down')"
                                        ></wa-icon>
                                        {{ period.sub2Trend.value }}
                                    </wa-tag>
                                    <template v-if="!period.isTotal">
                                        <wa-tag v-if="!period.sub2Trend" :id="`na-sub2-${mode}-${period.key}`" variant="neutral" pill size="small">{{ $t('activity.overview.notAvailable') }}</wa-tag>
                                        <AppTooltip v-if="!period.sub2Trend" :for="`na-sub2-${mode}-${period.key}`">{{ $t('activity.overview.noDataFor', { period: period.previousLabel }) }}</AppTooltip>
                                    </template>
                                </div>
                                <span class="wa-caption-xs kpi-label">{{ isSessionsMode ? $t('activity.overview.averageCostPerSession') : $t('activity.overview.averageCostPerTurn') }}</span>
                            </div>
                        </template>
                    </div>
                </div>
            </wa-card>
        </div>
    </div>
</template>

<style scoped>
.activity-dashboard {
    padding-inline: var(--wa-space-m);
    display: flex;
    flex-direction: column;
    align-items: stretch;
    box-sizing: border-box;
    width: 100%;
    max-width: 85rem;
    margin-inline: auto;
}

.dashboard-title {
    margin-block: var(--wa-space-l);
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-l);
    text-align: center;
}

/* Explicit 1 / 2 / 4 columns (container queries below): the four periods never wrap as 3 + 1.
   Each column is at most 16rem wide, hence one max-width per column count. */
.dashboard-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: var(--wa-space-m);
    width: 100%;
    max-width: 16rem;
    margin-inline: auto;
}

h3 > span {
    row-gap: var(--wa-space-3xs);
}

wa-card {
    --spacing: var(--wa-space-m);
    /* Lifts to level 2 on hover (rests at level 1 through --wa-shadow-s). No translate:
       the cards are not clickable. */
    &:hover {
        box-shadow: var(--depth-2);
    }
}

.kpi-label {
    color: var(--wa-color-text-quiet);
}

.period-sublabel {
    color: var(--wa-color-text-quiet);
}

.prev-value {
    color: var(--wa-color-text-quiet);
}

/* Counted numbers: a vertical text gradient toward the accent (visual refresh step 7a). The
   dollar icon of CostDisplay paints with currentColor, which is transparent here. */
.stat-number {
    background: linear-gradient(180deg, var(--wa-color-text-normal),
        color-mix(in oklab, var(--wa-color-text-normal) 70%, var(--wa-color-brand-60)));
    background-clip: text;
    color: transparent;
}
.stat-number :deep(.cost-icon) {
    color: var(--wa-color-text-normal);
}

wa-tag {
    font-size: var(--wa-font-size-m);
}
.sub-metric wa-tag {
    font-size: var(--wa-font-size-s);
}

/* 24rem = 2 columns of 10rem + 1 gap + the 2 side paddings + 1rem for the panel's scrollbar
   and border. At 10rem the cards still fit: a trend tag wraps below its number. */
@container project-detail (width >= 24rem) {
    .dashboard-grid {
        grid-template-columns: repeat(2, minmax(0, 1fr));
        max-width: 33rem;
    }
}
/* 46rem = 4 columns of 10rem + 3 gaps + the 2 side paddings + 1rem (scrollbar, border). */
@container project-detail (width >= 46rem) {
    .dashboard-grid {
        grid-template-columns: repeat(4, minmax(0, 1fr));
        max-width: 67rem;
    }
}
/* 69rem: the 4 columns reach 16rem, so the cards get their full padding. */
@container project-detail (width >= 69rem) {
    wa-card {
        --spacing: var(--wa-space-l);
    }
}

</style>

<style>
/* The Web Awesome layout utilities this component uses (cluster, flank, stack), copied from
   @awesome.me/webawesome/dist/styles/utilities/layout.css, which the app no longer loads (see
   styles/webawesome-without-layout.css). Same layer and same specificity; the class-substring
   selectors (`[class*='wa-stack']`, also true for `wa-stack-wrap`) become the class names used
   here, and the rules for variants nothing uses (`:start`, `:end`, frame, grid, split) are left
   out. styles/webawesomeWithoutLayout.test.js pins both sides. */
@layer wa-utilities {
    :is(.wa-cluster, .wa-flank, .wa-stack, .wa-stack-wrap) > * {
        margin-block: 0;
        margin-inline: 0;
    }

    :where(.wa-cluster, .wa-flank, .wa-stack, .wa-stack-wrap) {
        gap: var(--wa-space-m);
    }

    .wa-cluster {
        display: flex;
    }

    :where(.wa-cluster) {
        align-items: center;
        justify-content: flex-start;
        flex-wrap: wrap;
    }

    .wa-flank {
        display: flex;

        --content-percentage: initial;
        --flank-size: initial;
    }

    .wa-flank:not(.wa-flank\:end) > :first-child {
        flex-basis: var(--flank-size, auto);
        flex-grow: 1;
    }
    .wa-flank:not(.wa-flank\:end) > :last-child {
        flex-basis: 0;
        flex-grow: 999;
        min-inline-size: var(--content-percentage, 50%);
    }

    :where(.wa-flank) {
        align-items: center;
        flex-wrap: wrap;
    }

    :is(.wa-stack, .wa-stack-wrap) {
        display: flex;
        flex-direction: column;
    }

    :where(.wa-stack, .wa-stack-wrap) {
        align-items: stretch;
        justify-content: flex-start;
    }
}
</style>
