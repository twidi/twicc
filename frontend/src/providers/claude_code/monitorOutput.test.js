import assert from 'node:assert/strict'
import test from 'node:test'

import { aggregateMonitorOutput } from './monitorOutput.js'

const started = { type: 'tool_result', tool_use_id: 'm', content: 'Monitor started (task t1, timeout 600000ms).' }
const tick = (content) => ({ type: 'tool_result', tool_use_id: 'm', content })
const terminal = (extra = {}) => ({
    type: 'tool_result', tool_use_id: 'm', content: 'completed', is_error: false, twiccMonitorTerminal: true, ...extra,
})

test('ticks are joined, the start row and the terminal status are left out', () => {
    assert.deepEqual(
        aggregateMonitorOutput('m', { resultsArray: [started, tick('tick 1'), tick('tick 2'), terminal()] }),
        { aggregatedOutput: 'tick 1\ntick 2', isTerminated: true },
    )
})

test('the last event carried by the terminal is shown after the ticks', () => {
    assert.deepEqual(
        aggregateMonitorOutput('m', { resultsArray: [started, tick('tick 1'), terminal({ twiccMonitorEvent: 'both idle' })] }),
        { aggregatedOutput: 'tick 1\nboth idle', isTerminated: true },
    )
    assert.deepEqual(
        aggregateMonitorOutput('m', { resultsArray: [started, terminal({ content: 'failed', is_error: true, twiccMonitorEvent: 'ERROR: boom' })] }),
        { aggregatedOutput: 'ERROR: boom', isTerminated: true },
    )
})

test('an empty or non-string terminal event adds nothing', () => {
    for (const twiccMonitorEvent of ['', null, 42]) {
        assert.deepEqual(
            aggregateMonitorOutput('m', { resultsArray: [started, terminal({ twiccMonitorEvent })] }),
            { aggregatedOutput: '', isTerminated: true },
        )
    }
})

test('a call rejected before it started adds nothing and is over', () => {
    for (const content of ['<tool_use_error>InputValidationError: description is missing</tool_use_error>',
        [{ type: 'text', text: 'boom' }]]) {
        assert.deepEqual(
            aggregateMonitorOutput('m', { resultsArray: [{ type: 'tool_result', tool_use_id: 'm', content, is_error: true }] }),
            { aggregatedOutput: '', isTerminated: true },
        )
    }
})

test('no rows, no aggregation', () => {
    assert.equal(aggregateMonitorOutput('m', { resultsArray: [] }), null)
    assert.equal(aggregateMonitorOutput('m', {}), null)
})
