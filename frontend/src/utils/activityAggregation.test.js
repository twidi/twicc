import { test } from 'node:test'
import assert from 'node:assert/strict'
import { padWeeklyActivity } from './activityAggregation.js'

const week = (date, count) => ({ date, user_message_count: count, session_count: count, cost: '0' })

test('padWeeklyActivity prepends zero weeks up to the wanted length', () => {
    const data = [week('2026-11-23', 4), week('2026-11-30', 2)]
    const padded = padWeeklyActivity(data, 5)
    assert.deepEqual(padded.map((entry) => entry.date), ['2026-11-02', '2026-11-09', '2026-11-16', '2026-11-23', '2026-11-30'])
    assert.deepEqual(padded.map((entry) => entry.user_message_count), [0, 0, 0, 4, 2])
    assert.equal(data.length, 2, 'the input is not changed')
})

test('padWeeklyActivity keeps an empty or long enough series as is', () => {
    const data = [week('2026-11-23', 4), week('2026-11-30', 2)]
    assert.equal(padWeeklyActivity(data, 2), data)
    assert.equal(padWeeklyActivity(data, 1), data)
    const empty = []
    assert.equal(padWeeklyActivity(empty, 10), empty)
})

test('padWeeklyActivity crosses a daylight saving change on whole Mondays', () => {
    const padded = padWeeklyActivity([week('2026-11-02', 1)], 3)
    assert.deepEqual(padded.map((entry) => entry.date), ['2026-10-19', '2026-10-26', '2026-11-02'])
})
