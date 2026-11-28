import test from 'node:test'
import assert from 'node:assert/strict'
import * as Vue from 'vue'
import { compileComponent, makeRenderer, descendants, flush, virtualScroller } from '../../../../tests/helpers/scrollerComponentHarness.js'
import * as description from '../../../utils/timeline/describeEvent.js'
import * as parts from '../../../utils/timeline/parts.js'
import * as messageSnapshot from '../../../utils/timeline/messageSnapshot.js'
import { Message, MessageLabel } from '../../../../tests/helpers/timelineMessageComponent.js'
const Mention = compileComponent(new URL('../../timeline/TimelineSessionMention.vue', import.meta.url), {
    'vue-router': { RouterLink: { props: ['to'], setup: (_, { slots }) => () => Vue.h('a', slots.default?.()) }, useRoute: () => ({}) },
    '../../utils/sessionRoute': { sessionRouteLocation: session => ({ name: 'session', params: { sessionId: session.id } }) },
    '../../utils/sessions': { isSessionUnread: () => false },
    '../../utils/backgroundWork': { processStateTooltip: (label, state) => `${label} ${state.state}`, userTurnBackgroundShellCount: () => 0 },
    '../../providers': { getProviderLabel: provider => provider },
    '../../stores/data': { useDataStore: () => ({ getProcessState: () => null, getPendingRequests: () => [], getSession: () => undefined }) },
    '../ui/ProviderIcon.vue': { props: ['provider'], setup: props => () => Vue.h('i', props.provider) },
    '../ui/ProcessIndicator.vue': { props: ['state', 'unread'], setup: () => () => Vue.h('s') },
    '../ui/ScrollableText.vue': { props: ['text'], setup: props => () => Vue.h('div', props.text) },
})
const WordingPart = compileComponent(new URL('../../timeline/TimelineWordingPart.vue', import.meta.url), { './TimelineSessionMention.vue': Mention })
const ClampText = compileComponent(new URL('../../timeline/TimelineClampText.vue', import.meta.url), {})
const QuestionAnswers = compileComponent(new URL('../../timeline/TimelineQuestionAnswers.vue', import.meta.url), { './TimelineWordingPart.vue': WordingPart, './TimelineClampText.vue': ClampText })
const AppTooltip = { props: ['for', 'trigger'], setup: (_, { slots }) => () => Vue.h('span', { class: 'app-tooltip' }, slots.default?.()) }
const settings = Vue.reactive({ areMessageTimestampsShown: true, isTouchDevice: false })
const openedActions = []
const Line = compileComponent(new URL('../../timeline/TimelineEventLine.vue', import.meta.url), {
    '../../stores/settings': { useSettingsStore: () => settings }, '../ui/AppTooltip.vue': AppTooltip, './TimelineSessionMention.vue': Mention,
    '../../utils/timeline/peerActions': { openTimelineAction: action => openedActions.push(action) },
    '../../utils/timeline/parts': parts, './TimelineWordingPart.vue': WordingPart, './TimelineQuestionAnswers.vue': QuestionAnswers,
})
const Notice = compileComponent(new URL('./SessionEventNotice.vue', import.meta.url), {
    '../../../stores/settings': { useSettingsStore: () => settings },
    '../../../utils/timeline/describeEvent.js': description, '../../timeline/TimelineEventLine.vue': Line,
    '../../../utils/timeline/messageSnapshot.js': messageSnapshot,
    '../../timeline/TimelineMessage.vue': Message, '../../timeline/TimelineMessageLabel.vue': MessageLabel,
})
const event = (kind, extra = {}) => ({ id: 1, session_id: 's', kind, occurred_at: '2026-10-27T14:32:00.000000Z', precision: 'exact', actor: 'user', data: {}, ...extra })
const text = n => n.type === '#comment' ? '' : `${n.text ?? ''}${n.children.map(text).join('')}`
async function mount(t, data, context = Vue.shallowReactive({ sessions: {}, time: { locale: 'en-GB', timeZone: 'UTC' } }), inScroller = false) {
    const { renderer, root } = makeRenderer(), Scroller = inScroller ? virtualScroller() : null
    const rows = [{ lineNum: 'event:1', event: data }]
    const app = renderer.createApp({ setup: () => () => inScroller
        ? Vue.h(Scroller, { items: rows, itemKey: row => row.lineNum, itemMemo: () => [] }, { default: ({ item }) => Vue.h(Notice, { event: item.event, context }) })
        : Vue.h(Notice, { event: data, context }) })
    app.mount(root); t.after(() => app.unmount()); await flush(); return root
}
test('all selected families and unknown payloads render individual text notices with time', async t => {
    for (const kind of ['session.created', 'title.changed', 'settings.changed', 'process.started', 'process.ended', 'awaiting_input.started', 'awaiting_input.ended',
        'archived.started', 'archived.ended', 'hidden.started', 'hidden.ended', 'muted.started', 'muted.ended', 'tree_detached.started', 'tree_detached.ended', 'pinned.started', 'pinned.ended', 'future.changed']) {
        const root = await mount(t, event(kind, { data: null }))
        assert.equal(descendants(root, n => String(n.props.class).includes('timeline-time'))[0].text, '14:32')
        assert.equal(descendants(root, n => n.type === 'details' || n.type === 'summary').length, 0)
        assert.equal(descendants(root, n => String(n.props.class).includes('timeline-event-line')).length > 0, true)
        assert.equal(descendants(root, n => String(n.props.class).includes('timeline-row-card')).length, 0)
        if (kind === 'future.changed') assert.match(text(root), /future.changed/)
    }
})
test('estimated time, full rename values and multiline error remain accessible as plain text', async t => {
    const value = `<script>alert('x')</script>${'long title '.repeat(30)}`
    const root = await mount(t, event('title.changed', { precision: 'estimated', data: { old: value, new: 'next' } }))
    assert.equal(descendants(root, n => String(n.props.class).includes('timeline-time'))[0].text, '~14:32')
    assert.ok(descendants(root, n => String(n.props.title ?? '').includes(value)).length > 0, 'the full title is in the tooltip'); assert.equal(descendants(root, n => n.type === 'script').length, 0)
    const error = await mount(t, event('process.ended', { reason: 'error', data: { error: 'first\nsecond' } }))
    assert.ok(text(error).includes('first')); assert.equal(descendants(error, n => String(n.props.class).includes('timeline-row__expand')).length, 1)
})
test('stable reactive context updates actor links behind scroller memo', async t => {
    const context = Vue.shallowReactive({ sessions: { actor: { title: 'Before', project_id: 'p', provider: 'codex' } } })
    const root = await mount(t, event('settings.changed', { actor: 'agent', via: 'mcp_internal', actor_ref: 'actor' }), context, true)
    assert.ok(text(root).includes('Before')); assert.equal(descendants(root, n => n.type === 'a').length, 1)
    context.sessions = { actor: { title: 'After', project_id: 'p', provider: 'claude_code', hidden: true } }; await flush()
    assert.ok(text(root).includes('After')); assert.equal(descendants(root, n => n.type === 'a').length, 0)
})
test('the time follows the message timestamps setting; the wording is not semibold', async t => {
    settings.areMessageTimestampsShown = false
    t.after(() => { settings.areMessageTimestampsShown = true })
    const root = await mount(t, event('turn.started'))
    assert.equal(descendants(root, n => String(n.props.class).includes('timeline-time')).length, 0)
    assert.equal(descendants(root, n => String(n.props.class).includes('timeline-event-line--instance')).length, 0)
    settings.areMessageTimestampsShown = true
    const shown = await mount(t, event('turn.started'))
    assert.equal(descendants(shown, n => String(n.props.class).includes('timeline-time')).length, 1)
    assert.equal(descendants(shown, n => n.props?.class === 'app-tooltip').length, 1)
})
test('a chat notice of an ended question shows its answers block', async t => {
    const answers = [{ request_id: 'r', tool_name: 'AskUserQuestion', outcome: 'answered', answered_at: '2026-10-27T14:32:00Z', answerer: { source: 'widget', session_id: null }, message: null,
        questions: [{ id: '1', header: '', question: 'Database?', description: null, status: 'answered', options: ['PostgreSQL', 'SQLite'], text: null, value: null }] }]
    const root = await mount(t, event('awaiting_input.ended', { data: { request_type: 'ask_user_question', answers } }))
    const byClass = name => descendants(root, n => String(n.props.class ?? '').split(' ').includes(name))
    // Closed by default in the chat too: the wording opens it.
    assert.equal(byClass('timeline-question-answers').length, 0)
    byClass('timeline-answers-toggle')[0].props.onClick()
    await flush()
    const [block] = byClass('timeline-question-answers')
    assert.ok(block, 'the answers block is rendered')
    assert.equal(block.props.role, 'group')
    assert.equal(block.props['aria-label'], 'Answers')
    assert.match(text(block), /Database\?/)
    assert.match(text(block), /PostgreSQL SQLite/)
    const main = descendants(root, n => String(n.props.class ?? '').split(' ').includes('timeline-row-main'))[0]
    assert.ok(descendants(main, n => n === block).length === 1, 'the block is inside the main column')
})
test('a turn trigger notice with a text opens it like the Timeline: label toggle, chevron, first line, full text', async t => {
    const root = await mount(t, event('turn_trigger.received', { actor: 'system', data: { source: 'cron', text: 'Check the build\n\nThen report.' } }))
    const byClass = name => descendants(root, n => String(n.props.class ?? '').split(' ').includes(name))
    const [toggle] = byClass('timeline-message-label')
    assert.ok(toggle, 'the wording is the toggle of the text')
    assert.equal(text(toggle), 'Cron started')
    assert.equal(toggle.props['aria-expanded'], 'false')
    assert.equal(byClass('timeline-message-chevron')[0]?.props.name, 'chevron-down')
    assert.equal(text(byClass('timeline-message-excerpt')[0]), 'Check the build…')
    assert.equal(byClass('timeline-message-body').length, 0, 'closed by default')
    // Still a simple notice: no speech, no summary in the chat.
    assert.equal(byClass('timeline-message-speech').length, 0)
    assert.equal(byClass('timeline-message-summary').length, 0)

    toggle.props.onClick()
    await flush()
    assert.equal(byClass('timeline-message-label')[0].props['aria-expanded'], 'true')
    assert.equal(byClass('timeline-message-chevron')[0]?.props.name, 'chevron-up')
    const [body] = byClass('timeline-message-body')
    assert.ok(body, 'the full text is shown')
    assert.match(text(body), /Then report\./)
})

