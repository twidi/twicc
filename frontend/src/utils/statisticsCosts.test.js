// frontend/src/utils/statisticsCosts.test.js
//
// The costs pushed by `statistics_updated`, recorded so that an HTTP response
// whose request started before the payload cannot write older costs.

import test from 'node:test'
import assert from 'node:assert/strict'

const module = await import('./statisticsCosts.js').catch(() => ({}))

test('statistics costs module exposes its interface', () => {
    for (const name of ['recordStatisticsCosts', 'recordedCostsFor', 'rowCosts', 'metricsCosts', 'resetStatisticsCosts']) {
        assert.equal(typeof module[name], 'function', `${name} is missing`)
    }
})

test('recordedCostsFor returns the values only for a request started before the record', () => {
    module.resetStatisticsCosts()
    module.recordStatisticsCosts([{ id: 's', self_cost: 1, subagents_cost: 0, total_cost: null }], 100)
    assert.deepEqual(module.recordedCostsFor('s', 50), { self_cost: 1, subagents_cost: 0, total_cost: null })
    assert.equal(module.recordedCostsFor('s', 150), null)
    assert.equal(module.recordedCostsFor('other', 50), null)
})

test('a record made at the request start time counts as after (tie rule)', () => {
    module.resetStatisticsCosts()
    module.recordStatisticsCosts([{ id: 's', self_cost: 1, subagents_cost: 0, total_cost: 1 }], 100)
    assert.deepEqual(module.recordedCostsFor('s', 100), { self_cost: 1, subagents_cost: 0, total_cost: 1 })
})

test('a later record replaces the earlier one, and reset forgets every record', () => {
    module.resetStatisticsCosts()
    module.recordStatisticsCosts([{ id: 's', self_cost: 1, subagents_cost: 2, total_cost: 3 }], 100)
    module.recordStatisticsCosts([{ id: 's', self_cost: 4, subagents_cost: 5, total_cost: 9 }], 200)
    assert.deepEqual(module.recordedCostsFor('s', 150), { self_cost: 4, subagents_cost: 5, total_cost: 9 })
    module.resetStatisticsCosts()
    assert.equal(module.recordedCostsFor('s', 0), null)
})

test('the record time defaults to performance.now()', () => {
    module.resetStatisticsCosts()
    const before = performance.now()
    module.recordStatisticsCosts([{ id: 's', self_cost: 1, subagents_cost: 1, total_cost: 2 }])
    assert.notEqual(module.recordedCostsFor('s', before), null)
    assert.equal(module.recordedCostsFor('s', performance.now() + 1000), null)
})

test('rowCosts maps 0 to null (serialize_session rule)', () => {
    assert.deepEqual(module.rowCosts({ self_cost: 0, subagents_cost: null, total_cost: 2.5 }),
        { self_cost: null, subagents_cost: null, total_cost: 2.5 })
})

test('metricsCosts keeps 0 (snapshot rule)', () => {
    assert.deepEqual(module.metricsCosts({ self_cost: 0, subagents_cost: null, total_cost: 2.5 }),
        { selfCost: 0, subagentsCost: null, totalCost: 2.5 })
})
