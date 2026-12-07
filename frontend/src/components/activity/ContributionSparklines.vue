<script setup>
import { useI18n } from 'vue-i18n'

const { t, locale } = useI18n()

// ContributionSparklines.vue - The history graph: the chosen metrics (sessions, message turns,
// cost) over the last year, one point per day, week, month or quarter. One metric: its curve
// with a gradient area. Several: their curves overlaid, each scaled to its own maximum over the
// year (the shapes compare, not the values). The range (`days`) is a zoom: the visible part of
// the year; the rest scrolls horizontally, as the heatmap (the latest days shown first). Under
// the graph, an axis with dates as dense as their length allows; on hover (or a long press), a
// tooltip with the values, the averages and the date.

import { ref, computed, watch, useId, onBeforeUnmount, nextTick } from 'vue'
import { useResizeObserver } from '@vueuse/core'
import { useSettingsStore } from '../../stores/settings'
import { areaPoints } from '../../utils/sparklineArea.js'
import { formatTooltipDay, tooltipContent } from '../../utils/activityTooltip.js'
import ActivityTooltip from './ActivityTooltip.vue'

const settingsStore = useSettingsStore()
const isTouchDevice = computed(() => settingsStore.isTouchDevice)
const showCosts = computed(() => settingsStore.areCostsShown)

const props = defineProps({
    /** Daily activity data: array of { date, user_message_count, session_count, cost } */
    dailyActivity: {
        type: Array,
        required: true,
    },
    /** The metrics drawn, in any order: 'sessions' | 'messages' | 'cost' */
    metrics: {
        type: Array,
        default: () => ['sessions'],
    },
    /** The zoom: the days visible at once (default: 365 = the full year, no scroll) */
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

/**
 * The scroll position, in days from the right end (0: the latest days visible). In days, not
 * pixels, so a zoom keeps the same right edge. A model: the parent keeps it across view changes.
 */
const scrollFromEnd = defineModel('scrollFromEnd', { type: Number, default: 0 })

const DAYS = 365
const SVG_HEIGHT = 150
const GRAPH_HEIGHT = 146
const VIEWBOX_HEIGHT = 150 // viewBox goes from 0 to VIEWBOX_HEIGHT, graph draws within 0..SVG_HEIGHT
const MIN_Y = 1.0

// Prefix of the area gradient id: unique per instance, so two cached project panels never
// share an id.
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

/** Format a "YYYY-MM-DD" date as "Jan 6" (axis ticks). */
function formatShortDate(dateStr) {
    return parseDateStr(dateStr).toLocaleDateString(locale.value, { month: 'short', day: 'numeric' })
}

/** Format a month key "YYYY-MM" as "Jan" (axis ticks). */
function formatShortMonth(monthKey) {
    const [y, m] = monthKey.split('-').map(Number)
    return new Date(y, m - 1, 1).toLocaleDateString(locale.value, { month: 'short' })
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
        tick: formatShortDate(g.startDate),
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
        tick: formatShortMonth(g.monthKey),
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
        tick: t('activity.graph.quarterTick', { quarter: g.quarter }),
    }))
}

// ── Displayed data: the whole year, aggregated ──────────────────────

const displayData = computed(() => {
    const data = fullYearData.value
    switch (props.granularity) {
        case 'week': return aggregateByWeek(data)
        case 'month': return aggregateByMonth(data)
        case 'quarter': return aggregateByQuarter(data)
        default: return data.map(d => ({ ...d, dateLabel: formatTooltipDate(d.date), tick: formatShortDate(d.date) }))
    }
})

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

// The curves, in a fixed order whatever the order of `metrics`. Cost only when costs are shown.
const CURVES = [
    { key: 'sessions', label: 'activity.graph.legend.sessions', colorPrefix: 'blue' },
    { key: 'messages', label: 'activity.graph.legend.turns', colorPrefix: 'green' },
    { key: 'cost', label: 'activity.graph.legend.cost', colorPrefix: 'red', isCost: true },
]

const curves = computed(() =>
    CURVES
        .filter(c => props.metrics.includes(c.key) && (!c.isCost || showCosts.value))
        .map(c => {
            const values = displayData.value.map(d => d[c.key])
            return { ...c, points: buildPolylinePoints(values, Math.max(...values), GRAPH_HEIGHT) }
        })
)

// The gradient area: under a lone curve only (overlaid areas would hide each other).
const areaCurves = computed(() => (curves.value.length === 1 ? curves.value : []))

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

/** The tooltip's left edge, in % of the visible graph (it stays in view when the year scrolls). */
const tooltipLeftPct = ref(0)

