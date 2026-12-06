<script setup>
import { useI18n } from 'vue-i18n'

const { t, locale } = useI18n()

// ContributionSparklines.vue - Three sparkline curves (sessions, messages, cost)
// rendered from daily activity data over 365 days, using the exact same SVG style
// as ActivitySparkline.vue. Each curve is independently scaled to its own max value,
// filling the full height of its graph area.
// Supports a "combined" mode that overlays all three curves in a single SVG
// with distinct colors (green for messages, blue for sessions, red for cost).

import { ref, computed, watch, useId, onBeforeUnmount } from 'vue'
import { useSettingsStore } from '../../stores/settings'
import { areaPoints } from '../../utils/sparklineArea.js'

const settingsStore = useSettingsStore()
const isTouchDevice = computed(() => settingsStore.isTouchDevice)
const showCosts = computed(() => settingsStore.areCostsShown)

const props = defineProps({
    /** Daily activity data: array of { date, user_message_count, session_count, cost } */
    dailyActivity: {
        type: Array,
        required: true,
    },
    /** Whether to display all three curves combined in a single SVG */
    combined: {
        type: Boolean,
        default: false,
    },
    /** Number of most recent days to display (default: 365 = full year) */
    days: {
        type: Number,
        default: 365,
    },
    /** Granularity: 'day' | 'week' | 'month' | 'quarter' */
    granularity: {
        type: String,
        default: 'day',
    },
})

const DAYS = 365
const SVG_HEIGHT = 150
const GRAPH_HEIGHT = 146
const VIEWBOX_HEIGHT = 150 // viewBox goes from 0 to VIEWBOX_HEIGHT, graph draws within 0..SVG_HEIGHT
const MIN_Y = 1.0

// Prefix of the Separate-mode gradient ids: unique per instance, so two cached project
// panels never share an id.
const uid = useId()

/**
 * Build a full 365-day array from sparse daily activity data.
 * Days with no data get 0 values. The array covers [today - 364 days, today].
 */
const dailyMap = computed(() => {
    const map = new Map()
    for (const d of props.dailyActivity) {
        map.set(d.date, d)
    }
    return map
})

const fullYearData = computed(() => {
    const today = new Date()
    today.setHours(0, 0, 0, 0)
    const result = []
    for (let i = DAYS - 1; i >= 0; i--) {
        const d = new Date(today)
        d.setDate(d.getDate() - i)
        const dateStr = toDateStr(d)
        const entry = dailyMap.value.get(dateStr)
        result.push({
            date: dateStr,
            sessions: entry ? entry.session_count || 0 : 0,
            messages: entry ? entry.user_message_count || 0 : 0,
            cost: entry ? (parseFloat(entry.cost) || 0) : 0,
        })
    }
    return result
})

function toDateStr(date) {
    const y = date.getFullYear()
    const m = String(date.getMonth() + 1).padStart(2, '0')
    const d = String(date.getDate()).padStart(2, '0')
    return `${y}-${m}-${d}`
}

// ── Aggregation helpers ─────────────────────────────────────────────

function parseDateStr(dateStr) {
    const [y, m, d] = dateStr.split('-').map(Number)
    return new Date(y, m - 1, d)
}

/** Return ISO week key "YYYY-Www" for a date (weeks start Monday). */
function getISOWeekKey(date) {
    const d = new Date(date)
    d.setDate(d.getDate() + 3 - ((d.getDay() + 6) % 7))
    const yearStart = new Date(d.getFullYear(), 0, 4)
    const weekNo = Math.ceil(((d - yearStart) / 86400000 + 1) / 7)
    return `${d.getFullYear()}-W${String(weekNo).padStart(2, '0')}`
}

/** Format a week range like "Jan 6–12, 2026" or "Dec 30–Jan 5, 2026" (cross-month). */
function formatWeekRange(startStr, endStr) {
    const start = parseDateStr(startStr)
    const end = parseDateStr(endStr)
    return new Intl.DateTimeFormat(locale.value, { month: 'short', day: 'numeric', year: 'numeric' }).formatRange(start, end)
}

