// Dates and time windows of the statistics (Stats tab, home statistics module). Every date is
// a local "YYYY-MM-DD" string, the format of the daily activity rows.

/** Local date as "YYYY-MM-DD". */
export function toDateStr(date) {
    const y = date.getFullYear()
    const m = String(date.getMonth() + 1).padStart(2, '0')
    const d = String(date.getDate()).padStart(2, '0')
    return `${y}-${m}-${d}`
}

/** A "YYYY-MM-DD" string as a local Date at midnight. */
export function parseDateStr(dateStr) {
    const [y, m, d] = dateStr.split('-').map(Number)
    return new Date(y, m - 1, d)
}

/** A copy of `date` moved by `days` days (calendar days: DST-safe). */
export function addDays(date, days) {
    const d = new Date(date)
    d.setDate(d.getDate() + days)
    return d
}

/** Today at local midnight. */
export function startOfToday(now = new Date()) {
    const today = new Date(now)
    today.setHours(0, 0, 0, 0)
    return today
}

/** The weekday index with Monday first: 0 = Monday … 6 = Sunday. */
export const mondayIndex = (date) => (date.getDay() + 6) % 7

// The overview periods. The rolling ones end today; their previous window has the same length
// and ends where the current one starts. Total is all time and has no previous window.
export const PERIOD_KEYS = ['daily', 'weekly', 'monthly', 'total']
export const ROLLING_DAYS = { daily: 1, weekly: 7, monthly: 30 }

/**
 * The windows of a period: `{ start, end, previousStart, previousEnd }`, "YYYY-MM-DD" strings,
 * starts included, ends excluded. Null for 'total'.
 */
export function periodWindows(period, today = startOfToday()) {
    const days = ROLLING_DAYS[period]
    if (!days) return null
    const end = addDays(today, 1)
    const start = addDays(today, 1 - days)
    return {
        start: toDateStr(start),
        end: toDateStr(end),
        previousStart: toDateStr(addDays(start, -days)),
        previousEnd: toDateStr(start),
    }
}

/** Sum the daily entries with start <= date < end. */
export function sumWindow(daily, start, end) {
    let userMessageCount = 0
    let sessionCount = 0
    let cost = 0
    for (const d of daily) {
        if (d.date >= start && d.date < end) {
            userMessageCount += d.user_message_count || 0
            sessionCount += d.session_count || 0
            cost += parseFloat(d.cost) || 0
        }
    }
    return { userMessageCount, sessionCount, cost }
}

// The history graph: a granularity (one point per day, week, month or quarter) and a range (the
// number of days shown, ending today). A granularity allows only the ranges where it gives enough
// points; ranges are in days.
export const GRANULARITIES = ['day', 'week', 'month', 'quarter']
export const HISTORY_RANGES = [7, 30, 91, 182, 365]
export const RANGES_BY_GRANULARITY = {
    day: [7, 30, 91, 182, 365],
    week: [30, 91, 182, 365],
    month: [182, 365],
    quarter: [365],
}

export const isValidHistory = (granularity, range) => RANGES_BY_GRANULARITY[granularity]?.includes(range) ?? false

/** After a granularity change: keep the range if allowed, else the closest longer one, else the longest. */
export function rangeFor(granularity, range) {
    const allowed = RANGES_BY_GRANULARITY[granularity]
    if (allowed.includes(range)) return range
    return allowed.find((r) => r >= range) ?? allowed.at(-1)
}

/** After a range change: keep the granularity if allowed, else the closest finer one that allows the range. */
export function granularityFor(range, granularity) {
    for (let i = GRANULARITIES.indexOf(granularity); i >= 0; i--) {
        if (isValidHistory(GRANULARITIES[i], range)) return GRANULARITIES[i]
    }
    return 'day'
}