test('a background task notice opens its summary as plain text, not Markdown', async t => {
    const summary = 'cd /tmp && npm test 2>&1 | tail -30\n*kept* as typed'
    const root = await mount(t, event('turn_trigger.received', { actor: 'system', data: { source: 'background_task', text: summary } }))
    const byClass = name => descendants(root, n => String(n.props.class ?? '').split(' ').includes(name))
    byClass('timeline-message-label')[0].props.onClick()
    await flush()
    const [plain] = byClass('timeline-message-plain')
    assert.ok(plain, 'the summary is a plain text block')
    assert.equal(text(plain), summary)
    assert.equal(descendants(root, n => n.type === 'article').length, 0, 'no Markdown renderer')
})

test('a turn trigger notice without a text, and other notices, keep a plain line', async t => {
    for (const data of [event('turn_trigger.received', { actor: 'system', data: { source: 'unknown' } }), event('title.changed', { data: { old: 'a', new: 'b' } })]) {
        const root = await mount(t, data)
        const byClass = name => descendants(root, n => String(n.props.class ?? '').split(' ').includes(name))
        assert.equal(byClass('timeline-message-label').length, 0)
        assert.equal(byClass('timeline-message').length, 0)
    }
})

test('a peer notice opens its message from the chat', async t => {
    openedActions.length = 0
    const root = await mount(t, event('peer_message.delivered', { actor: 'user', data: { peer_id: 'pe1', message_pk: 42, title: 'Deploy notes', peer_label: 'Alice', redelivery: false } }))
    const [wording] = descendants(root, n => String(n.props.class).includes('timeline-wording--action'))
    assert.equal(wording.type, 'button')
    assert.equal(text(wording), 'Message from Alice delivered: Deploy notes')
    wording.props.onClick({ detail: 1 })
    assert.deepEqual(openedActions, [{ type: 'peer-message', messageId: 42 }])
})
