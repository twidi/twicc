import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { buildQuestionSelections } from './questionSelections.js'

test('selections keep each label apart and key questions by 1-based id', () => {
    const questions = [{ question: 'A?', multiSelect: true }, { question: 'B?' }, { question: 'C?' }, { question: 'D?' }]
    const selections = buildQuestionSelections(questions, {
        otherActive: { 2: true, 3: true }, otherTexts: { 2: '  mine  ', 3: '   ' },
        questionSelections: { 0: new Set(['X, Y', 'Z']), 1: 'Only' },
    })
    assert.deepEqual(selections, {
        1: { options: ['X, Y', 'Z'], text: null }, 2: { options: ['Only'], text: null }, 3: { options: [], text: 'mine' },
    })
})

test('an empty multi-select set and a missing single choice are omitted', () => {
    const questions = [{ question: 'A?', multiSelect: true }, { question: 'B?' }, { question: 'C?', multiSelect: true }]
    const selections = buildQuestionSelections(questions, {
        otherActive: {}, otherTexts: {},
        questionSelections: { 0: new Set(), 1: null },
    })
    assert.deepEqual(selections, {})
})

test('an active "Other" wins over a stale selection, as in getQuestionAnswer', () => {
    const questions = [{ question: 'A?' }, { question: 'B?', multiSelect: true }]
    const selections = buildQuestionSelections(questions, {
        otherActive: { 0: true, 1: true }, otherTexts: { 0: 'typed' },
        questionSelections: { 0: 'Stale', 1: new Set(['Stale']) },
    })
    assert.deepEqual(selections, { 1: { options: [], text: 'typed' } })
})

test('the submit and partial payloads carry the selections', () => {
    const source = readFileSync(new URL('../components/session/detail/items/claude_code/PendingRequestBody.vue', import.meta.url), 'utf8')
    for (const action of ['submit', 'partial']) {
        const block = source.slice(source.indexOf(`action: '${action}'`), source.indexOf('})', source.indexOf(`action: '${action}'`)))
        assert.match(block, /selections: buildQuestionSelections\(/)
    }
})