/** Format a month key "YYYY-MM" as "January 2026". */
function formatMonthLabel(monthKey) {
    const [y, m] = monthKey.split('-').map(Number)
    const date = new Date(y, m - 1, 1)
    return date.toLocaleDateString(locale.value, { month: 'long', year: 'numeric' })
}

/**
 * Aggregate daily data by ISO week (Monday–Sunday).
 * Drops the first group if its first day is not a Monday (incomplete week at data start).
 */
function aggregateByWeek(days) {
    if (!days.length) return []
    const groups = []
    let currentGroup = null

    for (const d of days) {
        const date = parseDateStr(d.date)
        const weekKey = getISOWeekKey(date)

        if (!currentGroup || currentGroup.weekKey !== weekKey) {
            currentGroup = {
                weekKey,
                startDate: d.date,
                endDate: d.date,
                sessions: 0,
                messages: 0,
                cost: 0,
            }
            groups.push(currentGroup)
        }

        currentGroup.endDate = d.date
        currentGroup.sessions += d.sessions
        currentGroup.messages += d.messages
        currentGroup.cost += d.cost
    }

    // Drop first group if incomplete (doesn't start on Monday)
    if (groups.length > 0) {
        const firstDay = parseDateStr(groups[0].startDate)
        const dayOfWeek = firstDay.getDay() // 0=Sun, 1=Mon
        if (dayOfWeek !== 1) {
            groups.shift()
        }
    }

    return groups.map(g => ({
        sessions: g.sessions,
        messages: g.messages,
        cost: g.cost,
        dateLabel: formatWeekRange(g.startDate, g.endDate),
    }))
}

/**
 * Aggregate daily data by calendar month.
 * Drops the first group if its first day is not the 1st (incomplete month at data start).
 */
function aggregateByMonth(days) {
    if (!days.length) return []
    const groups = []
    let currentGroup = null

    for (const d of days) {
        const monthKey = d.date.substring(0, 7) // "YYYY-MM"

        if (!currentGroup || currentGroup.monthKey !== monthKey) {
            currentGroup = {
                monthKey,
                firstDayOfMonth: d.date,
                sessions: 0,
                messages: 0,
                cost: 0,
            }
            groups.push(currentGroup)
        }

        currentGroup.sessions += d.sessions
        currentGroup.messages += d.messages
        currentGroup.cost += d.cost
    }

    // Drop first group if incomplete (doesn't start on 1st)
    if (groups.length > 0) {
        const firstDate = parseDateStr(groups[0].firstDayOfMonth)
        if (firstDate.getDate() !== 1) {
            groups.shift()
        }
    }

    return groups.map(g => ({
        sessions: g.sessions,
        messages: g.messages,
        cost: g.cost,
        dateLabel: formatMonthLabel(g.monthKey),
    }))
}

/**
 * Aggregate daily data by quarter (Q1=Jan-Mar, Q2=Apr-Jun, Q3=Jul-Sep, Q4=Oct-Dec).
 * Drops the first group if its first day is not the 1st day of its quarter.
 */
function aggregateByQuarter(days) {
    if (!days.length) return []
    const groups = []
    let currentGroup = null

    for (const d of days) {
        const [y, m] = d.date.split('-').map(Number)
        const q = Math.ceil(m / 3)
        const qKey = `${y}-Q${q}`

        if (!currentGroup || currentGroup.qKey !== qKey) {
            currentGroup = {
                qKey,
                year: y,
                quarter: q,
                firstDayOfQuarter: d.date,
                sessions: 0,
                messages: 0,
                cost: 0,
            }
            groups.push(currentGroup)
        }

        currentGroup.sessions += d.sessions
        currentGroup.messages += d.messages
        currentGroup.cost += d.cost
    }

    // Drop first group if incomplete (doesn't start on 1st day of its quarter)
    if (groups.length > 0) {
        const g0 = groups[0]
        const quarterStartMonth = (g0.quarter - 1) * 3 + 1 // 1, 4, 7, or 10
        const firstDate = parseDateStr(g0.firstDayOfQuarter)
        if (firstDate.getMonth() + 1 !== quarterStartMonth || firstDate.getDate() !== 1) {
            groups.shift()
        }
    }

    return groups.map(g => ({
        sessions: g.sessions,
        messages: g.messages,
        cost: g.cost,
        dateLabel: t('activity.graph.quarterLabel', { quarter: g.quarter, year: g.year }),
    }))
}

