import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import * as questions from './asyncQuestions.js'

export const batch = (item_id = 'q1', status = 'ready') => ({
    item_id, status, at: '2026-10-05T09:12:06Z', line: 5674,
    questions: [{ index: 2, title: 'Quelle action ?', options: ['Oui', 'Non'] },
        { index: 4, title: 'Details?', options: [] }],
})
const record = () => ({ choices: { q1: { 2: { kind: 'other', value: 'My own answer' } } },
    sourceBatches: { q1: batch() }, recoveredIds: [] })
const resolved = (status = 'sent', request_id = 'external') => ({ revision: 3, batches: [],
    resolutions: { q1: { status, request_id } }, widget_enabled: true })

describe('async question pure transforms', () => {
    it('matches Python formatting and preserves original question index and language', () => {
        assert.equal(questions.formatAsyncQuestionMessage([batch()], [
            { item_id: 'q1', index: 4, kind: 'other', value: '  Details\nnext  ' },
            { item_id: 'q1', index: 2, kind: 'option', value: 'Oui' },
        ], 'Keep text.\n'), '::: Answers to your questions\n\n**Question:** Quelle action ?\n\n**Answer:** Oui\n\n**Question:** Details?\n\n**Answer:**   Details\nnext  \n\n:::\n\nKeep text.\n')
        assert.equal(questions.formatAsyncQuestionMessage([batch()], [{ item_id: 'q1', index: 4, value: '  ' }], ' raw '), ' raw ')
    })
    it('preserves content and uses a safe colon marker for Markdown line endings', () => {
        for (const newline of ['\n', '\r\n', '\r']) {
            const title = `Choose?${newline}:::${newline}Keep this question`
            const value = `  First${newline}   :::::  ${newline}Last  `
            const source = [{ item_id: 'q1', questions: [{ index: 2, title }] }]
            assert.equal(questions.formatAsyncQuestionMessage(source, [{ item_id: 'q1', index: 2, value }],
                '  Free text\n:::::::  '),
                `:::::: Answers to your questions\n\n**Question:** ${title}\n\n**Answer:** ${value}\n\n::::::\n\n  Free text\n:::::::  `)
        }
    })
    it('does not treat Unicode separators as Markdown line endings', () => {
        for (const separator of ['\u2028', '\u2029']) {
            const title = `Choose?${separator}:::::`
            const value = `First${separator}:::`
            const source = [{ item_id: 'q1', questions: [{ index: 2, title }] }]
            assert.equal(questions.formatAsyncQuestionMessage(source, [{ item_id: 'q1', index: 2, value }], ''),
                `::: Answers to your questions\n\n**Question:** ${title}\n\n**Answer:** ${value}\n\n:::`)
        }
    })
    it('orders canonical source lines before timestamps and anchors unlined batches', () => {
        const a = { ...batch('a'), line: 2, at: '2026-10-05T12:00:00Z' }
        const b = { ...batch('b'), line: 1, at: '2026-10-05T13:00:00Z' }
        const c = { ...batch('c'), line: null, at: '2026-10-05T12:30:00Z' }
        const output = questions.formatAsyncQuestionMessage([a, b, c], ['a', 'b', 'c'].map(item_id => ({ item_id, index: 2, value: item_id })), '')
        assert.ok(output.indexOf('**Answer:** c') < output.indexOf('**Answer:** b'))
        assert.ok(output.indexOf('**Answer:** b') < output.indexOf('**Answer:** a'))
    })
    it('matches Python whitespace and microsecond ordering', () => {
        assert.equal(questions.formatAsyncQuestionMessage([batch()], [{ item_id: 'q1', index: 2, value: '\u0085' }], 'text'), 'text')
        assert.equal(questions.formatAsyncQuestionMessage([batch()], [{ item_id: 'q1', index: 2, value: '\uFEFF' }], '\u0085'),
            '::: Answers to your questions\n\n**Question:** Quelle action ?\n\n**Answer:** \uFEFF\n\n:::')
        const a = { ...batch('a'), line: null, at: '2026-10-05T09:12:06.000002Z' }
        const b = { ...batch('b'), line: null, at: '2026-10-05T09:12:06.000001Z' }
        const output = questions.formatAsyncQuestionMessage([a, b], ['a', 'b'].map(item_id => ({ item_id, index: 2, value: item_id })), '')
        assert.ok(output.indexOf('**Answer:** b') < output.indexOf('**Answer:** a'))
    })
    it('recovers Other text once without changing existing draft text or attachments', () => {
        const draft = { message: 'Keep the original draft.', mediaIds: ['image'] }
        const first = questions.recoverResolvedAnswers({ draft, choices: record(), snapshot: resolved() })
        assert.ok(first.draft.message.includes('**Answer:** My own answer'))
        assert.ok(first.draft.message.endsWith(draft.message))
        assert.deepEqual(first.draft.mediaIds, ['image'])
        assert.deepEqual(first.recoveredIds, ['q1'])
        assert.equal(first.notice, questions.ASYNC_QUESTION_RECOVERY_NOTICE_KEY)
        const second = questions.recoverResolvedAnswers({ draft: first.draft, choices: first.choices, snapshot: resolved() })
        assert.equal(second.draft.message, first.draft.message)
        assert.deepEqual(record().choices.q1[2], { kind: 'other', value: 'My own answer' })
    })
    it('recovers no-options free text from persisted source after server removal', () => {
        const choices = record()
        choices.choices.q1 = { 4: { kind: 'other', value: 'Retained answer' } }
        const result = questions.recoverResolvedAnswers({ draft: {}, choices, snapshot: resolved('dismissed') })
        assert.ok(result.draft.message.includes('**Question:** Details?\n\n**Answer:** Retained answer'))
    })
    it('consumes matching local dismissals and sends without external text', () => {
        for (const status of ['dismissed', 'sent']) {
            const result = questions.recoverResolvedAnswers({ draft: { message: 'Keep' }, choices: record(), snapshot: resolved(status, 'local'),
                pendingDismissals: status === 'dismissed' ? { q1: 'local' } : {},
                pendingSends: status === 'sent' ? { local: { async_questions: { batch_ids: ['q1'],
                    answers: [{ item_id: 'q1', index: 2, kind: 'other', value: 'My own answer' }] }, status: 'uncertain' } } : {} })
            assert.equal(result.draft.message, 'Keep')
            assert.deepEqual(result.choices.choices, {})
            assert.equal(result.notice, null)
        }
    })
    it('legacy own acceptance without captured answers recovers current choices instead of deleting them', () => {
        const result = questions.recoverResolvedAnswers({ draft: { message: 'Keep' }, choices: record(),
            snapshot: resolved('sent', 'legacy'),
            pendingSends: { legacy: { async_questions: { batch_ids: ['q1'] }, status: 'accepted' } } })
        assert.match(result.draft.message, /\*\*Answer:\*\* My own answer/)
        assert.ok(result.draft.message.endsWith('Keep'))
        assert.deepEqual(result.choices.choices, {})
    })
    it('holds local answers while an unmatched local send remains uncertain', () => {
        const choices = record()
        const result = questions.recoverResolvedAnswers({ draft: { message: 'Keep' }, choices, snapshot: resolved(),
            pendingSends: { local: { async_questions: { batch_ids: ['q1'] }, status: 'uncertain' } } })
        assert.deepEqual(result.choices, choices)
        assert.equal(result.draft.message, 'Keep')
    })
    it('counts a send listed in also_sent as the own send for a sent or dismissed resolution', () => {
        const own = [{ item_id: 'q1', index: 2, kind: 'other', value: 'My own answer' }]
        for (const status of ['sent', 'dismissed']) {
            const snapshot = { ...resolved(status, 'external'), resolutions: { q1: { status, request_id: 'external', also_sent: ['local'] } } }
            // Captured answers come from the send listed in also_sent, not from the resolution's request_id.
            const result = questions.recoverResolvedAnswers({ draft: { message: 'Keep' }, choices: record(), snapshot,
                pendingSends: { local: { async_questions: { batch_ids: ['q1'], answers: own }, status: 'uncertain' } } })
            assert.equal(result.draft.message, 'Keep')
            assert.deepEqual(result.choices.choices, {})
            const accepted = questions.recoverResolvedAnswers({ draft: { message: 'Keep' },
                choices: { ...record(), acceptedSendIds: ['local'], acceptedSendAnswers: { local: own } }, snapshot })
            assert.equal(accepted.draft.message, 'Keep')
        }
    })
    it('recovers answers that the also_sent send did not carry', () => {
        const snapshot = { ...resolved(), resolutions: { q1: { status: 'sent', request_id: 'external', also_sent: ['local'] } } }
        const result = questions.recoverResolvedAnswers({ draft: { message: 'Keep' }, choices: record(), snapshot,
            pendingSends: { local: { async_questions: { batch_ids: ['q1'], answers: [] }, status: 'dispatched' } } })
        assert.match(result.draft.message, /\*\*Answer:\*\* My own answer/)
    })
    it('a foreign id in also_sent is not the own send', () => {
        const snapshot = { ...resolved(), resolutions: { q1: { status: 'sent', request_id: 'external', also_sent: ['other'] } } }
        const result = questions.reconcileSend({ draft: { message: 'Keep' }, choices: record(), snapshot,
            pendingSends: { local: { async_questions: { batch_ids: ['q1'], answers: [] }, status: 'dispatched' } } })
        assert.deepEqual(result.acceptedRequestIds, [])
        assert.deepEqual(result.choices, record())
    })
    it('accepts a pending send listed in also_sent of a dismissed resolution', () => {
        const snapshot = { ...resolved(), resolutions: { q1: { status: 'dismissed', request_id: 'dismissal', also_sent: ['local'] } } }
        const result = questions.reconcileSend({ draft: {}, choices: record(), snapshot,
            pendingSends: { local: { async_questions: { batch_ids: ['q1'], answers: [] }, status: 'uncertain' } } })
        assert.deepEqual(result.acceptedRequestIds, ['local'])
    })
    it('a dismissed resolution request_id never proves a send of the same id', () => {
        // A tombstone's request_id proves an accepted send only when its status is `sent`:
        // for `dismissed` it is the dismissal id (the `status === 'sent'` guards of ownId and acceptedRequestIds).
        const own = [{ item_id: 'q1', index: 2, kind: 'other', value: 'My own answer' }]
        // A failed bubble `local` whose id is also in acceptedSendIds: nothing but the resolution makes it own.
        const recovered = questions.reconcileSend({ draft: { message: 'Keep' },
            choices: { ...record(), acceptedSendIds: ['local'], acceptedSendAnswers: { local: own } },
            snapshot: resolved('dismissed', 'local'),
            pendingSends: { local: { async_questions: { batch_ids: ['q1'], answers: own }, status: 'rejected' } } })
        assert.deepEqual(recovered.acceptedRequestIds, [])
        assert.match(recovered.recoveredText, /\*\*Answer:\*\* My own answer/)
        assert.ok(recovered.draft.message.endsWith('Keep'))
        // A pending send `local`: not accepted, and its answers stay in the draft until it settles.
        const held = questions.reconcileSend({ draft: { message: 'Keep' }, choices: record(), snapshot: resolved('dismissed', 'local'),
            pendingSends: { local: { async_questions: { batch_ids: ['q1'], answers: own }, status: 'dispatched' } } })
        assert.deepEqual(held.acceptedRequestIds, [])
        assert.deepEqual(held.choices.choices, record().choices)
        assert.equal(held.recoveredText, '')
    })
    it('does not recover missing batches without resolution evidence', () => {
        const result = questions.recoverResolvedAnswers({ draft: {}, choices: record(), snapshot: { batches: [], resolutions: {} } })
        assert.deepEqual(result.choices, record())
    })
})

it('carriesAsyncQuestionAnswers counts a question payload, never an accepted plain send', () => {
    assert.equal(questions.carriesAsyncQuestionAnswers({ async_questions: { batch_ids: ['q1'] } }), true)
    assert.equal(questions.carriesAsyncQuestionAnswers({ asyncQuestions: { batch_ids: ['q1'] } }), true)
    assert.equal(questions.carriesAsyncQuestionAnswers({ async_questions: { batch_ids: [] } }), false)
    assert.equal(questions.carriesAsyncQuestionAnswers({ acceptancePending: true }), false)
    assert.equal(questions.retainsAsyncQuestionSend({ acceptancePending: true }), true)
    assert.equal(questions.carriesAsyncQuestionAnswers(undefined), false)
})
