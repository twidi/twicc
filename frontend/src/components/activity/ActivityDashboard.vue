<script setup>
// ActivityDashboard.vue - The activity overview: a period selector (Daily, Weekly
// = rolling 7 days, Monthly = rolling 30 days, Total = all time), the sessions per
// provider of that period (ProviderSplit, also the provider filter, shown when more
// than one provider is registered) and one tile per metric of that period: sessions created, message turns,
// average turns per session, then (when the "show costs" setting is on) total cost, average cost
// per session and average cost per turn. Each tile shows the current value big,
// the previous period's value small (above it when the value went down, below it
// when it went up) and a trend tag, green or red depending on whether the change
// is good. Total has no comparison. The chosen period is kept on the device.
// The selector and the split are always shown, even without data: a provider turned
// off can always be turned on again.
// Pure presentation component: receives pre-fetched daily activity data via props.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useSettingsStore } from '../../stores/settings'
import AnimatedNumber from '../ui/AnimatedNumber.vue'
import AppTooltip from '../ui/AppTooltip.vue'
import CostDisplay from '../ui/CostDisplay.vue'
import SegmentedControl from '../ui/SegmentedControl.vue'
import { formatAvg } from '../../utils/countUp.js'
import { PERIOD_KEYS, periodWindows, sumWindow } from '../../utils/activityPeriods.js'
import { getProviderOptions } from '../../providers'
import ProviderSplit from './ProviderSplit.vue'

const { t, locale } = useI18n()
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
    /** The `providers` split of the API (sessions per provider, whatever the filter) */
    providers: {
        type: Object,
        default: () => ({}),
    },
    /** The provider filter: the providers whose activity is shown */
    selectedProviders: {
        type: Array,
        required: true,
    },
})

const emit = defineEmits(['update:selectedProviders'])


const showProviderSplit = getProviderOptions().length > 1

const PERIOD_STORAGE_KEY = 'twicc-activity-overview-period'

function readStoredPeriod() {
    try {
        const stored = localStorage.getItem(PERIOD_STORAGE_KEY)
        return PERIOD_KEYS.includes(stored) ? stored : 'weekly'
    } catch {
        return 'weekly'
    }
}

const period = ref(readStoredPeriod())
watch(period, (value) => {
    try {
        localStorage.setItem(PERIOD_STORAGE_KEY, value)
    } catch {
        // Storage unavailable (private mode, quota): the choice lasts for this page only.
    }
})

const periodOptions = computed(() => [
    { value: 'daily', label: t('activity.periods.daily'), title: `${t('activity.periods.daily')} (${t('activity.periods.currentDay')})` },
    { value: 'weekly', label: t('activity.periods.weekly'), title: `${t('activity.periods.weekly')} (${t('activity.periods.rollingWeek')})` },
    { value: 'monthly', label: t('activity.periods.monthly'), title: `${t('activity.periods.monthly')} (${t('activity.periods.rollingMonth')})` },
    { value: 'total', label: t('activity.periods.total'), title: `${t('activity.periods.total')} (${t('activity.periods.allTime')})` },
])

const isTotal = computed(() => period.value === 'total')

// What the comparison of the chosen period is made with ("vs yesterday"…).
const previousLabel = computed(() => ({
    daily: t('activity.periods.yesterday'),
    weekly: t('activity.periods.previousWeek'),
    monthly: t('activity.periods.previousMonth'),
}[period.value] ?? null))

/** The trend from prev to cur, or null when there is nothing to compare with. */
function computeTrend(cur, prev, upIsGood) {
    if (cur === null || prev === null || prev === 0) return null
    const pctChange = ((cur - prev) / prev) * 100
    const direction = pctChange >= 0 ? 'up' : 'down'
    return {
        value: new Intl.NumberFormat(locale.value, { style: 'percent', maximumFractionDigits: 0 }).format(Math.abs(pctChange) / 100),
        direction,
        variant: ((pctChange >= 0) === upIsGood) ? 'success' : 'danger',
    }
}

/** The six metrics of a set of totals (the averages are null without a divisor). */
function metricsOf({ userMessageCount, sessionCount, cost }) {
    return {
        sessions: sessionCount,
        turns: userMessageCount,
        turnsPerSession: sessionCount > 0 ? userMessageCount / sessionCount : null,
        cost,
        costPerSession: sessionCount > 0 ? cost / sessionCount : null,
        costPerTurn: userMessageCount > 0 ? cost / userMessageCount : null,
    }
}