// ── Displayed data: slice then aggregate ────────────────────────────

const slicedData = computed(() => {
    const data = fullYearData.value
    if (props.days >= DAYS) return data
    return data.slice(data.length - props.days)
})

const displayData = computed(() => {
    const data = slicedData.value
    switch (props.granularity) {
        case 'week': return aggregateByWeek(data)
        case 'month': return aggregateByMonth(data)
        case 'quarter': return aggregateByQuarter(data)
        default: return data.map(d => ({ ...d, dateLabel: formatTooltipDate(d.date) }))
    }
})

/** Label suffix that adapts to the selected granularity */
const granularityKey = computed(() => ['day', 'week', 'month', 'quarter'].includes(props.granularity) ? props.granularity : 'day')
const periodLabel = computed(() => t(`activity.graph.period.${granularityKey.value}`))

// SVG width is always based on 365 days to keep a consistent stroke thickness
// regardless of the displayed time range or granularity (avoids stroke scaling
// with preserveAspectRatio="none")
const svgWidth = computed(() => DAYS * 3 - 1)

/**
 * Build polyline points for a given data array with its max value.
 * Each curve fills the full graph height based on its own maximum.
 */
function buildPolylinePoints(values, maxValue, graphHeight) {
    if (!values.length) return ''
    const xStep = values.length > 1 ? svgWidth.value / (values.length - 1) : 0
    return values
        .map((count, i) => {
            const x = Math.round(i * xStep * 100) / 100
            const y = maxValue > 0
                ? MIN_Y + (count / maxValue) * (graphHeight - MIN_Y)
                : MIN_Y
            return `${x},${Math.round(y * 100) / 100}`
        })
        .join(' ')
}

// Extract arrays for each metric from the displayed window
const sessionsValues = computed(() => displayData.value.map(d => d.sessions))
const messagesValues = computed(() => displayData.value.map(d => d.messages))
const costValues = computed(() => displayData.value.map(d => d.cost))

// Max values for each metric (each graph is independently scaled)
const sessionsMax = computed(() => Math.max(...sessionsValues.value))
const messagesMax = computed(() => Math.max(...messagesValues.value))
const costMax = computed(() => Math.max(...costValues.value))

// Build polyline points for each metric
const sessionsPoints = computed(() => buildPolylinePoints(sessionsValues.value, sessionsMax.value, GRAPH_HEIGHT))
const messagesPoints = computed(() => buildPolylinePoints(messagesValues.value, messagesMax.value, GRAPH_HEIGHT))
const costPoints = computed(() => buildPolylinePoints(costValues.value, costMax.value, GRAPH_HEIGHT))

// All separate curves (one SVG per metric, each with its own color)
const allSeparateCurves = [
    {
        key: 'sessions',
        label: () => t(`activity.graph.sessions.${granularityKey.value}`),
        points: () => sessionsPoints.value,
        colorPrefix: 'blue',
    },
    {
        key: 'messages',
        label: () => t(`activity.graph.messages.${granularityKey.value}`),
        points: () => messagesPoints.value,
        colorPrefix: 'green',
    },
    {
        key: 'cost',
        label: () => t(`activity.graph.cost.${granularityKey.value}`),
        points: () => costPoints.value,
        colorPrefix: 'red',
        isCost: true,
    },
]

