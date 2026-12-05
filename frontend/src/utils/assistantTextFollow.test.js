import assert from 'node:assert/strict'
import test from 'node:test'
import { latestAssistantBlock, textFollowTop } from './assistantTextFollow.js'
import { SYNTHETIC_ITEM } from '../constants.js'
import { setParsedContent } from './parsedContent.js'

test('the latest visible text range uses the same tool boundaries as navigation', () => {
    const user = { kind: 'user_message', lineNum: 10 }
    const text = lineNum => ({ kind: 'assistant_message', lineNum })
    const live = { ...text(-100), syntheticKind: SYNTHETIC_ITEM.STREAMING_BLOCK.kind }
    setParsedContent(live, { message: { content: [{ type: 'text', text: 'live' }] } })
    const rows = [user, text(11), { kind: 'tool_use' }, text(13), { isSessionEvent: true }, live,
        { ...text(-3), syntheticKind: SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE.kind }]
    assert.deepEqual(latestAssistantBlock(rows, 10), { first: rows[3], last: live })
    assert.equal(latestAssistantBlock([...rows, { ...user, lineNum: 14 }], 10), null)
    assert.equal(latestAssistantBlock([user, { kind: 'tool_use' }], 10), null)
})

test('reveal only the overflow and stop at the first line of the whole block', () => {
    const state = { scrollTop: 500, clientHeight: 400, scrollHeight: 3000 }
    assert.equal(textFollowTop(state, 650, 895), 500)
    assert.equal(textFollowTop(state, 650, 920), 520)
    assert.equal(textFollowTop(state, 650, 1150), 650)
    assert.equal(textFollowTop(state, 1100, 1150), 750)
    assert.equal(textFollowTop(state, 350, 1250), 500)
    assert.equal(textFollowTop(state, 350, 1250, true), 350)
})
