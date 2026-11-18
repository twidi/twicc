import assert from 'node:assert/strict'
import test from 'node:test'

import { validAnswerRecords } from './answerRecords.js'
import { describeQuestionAnswers } from './questionAnswers.js'

const entry = (fields) => ({ id: '1', header: '', question: 'Q?', description: null, status: 'answered', options: [], text: null, value: null, ...fields })
const RECORD = {
    request_id: 'req-1', tool_name: 'AskUserQuestion', outcome: 'partial', answered_at: '2026-11-18T10:00:00Z',
    answerer: { source: 'widget', session_id: null }, message: null,
    questions: [
        entry({ id: '1', header: 'DB', question: 'Database?', options: ['PostgreSQL'] }),
        entry({ id: '2', question: 'Strategy?', text: 'keep both' }),
        entry({ id: '3', question: 'Deadline?', status: 'skipped' }),
    ],
}
const record = (fields) => ({ ...RECORD, ...fields })
const describe = (records, options = {}) => describeQuestionAnswers(records, { showOutcome: true, sessions: {}, ...options })
const joined = (parts) => parts.map((part) => (part.type === 'session' ? `<${part.mention.title}>` : part.text)).join('')

test('a record becomes items with options apart, free text and skipped marks', () => {
    const [view] = describe([RECORD])
    assert.equal(view.outcome, 'partial')
    assert.equal(view.outcomeLabel, 'Partly answered')
    assert.equal(view.answerer, null)
    assert.equal(view.message, null)
    assert.deepEqual(view.items.map(i => [i.question, i.options, i.text, i.statusLabel]), [
        ['Database?', ['PostgreSQL'], null, null], ['Strategy?', [], 'keep both', null], ['Deadline?', [], null, 'skipped']])
    assert.deepEqual(view.items.map(i => i.header), ['DB', null, null])
    assert.deepEqual(view.items.map(i => i.status), ['answered', 'answered', 'skipped'])
    assert.equal(new Set(view.items.map(i => i.key)).size, 3)
})

test('showOutcome false hides the outcome label', () => {
    const [view] = describe([RECORD], { showOutcome: false })
    assert.equal(view.outcomeLabel, null)
    assert.equal(view.outcome, 'partial')
})

test('every known outcome has its label', () => {
    const labels = ['answered', 'partial', 'skipped', 'declined', 'interrupted'].map((outcome) => describe([record({ outcome })])[0].outcomeLabel)
    assert.deepEqual(labels, ['Answered', 'Partly answered', 'Not answered', 'Declined', 'Left unanswered'])
})

test('a cli answer names the calling session', () => {
    const sessions = { caller: { title: 'Boss', project_id: 'p', provider: 'claude_code', hidden: false, archived: false } }
    const [named] = describe([record({ answerer: { source: 'cli', session_id: 'caller' } })], { sessions })
    const mention = named.answerer.parts.find(part => part.type === 'session')
    assert.equal(mention.mention.title, 'Boss')
    assert.equal(mention.mention.link, true)
    assert.deepEqual(named.answerer.parts.filter(part => part.type === 'text').map(part => part.text), ['via the CLI, from '])
    assert.equal(joined(named.answerer.parts), 'via the CLI, from <Boss>')
    const [subagent] = describe([record({ answerer: { source: 'cli', session_id: 'caller' } })], { sessions, isSubagent: (id) => id === 'caller' })
    assert.equal(subagent.answerer.parts.find(part => part.type === 'session').mention.link, false)
    for (const sessionId of [null, '', 3]) {
        const [anonymous] = describe([record({ answerer: { source: 'cli', session_id: sessionId } })])
        assert.equal(joined(anonymous.answerer.parts), 'via the CLI')
    }
    for (const answerer of [{ source: 'widget', session_id: 'caller' }, null, 'cli', { source: 'future' }]) {
        assert.equal(describe([record({ answerer })])[0].answerer, null)
    }
})

