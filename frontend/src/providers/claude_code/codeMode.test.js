import assert from 'node:assert/strict'
import test from 'node:test'

import {
    CODE_MODE_HELPER_SUMMARY_KEYS,
    firstCodeLine,
    isMonitorStartRow,
    isNestedToolId,
    isReplRunning,
    replOutcomeRow,
    replSummary,
} from './codeMode.js'

const dispatch = { type: 'tool_result', tool_use_id: 'r', content: '(dispatched #2)' }
const outcome = { type: 'tool_result', tool_use_id: 'r', content: 'ok', twiccRepl: { logs: [], result: 'ok', error: null } }

test('summary is the description, else the first non-empty code line', () => {
    assert.equal(replSummary({ description: 'List files', code: 'ls()' }), 'List files')
    assert.equal(replSummary({ code: '\n  const a = 1\nfoo()' }), 'const a = 1')
    assert.equal(replSummary({ code: '\n \n' }), null)
    assert.equal(firstCodeLine(undefined), null)
})

test('the outcome row is picked, the dispatch ack alone shows nothing', () => {
    assert.equal(replOutcomeRow([dispatch]), null)
    assert.equal(replOutcomeRow([dispatch, outcome]), outcome)
    assert.equal(replOutcomeRow(null), undefined)
})

test('a REPL result without outcome keeps the default display', () => {
    const declined = { type: 'tool_result', tool_use_id: 'r', content: "The user doesn't want to proceed", is_error: true }
    assert.equal(replOutcomeRow([declined]), undefined)
})

test('nested tool ids are recognised', () => {
    assert.equal(isNestedToolId('repl_5ebd1d0e-73b9'), true)
    assert.equal(isNestedToolId('toolu_cc_4832e8e6'), true)
    assert.equal(isNestedToolId('toolu_01U4NYY'), false)
    assert.equal(isNestedToolId(undefined), false)
})

test('a REPL runs until its outcome, an error or the end of the turn', () => {
    assert.equal(isReplRunning({ toolState: { extra: '{"is_terminated": true}' }, processState: 'assistant_turn' }), false)
    assert.equal(isReplRunning({ toolState: {}, processState: 'user_turn' }), false)
    assert.equal(isReplRunning({ toolState: {}, processState: 'awaiting_user_input' }), true)
    assert.equal(isReplRunning({ toolState: {}, processState: null }), true)
    assert.equal(isReplRunning({ toolState: { error: 'boom' }, processState: 'assistant_turn' }), false)
    assert.equal(isReplRunning({ toolState: {}, processState: 'user_turn', backgroundShells: 1 }), true)
})

test('the Monitor start row is recognised by shape', () => {
    assert.equal(isMonitorStartRow({ content: 'Monitor started (task t1)' }), true)
    assert.equal(isMonitorStartRow({ content: 'tick 1' }), false)
    assert.equal(isMonitorStartRow({ content: [{ type: 'text', text: 'Monitor started (task t1)' }] }), true)
    assert.equal(isMonitorStartRow({ content: [{ type: 'text', text: 'tick 1' }] }), false)
})

test('Code Mode helper cards summarise their argument', () => {
    assert.deepEqual(CODE_MODE_HELPER_SUMMARY_KEYS, { describeTool: 'name', searchTools: 'query' })
})
