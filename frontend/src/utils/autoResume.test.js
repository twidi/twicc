import test from 'node:test'
import assert from 'node:assert/strict'
import { autoResumeMutesNotifications, autoResumeNotice, formatAutoResumeTime } from './autoResume.js'

const DUE = '2026-12-02T02:05:00+00:00'
const SAME_DAY_IN_UTC = Date.UTC(2026, 11, 2, 1, 0)

test('a due time on the same day shows the hour and minute only, in the given time zone', () => {
    assert.equal(formatAutoResumeTime(DUE, 'en-GB', { timeZone: 'UTC', now: SAME_DAY_IN_UTC }), '02:05')
    // 02:05 UTC is 11:05 in Tokyo, the same Tokyo day as 10:00 Tokyo.
    assert.equal(formatAutoResumeTime(DUE, 'en-GB', { timeZone: 'Asia/Tokyo', now: SAME_DAY_IN_UTC }), '11:05')
})

test('a due time on another day adds the weekday and the date', () => {
    const shown = formatAutoResumeTime(DUE, 'en-GB', { timeZone: 'UTC', now: Date.UTC(2026, 11, 1, 23, 0) })

    assert.match(shown, /Wed/)
    assert.match(shown, /2/)
    assert.match(shown, /Dec/)
    assert.match(shown, /02:05/)
})

test('the day is compared in the given time zone, not in UTC', () => {
    // 02:05 UTC on Dec 2 is still Dec 1 in New York (21:05), like 23:00 UTC on Dec 1 (18:00).
    const shown = formatAutoResumeTime(DUE, 'en-US', { timeZone: 'America/New_York', now: Date.UTC(2026, 11, 1, 23, 0) })

    assert.doesNotMatch(shown, /Tue|Dec/)
    assert.match(shown, /09:05/)
})

test('an invalid due time formats to null', () => {
    assert.equal(formatAutoResumeTime('not a date', 'en'), null)
    assert.equal(formatAutoResumeTime(null, 'en'), null)
})

test('the notice follows the phase', () => {
    const options = { timeZone: 'UTC', now: SAME_DAY_IN_UTC }

    assert.deepEqual(
        autoResumeNotice({ phase: 'scheduled', due_at: DUE, attempt: 2 }, 'en-GB', options),
        { key: 'session.autoResume.scheduled', params: { time: '02:05', attempt: 2 } },
    )
    assert.deepEqual(
        autoResumeNotice({ phase: 'in_flight', due_at: DUE, attempt: 2 }, 'en-GB', options),
        { key: 'session.autoResume.inFlight', params: {} },
    )
    assert.equal(autoResumeNotice(null, 'en-GB', options), null)
    assert.equal(autoResumeNotice({ phase: 'other' }, 'en-GB', options), null)
    assert.equal(autoResumeNotice({ phase: 'scheduled', due_at: 'bad', attempt: 1 }, 'en-GB', options), null)
})

test('the notification mute follows the backend rule', () => {
    assert.equal(autoResumeMutesNotifications(null), false)
    assert.equal(autoResumeMutesNotifications({ phase: 'scheduled', attempt: 1 }), false)
    assert.equal(autoResumeMutesNotifications({ phase: 'scheduled', attempt: 2 }), true)
    assert.equal(autoResumeMutesNotifications({ phase: 'in_flight', attempt: 1 }), true)
})
