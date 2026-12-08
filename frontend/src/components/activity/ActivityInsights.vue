<script setup>
// ActivityInsights.vue - Three insight cards under the history, always side by side:
// - Busiest weekday: the average of the metric per weekday over the last 52 weeks, the
//   busiest one highlighted. The bars go from the quietest weekday (a short bar) to the busiest
//   (a full one): averages close to each other still look different.
// - Record day: the day with the highest value of the metric of the last 365, how many times an
//   average active day it is (on the line of its value), and the bars of the 15 days around it
//   (the record highlighted).
// - Current streak: the active days in a row up to today, the best run of the year, and a
//   calendar of the last five weeks (Monday first): the streak in full color, the other
//   active days pale, today outlined, the rest of the week dashed.
// The metric of the first two cards (and their color) is the heatmap's one (`metric`): sessions,
// message turns or cost. A metric chip of the heatmap switches them too.
// Every calendar day and bar has the statistics tooltip (ActivityTooltip, as in the history), on
// hover or on a tap: a day's values, or a weekday's averages per day.
// A day is active with a session created or a message turn. Each card is its own `insight`
// container: below 12rem it shows short labels and smaller drawings.
// Pure presentation component: receives pre-fetched daily activity data via props.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useSettingsStore } from '../../stores/settings'
import { useAnchoredTooltip } from '../../composables/useAnchoredTooltip.js'
import { METRIC_COLORS, dayValues, formatTooltipDay, tooltipContent } from '../../utils/activityTooltip.js'
import ActivityTooltip from './ActivityTooltip.vue'
import { recordDay, streakCalendar, streaks, weekdayAverages } from '../../utils/activityInsights.js'
import { parseDateStr, startOfToday, toDateStr } from '../../utils/activityPeriods.js'
import { formatAvg } from '../../utils/countUp.js'

const { t, locale } = useI18n()
const settingsStore = useSettingsStore()

const props = defineProps({
    /** Daily activity data: array of { date, user_message_count, session_count, cost } */
    dailyActivity: { type: Array, required: true },
    /** The metric of the busiest weekday and record day cards: 'sessions', 'messages' or 'cost'. */
    metric: { type: String, default: 'sessions' },
})

/** The daily activity field of each metric. */
const METRIC_FIELDS = { sessions: 'session_count', messages: 'user_message_count', cost: 'cost' }
const field = computed(() => METRIC_FIELDS[props.metric] ?? METRIC_FIELDS.sessions)
const isCost = computed(() => props.metric === 'cost')
const metricColor = computed(() => METRIC_COLORS[props.metric] ?? METRIC_COLORS.sessions)

