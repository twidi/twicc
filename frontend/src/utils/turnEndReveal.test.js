import assert from 'node:assert/strict'
import test from 'node:test'
import { getTurnEndRevealDecision, turnEndingForMessage, turnEndTextTarget } from './turnEndReveal.js'

test('turn-end reveal jumps just far enough and shows the actual bottom for a short final block', () => {
    const scroll = { scrollTop: 100, scrollHeight: 1400, clientHeight: 400 }
    assert.deepEqual(getTurnEndRevealDecision(scroll, 100, 800), { action: 'scroll', top: 800 })
    assert.deepEqual(getTurnEndRevealDecision(scroll, 100, 1150), { action: 'scroll', top: 1000 })
    assert.deepEqual(getTurnEndRevealDecision(scroll, 100, 490), { action: 'none' })
    assert.deepEqual(getTurnEndRevealDecision(scroll, 100, 30), { action: 'none' })
    assert.deepEqual(getTurnEndRevealDecision(scroll, 500, 1150), { action: 'none' })
})

test('selects the start of the last text block from the matching logical turn', () => {
    const time = i => `2026-12-04T15:00:${String(i).padStart(2, '0')}Z`
    const item = (lineNum, kind, content) => ({ lineNum, kind, timestamp: time(lineNum),
        ...(content ? { content: JSON.stringify(content) } : {}) })
    const text = n => item(n, 'assistant_message', { uuid: `assistant-${n}` })
    const items = [item(1, 'user_message', { uuid: 'local-send' }), text(2), item(3, 'tool_use'), text(4),
        { isSessionEvent: true }, text(6), item(8, 'user_message', { uuid: 'later-send' }), text(9)]
    const ending = { kind: 'turn.ended', occurred_at: time(7),
        data: { message_refs: [{ kind: 'claude_uuid', native_id: 'local-send' },
            { kind: 'claude_uuid', native_id: 'assistant-6' }] } }
    assert.equal(turnEndTextTarget(items, items[0], ending), 4)
    assert.equal(turnEndTextTarget(items, items[6], ending), null)
    assert.equal(turnEndTextTarget(items.slice(0, 5), items[0], ending), null, 'wait for transcript materialization')
})

test('matches a Codex client input via the native turn ID on its persisted item', () => {
    const item = (lineNum, kind, id, type, turn_id) => ({ lineNum, kind,
        content: JSON.stringify({ type: 'event_msg', payload: { type: 'item_completed', turn_id, item: { id, type } } }) })
    const user = item(1, 'user_message', 'native-user-item', 'UserMessage', 'turn-with-user')
    const text = item(2, 'assistant_message', 'first-output', 'AgentMessage', 'turn-with-user')
    const final = item(3, 'assistant_message', 'final-output', 'AgentMessage', 'turn-with-user')
    const ending = { id: 8, kind: 'turn.ended', session_id: 'codex', occurred_at: '2026-12-04T15:00:00Z',
        data: { message_refs: [
            { kind: 'codex_client', native_id: 'send-token' },
            { kind: 'codex_item', native_id: 'final-output', turn_id: 'turn-with-user' },
        ] } }
    const previous = { ...ending, id: 7, data: { message_refs: [
        { kind: 'codex_item', native_id: 'older-output', turn_id: 'older-turn' },
    ] } }
    assert.equal(turnEndingForMessage([ending, previous], user, 'codex'), ending)
    assert.equal(turnEndTextTarget([user, text, final], user, ending), 2)
    assert.equal(turnEndTextTarget([user, text], user, ending, [null, user, text, final]), 2)
})
