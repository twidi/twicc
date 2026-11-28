import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const module = await import('./statisticsRefresh.js').catch(() => ({}))

for (const target of ['home', 'daily']) {
    test(`${target}: concurrent signals coalesce and an in-flight signal schedules a trailing refresh`, async () => {
        assert.equal(typeof module.createStatisticsRefresh, 'function', 'statistics refresh is missing')
        const gates = []
        let calls = 0
        const refresh = module.createStatisticsRefresh(() => {
            calls++
            return new Promise(resolve => gates.push(resolve))
        })
        const first = refresh()
        refresh()
        refresh()
        await Promise.resolve()
        assert.equal(calls, 1)
        refresh()
        refresh()
        gates.shift()()
        await new Promise(resolve => setImmediate(resolve))
        assert.equal(calls, 2)
        gates.shift()()
        await first
        assert.equal(calls, 2)
    })
}

// useWebSocket.js cannot be imported under Node (browser-only wiring at module
// scope): cut the `statistics_updated` case out of its source, as
// wsAgentDispatch.test.js does.
const wsSource = readFileSync(new URL('./useWebSocket.js', import.meta.url), 'utf8')
function wsCase(type) {
    const start = wsSource.indexOf(`case '${type}': {`)
    assert.notEqual(start, -1, `case ${type} not found`)
    return wsSource.slice(start, wsSource.indexOf("            case '", start + 1))
}

test('statistics_updated applies the pushed costs and reads nothing', () => {
    const code = wsCase('statistics_updated')
    const calls = []
    const store = {
        applyStatisticsCosts: (...args) => calls.push(['applyStatisticsCosts', args]),
        refreshSessionRecord: (...args) => calls.push(['refreshSessionRecord', args]),
        fetchSubagentsState: (...args) => calls.push(['fetchSubagentsState', args]),
    }
    const run = new Function('store', 'msg', `switch (msg.type) { ${code} }`)
    const sessions = [{ id: 'child', self_cost: 1, subagents_cost: 0, total_cost: 1 }]
    run(store, { type: 'statistics_updated', root_ids: ['root'], project_ids: ['p'], sessions })
    assert.deepEqual(calls, [['applyStatisticsCosts', [sessions]]])

    calls.length = 0
    run(store, { type: 'statistics_updated', root_ids: ['root'], project_ids: ['p'] })
    assert.deepEqual(calls, [['applyStatisticsCosts', [[]]]])
})

test('a payload split into several statistics_updated frames applies the rows of every frame', () => {
    const code = wsCase('statistics_updated')
    const calls = []
    const store = { applyStatisticsCosts: (...args) => calls.push(args) }
    const run = new Function('store', 'msg', `switch (msg.type) { ${code} }`)
    const frames = [[{ id: 'a', self_cost: 1, subagents_cost: 0, total_cost: 1 }],
        [{ id: 'b', self_cost: 2, subagents_cost: 0, total_cost: 2 }]]
    for (const sessions of frames) run(store, { type: 'statistics_updated', root_ids: ['root'], project_ids: ['p'], sessions })
    assert.deepEqual(calls, frames.map(sessions => [sessions]))
})

test('the per-root statistics fan-out is gone', () => {
    assert.equal(module.refreshStatisticsSessions, undefined)
    assert.doesNotMatch(wsSource, /refreshStatisticsSessions/)
})
