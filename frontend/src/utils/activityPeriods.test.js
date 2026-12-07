import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
    addDays, granularityFor, isValidHistory, mondayIndex, parseDateStr, periodWindows, rangeFor, sumWindow, toDateStr,
} from './activityPeriods.js'

const today = new Date(2026, 11, 7) // Monday, December 7, 2026

test('dates: local strings, calendar-day moves, Monday-first weekdays', () => {
    assert.equal(toDateStr(today), '2026-12-07')
    assert.equal(toDateStr(parseDateStr('2026-03-01')), '2026-03-01')
    assert.equal(toDateStr(addDays(new Date(2026, 2, 1), -1)), '2026-02-28')
    // Across a DST change (March 29, 2026 in Europe): still one calendar day per step.
    assert.equal(toDateStr(addDays(new Date(2026, 2, 28), 2)), '2026-03-30')
    assert.equal(mondayIndex(today), 0)
    assert.equal(mondayIndex(new Date(2026, 11, 6)), 6, 'Sunday is last')
})

test('periodWindows: rolling windows that end today, the previous ones right before', () => {
    assert.deepEqual(periodWindows('daily', today), {
        start: '2026-12-07', end: '2026-12-08', previousStart: '2026-12-06', previousEnd: '2026-12-07',
    })
    assert.deepEqual(periodWindows('weekly', today), {
        start: '2026-12-01', end: '2026-12-08', previousStart: '2026-11-24', previousEnd: '2026-12-01',
    })
    assert.deepEqual(periodWindows('monthly', today), {
        start: '2026-11-08', end: '2026-12-08', previousStart: '2026-10-09', previousEnd: '2026-11-08',
    })
    assert.equal(periodWindows('total', today), null)
})

test('sumWindow: start included, end excluded, cost strings parsed', () => {
    const daily = [
        { date: '2026-11-30', session_count: 9, user_message_count: 9, cost: '9' },
        { date: '2026-12-01', session_count: 2, user_message_count: 5, cost: '1.25' },
        { date: '2026-12-07', session_count: 1, user_message_count: 3, cost: '0.5' },
        { date: '2026-12-08', session_count: 9, user_message_count: 9, cost: '9' },
    ]
    assert.deepEqual(sumWindow(daily, '2026-12-01', '2026-12-08'), { userMessageCount: 8, sessionCount: 3, cost: 1.75 })
})

test('history ranges: a granularity change keeps or lengthens the range', () => {
    assert.equal(isValidHistory('day', 7), true)
    assert.equal(isValidHistory('week', 7), false)
    assert.equal(rangeFor('week', 7), 30)
    assert.equal(rangeFor('month', 91), 182)
    assert.equal(rangeFor('quarter', 30), 365)
    assert.equal(rangeFor('day', 91), 91)
})

test('history ranges: a range change keeps or refines the granularity', () => {
    assert.equal(granularityFor(365, 'quarter'), 'quarter')
    assert.equal(granularityFor(182, 'quarter'), 'month')
    assert.equal(granularityFor(91, 'month'), 'week')
    assert.equal(granularityFor(7, 'week'), 'day')
    assert.equal(granularityFor(30, 'day'), 'day')
})
