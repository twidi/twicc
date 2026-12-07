// The content of the statistics' tooltips (the history graph and heatmap, the insight cards):
// one row per metric with its color, the averages, then a caption (a date, a weekday...). One
// content, one look everywhere (ActivityTooltip.vue). Pure: `t` and `locale` come from the caller.

/** The color of each metric, as drawn in the history (sessions blue, message turns green, cost red). */
export const METRIC_COLORS = {
    sessions: 'var(--sparkline-blue-gradient-color-3)',
    messages: 'var(--sparkline-project-gradient-color-3)',
    cost: 'var(--sparkline-red-gradient-color-3)',
}

/** The plural choice of a count that can be a mean (0.6 sessions, 1 session, 2.5 sessions). */
const choiceOf = (value) => (value === 1 ? 1 : value === 0 ? 0 : 2)

/** A metric value: "3 sessions", "12.5 message turns" (a mean), "$4.20", or "No cost". */
export function formatMetricValue(t, locale, key, value) {
    if (key === 'cost') {
        return value === 0 ? t('activity.graph.noCost') : new Intl.NumberFormat(locale, { style: 'currency', currency: 'USD' }).format(value)
    }
    const count = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(value)
    return t(key === 'sessions' ? 'activity.graph.sessionCount' : 'activity.graph.turnCount', { count }, choiceOf(value))
}

/** An average: one decimal, or a currency amount; a dash when it does not exist (a division by 0). */
export function formatAverage(locale, value, isCost) {
    if (value === null) return '–'
    if (isCost) return new Intl.NumberFormat(locale, { style: 'currency', currency: 'USD' }).format(value)
    return new Intl.NumberFormat(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(value)
}

/**
 * The tooltip content of a set of values `{ sessions, messages, cost }`: a row per metric of
 * `metrics` (in that order), the averages (turns per session; with the costs, cost per session
 * and per turn), and the `caption`.
 */
export function tooltipContent({ t, locale, values, metrics, showCosts, caption }) {
    const { sessions, messages, cost } = values
    const notes = [
        t('activity.graph.averageTurnsPerSession', { value: formatAverage(locale, sessions > 0 ? messages / sessions : null, false) }),
    ]
    if (showCosts) {
        notes.push(
            t('activity.graph.averageCostPerSession', { value: formatAverage(locale, sessions > 0 ? cost / sessions : null, true) }),
            t('activity.graph.averageCostPerTurn', { value: formatAverage(locale, messages > 0 ? cost / messages : null, true) }),
        )
    }
    return {
        rows: metrics.map((key) => ({ key, color: METRIC_COLORS[key], text: formatMetricValue(t, locale, key, values[key]) })),
        notes,
        caption,
    }
}

/** The caption of a day: "Wed, Nov 18, 2026" (from "YYYY-MM-DD"). */
export function formatTooltipDay(locale, dateStr) {
    const [y, m, d] = dateStr.split('-').map(Number)
    return new Date(y, m - 1, d).toLocaleDateString(locale, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })
}

/** The values of a daily activity row (missing: an inactive day), as `{ sessions, messages, cost }`. */
export function dayValues(entry) {
    return {
        sessions: entry?.session_count || 0,
        messages: entry?.user_message_count || 0,
        cost: parseFloat(entry?.cost) || 0,
    }
}