// All combined curves (all overlaid in one SVG, distinct colors)
const allCombinedCurves = [
    {
        key: 'sessions',
        label: () => t('activity.graph.legend.sessions'),
        points: () => sessionsPoints.value,
        colorPrefix: 'blue',
    },
    {
        key: 'messages',
        label: () => t('activity.graph.legend.turns'),
        points: () => messagesPoints.value,
        colorPrefix: 'green',
    },
    {
        key: 'cost',
        label: () => t('activity.graph.legend.cost'),
        points: () => costPoints.value,
        colorPrefix: 'red',
        isCost: true,
    },
]

// Filtered curves that exclude cost when showCosts is disabled.
// Each entry resolves the label/points getters into plain values for the template.
const separateCurves = computed(() =>
    allSeparateCurves
        .filter(c => !c.isCost || showCosts.value)
        .map(c => ({ ...c, label: c.label(), points: c.points() }))
)
const combinedCurves = computed(() =>
    allCombinedCurves
        .filter(c => !c.isCost || showCosts.value)
        .map(c => ({ ...c, label: c.label(), points: c.points() }))
)

/**
 * Return CSS variable names for gradient stops and stroke based on color prefix.
 * 'green' uses the default sparkline vars, 'blue' and 'red' use the new dedicated vars.
 */
function colorVars(prefix) {
    if (prefix === 'green') {
        return {
            g1: 'var(--sparkline-project-gradient-color-1)',
            g2: 'var(--sparkline-project-gradient-color-2)',
            g3: 'var(--sparkline-project-gradient-color-3)',
            g4: 'var(--sparkline-project-gradient-color-4)',
            stroke: 'var(--sparkline-project-stroke-color)',
        }
    }
    return {
        g1: `var(--sparkline-${prefix}-gradient-color-1)`,
        g2: `var(--sparkline-${prefix}-gradient-color-2)`,
        g3: `var(--sparkline-${prefix}-gradient-color-3)`,
        g4: `var(--sparkline-${prefix}-gradient-color-4)`,
        stroke: `var(--sparkline-${prefix}-stroke-color)`,
    }
}

// ── Tooltip hover state ──────────────────────────────────────────────

/** Index of the hovered data point in displayData, or null when not hovering */
const hoveredIndex = ref(null)

// Reset hover when the displayed data changes (e.g. range slider moves)
watch(displayData, () => { hoveredIndex.value = null })

/**
 * Hover the data point closest to a pointer X.
 * Works because points are evenly distributed and preserveAspectRatio="none"
 * linearly maps the SVG viewBox to the rendered CSS width.
 */
function inspectAt(svg, clientX) {
    const rect = svg.getBoundingClientRect()
    const ratio = (clientX - rect.left) / rect.width
    const count = displayData.value.length
    hoveredIndex.value = Math.max(0, Math.min(count - 1, Math.round(ratio * (count - 1))))
}

function onSvgMouseMove(event) {
    if (isTouchDevice.value) return
    inspectAt(event.currentTarget, event.clientX)
}

function onSvgMouseLeave() {
    // A touch device emits emulated mouse events: only the touch handlers drive it.
    if (isTouchDevice.value) return
    hoveredIndex.value = null
}

// Touch: same gesture as the usage history graphs (UsageGraphDialog.vue). Holding still for
// LONG_PRESS_MS starts the inspection, then the finger moves the cursor; releasing ends it.
// A drag before that scrolls the page (touch-action: pan-y on the SVG).
const LONG_PRESS_MS = 450
let longPressTimer = null
let isInspecting = false
let touchStartX = 0
let touchStartY = 0

function clearLongPress() {
    clearTimeout(longPressTimer)
    longPressTimer = null
}

function onSvgTouchStart(event) {
    if (event.touches.length !== 1) return
    const svg = event.currentTarget
    touchStartX = event.touches[0].clientX
    touchStartY = event.touches[0].clientY
    clearLongPress()
    longPressTimer = setTimeout(() => {
        longPressTimer = null
        isInspecting = true
        navigator.vibrate?.(10)
        inspectAt(svg, touchStartX)
    }, LONG_PRESS_MS)
}

