import { test } from 'node:test'
import assert from 'node:assert/strict'
import { METRIC_COLORS, dayValues, formatAverage, formatMetricValue, formatTooltipDay, tooltipContent } from './activityTooltip.js'

// A stand-in for vue-i18n's `t`: the key, its parameters and the plural choice.
const t = (key, params = {}, choice) => `${key}${choice === undefined ? '' : `#${choice}`}(${Object.values(params).join(',')})`

test('formatMetricValue: counts (a mean keeps one decimal, its plural choice), costs, no cost', () => {
    assert.equal(formatMetricValue(t, 'en', 'sessions', 1), 'activity.graph.sessionCount#1(1)')
    assert.equal(formatMetricValue(t, 'en', 'messages', 0), 'activity.graph.turnCount#0(0)')
    assert.equal(formatMetricValue(t, 'en', 'messages', 12.345), 'activity.graph.turnCount#2(12.3)')
    assert.equal(formatMetricValue(t, 'en', 'sessions', 0.6), 'activity.graph.sessionCount#2(0.6)')
    assert.equal(formatMetricValue(t, 'en', 'cost', 4.2), '$4.20')
    assert.equal(formatMetricValue(t, 'en', 'cost', 0), 'activity.graph.noCost()')
})

test('formatAverage: one decimal, a currency, a dash without a value', () => {
    assert.equal(formatAverage('en', 2, false), '2.0')
    assert.equal(formatAverage('en', 0.5, true), '$0.50')
    assert.equal(formatAverage('en', null, false), '–')
})

test('tooltipContent: rows in the given order, averages, cost averages only with the costs', () => {
    const values = { sessions: 2, messages: 10, cost: 5 }
    const content = tooltipContent({ t, locale: 'en', values, metrics: ['messages', 'sessions'], showCosts: false, caption: 'Nov 18' })
    assert.deepEqual(content.rows.map((row) => [row.key, row.color]), [['messages', METRIC_COLORS.messages], ['sessions', METRIC_COLORS.sessions]])
    assert.deepEqual(content.notes, ['activity.graph.averageTurnsPerSession(5.0)'])
    assert.equal(content.caption, 'Nov 18')

    const withCosts = tooltipContent({ t, locale: 'en', values, metrics: ['cost'], showCosts: true, caption: '' })
    assert.deepEqual(withCosts.notes, [
        'activity.graph.averageTurnsPerSession(5.0)',
        'activity.graph.averageCostPerSession($2.50)',
        'activity.graph.averageCostPerTurn($0.50)',
    ])
    const empty = tooltipContent({ t, locale: 'en', values: dayValues(undefined), metrics: [], showCosts: true, caption: '' })
    assert.deepEqual(empty.notes, ['activity.graph.averageTurnsPerSession(–)', 'activity.graph.averageCostPerSession(–)', 'activity.graph.averageCostPerTurn(–)'])
})

test('dayValues: a daily row as numbers, an inactive day at 0', () => {
    assert.deepEqual(dayValues({ session_count: 3, user_message_count: 7, cost: '1.25' }), { sessions: 3, messages: 7, cost: 1.25 })
    assert.deepEqual(dayValues(undefined), { sessions: 0, messages: 0, cost: 0 })
})

test('formatTooltipDay: the weekday and the date', () => {
    assert.equal(formatTooltipDay('en', '2026-11-18'), 'Wed, Nov 18, 2026')
})
