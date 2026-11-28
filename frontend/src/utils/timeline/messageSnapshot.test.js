import assert from 'node:assert/strict'
import test from 'node:test'
import { describeMessageSnapshot, showsMessageText, shownMessageText } from './messageSnapshot.js'

test('snapshot keeps full Markdown and previews only the first text line', () => {
    const text = '**Reply**\n' + 'x'.repeat(10000)
    const vm = describeMessageSnapshot('assistant_message.sent', { text })
    assert.equal(vm.role, 'assistant')
    assert.equal(vm.text, text)
    assert.equal(vm.excerpt, 'Reply…')
    assert.equal(vm.hasMoreLines, true)
    assert.equal(vm.expandable, true)
})

test('the event kind determines the role independently of payload fields', () => {
    assert.deepEqual(describeMessageSnapshot('user_message.sent', { text: 'Hello', role: 'assistant' }), {
        role: 'user', text: 'Hello', plain: false, excerpt: 'Hello', expandable: true, hasMoreLines: false,
    })
    assert.deepEqual(describeMessageSnapshot('assistant_message.sent', { text: 'Done', role: 'user' }), {
        role: 'assistant', text: 'Done', plain: false, excerpt: 'Done', expandable: true, hasMoreLines: false,
    })
})

test('the first line removes Markdown syntax without changing saved text', () => {
    const text = '# Title\n\n**Bold** [link](https://example.com) ![image](image.png)\n`code`\n\n```js\n  value()\n```\n'
    const vm = describeMessageSnapshot('user_message.sent', { text })
    assert.equal(vm.text, text)
    assert.equal(vm.excerpt, 'Title…')
    assert.equal(vm.hasMoreLines, true)
})

test('a long single line has no character cutoff; the layout clips it', () => {
    const text = 'x'.repeat(10000)
    const vm = describeMessageSnapshot('user_message.sent', { text })
    assert.equal(vm.excerpt, text)
    assert.equal(vm.hasMoreLines, false)
})

test('unknown kinds and malformed payloads have safe empty fallbacks', () => {
    for (const kind of ['turn.ended', 'constructor', null]) {
        assert.deepEqual(describeMessageSnapshot(kind, { text: 'Not a snapshot' }), {
            role: null, text: '', plain: false, excerpt: '', expandable: false, hasMoreLines: false,
        })
    }
    for (const data of [null, undefined, [], 'text', {}, { text: 42 }, { text: ' \n\t' }]) {
        const vm = describeMessageSnapshot('assistant_message.sent', data)
        assert.equal(vm.role, 'assistant')
        assert.equal(vm.excerpt, '')
        assert.equal(vm.expandable, false)
        assert.equal(typeof vm.text, 'string')
    }
})

test('a compaction shows its text like a message: the instructions as the user, the summary as the assistant', () => {
    assert.equal(describeMessageSnapshot('compaction.requested', { text: 'Keep **X**' }).role, 'user')
    assert.equal(describeMessageSnapshot('compaction.completed', { text: 'Summary' }).role, 'assistant')
    assert.equal(describeMessageSnapshot('compaction.completed', { text: null }).expandable, false)
    assert.equal(describeMessageSnapshot('turn.ended', { text: 'x' }).role, null)
})

test('a message with answers shows only the typed text', () => {
    const answers = [{ outcome: 'answered', questions: [] }]
    const vm = describeMessageSnapshot('user_message.sent', { text: '::: Answers…\n\nmine', answers, answers_typed_text: 'mine' })
    assert.equal(vm.text, 'mine')
    assert.equal(vm.excerpt, 'mine')
    assert.equal(describeMessageSnapshot('user_message.sent', { text: '::: Answers…', answers, answers_typed_text: '' }).expandable, false)
    assert.equal(describeMessageSnapshot('user_message.sent', { text: '::: Answers…', answers }).text, '')
    assert.equal(describeMessageSnapshot('user_message.sent', { text: '::: Answers…', answers, answers_typed_text: 4 }).text, '')
})

test('invalid answers never hide the message text', () => {
    assert.equal(describeMessageSnapshot('user_message.sent', { text: 'full', answers: [{}], answers_typed_text: '' }).text, 'full')
    assert.equal(describeMessageSnapshot('user_message.sent', { text: 'full', answers: 'x', answers_typed_text: '' }).text, 'full')
})

test('shownMessageText is the text rule without parsing', () => {
    const answers = [{ outcome: 'answered', questions: [] }]
    assert.equal(shownMessageText('user_message.sent', { text: '**full**' }), '**full**')
    assert.equal(shownMessageText('user_message.sent', { text: '::: Answers', answers, answers_typed_text: 'mine' }), 'mine')
    assert.equal(shownMessageText('user_message.sent', { text: '::: Answers', answers, answers_typed_text: null }), '')
    assert.equal(shownMessageText('user_message.sent', { text: 'full', answers: [{}], answers_typed_text: 'mine' }), 'full')
    assert.equal(shownMessageText('turn.started', { text: 'not a message' }), '')
    assert.equal(shownMessageText('constructor', { text: 'x' }), '')
    for (const data of [null, 'x', [], undefined]) assert.equal(shownMessageText('assistant_message.sent', data), '')
    assert.equal(describeMessageSnapshot('user_message.sent', { text: '::: Answers', answers, answers_typed_text: 'mine' }).text, 'mine')
})

test('turn triggers show their text like a user message', () => {
    assert.ok(showsMessageText('turn_trigger.received'))
    const vm = describeMessageSnapshot('turn_trigger.received', { source: 'cron', text: 'Check the build\nthen report' })
    assert.deepEqual([vm.role, vm.excerpt, vm.hasMoreLines], ['user', 'Check the build…', true])
    assert.equal(describeMessageSnapshot('turn_trigger.received', { source: 'unknown' }).expandable, false)
})

test('a background task summary is plain text: no Markdown, the excerpt is its raw first line', () => {
    // The CLI writes this summary: a sentence, or the bare shell command; never Markdown.
    const text = 'cd /tmp && npm test 2>&1 | tail -30 # *not* _italic_\nsecond line'
    const vm = describeMessageSnapshot('turn_trigger.received', { source: 'background_task', text })
    assert.deepEqual([vm.plain, vm.text, vm.excerpt, vm.hasMoreLines], [true, text, 'cd /tmp && npm test 2>&1 | tail -30 # *not* _italic_…', true])
    const sentence = describeMessageSnapshot('turn_trigger.received', { source: 'background_task', text: 'Background command "x" completed (exit code 0)' })
    assert.deepEqual([sentence.excerpt, sentence.hasMoreLines], ['Background command "x" completed (exit code 0)', false])
    // Every other text stays Markdown.
    assert.equal(describeMessageSnapshot('turn_trigger.received', { source: 'cron', text: 'x' }).plain, false)
    assert.equal(describeMessageSnapshot('assistant_message.sent', { text: 'x' }).plain, false)
})
