// The facts drawn by the statistics' insight cards (current streak, busiest weekday, record
// day). Pure functions over the daily activity rows
// ({ date: "YYYY-MM-DD", session_count, user_message_count, cost }); `today` is a local Date at
// midnight.
import { addDays, mondayIndex, toDateStr } from './activityPeriods.js'

/** A day counts as active when it has a session created or a message turn. */
export const isActiveDay = (entry) => (entry.session_count || 0) > 0 || (entry.user_message_count || 0) > 0

/** The active dates, as a Set of "YYYY-MM-DD" strings. */
export function activeDates(daily) {
    return new Set(daily.filter(isActiveDay).map((entry) => entry.date))
}

/**
 * The streaks: `current` (active days in a row up to today, or up to yesterday while today is
 * still inactive) with its `start` and `end` dates (null when 0), and the `best` run over the
 * last `days` days: `{ length, start, end }`.
 */
export function streaks(daily, today, days = 365) {
    const active = activeDates(daily)
    const isOn = (date) => active.has(toDateStr(date))

    let end = today
    if (!isOn(end)) end = addDays(today, -1)
    let current = 0
    let start = end
    while (isOn(start)) {
        current++
        start = addDays(start, -1)
    }

    let best = { length: 0, start: null, end: null }
    let run = 0
    for (let i = days - 1; i >= 0; i--) {
        const date = addDays(today, -i)
        if (isOn(date)) {
            run++
            if (run > best.length) best = { length: run, start: toDateStr(addDays(date, 1 - run)), end: toDateStr(date) }
        } else {
            run = 0
        }
    }

    return {
        current,
        start: current ? toDateStr(addDays(start, 1)) : null,
        end: current ? toDateStr(end) : null,
        best,
    }
}

/**
 * The streak calendar: the last `weeks` weeks, Monday first, the current week last. One cell per
 * day: `{ date, state, isToday, sessions, turns }`, state = 'streak' (in the current streak),
 * 'on' (another active day), 'off' or 'future' (the rest of the current week).
 */
export function streakCalendar(daily, today, streak, weeks = 5) {
    const byDate = new Map(daily.map((entry) => [entry.date, entry]))
    const todayStr = toDateStr(today)
    const first = addDays(today, -mondayIndex(today) - (weeks - 1) * 7)
    const cells = []
    for (let k = 0; k < weeks * 7; k++) {
        const date = toDateStr(addDays(first, k))
        if (date > todayStr) {
            cells.push({ date, state: 'future', isToday: false, sessions: 0, turns: 0 })
            continue
        }
        const entry = byDate.get(date)
        const inStreak = streak.current > 0 && date >= streak.start && date <= streak.end
        cells.push({
            date,
            state: inStreak ? 'streak' : entry && isActiveDay(entry) ? 'on' : 'off',
            isToday: date === todayStr,
            sessions: entry?.session_count || 0,
            turns: entry?.user_message_count || 0,
        })
    }
    return cells
}

/**
 * The average of a metric per weekday (Monday first) over the last `days` days: 364 days hold
 * each weekday exactly 52 times. `busiest`: the index of the highest average, null when all are 0.
 */
export function weekdayAverages(daily, today, metric = 'user_message_count', days = 364) {
    const from = toDateStr(addDays(today, 1 - days))
    const to = toDateStr(today)
    const sums = [0, 0, 0, 0, 0, 0, 0]
    for (const entry of daily) {
        if (entry.date >= from && entry.date <= to) {
            const [y, m, d] = entry.date.split('-').map(Number)
            sums[mondayIndex(new Date(y, m - 1, d))] += parseFloat(entry[metric]) || 0
        }
    }
    const counts = [0, 0, 0, 0, 0, 0, 0]
    for (let i = 0; i < days; i++) counts[mondayIndex(addDays(today, -i))]++
    const averages = sums.map((sum, i) => (counts[i] ? sum / counts[i] : 0))
    const max = Math.max(...averages)
    return { averages, busiest: max > 0 ? averages.indexOf(max) : null }
}

/**
 * The record day: the day with the highest value of a metric over the last `days` days (the most
 * recent one on a tie), or null when every day is at 0. `{ date, value, average, factor, window }`:
 * `average` is the mean over the active days (null without any), `factor` the record over that
 * mean, `window` the `span` days around the record, `{ date, value, isRecord }`: centered on it,
 * shifted back so that it never goes past today.
 */
export function recordDay(daily, today, metric = 'user_message_count', days = 365, span = 15) {
    const from = toDateStr(addDays(today, 1 - days))
    const to = toDateStr(today)
    const valueOf = (entry) => parseFloat(entry?.[metric]) || 0
    const inYear = daily.filter((entry) => entry.date >= from && entry.date <= to)

    let record = null
    for (const entry of inYear) {
        const value = valueOf(entry)
        if (value > 0 && (!record || value > record.value || (value === record.value && entry.date > record.date))) {
            record = { date: entry.date, value }
        }
    }
    if (!record) return null

    const active = inYear.filter(isActiveDay)
    const average = active.length ? active.reduce((sum, entry) => sum + valueOf(entry), 0) / active.length : null

    const byDate = new Map(daily.map((entry) => [entry.date, entry]))
    const [y, m, d] = record.date.split('-').map(Number)
    const recordDate = new Date(y, m - 1, d)
    const lastStart = addDays(today, 1 - span)
    let start = addDays(recordDate, -Math.floor(span / 2))
    if (start > lastStart) start = lastStart
    const window = []
    for (let k = 0; k < span; k++) {
        const date = toDateStr(addDays(start, k))
        window.push({ date, value: valueOf(byDate.get(date)), isRecord: date === record.date })
    }

    return { ...record, average, factor: average ? record.value / average : null, window }
}