// Reset hover when the displayed data changes (e.g. a new granularity)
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
    const index = Math.max(0, Math.min(count - 1, Math.round(ratio * (count - 1))))
    hoveredIndex.value = index
    // The point's position in the visible part (the scroller's box), clamped to it.
    const view = scrollerRef.value?.getBoundingClientRect()
    if (!view?.width) return
    const x = rect.left + (count > 1 ? (index / (count - 1)) * rect.width : rect.width / 2) - view.left
    tooltipLeftPct.value = Math.max(0, Math.min(100, (x / view.width) * 100))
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
// A drag before that scrolls the page or the zoomed year (touch-action on the SVG).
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

/** The data entry at the hovered index */
const hoveredData = computed(() => {
    if (hoveredIndex.value === null) return null
    return displayData.value[hoveredIndex.value]
})

/**
 * A day's tooltip caption, as in the heatmap and the insight cards. A hoisted declaration: the
 * day points need it as soon as `displayData` is first read (its watcher, during the setup).
 */
function formatTooltipDate(dateStr) {
    return formatTooltipDay(locale.value, dateStr)
}

/** The tooltip of the hovered point: its values for the drawn curves, the averages, its date. */
const tooltipData = computed(() => {
    const data = hoveredData.value
    if (!data) return null
    return tooltipContent({
        t,
        locale: locale.value,
        values: data,
        metrics: curves.value.map((curve) => curve.key),
        showCosts: showCosts.value,
        caption: data.dateLabel,
    })
})

// ── Zoom and scroll ──────────────────────────────────────────────────

/** How many times the visible width the year takes (1: the full year, no scroll). */
const zoom = computed(() => Math.max(1, DAYS / props.days))

const scrollerRef = ref(null)
const wrapperRef = ref(null)
/** The width of the whole year's graph, in pixels. */
const wrapperWidth = ref(0)
useResizeObserver(wrapperRef, (entries) => {
    wrapperWidth.value = entries[0].contentRect.width
})

/** Largest scrollLeft; 0 when there is nothing to scroll (the full year, hidden, empty). */
const maxScroll = (el) => Math.max(el.scrollWidth - el.clientWidth, 0)

function applyScroll() {
    const el = scrollerRef.value
    if (!el || !maxScroll(el)) return
    const left = Math.max(maxScroll(el) - (scrollFromEnd.value / DAYS) * el.scrollWidth, 0)
    // The 1px tolerance absorbs fractional scroll positions.
    if (Math.abs(el.scrollLeft - left) > 1) el.scrollLeft = left
}

function onScroll() {
    hoveredIndex.value = null // its tooltip is anchored on a point that moved
    const el = scrollerRef.value
    if (!el || !maxScroll(el)) return
    const fromEnd = ((maxScroll(el) - el.scrollLeft) / el.scrollWidth) * DAYS
    if (Math.abs(fromEnd - scrollFromEnd.value) > 0.01) scrollFromEnd.value = fromEnd
}

// A zoom keeps the right edge (in days); the first render and a resize place it too.
watch(zoom, () => nextTick(applyScroll))
useResizeObserver(scrollerRef, applyScroll)

// ── Axis ─────────────────────────────────────────────────────────────

/** The axis labels' font (0.66rem) is about 10.5px: ~6.5px per character, and 1.25rem between two. */
const TICK_CHAR_PX = 6.5
const TICK_GAP_PX = 20

/**
 * Evenly spaced dates under the graph: as many as their length allows (one per point at most),
 * but no more than 7 per visible width.
 */
const ticks = computed(() => {
    const count = displayData.value.length
    if (!count || !wrapperWidth.value) return []
    const longest = Math.max(...displayData.value.map((d) => d.tick.length))
    const fitting = Math.floor(wrapperWidth.value / (longest * TICK_CHAR_PX + TICK_GAP_PX))
    const wanted = Math.max(2, Math.min(count, Math.round(7 * zoom.value), fitting))
    if (count === 1) return [{ index: 0, left: 50, align: 'middle', text: displayData.value[0].tick }]
    const out = []
    for (let j = 0; j < wanted; j++) {
        const index = Math.round((j * (count - 1)) / (wanted - 1))
        out.push({
            index,
            left: (index / (count - 1)) * 100,
            align: j === 0 ? 'start' : j === wanted - 1 ? 'end' : 'middle',
            text: displayData.value[index].tick,
        })
    }
    return out
})
</script>