// Current and previous metrics of the chosen period (previous: null for Total).
const values = computed(() => {
    if (isTotal.value) {
        const totals = props.totals || {}
        return {
            current: metricsOf({
                userMessageCount: totals.user_message_count || 0,
                sessionCount: totals.session_count || 0,
                cost: parseFloat(totals.cost) || 0,
            }),
            previous: null,
        }
    }
    const windows = periodWindows(period.value)
    return {
        current: metricsOf(sumWindow(props.dailyActivity, windows.start, windows.end)),
        previous: metricsOf(sumWindow(props.dailyActivity, windows.previousStart, windows.previousEnd)),
    }
})

// From this amount on, a cost shows whole dollars: the cents only clutter a large number.
const WHOLE_COST_FROM = 1000

// The tiles, in display order. `upIsGood`: whether a rise is good news (green).
const KPI_DEFS = [
    { key: 'sessions', label: 'activity.overview.sessionsCreated', format: 'integer', upIsGood: true, main: true },
    { key: 'turns', label: 'activity.overview.messageTurnsLabel', format: 'integer', upIsGood: true, main: true },
    { key: 'turnsPerSession', label: 'activity.overview.averageTurnsPerSession', format: 'average', upIsGood: true },
    { key: 'cost', label: 'activity.overview.totalCost', format: 'cost', upIsGood: false, cost: true },
    { key: 'costPerSession', label: 'activity.overview.averageCostPerSession', format: 'cost', upIsGood: false, cost: true },
    { key: 'costPerTurn', label: 'activity.overview.averageCostPerTurn', format: 'cost', upIsGood: false, cost: true },
]

const kpis = computed(() => {
    const { current, previous } = values.value
    return KPI_DEFS
        .filter((def) => !def.cost || showCosts.value)
        .map((def) => {
            const value = current[def.key]
            const prev = previous ? previous[def.key] : null
            return { ...def, value, prev, trend: previous ? computeTrend(value, prev, def.upIsGood) : null }
        })
})

/** The characters of a value as AnimatedNumber shows it at the end of its count (the dollar icon: one). */
function valueChars(kpi) {
    if (typeof kpi.value !== 'number') return 1
    if (kpi.format === 'average') return formatAvg(kpi.value).length
    if (kpi.format === 'cost') {
        const digits = Math.abs(kpi.value) >= WHOLE_COST_FROM ? 0 : 2
        return new Intl.NumberFormat(locale.value, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(kpi.value).length + 1
    }
    return new Intl.NumberFormat(locale.value, { maximumFractionDigits: 0 }).format(kpi.value).length
}

/**
 * The longest value of the tiles: every value takes the font size that fits it in its tile
 * (CSS `--value-chars`), the same in every tile, so the tiles all look alike.
 */
const valueCharsMax = computed(() => Math.max(1, ...kpis.value.map(valueChars)))

function formatPrevious(kpi) {
    return kpi.format === 'average'
        ? formatAvg(kpi.prev)
        : new Intl.NumberFormat(locale.value).format(kpi.prev)
}
</script>

<template>
    <div class="activity-dashboard">
        <div class="overview-periods">
            <SegmentedControl v-model="period" fit dense :options="periodOptions" :label="$t('activity.overview.period')" />
        </div>
        <ProviderSplit
            v-if="showProviderSplit"
            :providers="providers"
            :model-value="selectedProviders"
            @update:model-value="emit('update:selectedProviders', $event)"
            :period="period"
        />
        <div v-if="dailyActivity.length > 0" class="overview-grid" :class="`has-${kpis.length}`" :style="{ '--value-chars': valueCharsMax }">
            <wa-card v-for="kpi in kpis" :key="kpi.key" class="overview-kpi" :class="{ 'is-main': kpi.main }">
                <div class="kpi-body">
                    <span class="kpi-label" :title="$t(kpi.label)">{{ $t(kpi.label) }}</span>
                    <div class="kpi-value">
                        <!-- The previous value: above the current one when the value went down,
                             below it when it went up (CSS order). -->
                        <span class="kpi-stack" :class="kpi.trend ? `is-${kpi.trend.direction}` : 'is-flat'">
                            <AnimatedNumber :value="kpi.value" :format="kpi.format" :cost-whole-from="WHOLE_COST_FROM" class="stat-number" />
                            <template v-if="kpi.trend">
                                <CostDisplay v-if="kpi.format === 'cost'" :cost="kpi.prev" :icon="false" :whole="kpi.prev >= WHOLE_COST_FROM" class="prev-value" />
                                <span v-else class="prev-value">{{ formatPrevious(kpi) }}</span>
                            </template>
                        </span>
                        <wa-tag v-if="kpi.trend" :variant="kpi.trend.variant" pill size="small">
                            <wa-icon
                                :name="kpi.trend.direction === 'up' ? 'arrow-up' : 'arrow-down'"
                                :label="kpi.trend.direction === 'up' ? $t('activity.trend.up') : $t('activity.trend.down')"
                            ></wa-icon>
                            {{ kpi.trend.value }}
                        </wa-tag>
                        <template v-else-if="!isTotal">
                            <wa-tag :id="`na-${kpi.key}`" variant="neutral" pill size="small">{{ $t('activity.overview.notAvailable') }}</wa-tag>
                            <AppTooltip :for="`na-${kpi.key}`">{{ $t('activity.overview.noDataFor', { period: previousLabel }) }}</AppTooltip>
                        </template>
                    </div>
                </div>
            </wa-card>
        </div>
    </div>
</template>

<style scoped>
.activity-dashboard {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
    min-width: 0;
}

.overview-periods {
    display: flex;
    justify-content: center;
}

/* Explicit column counts (container queries below), so the tiles never end on a lone
   one: 6 tiles in 1, 2, 3 or 6 columns; 3 tiles (costs hidden) in 1 column, then 2 with
   the third tile on a full row, then 3. */
.overview-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: var(--wa-space-s);
}

