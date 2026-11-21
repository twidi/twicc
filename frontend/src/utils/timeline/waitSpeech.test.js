import { describe, it } from 'node:test'
import assert from 'node:assert/strict'

import { WAIT_SPEECH_KEYS, isWaitSpeechRow, waitSpeechKey } from './waitSpeech.js'

const wait = (requestType, toolName, data = {}) => ({
    kind: 'awaiting_input.started',
    data: { request_type: requestType, tool_name: toolName, ...data },
})

describe('waitSpeechKey', () => {
    it('chooses one key per line of the case table', () => {
        const cases = [
            [wait('ask_user_question', 'AskUserQuestion'), 'question'],
            [wait('ask_user_question', 'elicitationForm'), 'form'],
            [wait('ask_user_question', 'elicitationUrl'), 'link'],
            [wait('ask_user_question', 'planImplementation'), 'planReady'],
            [wait('tool_approval', 'ExitPlanMode'), 'planApproval'],
            [wait('tool_approval', 'autoReviewDenial'), 'autoReview'],
            [wait('tool_approval', 'Bash'), 'command'],
            [wait('tool_approval', 'Edit'), 'files'],
            [wait('tool_approval', 'WebFetch'), 'web'],
            [wait('tool_approval', 'permissions'), 'permissions'],
            [wait('tool_approval', 'mcp__github__create_issue'), 'mcpTool'],
            [wait('tool_approval', 'Read'), 'approval'],
            [wait(null, null), 'request'],
        ]
        for (const [event, key] of cases) assert.equal(waitSpeechKey(event), key, JSON.stringify(event))
        assert.deepEqual(cases.map(([, key]) => key).sort(), [...WAIT_SPEECH_KEYS].sort())
    })

    it('reads no armed row, no hybrid terminal row and no ended row', () => {
        assert.equal(waitSpeechKey(wait('tool_approval', 'Bash', { auto_deny_armed: true })), null)
        assert.equal(waitSpeechKey(wait('hybrid_terminal', 'Bash')), null)
        assert.equal(waitSpeechKey({ kind: 'awaiting_input.ended', data: { request_type: 'tool_approval' } }), null)
        assert.equal(isWaitSpeechRow(wait('tool_approval', 'Bash', { auto_deny_armed: false })), true)
    })

    it('matches no named line for a prototype name', () => {
        assert.equal(waitSpeechKey(wait('ask_user_question', 'constructor')), 'question')
        assert.equal(waitSpeechKey(wait('toString', 'Bash')), 'request')
    })
})
