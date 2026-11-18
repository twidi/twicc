import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { answerFromSelection, buildQuestionSelections, questionSelection } from './questionSelections.js'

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

test('the answer string derives from the selection with the current rules', () => {
    const questions = [
        { question: 'A?', multiSelect: true }, { question: 'B?' }, { question: 'C?' },
        { question: 'D?' }, { question: 'E?', multiSelect: true }, { question: 'F?' },
    ]
    const state = {
        otherActive: { 2: true, 3: true }, otherTexts: { 2: '  mine  ', 3: '   ' },
        questionSelections: { 0: new Set(['X, Y', 'Z']), 1: 'Only', 2: 'Stale', 4: new Set() },
    }
    const answers = questions.map((question, index) => answerFromSelection(questionSelection(question, index, state)))
    assert.deepEqual(answers, ['X, Y, Z', 'Only', 'mine', null, null, null])
})

test('the component derives its answer from the shared selection helper', () => {
    const source = readFileSync(new URL('../components/session/detail/items/claude_code/PendingRequestBody.vue', import.meta.url), 'utf8')
    const start = source.indexOf('function getQuestionAnswer(')
    const body = source.slice(start, source.indexOf('\n}\n', start))
    assert.match(body, /questionSelection\(/)
    assert.match(body, /answerFromSelection\(/)
    assert.doesNotMatch(body, /otherActive\[|\.join\(/)
})

test('the submit and partial payloads carry the selections', () => {
    const source = readFileSync(new URL('../components/session/detail/items/claude_code/PendingRequestBody.vue', import.meta.url), 'utf8')
    for (const action of ['submit', 'partial']) {
        const block = source.slice(source.indexOf(`action: '${action}'`), source.indexOf('})', source.indexOf(`action: '${action}'`)))
        assert.match(block, /selections: buildQuestionSelections\(/)
    }
})