.overview-kpi {
    --spacing: var(--wa-space-s);
    min-width: 0;
    &:hover {
        box-shadow: var(--depth-2);
    }
}

/* The two count tiles (sessions, message turns) stand out a little. */
.overview-kpi.is-main {
    border-color: color-mix(in oklab, var(--wa-color-brand-60) 35%, var(--wa-color-surface-border));
}

.kpi-body {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-2xs);
}

.kpi-label {
    /* One line in every tile: an ellipsis when it does not fit (the title has it in full). */
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    font-size: var(--wa-font-size-xs);
    font-weight: 600;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    color: var(--wa-color-text-quiet);
}

/* The value and its trend tag, always on one line: the value at the left, the tag at the right
   edge of the tile. The line is the `kpi-value` container of the value's font size (below). */
.kpi-value {
    --kpi-gap: var(--wa-space-2xs);
    /* The room of the trend tag ("↓ 100%") next to the value. */
    --kpi-tag-room: 4.75rem;
    container: kpi-value / inline-size;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--kpi-gap);
}
.kpi-value > wa-tag {
    flex: none;
}
/* A narrow line: a smaller tag leaves more room to the value. */
@container kpi-value (width < 10rem) {
    .kpi-value > wa-tag {
        font-size: var(--wa-font-size-2xs);
        padding-inline: 0.45em;
        gap: 0.25em;
    }
    .kpi-stack {
        --kpi-tag-room: 3.25rem;
    }
}

.kpi-stack {
    min-width: 0;
    display: inline-flex;
    flex-direction: column;
    align-items: center;
    line-height: 1.1;
}

.kpi-stack.is-down .prev-value {
    order: -1;
}

/* Without a trend (no previous value, the total period), no previous value line: half of its
   height above and below keeps the tile as tall as the others, the value centered. */
.kpi-stack.is-flat {
    padding-block: calc(var(--wa-font-size-xs) * 1.1 / 2);
}

.prev-value {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
}

/* The current value: big, bold, digits of equal width. Its size fits the longest value of the
   tiles (`--value-chars`, ~0.56em per character) in the line minus the tag, from `--kpi-value-size`
   down to a floor: the same in every tile. */
.kpi-stack .stat-number {
    --kpi-value-size: var(--wa-font-size-xl);
    font-size: clamp(var(--wa-font-size-xs),
        calc((100cqi - var(--kpi-tag-room) - var(--kpi-gap)) / (0.56 * var(--value-chars, 1))),
        var(--kpi-value-size));
    white-space: nowrap;
    font-weight: var(--wa-font-weight-bold);
    font-variant-numeric: tabular-nums;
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

/* `project-detail`: the container of the Stats tab's panel, and of the home's statistics
   module. */
@container project-detail (width >= 19rem) {
    .overview-grid.has-6,
    .overview-grid.has-3 {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .overview-grid.has-3 > :last-child {
        grid-column: 1 / -1;
    }
}
@container project-detail (width >= 32rem) {
    .overview-grid.has-6,
    .overview-grid.has-3 {
        grid-template-columns: repeat(3, minmax(0, 1fr));
    }
    .overview-grid.has-3 > :last-child {
        grid-column: auto;
    }
    .kpi-stack .stat-number {
        --kpi-value-size: var(--wa-font-size-2xl);
    }
}
@container project-detail (width >= 66rem) {
    .overview-grid.has-6 {
        grid-template-columns: repeat(6, minmax(0, 1fr));
    }
}
</style>
