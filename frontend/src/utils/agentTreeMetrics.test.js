import test from 'node:test'
import assert from 'node:assert/strict'
import { agentOwnCost, agentSubtreeCost, agentForestCost, agentToolbarCost } from './agentTreeMetrics.js'
import * as metricsModule from './agentTreeMetrics.js'

const storeWith = (rows = {}) => ({ getSession: id => rows[id] })
const node = (id, metrics, children = []) => ({ id, entry: { metrics }, children })
const close = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-9, `${actual} != ${expected}`)

// Real launcher of the design (§5.1): self 3.37, total 27.25, children 23.89.
const launcher = () => node('launcher', { selfCost: 3.37, totalCost: 27.25 }, [
    node('child-a', { selfCost: 20, totalCost: 20 }),
    node('child-b', { selfCost: 3.89, totalCost: 3.89 }),
])

test('the old agentCost export is gone', () => {
    assert.equal(metricsModule.agentCost, undefined)
})

test('own cost is the self cost: a loaded row wins over the snapshot metrics', () => {
    const store = storeWith({ a: { self_cost: '2.5', total_cost: '9' } })
    assert.equal(agentOwnCost(store, 'a', { selfCost: 1, totalCost: 4 }), 2.5)
    assert.equal(agentOwnCost(store, 'b', { selfCost: 1, totalCost: 4 }), 1)
    assert.equal(agentOwnCost(store, 'b', { totalCost: 4 }), null)
    assert.equal(agentOwnCost(store, 'b', undefined), null)
})

test('a launcher shows its own cost, and its total as the subtree cost', () => {
    const store = storeWith()
    const tree = launcher()
    close(agentOwnCost(store, tree.id, tree.entry.metrics), 3.37)
    close(agentSubtreeCost(store, tree), 27.25)
    assert.ok(agentOwnCost(store, tree.id, tree.entry.metrics) < agentSubtreeCost(store, tree))
})

test('the subtree cost reads the loaded row total before the snapshot, never adding the children', () => {
    const store = storeWith({ launcher: { self_cost: 4, total_cost: 30 }, 'child-a': { self_cost: 21, total_cost: 21 } })
    assert.equal(agentSubtreeCost(store, launcher()), 30)
})

test('the toolbar total counts each agent once over two launchers', () => {
    const other = node('other', { selfCost: 1, totalCost: 2.5 }, [node('other-child', { selfCost: 1.5, totalCost: 1.5 })])
    close(agentForestCost(storeWith(), [launcher(), other]), 29.75)
})

test('an agent with no total falls back to the sum of its children', () => {
    const tree = node('a', undefined, [node('b', { totalCost: 3 }), node('c', { totalCost: 0.5 }), node('d', undefined)])
    assert.equal(agentSubtreeCost(storeWith(), tree), 3.5)
    // The fallback recurses: a child without a total sums its own children.
    const deep = node('a', undefined, [node('b', undefined, [node('c', { totalCost: 2 })])])
    assert.equal(agentSubtreeCost(storeWith(), deep), 2)
})

test('nothing known stays null instead of reading as free', () => {
    assert.equal(agentSubtreeCost(storeWith(), node('a', undefined)), null)
    assert.equal(agentSubtreeCost(storeWith(), node('a', undefined, [node('b', undefined)])), null)
    assert.equal(agentForestCost(storeWith(), []), null)
    assert.equal(agentForestCost(storeWith(), [node('a', undefined)]), null)
})

test('the toolbar total is the root row subagents_cost when known, else the forest sum', () => {
    // An orphan anchored on the root (its owner is missing) while its grandparent's
    // total already includes it: the forest counts it twice, the root row once.
    const orphan = node('orphan', { selfCost: 4, totalCost: 4 })
    const forest = [node('gp', { selfCost: 1, totalCost: 5 }), orphan]
    assert.equal(agentForestCost(storeWith(), forest), 9)
    assert.equal(agentToolbarCost(storeWith({ root: { subagents_cost: 5 } }), 'root', forest), 5)
    assert.equal(agentToolbarCost(storeWith({ root: { subagents_cost: '5.5' } }), 'root', forest), 5.5)
    assert.equal(agentToolbarCost(storeWith({ root: { subagents_cost: null } }), 'root', forest), 9)
    assert.equal(agentToolbarCost(storeWith(), 'root', forest), 9)
    assert.equal(agentToolbarCost(storeWith(), 'root', []), null)
})