/** A cost: cents below $1,000 (as the overview's tiles). */
const formatCost = (value) => {
    const digits = value >= 1000 ? 0 : 2
    return new Intl.NumberFormat(locale.value, { style: 'currency', currency: 'USD', minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value)
}

// Read again with the data: a refresh after midnight moves every window to the new day.
const today = computed(() => {
    void props.dailyActivity
    return startOfToday()
})

const streak = computed(() => streaks(props.dailyActivity, today.value))
const calendar = computed(() => streakCalendar(props.dailyActivity, today.value, streak.value))
const weekdays = computed(() => weekdayAverages(props.dailyActivity, today.value, field.value))
const record = computed(() => recordDay(props.dailyActivity, today.value, field.value))

// Weekday names, Monday first (January 5, 2026 is a Monday).
const weekdayName = (index, weekday) => new Intl.DateTimeFormat(locale.value, { weekday }).format(new Date(2026, 0, 5 + index))
const weekdayInitials = computed(() => [0, 1, 2, 3, 4, 5, 6].map((i) => weekdayName(i, 'narrow')))

const busiest = computed(() => {
    const index = weekdays.value.busiest
    if (index === null) return null
    const mean = weekdays.value.averages[index]
    const average = isCost.value ? formatCost(mean) : formatAvg(mean)
    const longKey = { sessions: 'activity.insights.sessionsPerDay', messages: 'activity.insights.turnsPerDay' }[props.metric]
    return {
        long: weekdayName(index, 'long'),
        short: weekdayName(index, 'short'),
        noteLong: t(longKey ?? 'activity.insights.perDay', { value: average }),
        noteShort: t('activity.insights.perDay', { value: average }),
    }
})

const bars = computed(() => {
    const { averages, busiest: top } = weekdays.value
    const max = Math.max(...averages)
    const min = Math.min(...averages)
    // From 20% (the quietest weekday) to 100% (the busiest); all equal: all full (or flat at 0).
    const heightOf = (average) => {
        if (max <= 0) return 4
        if (max === min) return 100
        return 20 + ((average - min) / (max - min)) * 80
    }
    return averages.map((average, i) => ({
        index: i,
        initial: weekdayInitials.value[i],
        height: heightOf(average),
        isTop: i === top,
    }))
})

const formatDate = (date, options) => parseDateStr(date).toLocaleDateString(locale.value, options)

const recordInfo = computed(() => {
    const day = record.value
    if (!day) return null
    // A record day is active: the mean of the active days, so the factor, always exists.
    const factor = formatAvg(day.factor)
    let summary
    if (isCost.value) {
        summary = t('activity.insights.recordSummaryCost', { amount: formatCost(day.value), factor })
    } else {
        const value = Math.round(day.value)
        const key = props.metric === 'messages' ? 'activity.insights.recordSummaryTurns' : 'activity.insights.recordSummarySessions'
        summary = t(key, { count: new Intl.NumberFormat(locale.value).format(value), factor }, value)
    }
    return {
        date: formatDate(day.date, { month: 'short', day: 'numeric' }),
        summary,
    }
})

// The days around the record, scaled on it (a day at 0 keeps a thin stub).
const recordBars = computed(() => (record.value?.window ?? []).map((cell) => ({
    ...cell,
    height: cell.value > 0 ? Math.max((cell.value / record.value.value) * 100, 6) : 3,
})))

// The tooltip: each calendar day and bar carries `data-tip`, "day:YYYY-MM-DD" or "weekday:N"
// (Monday 0). A day shows its values, a weekday its averages per day over the 52 weeks.
const hostRef = ref(null)
const byDate = computed(() => new Map(props.dailyActivity.map((entry) => [entry.date, entry])))
const weekdayMeans = computed(() => ({
    sessions: weekdayAverages(props.dailyActivity, today.value, 'session_count').averages,
    messages: weekdayAverages(props.dailyActivity, today.value, 'user_message_count').averages,
    cost: weekdayAverages(props.dailyActivity, today.value, 'cost').averages,
}))

function tipOf(item) {
    const [kind, value] = item.dataset.tip.split(':')
    const showCosts = settingsStore.areCostsShown
    const metrics = showCosts ? ['sessions', 'messages', 'cost'] : ['sessions', 'messages']
    if (kind === 'weekday') {
        const means = weekdayMeans.value
        const index = Number(value)
        return tooltipContent({
            t, locale: locale.value, metrics, showCosts,
            values: { sessions: means.sessions[index], messages: means.messages[index], cost: means.cost[index] },
            caption: t('activity.insights.weekdayCaption', { day: weekdayName(index, 'long') }),
        })
    }
    const date = formatTooltipDay(locale.value, value)
    return tooltipContent({
        t, locale: locale.value, metrics, showCosts,
        values: dayValues(byDate.value.get(value)),
        caption: value === toDateStr(today.value) ? t('activity.insights.todayDate', { date }) : date,
    })
}

const { tooltip, listeners: tooltipListeners } = useAnchoredTooltip(hostRef, '[data-tip]', tipOf)
</script>

<template>
    <div ref="hostRef" class="activity-insights" v-on="tooltipListeners">
        <!-- Busiest weekday -->
        <wa-card class="insight-card" :style="{ '--metric-color': metricColor }">
            <div class="insight-body">
                <span class="insight-label">
                    <span class="is-long">{{ $t('activity.insights.busiestWeekday') }}</span>
                    <span class="is-short">{{ $t('activity.insights.busiestWeekdayShort') }}</span>
                </span>
                <div class="insight-main">
                    <span class="insight-value">
                        <template v-if="busiest">
                            <span class="is-long">{{ busiest.long }}</span>
                            <span class="is-short">{{ busiest.short }}</span>
                        </template>
                        <template v-else>–</template>
                    </span>
                    <span v-if="busiest" class="insight-note">
                        <span class="is-long">{{ busiest.noteLong }}</span>
                        <span class="is-short">{{ busiest.noteShort }}</span>
                    </span>
                    <span v-else class="insight-note">&nbsp;</span>
                </div>
                <div class="insight-drawing">
                    <div class="weekday-bars">
                        <div v-for="bar in bars" :key="bar.index" class="weekday-bar" :class="{ 'is-top': bar.isTop }" :data-tip="`weekday:${bar.index}`">
                            <small aria-hidden="true">{{ bar.initial }}</small>
                            <span class="weekday-track"><span class="weekday-fill" :style="{ height: `${bar.height}%` }"></span></span>
                        </div>
                    </div>
                </div>
            </div>
        </wa-card>

        <!-- Record day -->
        <wa-card class="insight-card" :style="{ '--metric-color': metricColor }">
            <div class="insight-body">
                <span class="insight-label">
                    <span class="is-long">{{ $t('activity.insights.recordDay') }}</span>
                    <span class="is-short">{{ $t('activity.insights.recordDayShort') }}</span>
                </span>
                <div class="insight-main">
                    <span class="insight-value">{{ recordInfo ? recordInfo.date : '–' }}</span>
                    <span v-if="!recordInfo" class="insight-note">&nbsp;</span>
                    <template v-else>
                        <span
                            class="insight-note record-summary"
                            :style="{ '--chars': recordInfo.summary.length }"
                        >{{ recordInfo.summary }}</span>
                    </template>
                </div>
                <div class="insight-drawing">
                    <div v-if="recordBars.length" class="record-bars">
                        <span
                            v-for="bar in recordBars"
                            :key="bar.date"
                            class="record-bar"
                            :class="{ 'is-record': bar.isRecord }"
                            :style="{ height: `${bar.height}%` }"
                            :data-tip="`day:${bar.date}`"
                        ></span>
                    </div>
                </div>
            </div>
        </wa-card>

        <!-- Current streak: its own color, none of the metrics' ones (it does not follow the metric) -->
        <wa-card class="insight-card" style="--metric-color: var(--sparkline-purple-gradient-color-3)">
            <div class="insight-body">
                <span class="insight-label">
                    <span class="is-long">{{ $t('activity.insights.streak') }}</span>
                    <span class="is-short">{{ $t('activity.insights.streakShort') }}</span>
                </span>
                <div class="insight-main">
                    <span class="insight-value">{{ streak.current }} <small>{{ $t('activity.insights.days', streak.current) }}</small></span>
                    <span class="insight-note">{{ $t('activity.insights.bestStreak', { count: streak.best.length }, streak.best.length) }}</span>
                </div>
                <div class="insight-drawing">
                    <div class="streak-calendar">
                        <span v-for="(initial, i) in weekdayInitials" :key="`h${i}`" class="calendar-head" aria-hidden="true">{{ initial }}</span>
                        <i
                            v-for="cell in calendar"
                            :key="cell.date"
                            :class="[`is-${cell.state}`, { 'is-today': cell.isToday }]"
                            :data-tip="cell.state === 'future' ? null : `day:${cell.date}`"
                        ></i>
                    </div>
                </div>
            </div>
        </wa-card>
        <ActivityTooltip v-if="tooltip" v-bind="tooltip.data" :style="tooltip.style" />
    </div>
</template>

<style scoped>
/* Always three columns: the cards shrink with the space, the gaps too. */
.activity-insights {
    position: relative; /* the tooltip's reference */
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: var(--wa-space-2xs);
}
@container project-detail (width >= 30rem) {
    .activity-insights {
        gap: var(--wa-space-s);
    }
}

.insight-card {
    --spacing: 0;
    container: insight / inline-size;
    min-width: 0;
}

/* The card's body fills the card (the grid row is as tall as the tallest card): with the
   drawings pushed down (margin-top: auto), they all stand on the same line. */
.insight-card::part(body) {
    flex: 1 1 auto;
}

.insight-body {
    box-sizing: border-box;
    height: 100%;
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-xs);
    --insight-pad: var(--wa-space-m);
    padding: var(--wa-space-s) var(--insight-pad);
}