function onSvgTouchMove(event) {
    if (event.touches.length !== 1) return
    const touch = event.touches[0]
    if (isInspecting) {
        event.preventDefault()
        inspectAt(event.currentTarget, touch.clientX)
    } else if (Math.abs(touch.clientX - touchStartX) >= 5 || Math.abs(touch.clientY - touchStartY) >= 5) {
        clearLongPress() // a real drag, not a long press
    }
}

function onSvgTouchEnd() {
    clearLongPress()
    if (isInspecting) {
        isInspecting = false
        hoveredIndex.value = null
    }
}

onBeforeUnmount(clearLongPress)

/** SVG x-coordinate for the vertical cursor line */
const cursorSvgX = computed(() => {
    if (hoveredIndex.value === null) return 0
    const count = displayData.value.length
    if (count <= 1) return 0
    return (hoveredIndex.value / (count - 1)) * svgWidth.value
})

/** Horizontal position of the tooltip as a percentage (0–100) */
const tooltipLeftPct = computed(() => {
    if (hoveredIndex.value === null) return 0
    const count = displayData.value.length
    if (count <= 1) return 0
    return (hoveredIndex.value / (count - 1)) * 100
})

/** The data entry at the hovered index */
const hoveredData = computed(() => {
    if (hoveredIndex.value === null) return null
    return displayData.value[hoveredIndex.value]
})

/**
 * Format a "YYYY-MM-DD" date string as "Jan 1, 2026".
 * Same convention as ContributionGraph.vue tooltipFormatter.
 */
function formatTooltipDate(dateStr) {
    const [y, m, d] = dateStr.split('-').map(Number)
    const date = new Date(y, m - 1, d)
    return date.toLocaleDateString(locale.value, { month: 'short', day: 'numeric', year: 'numeric' })
}

/** Format a metric value for display in the tooltip */
function formatMetricValue(key, value) {
    if (key === 'cost') {
        return value === 0 ? t('activity.graph.noCost') : new Intl.NumberFormat(locale.value, { style: 'currency', currency: 'USD' }).format(value)
    }
    return t(key === 'sessions' ? 'activity.graph.sessionCount' : 'activity.graph.turnCount', { count: value }, value)
}

/**
 * Computed averages for the hovered data point.
 * - avgTurnsPerSession: messages / sessions
 * - avgCostPerSession: cost / sessions
 * - avgCostPerTurn: cost / messages
 */
const hoveredAverages = computed(() => {
    const d = hoveredData.value
    if (!d) return null
    const { sessions, messages, cost } = d
    return {
        avgTurnsPerSession: sessions > 0 ? messages / sessions : null,
        avgCostPerSession: sessions > 0 ? cost / sessions : null,
        avgCostPerTurn: messages > 0 ? cost / messages : null,
    }
})

