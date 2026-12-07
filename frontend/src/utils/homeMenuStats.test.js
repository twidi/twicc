import { test } from 'node:test'
import assert from 'node:assert/strict'
import { topProjectOfWeek, weekTurns, withHomeTilde } from './homeMenuStats.js'

const week = (date, count) => ({ date, user_message_count: count })

test('weekTurns reads the turns of the given week, 0 when absent', () => {
    const series = [week('2026-11-23', 4), week('2026-11-30', 7)]
    assert.equal(weekTurns(series, '2026-11-30'), 7)
    assert.equal(weekTurns(series, '2026-12-07'), 0)
    assert.equal(weekTurns(series, null), 0)
})

test('topProjectOfWeek returns the busiest project and its share of the week', () => {
    const top = topProjectOfWeek([
        { id: 'a', series: [week('2026-12-07', 1)] },
        { id: 'b', series: [week('2026-12-07', 3)] },
        { id: 'c', series: [week('2026-11-30', 50)] },
    ], '2026-12-07')
    assert.deepEqual(top, { id: 'b', turns: 3, share: 0.75 })
})

test('topProjectOfWeek returns null for a quiet week', () => {
    assert.equal(topProjectOfWeek([{ id: 'a', series: [week('2026-11-30', 5)] }], '2026-12-07'), null)
    assert.equal(topProjectOfWeek([], '2026-12-07'), null)
})

test('withHomeTilde shows the home directory as "~"', () => {
    assert.equal(withHomeTilde('/home/me/dev/x', '/home/me'), '~/dev/x')
    assert.equal(withHomeTilde('/home/me', '/home/me/'), '~')
    assert.equal(withHomeTilde('/home/me2/x', '/home/me'), '/home/me2/x')
    assert.equal(withHomeTilde('/srv/x', null), '/srv/x')
})