test('free text is quoted by the locale', () => {
    const [view] = describe([RECORD])
    const item = view.items[1]
    assert.equal(joined(item.quotedParts), '“keep both”')
    assert.equal(item.freeTextLabel, 'free text')
    // The user's text stays one text part: it never goes through message syntax.
    const [braces] = describe([record({ questions: [entry({ text: '{text} @:x |' })] })])
    assert.equal(joined(braces.items[0].quotedParts), '“{text} @:x |”')
    assert.equal(view.items[0].quotedParts, null)
    assert.equal(view.items[0].freeTextLabel, null)
})

test('elicitation values read as text', () => {
    const [view] = describe([record({
        tool_name: 'elicitationForm', message: 'Fill the form', questions: [
            entry({ question: 'Agree?', value: true, description: 'Read it first' }), entry({ question: 'Refuse?', value: false }),
            entry({ question: 'Count?', value: 3 }), entry({ question: 'Bad?', value: Number.NaN }), entry({ question: 'Other?', value: '4' }),
        ],
    })])
    assert.equal(view.message, 'Fill the form')
    assert.deepEqual(view.items.map(i => i.valueText), ['Yes', 'No', '3', null, null])
    assert.equal(view.items[0].description, 'Read it first')
    assert.equal(view.items[1].description, null)
})

test('a secret entry shows no value', () => {
    const [view] = describe([record({ questions: [entry({ status: 'secret', options: ['leak'], text: 'leak', value: 1 })] })])
    const [item] = view.items
    assert.equal(item.status, 'secret')
    assert.equal(item.statusLabel, 'answered (hidden)')
    assert.deepEqual(item.options, [])
    assert.equal(item.text, null)
    assert.equal(item.quotedParts, null)
    assert.equal(item.valueText, null)
})

test('malformed answers never break a row', () => {
    for (const raw of [null, 'x', {}, [], [null], [{ questions: 'x' }]]) {
        assert.equal(describeQuestionAnswers(raw, { showOutcome: true, sessions: {} }), null)
    }
    const [view] = describeQuestionAnswers([{ outcome: 'constructor', questions: [null, 3,
        { question: 5, options: 3, status: 'toString', text: 7 }] }], { showOutcome: true, sessions: {} })
    assert.equal(view.outcomeLabel, null)
    assert.deepEqual(view.items.map(i => [i.question, i.options, i.text, i.status]), [['', [], null, 'skipped']])
    const [items] = describe([record({ message: 4, questions: [entry({ header: 1, description: {}, options: ['A', 2, null, 'B'] })] })])
    assert.equal(items.message, null)
    assert.deepEqual([items.items[0].header, items.items[0].description, items.items[0].options], [null, null, ['A', 'B']])
    // Missing options, missing sessions: still a view.
    assert.equal(describeQuestionAnswers([{ outcome: 'answered', answerer: { source: 'cli', session_id: 'x' }, questions: [{}] }], {}).length, 1)
})

test('a record with nothing to show is dropped', () => {
    const empty = { outcome: 'answered', questions: [] }
    assert.equal(describe([empty], { showOutcome: false }), null)
    const [view] = describe([empty])
    assert.equal(view.outcomeLabel, 'Answered')
    assert.deepEqual(view.items, [])
    // An unknown outcome has no label: nothing to show either.
    assert.equal(describe([{ outcome: 'future', questions: [] }]), null)
    // Only the empty record goes; the others keep their own key.
    const views = describe([empty, RECORD], { showOutcome: false })
    assert.equal(views.length, 1)
    assert.equal(views[0].items.length, 3)
    // A head alone is something to show.
    assert.equal(describe([{ ...empty, message: 'Fill the form' }], { showOutcome: false }).length, 1)
    assert.equal(describe([{ ...empty, answerer: { source: 'cli', session_id: null } }], { showOutcome: false }).length, 1)
})

test('validAnswerRecords keeps the plain-object records whose questions is an array', () => {
    assert.equal(validAnswerRecords(undefined), null)
    assert.equal(validAnswerRecords([[], { questions: {} }]), null)
    const kept = { questions: [] }
    assert.deepEqual(validAnswerRecords([null, kept, [{ questions: [] }]]), [kept])
})