function formatAverage(value, isCost) {
    if (value === null) return '–'
    if (isCost) return new Intl.NumberFormat(locale.value, { style: 'currency', currency: 'USD' }).format(value)
    return new Intl.NumberFormat(locale.value, { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(value)
}
</script>

<template>
    <div v-if="dailyActivity.length > 0" class="contribution-sparklines">

        <!-- Combined mode: single SVG with all three curves overlaid -->
        <template v-if="combined">
            <div class="sparkline-row">
                <h3 class="sparkline-title">{{ $t('activity.graph.activityForPeriod', { period: periodLabel }) }}</h3>
                <div class="sparkline-graph-wrapper">
                    <svg
                        :width="svgWidth"
                        aria-hidden="true"
                        :height="SVG_HEIGHT"
                        class="contribution-sparkline"
                        :viewBox="`0 0 ${svgWidth} ${VIEWBOX_HEIGHT}`"
                        preserveAspectRatio="none"
                        @mousemove="onSvgMouseMove"
                        @mouseleave="onSvgMouseLeave"
                        @touchstart="onSvgTouchStart"
                        @touchmove="onSvgTouchMove"
                        @touchend="onSvgTouchEnd"
                        @touchcancel="onSvgTouchEnd"
                        @contextmenu="isTouchDevice && $event.preventDefault()"
                    >
                        <g transform="translate(0, 2.0)">
                            <polyline
                                v-for="curve in combinedCurves"
                                :key="curve.key"
                                class="sparkline-line"
                                :style="{ '--curve-color': colorVars(curve.colorPrefix).stroke }"
                                :transform="`translate(0, ${GRAPH_HEIGHT}) scale(1,-1)`"
                                :points="curve.points"
                                fill="none"
                                :stroke="colorVars(curve.colorPrefix).stroke"
                                stroke-width="2"
                            ></polyline>
                        </g>

                        <!-- Vertical cursor line at hovered point -->
                        <line
                            v-if="hoveredIndex !== null"
                            :x1="cursorSvgX" :x2="cursorSvgX"
                            y1="0" :y2="VIEWBOX_HEIGHT"
                            class="sparkline-cursor-line"
                            stroke="var(--wa-color-text-quiet)"
                            stroke-width="1"
                            stroke-dasharray="4 3"
                            vector-effect="non-scaling-stroke"
                        />
                    </svg>

                    <!-- Hover tooltip (combined: shows all three metrics + averages) -->
                    <div
                        v-if="hoveredIndex !== null && hoveredData && hoveredAverages"
                        class="sparkline-tooltip glass-surface"
                        :style="{ left: `${tooltipLeftPct}%`, transform: `translateX(-${tooltipLeftPct}%)` }"
                    >
                        <div v-for="c in combinedCurves" :key="c.key" class="sparkline-tooltip-row">
                            <span class="sparkline-tooltip-swatch" :class="`sparkline-tooltip-swatch--${c.colorPrefix}`"></span>
                            <span>{{ formatMetricValue(c.key, hoveredData[c.key]) }}</span>
                        </div>
                        <div class="sparkline-tooltip-separator"></div>
                        <div class="sparkline-tooltip-avg">{{ $t('activity.graph.averageTurnsPerSession', { value: formatAverage(hoveredAverages.avgTurnsPerSession, false) }) }}</div>
                        <div v-if="showCosts" class="sparkline-tooltip-avg">{{ $t('activity.graph.averageCostPerSession', { value: formatAverage(hoveredAverages.avgCostPerSession, true) }) }}</div>
                        <div v-if="showCosts" class="sparkline-tooltip-avg">{{ $t('activity.graph.averageCostPerTurn', { value: formatAverage(hoveredAverages.avgCostPerTurn, true) }) }}</div>
                        <div class="sparkline-tooltip-date">{{ hoveredData.dateLabel }}</div>
                    </div>
                </div>

                <!-- Legend -->
                <div class="sparkline-legend">
                    <div v-for="curve in combinedCurves" :key="curve.key" class="sparkline-legend-item">
                        <span class="sparkline-legend-swatch" :class="`sparkline-legend-swatch--${curve.colorPrefix}`"></span>
                        <span class="sparkline-legend-text">{{ curve.label }}</span>
                    </div>
                </div>
            </div>
        </template>

        <!-- Separate mode: one SVG per metric (all green) -->
        <template v-else>
            <div v-for="curve in separateCurves" :key="curve.key" class="sparkline-row">
                <h3 class="sparkline-title">{{ curve.label }}</h3>
                <div class="sparkline-graph-wrapper">
                    <svg
                        :width="svgWidth"
                        aria-hidden="true"
                        :height="SVG_HEIGHT"
                        class="contribution-sparkline"
                        :viewBox="`0 0 ${svgWidth} ${VIEWBOX_HEIGHT}`"
                        preserveAspectRatio="none"
                        @mousemove="onSvgMouseMove"
                        @mouseleave="onSvgMouseLeave"
                        @touchstart="onSvgTouchStart"
                        @touchmove="onSvgTouchMove"
                        @touchend="onSvgTouchEnd"
                        @touchcancel="onSvgTouchEnd"
                        @contextmenu="isTouchDevice && $event.preventDefault()"
                    >
                        <!-- Area gradient: opaque at the peaks, transparent at the baseline -->
                        <defs>
                            <linearGradient :id="`${uid}-${curve.key}-area`" x1="0" x2="0" y1="1" y2="0">
                                <stop offset="0" :stop-color="colorVars(curve.colorPrefix).stroke" stop-opacity="0.35"></stop>
                                <stop offset="1" :stop-color="colorVars(curve.colorPrefix).stroke" stop-opacity="0"></stop>
                            </linearGradient>
                        </defs>
                        <g transform="translate(0, 2.0)">
                            <polygon
                                class="sparkline-area"
                                :transform="`translate(0, ${GRAPH_HEIGHT}) scale(1,-1)`"
                                :points="areaPoints(curve.points, MIN_Y)"
                                :fill="`url(#${uid}-${curve.key}-area)`"
                            ></polygon>
                            <polyline
                                class="sparkline-line"
                                :style="{ '--curve-color': colorVars(curve.colorPrefix).stroke }"
                                :transform="`translate(0, ${GRAPH_HEIGHT}) scale(1,-1)`"
                                :points="curve.points"
                                fill="none"
                                :stroke="colorVars(curve.colorPrefix).stroke"
                                stroke-width="2"
                            ></polyline>
                        </g>

                        <!-- Vertical cursor line at hovered point -->
                        <line
                            v-if="hoveredIndex !== null"
                            :x1="cursorSvgX" :x2="cursorSvgX"
                            y1="0" :y2="VIEWBOX_HEIGHT"
                            class="sparkline-cursor-line"
                            stroke="var(--wa-color-text-quiet)"
                            stroke-width="1"
                            stroke-dasharray="4 3"
                            vector-effect="non-scaling-stroke"
                        />
                    </svg>

                    <!-- Hover tooltip (separate: single metric + relevant averages) -->
                    <div
                        v-if="hoveredIndex !== null && hoveredData && hoveredAverages"
                        class="sparkline-tooltip glass-surface"
                        :style="{ left: `${tooltipLeftPct}%`, transform: `translateX(-${tooltipLeftPct}%)` }"
                    >
                        <div class="sparkline-tooltip-value">{{ formatMetricValue(curve.key, hoveredData[curve.key]) }}</div>
                        <div class="sparkline-tooltip-separator"></div>
                        <template v-if="curve.key === 'sessions'">
                            <div class="sparkline-tooltip-avg">{{ $t('activity.graph.averageTurnsPerSession', { value: formatAverage(hoveredAverages.avgTurnsPerSession, false) }) }}</div>
                            <div v-if="showCosts" class="sparkline-tooltip-avg">{{ $t('activity.graph.averageCostPerSession', { value: formatAverage(hoveredAverages.avgCostPerSession, true) }) }}</div>
                        </template>
                        <template v-else-if="curve.key === 'messages'">
                            <div class="sparkline-tooltip-avg">{{ $t('activity.graph.averageTurnsPerSession', { value: formatAverage(hoveredAverages.avgTurnsPerSession, false) }) }}</div>
                            <div v-if="showCosts" class="sparkline-tooltip-avg">{{ $t('activity.graph.averageCostPerTurn', { value: formatAverage(hoveredAverages.avgCostPerTurn, true) }) }}</div>
                        </template>
                        <template v-else-if="curve.key === 'cost'">
                            <div class="sparkline-tooltip-avg">{{ $t('activity.graph.averageCostPerSession', { value: formatAverage(hoveredAverages.avgCostPerSession, true) }) }}</div>
                            <div class="sparkline-tooltip-avg">{{ $t('activity.graph.averageCostPerTurn', { value: formatAverage(hoveredAverages.avgCostPerTurn, true) }) }}</div>
                        </template>
                        <div class="sparkline-tooltip-date">{{ hoveredData.dateLabel }}</div>
                    </div>
                </div>
            </div>
        </template>

    </div>
    <div v-else class="no-data">
        {{ $t('activity.noData') }}
    </div>
</template>

<style scoped>
.contribution-sparklines {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-l);
    padding-inline: var(--wa-space-m);
    max-width: 80rem;
    margin-inline: auto;
    width: 100%;
}

.sparkline-row {
    display: flex;
    flex-direction: column;
    align-items: center;
}

.sparkline-graph-wrapper {
    position: relative;
    width: 100%;
}

.sparkline-title {
    margin-block: var(--wa-space-l) var(--wa-space-s);
    padding-inline: var(--wa-space-m);
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-l);
}