<template>
    <div v-if="dailyActivity.length > 0" class="contribution-sparklines">
        <!-- The year scrolls inside; the tooltip stays outside, in the visible part. -->
        <div ref="scrollerRef" class="sparkline-scroll" @scroll.passive="onScroll">
            <div class="sparkline-content" :style="{ width: zoom > 1 ? `${zoom * 100}%` : '100%' }">
                <div ref="wrapperRef" class="sparkline-graph-wrapper">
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
                        <!-- Area gradient of a lone curve: opaque at the peaks, transparent at the baseline -->
                        <defs v-for="curve in areaCurves" :key="curve.key">
                            <linearGradient :id="`${uid}-${curve.key}-area`" x1="0" x2="0" y1="1" y2="0">
                                <stop offset="0" :stop-color="colorVars(curve.colorPrefix).stroke" stop-opacity="0.35"></stop>
                                <stop offset="1" :stop-color="colorVars(curve.colorPrefix).stroke" stop-opacity="0"></stop>
                            </linearGradient>
                        </defs>
                        <g transform="translate(0, 2.0)">
                            <polygon
                                v-for="curve in areaCurves"
                                :key="curve.key"
                                class="sparkline-area"
                                :transform="`translate(0, ${GRAPH_HEIGHT}) scale(1,-1)`"
                                :points="areaPoints(curve.points, MIN_Y)"
                                :fill="`url(#${uid}-${curve.key}-area)`"
                            ></polygon>
                            <polyline
                                v-for="curve in curves"
                                :key="curve.key"
                                class="sparkline-line"
                                :style="{ '--curve-color': colorVars(curve.colorPrefix).stroke }"
                                :transform="`translate(0, ${GRAPH_HEIGHT}) scale(1,-1)`"
                                :points="curve.points"
                                fill="none"
                                :stroke="colorVars(curve.colorPrefix).stroke"
                                stroke-width="1.5"
                                vector-effect="non-scaling-stroke"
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
                </div>

                <!-- Axis: a few dates, the first one left-aligned, the last one right-aligned -->
                <div class="sparkline-axis" aria-hidden="true">
                    <span
                        v-for="tick in ticks"
                        :key="tick.index"
                        class="sparkline-tick"
                        :class="`is-${tick.align}`"
                        :style="{ left: `${tick.left}%` }"
                    >{{ tick.text }}</span>
                </div>
            </div>
        </div>

        <!-- Hover tooltip: the values of the drawn metrics, the averages, the date -->
        <ActivityTooltip
            v-if="hoveredIndex !== null && tooltipData"
            v-bind="tooltipData"
            class="sparkline-tooltip"
            :style="{ left: `${tooltipLeftPct}%`, transform: `translateX(-${tooltipLeftPct}%)` }"
        />
    </div>
    <div v-else class="no-data">
        {{ $t('activity.noData') }}
    </div>
</template>

<style scoped>
/* The graph and its axis take the height ActivityHistory.vue gives (the heatmap's): the SVG
   stretches to what the axis (and a scrollbar) leave (preserveAspectRatio="none"). */
.contribution-sparklines {
    position: relative;
    width: 100%;
    height: var(--history-chart-height, 10rem);
    min-width: 0;
}

/* The visible part of the year: scrolls horizontally when zoomed in. */
.sparkline-scroll {
    width: 100%;
    height: 100%;
    overflow-x: auto;
    overflow-y: hidden;
}

/* The whole year (`zoom` times the visible width). The top padding leaves room for the halo of
   a peak, which the scroller would clip. */
.sparkline-content {
    box-sizing: border-box;
    height: 100%;
    padding-top: 0.25rem;
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-2xs);
}

.sparkline-graph-wrapper {
    position: relative;
    flex: 1 1 0;
    min-height: 0;
    width: 100%;
}

/* Reveal, left to right (visual refresh step 7a, stats motion design §6.1): a wipe shows the
   line and its area together. Both keyframes are written (inset() does not interpolate with
   none); the -1rem insets and the visible overflow leave room for the line halo. */
.contribution-sparkline {
    display: block;
    width: 100%;
    height: 100%;
    overflow: visible;
    /* Long-press inspection: scrolls stay native (the page, the zoomed year), no iOS callout, no
       text selection. */
    touch-action: pan-x pan-y;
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

/* Gradient area under a lone curve */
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

/* Axis */
.sparkline-axis {
    flex: none;
    position: relative;
    height: 1.1rem;
    border-top: 1px solid var(--wa-color-surface-border);
    padding-top: var(--wa-space-3xs);
}

.sparkline-tick {
    position: absolute;
    top: var(--wa-space-3xs);
    font-size: 0.66rem;
    color: var(--wa-color-text-quiet);
    white-space: nowrap;
    font-variant-numeric: tabular-nums;
}
.sparkline-tick.is-middle {
    transform: translateX(-50%);
}
.sparkline-tick.is-end {
    transform: translateX(-100%);
}

/* Hover tooltip (ActivityTooltip): above the graph. */
.sparkline-tooltip {
    bottom: 100%;
    margin-bottom: var(--wa-space-2xs);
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
