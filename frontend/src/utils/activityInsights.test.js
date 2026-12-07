import { test } from 'node:test'
import assert from 'node:assert/strict'
import { isActiveDay, recordDay, streakCalendar, streaks, weekdayAverages } from './activityInsights.js'
import { addDays, toDateStr } from './activityPeriods.js'

const today = new Date(2026, 11, 9) // Wednesday, December 9, 2026
const day = (offset, sessions = 1, turns = 0) => ({
    date: toDateStr(addDays(today, offset)), session_count: sessions, user_message_count: turns, cost: '0',
})

test('a day is active with a session or a message turn', () => {
    assert.equal(isActiveDay({ session_count: 1, user_message_count: 0 }), true)
    assert.equal(isActiveDay({ session_count: 0, user_message_count: 4 }), true)
    assert.equal(isActiveDay({ session_count: 0, user_message_count: 0 }), false)
})

test('streaks: the current run ends today, the best run over the year', () => {
    const daily = [day(0), day(-1, 0, 3), day(-2), day(-4), day(-10), day(-11), day(-12), day(-13), day(-400)]
    const s = streaks(daily, today)
    assert.equal(s.current, 3)
    assert.equal(s.start, '2026-12-07')
    assert.equal(s.end, '2026-12-09')
    assert.deepEqual(s.best, { length: 4, start: '2026-11-26', end: '2026-11-29' })
})

test('streaks: an inactive today does not break the run that ends yesterday', () => {
    const s = streaks([day(-1), day(-2)], today)
    assert.equal(s.current, 2)
    assert.equal(s.end, '2026-12-08')
    assert.deepEqual(streaks([day(-2)], today), { current: 0, start: null, end: null, best: { length: 1, start: '2026-12-07', end: '2026-12-07' } })
})

test('streakCalendar: five weeks from Monday, the rest of this week in the future', () => {
    const daily = [day(0), day(-1), day(-5, 0, 0), day(-6), day(-30)]
    const cells = streakCalendar(daily, today, streaks(daily, today))
    assert.equal(cells.length, 35)
    assert.equal(cells[0].date, '2026-11-09', 'a Monday, four weeks before this one')
    const at = (offset) => cells.find((cell) => cell.date === toDateStr(addDays(today, offset)))
    assert.equal(at(0).state, 'streak')
    assert.equal(at(0).isToday, true)
    assert.equal(at(-1).state, 'streak')
    assert.equal(at(-5).state, 'off', 'a row without activity')
    assert.equal(at(-6).state, 'on')
    assert.equal(at(-2).state, 'off')
    assert.deepEqual(cells.slice(-4).map((cell) => cell.state), ['future', 'future', 'future', 'future'])
})

test('weekdayAverages: the mean per weekday over 52 weeks, Monday first', () => {
    // Two Wednesdays with 26 turns each, one Monday with 52 turns.
    const daily = [day(0, 0, 26), day(-7, 0, 26), day(-2, 1, 52), day(-400, 0, 999)]
    const { averages, busiest } = weekdayAverages(daily, today)
    assert.deepEqual(averages, [1, 0, 1, 0, 0, 0, 0])
    assert.equal(busiest, 0, 'the first of the ties')
    assert.equal(weekdayAverages([], today).busiest, null)
})

test('recordDay: the highest day of the year, its factor over an active day, the days around it', () => {
    // Active days: 40, 10, 10 and a session without turns (0): a mean of 15 turns.
    const daily = [day(-30, 1, 40), day(-20, 1, 10), day(-3, 1, 10), day(-5, 1, 0), day(-400, 0, 999)]
    const record = recordDay(daily, today)
    assert.equal(record.date, toDateStr(addDays(today, -30)))
    assert.equal(record.value, 40)
    assert.equal(record.average, 15)
    assert.equal(record.factor, 40 / 15)
    assert.equal(record.window.length, 15)
    assert.equal(record.window[7].isRecord, true, 'centered on the record')
    assert.equal(record.window.filter((cell) => cell.isRecord).length, 1)
    assert.equal(record.window[0].date, toDateStr(addDays(today, -37)))
})

test('recordDay: the most recent on a tie, a window that stops at today, null without any value', () => {
    const record = recordDay([day(-10, 1, 8), day(-2, 1, 8)], today)
    assert.equal(record.date, toDateStr(addDays(today, -2)))
    assert.equal(record.window.at(-1).date, toDateStr(today), 'shifted back to end today')
    assert.equal(record.window.at(-3).isRecord, true)
    assert.equal(recordDay([day(-1, 1, 0)], today), null)
    assert.equal(recordDay([], today), null)
})