/* Reveal, left to right (visual refresh step 7a, stats motion design §6.1): a wipe shows the
   line and its area together. Both keyframes are written (inset() does not interpolate with
   none); the -1rem insets and the visible overflow leave room for the line halo. */
.contribution-sparkline {
    display: block;
    width: 100%;
    height: 150px;
    overflow: visible;
    /* Long-press inspection: vertical scroll stays native, no iOS callout, no text selection. */
    touch-action: pan-y;
    -webkit-touch-callout: none;
    user-select: none;
    animation: sparkline-reveal 1100ms var(--motion-ease-out) backwards;
}
@keyframes sparkline-reveal {
    from { clip-path: inset(-1rem 100% -1rem -1rem); }
    to { clip-path: inset(-1rem -1rem -1rem -1rem); }
}

/* Reduced motion: a fade instead of the wipe. After the rule above (same specificity). */
:root.reduce-motion .contribution-sparkline {
    animation: sparkline-fade 300ms ease-in-out backwards;
}
@keyframes sparkline-fade { from { opacity: 0; } }

/* Gradient area under a Separate-mode curve */
.sparkline-area {
    stroke: none;
}

/* Soft halo of the curve's own color */
.sparkline-line {
    filter: drop-shadow(0 0 0.1875rem color-mix(in oklab, var(--curve-color) 60%, transparent));
}
/* "Reduce effects": no halo. */
:root.reduce-effects .sparkline-line {
    filter: none;
}