.insight-label {
    font-size: var(--wa-font-size-xs);
    font-weight: 600;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    color: var(--wa-color-text-quiet);
}

.insight-main {
    display: flex;
    flex-direction: column;
    gap: 0.1rem;
}

.insight-value {
    font-size: var(--wa-font-size-2xl);
    font-weight: var(--wa-font-weight-bold);
    line-height: 1.1;
    font-variant-numeric: tabular-nums;
    small {
        line-height: 1; /* no taller line: the three cards keep one text height */
        font-size: var(--wa-font-size-s);
        font-weight: var(--wa-font-weight-normal);
        color: var(--wa-color-text-quiet);
    }
}

.insight-note {
    --note-size: var(--wa-font-size-xs);
    font-size: var(--note-size);
    /* From the note size, not the font size: a shrunk record summary keeps the line height. */
    line-height: calc(var(--note-size) * 1.5);
    color: var(--wa-color-text-quiet);
    /* One line, always: the drawings below start at the same height in the three cards. */
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

/* The record's turns and factor stay on one line, whatever the card width: the text shrinks to
   the room the card gives it (100cqi less the padding), for its number of characters (--chars,
   an average glyph of 0.6em, with a little margin), never above the other notes nor below 0.5rem. */
.record-summary {
    font-size: max(0.5rem, min(var(--note-size), calc((100cqi - 2 * var(--insight-pad)) / (0.6 * var(--chars)))));
}

/* The drawings share one height: each card has two lines of text above its drawing, and the
   drawing takes the rest of the card (the streak calendar, the tallest, sets the row height).
   The bars stretch to it, the calendar stands at its bottom. */
.insight-drawing {
    flex: 1 1 auto;
    padding-top: var(--wa-space-2xs);
    min-height: 5.2rem;
    display: flex;
    align-items: flex-end;
}

.is-short {
    display: none;
}

/* Streak calendar: seven columns, Monday first, the current week last. */
.streak-calendar {
    width: 100%;
    max-width: 6.6rem;
    display: grid;
    grid-template-columns: repeat(7, minmax(0, 1fr));
    gap: 3px;
    i {
        aspect-ratio: 1;
        border-radius: 24%;
        background: var(--sparkline-project-gradient-color-0);
    }
    i.is-on {
        background: color-mix(in oklab, var(--metric-color) 38%, transparent);
    }
    i.is-streak {
        background: var(--metric-color);
    }
    i.is-future {
        background: transparent;
        box-shadow: inset 0 0 0 1px color-mix(in oklab, var(--wa-color-text-normal) 14%, transparent);
    }
    i.is-today {
        outline: 1.5px solid var(--wa-color-text-normal);
        outline-offset: 1px;
    }
}

/* The day or bar under the tooltip. */
.streak-calendar i.is-tooltip-target {
    outline: 1.5px solid var(--wa-color-text-quiet);
    outline-offset: 1px;
}
.weekday-bar.is-tooltip-target .weekday-fill,
.record-bar.is-tooltip-target {
    box-shadow: 0 0 0 1.5px var(--wa-color-text-quiet);
}

.calendar-head {
    font-size: 0.6rem;
    line-height: 1.1;
    text-align: center;
    color: var(--wa-color-text-quiet);
}

/* Busiest weekday: seven bars, Monday first, their initials on top (as the streak calendar's):
   the bars stand on the bottom of the card, aligned with the other drawings. */
.weekday-bars {
    align-self: stretch;
    width: 100%;
    max-width: 11rem;
    display: flex;
    align-items: stretch;
    gap: 0.3rem;
}

.weekday-bar {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 0.2rem;
    small {
        font-size: 0.62rem;
        line-height: 1.1;
        text-align: center;
        color: var(--wa-color-text-quiet);
    }
}

.weekday-track {
    flex: 1;
    display: flex;
    align-items: flex-end;
}

.weekday-fill {
    width: 100%;
    border-radius: 3px 3px 1px 1px;
    background: color-mix(in oklab, var(--metric-color) 40%, transparent);
}

.weekday-bar.is-top .weekday-fill {
    background: var(--metric-color);
}

/* Record day: the days around the record, scaled on it, the record in full color. */
.record-bars {
    align-self: stretch;
    width: 100%;
    max-width: 11rem;
    display: flex;
    align-items: flex-end;
    gap: 2px;
}

.record-bar {
    flex: 1;
    min-width: 0;
    border-radius: 2px 2px 1px 1px;
    background: color-mix(in oklab, var(--metric-color) 35%, transparent);
}

.record-bar.is-record {
    background: var(--metric-color);
}

/* A narrow card: short labels, smaller numbers and drawings. */
@container insight (width < 12rem) {
    .insight-body {
        gap: var(--wa-space-2xs);
        --insight-pad: var(--wa-space-s);
        padding: var(--wa-space-xs) var(--insight-pad);
    }
    .insight-value {
        font-size: var(--wa-font-size-l);
        small {
            font-size: 0.66rem; /* "active days" stays on the line of its number */
        }
    }
    .is-long {
        display: none;
    }
    .is-short {
        display: inline;
    }
    .insight-label {
        font-size: 0.62rem;
        letter-spacing: 0.02em;
    }
    .insight-note {
        --note-size: 0.66rem;
    }
    .insight-drawing {
        min-height: 3.8rem;
    }
    .streak-calendar {
        gap: 2px;
    }
    .calendar-head {
        font-size: 0.5rem;
    }
    .weekday-bars {
        gap: 0.15rem;
        small {
            font-size: 0.52rem;
        }
    }
    .record-bars {
        gap: 1px;
    }
}
</style>