/* Legend */
.sparkline-legend {
    display: flex;
    justify-content: center;
    gap: var(--wa-space-l);
    margin-top: var(--wa-space-s);
}

.sparkline-legend-item {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
}

.sparkline-legend-swatch {
    display: inline-block;
    width: 12px;
    height: 3px;
    border-radius: 1px;
}

.sparkline-legend-swatch--green {
    background: var(--sparkline-project-gradient-color-3);
}

.sparkline-legend-swatch--blue {
    background: var(--sparkline-blue-gradient-color-3);
}

.sparkline-legend-swatch--red {
    background: var(--sparkline-red-gradient-color-3);
}

.sparkline-legend-text {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
}

/* Hover tooltip */
.sparkline-tooltip {
    position: absolute;
    bottom: 100%;
    margin-bottom: var(--wa-space-2xs);
    pointer-events: none;
    z-index: 10;
    border-radius: var(--wa-border-radius-m);
    padding: var(--wa-space-xs) var(--wa-space-s);
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-normal);
    white-space: nowrap;
}

.sparkline-tooltip-separator {
    border-top: 1px solid var(--wa-color-text-quiet);
    margin-block: var(--wa-space-3xs);
}

.sparkline-tooltip-avg {
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-s);
}

.sparkline-tooltip-date {
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-xs);
    margin-top: var(--wa-space-3xs);
}

.sparkline-tooltip-row {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
}

.sparkline-tooltip-swatch {
    display: inline-block;
    width: 8px;
    height: 8px;
    border-radius: 50%;
}

.sparkline-tooltip-swatch--green {
    background: var(--sparkline-project-gradient-color-3);
}

.sparkline-tooltip-swatch--blue {
    background: var(--sparkline-blue-gradient-color-3);
}

.sparkline-tooltip-swatch--red {
    background: var(--sparkline-red-gradient-color-3);
}

/* Vertical cursor line inside SVG */
.sparkline-cursor-line {
    pointer-events: none;
}

.no-data {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
    text-align: center;
    padding: var(--wa-space-m);
}
</style>
