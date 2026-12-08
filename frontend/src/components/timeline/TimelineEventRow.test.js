import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import * as Vue from 'vue'
import { createPinia } from 'pinia'
import { Message, MessageLabel } from '../../../tests/helpers/timelineMessageComponent.js'
import { messageSummaryModule } from '../../../tests/helpers/messageSummaryHarness.js'
import * as speechModule from '../../stores/textToSpeech.js'
import { setSpeechPlayerFactory } from '../../utils/speechPlayer.js'
import { setPcmStreamPlayerFactory } from '../../utils/pcmStreamPlayer.js'

import { declarationsOf } from '../../../tests/helpers/cssDeclarations.js'
import { compileComponent, descendants, flush, makeRenderer } from '../../../tests/helpers/scrollerComponentHarness.js'
import * as describeEventModule from '../../utils/timeline/describeEvent.js'
import * as messageSnapshotModule from '../../utils/timeline/messageSnapshot.js'
import * as filtersModule from '../../utils/timeline/filters.js'
import * as partsModule from '../../utils/timeline/parts.js'
import { buildTimelineRows } from '../../utils/timeline/rows.js'

const RouterLink = { props: ['to'], setup: (props, { slots }) => () => Vue.h('a', { 'data-to': JSON.stringify(props.to) }, slots.default?.()) }
const ProviderIcon = { props: ['provider'], setup: (props) => () => Vue.h('i', { 'data-provider': props.provider }) }
const ProcessIndicator = { props: ['state', 'unread'], setup: (props) => () => Vue.h('s', { class: 'process', 'data-state': props.state, 'data-unread': String(!!props.unread) }) }
const ScrollableText = { props: ['text'], setup: (props) => () => Vue.h('div', { class: 'scrollable-text' }, props.text) }
const ProjectBadge = { props: ['projectId'], setup: (props) => () => Vue.h('b', props.projectId) }

const knownProjects = new Set(['p1'])
const loadedSessions = Vue.reactive({})
const processStates = Vue.reactive({})
const pendingRequests = Vue.reactive({})
const dataStore = {
    getProject: (id) => (knownProjects.has(id) ? { id } : null),
    getSession: id => loadedSessions[id],
    getProcessState: id => processStates[id] || null,
    getPendingRequests: id => pendingRequests[id] || [],
}
const route = { name: 'project', params: { projectId: 'p1' }, query: {} }

const Mention = compileComponent(new URL('./TimelineSessionMention.vue', import.meta.url), {
    'vue-router': { RouterLink, useRoute: () => route },
    '../../utils/sessionRoute': { sessionRouteLocation: (target) => ({ name: 'session', params: { projectId: 'p1', sessionId: target.id } }) },
    '../../utils/sessions': { isSessionUnread: (session) => !!session.unread },
    '../../utils/backgroundWork': { processStateTooltip: (label, state) => `${label} ${state.state}`, userTurnBackgroundShellCount: () => 0 },
    '../../providers': { getProviderLabel: (provider) => provider },
    '../../stores/data': { useDataStore: () => dataStore },
    '../ui/ProviderIcon.vue': ProviderIcon,
    '../ui/ProcessIndicator.vue': ProcessIndicator,
    '../ui/ScrollableText.vue': ScrollableText,
})
const WordingPart = compileComponent(new URL('./TimelineWordingPart.vue', import.meta.url), { './TimelineSessionMention.vue': Mention })
const ClampText = compileComponent(new URL('./TimelineClampText.vue', import.meta.url), {})
const QuestionAnswers = compileComponent(new URL('./TimelineQuestionAnswers.vue', import.meta.url), { './TimelineWordingPart.vue': WordingPart, './TimelineClampText.vue': ClampText })
const AppTooltip = { props: ['for', 'trigger'], setup: (_, { slots }) => () => Vue.h('span', { class: 'app-tooltip' }, slots.default?.()) }
/** The actions the event lines opened, in order (the real module dispatches window events). */
const openedActions = []
const peerActions = { openTimelineAction: (action) => openedActions.push(action) }
const Line = compileComponent(new URL('./TimelineEventLine.vue', import.meta.url), {
    '../../stores/settings': { useSettingsStore: () => ({ isTouchDevice: false }) },
    '../../utils/timeline/peerActions': peerActions,
    '../ui/AppTooltip.vue': AppTooltip,
    '../../utils/timeline/parts': partsModule,
    './TimelineSessionMention.vue': Mention,
    './TimelineWordingPart.vue': WordingPart,
    './TimelineQuestionAnswers.vue': QuestionAnswers,
})
const SpeechButton = compileComponent(new URL('../ui/TextToSpeechButton.vue', import.meta.url), {
    '../../stores/textToSpeech': speechModule,
    '../../composables/useToast': { toast: { error(message) { throw new Error(message) } } },
})
const TurnLine = compileComponent(new URL('./TimelineTurnLine.vue', import.meta.url), {
    'vue-i18n': { useI18n: () => ({ t: (key, params) => (params?.duration ? `${key}:${params.duration}` : key) }) },
    '../../composables/useSecondClock': { useSecondClock: () => Vue.ref(Date.parse('2026-10-14T12:01:00.000Z')) },
    '../../utils/date': { formatDuration: (seconds) => `${seconds}s` },
})
const Row = compileComponent(new URL('./TimelineEventRow.vue', import.meta.url), {
    'vue-router': { RouterLink },
    '../../composables/useMessageSummary.js': messageSummaryModule(),
    '../../stores/textToSpeech': speechModule,
    '../../constants': { SUMMARY_MIN_CHARS: 500 }, '../../utils/summaryIcon': { SUMMARY_ICON_SRC: 'summary.svg' }, '../../stores/data': { useDataStore: () => dataStore },
    '../../utils/timeline/describeEvent': describeEventModule,
    '../../utils/timeline/messageSnapshot': messageSnapshotModule,
    '../project/ProjectBadge.vue': ProjectBadge,
    './TimelineSessionMention.vue': Mention,
    './TimelineEventLine.vue': Line,
    './TimelineTurnLine.vue': TurnLine,
    './TimelineMessage.vue': Message,
    './TimelineMessageLabel.vue': MessageLabel,
    '../ui/TextToSpeechButton.vue': SpeechButton,
})

const sessions = {
    s1: { title: 'Fix the build', project_id: 'p1', provider: 'codex', hidden: false, archived: false },
    secret: { title: 'Hidden one', project_id: 'p1', provider: 'claude_code', hidden: true, archived: true },
    parent: { title: 'The parent', project_id: 'p1', provider: 'codex', hidden: false, archived: false },
}
let nextId = 1
const make = (kind, fields = {}) => ({
    id: nextId++, kind, occurred_at: '2026-10-14T14:32:07.000000Z', precision: 'exact', actor: 'agent', via: null,
    actor_ref: null, actor_name: null, reason: '', data: {}, session_id: 's1', project_id: 'p1', provider: 'codex', ...fields,
})

const rawText = (node) => node.type === '#comment' ? '' : `${node.text ?? ''}${node.children.map(rawText).join('')}`

/** The visible text: a tooltip's text is shown only on hover, never in the row's text. */
function textOf(node) {
    if (node.type === '#comment' || String(node.props.class ?? '') === 'app-tooltip') return ''
    return `${node.text ?? ''}${node.children.map(textOf).join('')}`
}

/** The links inside the session mentions (the project name is a link too). */
const sessionLinks = (root) => byClass(root, 'timeline-session').flatMap((mention) => descendants(mention, (n) => n.type === 'a'))

/** `emitted`: the `toggle-session` payloads of the row, in order. */
async function render(t, events, { scope = { kind: 'global' }, index = 0, sessionTable = sessions, sessionFilterId = null, emitted = [], pinia = createPinia(), turnRail = false } = {}) {
    const rows = buildTimelineRows(events, { sessions: sessionTable, scope, dayKeyOf: () => 'd', dayLabelOf: () => 'Day', turnRail })
        .filter((row) => row.type === 'event')
    const { renderer, root } = makeRenderer(140, node => { node.focus = () => { node.focused = true } })
    const context = { sessions: sessionTable, labelsFor: () => null, time: { locale: 'en-GB', timeZone: 'UTC' } }
    const app = renderer.createApp({
        render: () => Vue.h(Row, { row: rows[index], context, sessionFilterId, onToggleSession: (payload) => emitted.push(payload) }),
    })
    app.use(pinia)
    app.mount(root)
    t.after(() => app.unmount())
    await flush()
    return root
}

const byClass = (root, name) => descendants(root, (node) => String(node.props.class ?? '').split(' ').includes(name))
const classesOf = (node) => String(node.props.class ?? '')

test('a plain row: icon with severity, wording and the time on the right with the tooltip', async (t) => {
    const root = await render(t, [make('process.started', { data: { cause: 'resume', hybrid: true } })])
    const [row] = byClass(root, 'timeline-row')
    assert.match(classesOf(row), /timeline-row--success/)
    assert.equal(row.props['data-kind'], 'process.started')
    assert.equal(descendants(root, (n) => n.type === 'wa-icon' && String(n.props.class).includes('timeline-row-icon'))[0].props.name, 'play')
    assert.equal(textOf(byClass(root, 'timeline-wording')[0]), 'Process resumed hybrid CLI')
    assert.deepEqual(byClass(root, 'timeline-tag').map(textOf), ['hybrid CLI'])
    const [time] = byClass(root, 'timeline-time')
    assert.match(textOf(time), /^14:32/)
    // The time's tooltip shows the date in the format of the chat's message timestamps.
    assert.match(rawText(byClass(root, 'app-tooltip')[0]), /^10\/14\/2026, \d{2}:32:07 [AP]M$/)
})

test('the group head: a header line (provider icon, title link) above its own event line', async (t) => {
    const root = await render(t, [make('turn.started')])
    const [row] = byClass(root, 'timeline-row')
    assert.equal(byClass(root, 'timeline-row-header').length, 1)
    const [header] = byClass(root, 'timeline-row-header')
    const [line] = byClass(root, 'timeline-event-line')
    // The header is a line of its own, above the body that holds the event line (and its saved message).
    const [card] = row.children.filter((n) => n.type !== '#comment')
    assert.equal(classesOf(card), 'timeline-row-card')
    // Elements only: the space between the two lines is for a copy, it renders nothing between two blocks.
    assert.deepEqual(card.children.filter((n) => n.type !== '#comment' && n.type !== '#text').map(classesOf), ['timeline-row-header', 'timeline-row-body'])
    assert.equal(descendants(line, (n) => n === header).length, 0)
    const link = descendants(header, (n) => n.type === 'a')[0]
    assert.equal(JSON.parse(link.props['data-to']).params.sessionId, 's1')
    assert.equal(textOf(link), 'Fix the build')
    assert.equal(descendants(header, (n) => n.type === 'i')[0].props['data-provider'], 'codex')
    // The event line carries the event only: icon, wording, time; no session mention.
    assert.equal(byClass(line, 'timeline-session').length, 0)
    assert.equal(descendants(line, (n) => n.type === 'wa-icon' && classesOf(n).includes('timeline-row-icon')).length, 1)
    assert.equal(byClass(line, 'timeline-time').length, 1)
})

const at = (second) => `2026-10-14T12:00:${String(second).padStart(2, '0')}.000000Z`
const turnEvents = () => [
    make('turn.ended', { occurred_at: at(40) }), make('assistant_message.sent', { occurred_at: at(30) }), make('turn.started', { occurred_at: at(10) }),
]

test('a turn on a rail: the end row is a sentence with the duration, the start row a stub, the others sit on the line', async (t) => {
    const events = turnEvents()
    const end = await render(t, events, { turnRail: true, index: 0 })
    const [endLine] = byClass(end, 'timeline-turn-line--end')
    assert.equal(textOf(endLine), 'session.timeline.turnEndedIn:30s')
    assert.equal(byClass(end, 'timeline-event-line').length, 0, 'no event line: the sentence replaces it')
    assert.equal(byClass(end, 'timeline-row-body')[0].props['data-rail-up'] ?? null, null)
    assert.equal(byClass(end, 'timeline-row-body')[0].props['data-rail-down'], 'solid')

    const inside = await render(t, events, { turnRail: true, index: 1 })
    assert.equal(byClass(inside, 'timeline-event-line').length, 1)
    assert.equal(byClass(inside, 'timeline-row-body')[0].props['data-rail-up'], 'solid')
    assert.equal(byClass(inside, 'timeline-row-body')[0].props['data-rail-down'], 'solid')

    const start = await render(t, events, { turnRail: true, index: 2 })
    const [startLine] = byClass(start, 'timeline-turn-line--start')
    assert.equal(byClass(start, 'timeline-turn-text').length, 0, 'no text on the start stub')
    assert.equal(textOf(startLine), 'session.timeline.turnStarted', 'a name for a screen reader, out of sight')
    assert.equal(byClass(start, 'timeline-row-body')[0].props['data-rail-up'], 'solid')
    assert.equal(byClass(start, 'timeline-row-body')[0].props['data-rail-down'] ?? null, null)
})

// A real stopped turn: an automatic row (`actor` system, the `kill_reason` or "error" as its reason).
const stoppedTurnEnd = (fields = {}) => make('turn.ended', { actor: 'system', reason: 'error', data: { stop_error: 'auth' }, ...fields })

test('a stopped turn on a rail: the error wording with its duration and the category tag', async (t) => {
    const events = [stoppedTurnEnd({ occurred_at: at(40) }), make('assistant_message.sent', { occurred_at: at(30) }), make('turn.started', { occurred_at: at(10) })]
    const end = await render(t, events, { turnRail: true, index: 0 })
    assert.equal(textOf(byClass(end, 'timeline-turn-text')[0]).startsWith('session.timeline.turnStoppedAfter:30s'), true)
    const [tag] = byClass(end, 'timeline-tag')
    assert.deepEqual([textOf(tag), tag.props.variant], ['Login required', 'danger'])
    assert.match(classesOf(byClass(end, 'timeline-row')[0]), /timeline-row--danger/)
    const plain = await render(t, turnEvents(), { turnRail: true, index: 0 })
    assert.equal(byClass(plain, 'timeline-tag').length, 0)
})

test('a stopped turn on a rail with no duration: the error wording alone and the category tag', async (t) => {
    // Its start is not on the page and the server gave no start time: no duration.
    const end = await render(t, [stoppedTurnEnd({ occurred_at: at(40), data: { stop_error: 'limit' } })], { turnRail: true, index: 0 })
    assert.equal(textOf(byClass(end, 'timeline-turn-text')[0]), 'session.timeline.turnStopped Usage limit')
    assert.deepEqual(byClass(end, 'timeline-tag').map(textOf), ['Usage limit'])
})

test('a running turn: its synthetic top row says how long the turn runs', async (t) => {
    const root = await render(t, [make('assistant_message.sent', { occurred_at: at(30) }), make('turn.started', { occurred_at: at(10) })], { turnRail: true, index: 0 })
    // The clock of the harness is one minute after 12:00:00: 60 - 10 seconds.
    assert.equal(textOf(byClass(root, 'timeline-turn-text')[0]), 'session.timeline.turnRunningFor:50s')
})

test('without the rail, the turn boundaries are plain event lines', async (t) => {
    const root = await render(t, turnEvents(), { index: 0 })
    assert.equal(byClass(root, 'timeline-turn-line').length, 0)
    assert.equal(byClass(root, 'timeline-event-line').length, 1)
    assert.equal(byClass(root, 'timeline-row-body')[0].props['data-rail-up'] ?? null, null)
})

test('the header title is one truncating line with the full title as tooltip, link or plain text', async (t) => {
    const long = 'A very long session title that will never fit on one narrow mobile line'
    const linked = await render(t, [make('turn.started')], { sessionTable: { s1: { ...sessions.s1, title: long } } })
    const [title] = byClass(byClass(linked, 'timeline-row-header')[0], 'timeline-session-title')
    assert.equal(title.type, 'a')
    assert.equal(title.props.title, long)
    assert.match(classesOf(byClass(linked, 'timeline-session')[0]), /timeline-session--truncate/)
    const plain = await render(t, [make('turn.started', { session_id: 'secret', provider: 'claude_code' })])
    const [plainTitle] = byClass(byClass(plain, 'timeline-row-header')[0], 'timeline-session-title')
    assert.equal(plainTitle.type, 'span')
    assert.equal(plainTitle.props.title, 'Hidden one')
})

test('the mention inside the wording keeps the plain variant; the author label cuts its title with the full one as tooltip', async (t) => {
    const created = await render(t, [make('session.created', { actor: 'user', via: 'ui', data: { origin: 'twicc', spawned_by: 'parent' } })])
    const [inWording] = byClass(byClass(created, 'timeline-wording')[0], 'timeline-session')
    assert.doesNotMatch(classesOf(inWording), /timeline-session--(truncate|ellipsis)/)
    assert.equal(byClass(inWording, 'timeline-session-title')[0].props.title ?? null, null)
    const labelled = await render(t, [make('archived.started', { actor: 'agent', via: 'cli', actor_ref: 'parent' })])
    const [byAuthor] = byClass(byClass(labelled, 'timeline-author')[0], 'timeline-session')
    assert.match(classesOf(byAuthor), /timeline-session--ellipsis/)
    assert.doesNotMatch(classesOf(byAuthor), /timeline-session--truncate/)
    assert.equal(byClass(byAuthor, 'timeline-session-title')[0].props.title, 'The parent')
})

test('the author line CSS: a line of its own that never wraps; the session title shrinks, "by" and the source do not', () => {
    const line = readFileSync(new URL('./TimelineEventLine.vue', import.meta.url), 'utf8')
    const style = line.slice(line.indexOf('<style'))
    const author = declarationsOf(style, '.timeline-author')
    assert.deepEqual(['display', 'white-space', 'min-width'].map((name) => author.get(name)), ['flex', 'nowrap', '0'])
    assert.equal(declarationsOf(style, '.timeline-author-text').get('flex'), 'none')
    const alone = declarationsOf(style, '.timeline-author-text:only-child')
    assert.deepEqual(['flex', 'overflow', 'text-overflow'].map((name) => alone.get(name)), ['0 1 auto', 'hidden', 'ellipsis'])
    const mention = readFileSync(new URL('./TimelineSessionMention.vue', import.meta.url), 'utf8')
    assert.equal(declarationsOf(mention, '.timeline-session--ellipsis').get('flex'), '0 1 auto')
    const title = declarationsOf(mention, '.timeline-session--ellipsis .timeline-session-title')
    // The cut itself (ellipsis, touch scroll) is drawn by ScrollableText inside the title.
    assert.deepEqual(['display', 'min-width'].map((name) => title.get(name)), ['block', '0'])
})

test('a following row has no header, and its event line has the same indent as the head one', async (t) => {
    const root = await render(t, [make('turn.ended', { occurred_at: '2026-10-14T14:32:09.000000Z', data: { background_work: null } }), make('turn.started')], { index: 1 })
    assert.doesNotMatch(classesOf(byClass(root, 'timeline-row')[0]), /timeline-row--indented/, 'no class without a rule')
    assert.equal(byClass(root, 'timeline-row-header').length, 0)
    assert.equal(byClass(root, 'timeline-session').length, 0)
    assert.match(classesOf(byClass(root, 'timeline-event-line')[0]), /timeline-event-line--indented/)
})

test('an instance event is one line: no header, not indented, the instance class for its semibold wording', async (t) => {
    const root = await render(t, [make('backend.started', { session_id: null, project_id: null, provider: null, actor: 'system', data: {} })])
    const [row] = byClass(root, 'timeline-row')
    assert.match(classesOf(row), /timeline-row--instance/)
    assert.equal(byClass(root, 'timeline-row-header').length, 0)
    const [line] = byClass(root, 'timeline-event-line')
    assert.doesNotMatch(classesOf(line), /timeline-event-line--indented/)
    assert.equal(byClass(line, 'timeline-time').length, 1)
})

test('every event line has its time: head, following and instance rows', async (t) => {
    const events = [
        make('turn.ended', { occurred_at: '2026-10-14T14:32:09.000000Z', data: { background_work: null } }),
        make('turn.started'),
        make('backend.started', { session_id: null, project_id: null, provider: null, actor: 'system', data: {} }),
    ]
    for (const index of [0, 1, 2]) {
        const root = await render(t, events, { index })
        const lines = byClass(root, 'timeline-event-line')
        assert.equal(lines.length, 1, `row ${index}`)
        assert.equal(byClass(lines[0], 'timeline-time').length, 1, `row ${index}`)
        assert.match(textOf(byClass(lines[0], 'timeline-time')[0]), /^\d\d:\d\d$/, `row ${index}`)
    }
})

const onlyControls = (root) => byClass(root, 'timeline-row-only')

test('a head row has an "Only this session" control after the title, before the project, not pressed', async (t) => {
    const root = await render(t, [make('turn.started')])
    const [header] = byClass(root, 'timeline-row-header')
    const [control] = onlyControls(header)
    assert.equal(control.type, 'button')
    assert.equal(control.props.type, 'button')
    assert.equal(control.props['aria-pressed'], 'false')
    assert.equal(control.props.title, 'Only this session')
    // The visible part is the filter icon (no label: hidden from assistive tech); the name is a visually hidden text.
    const [icon] = descendants(control, (n) => n.type === 'wa-icon')
    assert.deepEqual([icon.props.name, icon.props.label], ['filter', undefined])
    assert.deepEqual(byClass(control, 'timeline-row-only-text').map(textOf), ['Only this session'])
    // The header's flex items, in order: the title, the control, the project.
    const items = header.children.filter((n) => n.type !== '#comment' && n.type !== '#text')
    const name = (n) => ['timeline-session', 'timeline-row-only', 'timeline-project'].find((c) => classesOf(n).split(' ').includes(c))
    assert.deepEqual(items.map(name), ['timeline-session', 'timeline-row-only', 'timeline-project'])
    // Only the head row carries it: one per block.
    assert.equal(onlyControls(root).length, 1)
})

test('with the session filter on the row\'s session, the control is pressed: same name, the tooltip says what a click does', async (t) => {
    const states = [[null, 'false', 'Only this session'], ['s1', 'true', 'Show every session'], ['parent', 'false', 'Only this session']]
    for (const [sessionFilterId, pressed, tooltip] of states) {
        const [control] = onlyControls(await render(t, [make('turn.started')], { sessionFilterId }))
        // A toggle button keeps its name in both states (WAI-ARIA APG): `aria-pressed` alone carries the state.
        assert.deepEqual(byClass(control, 'timeline-row-only-text').map(textOf), ['Only this session'], `filter ${sessionFilterId}`)
        assert.equal(control.props['aria-pressed'], pressed, `filter ${sessionFilterId}`)
        assert.equal(control.props.title, tooltip, `filter ${sessionFilterId}`)
        assert.equal(control.props['aria-label'], undefined, 'the name is the hidden text')
    }
})

test('a click emits toggle-session with the id and the side-table title, pressed or not', async (t) => {
    const emitted = []
    const root = await render(t, [make('turn.started')], { emitted })
    onlyControls(root)[0].props.onClick()
    assert.equal(emitted.length, 1)
    assert.deepEqual(Object.entries(emitted[0]), [['id', 's1'], ['title', 'Fix the build']])
    const pressedEmitted = []
    const pressed = await render(t, [make('turn.started')], { sessionFilterId: 's1', emitted: pressedEmitted })
    onlyControls(pressed)[0].props.onClick()
    assert.deepEqual(Object.entries(pressedEmitted[0]), [['id', 's1'], ['title', 'Fix the build']])
})

test('an untitled session emits title null (not the full id of the header), and its pill shows the short id', async (t) => {
    const untitled = { 'abcdef0123456789': { title: '', project_id: 'p1', provider: 'codex', hidden: false, archived: false } }
    for (const sessionTable of [untitled, {}]) {
        const emitted = []
        const root = await render(t, [make('turn.started', { session_id: 'abcdef0123456789' })], { sessionTable, emitted })
        // The header itself shows the full id.
        assert.equal(textOf(byClass(root, 'timeline-session-title')[0]), 'abcdef0123456789')
        onlyControls(root)[0].props.onClick()
        assert.deepEqual(Object.entries(emitted[0]), [['id', 'abcdef0123456789'], ['title', null]])
        const filters = { ...filtersModule.createFilters(), session: emitted[0] }
        const pills = filtersModule.groupPills(filters, { providerLabel: (p) => p })
        assert.equal(pills.length, 1)
        assert.deepEqual([pills[0].group, pills[0].label, pills[0].shown.join()], ['session', 'Session', 'abcdef01'])
    }
})

test('a following row and an instance row have no "Only this session" control', async (t) => {
    const following = await render(t, [make('turn.ended', { occurred_at: '2026-10-14T14:32:09.000000Z', data: { background_work: null } }), make('turn.started')], { index: 1 })
    assert.equal(onlyControls(following).length, 0)
    const instance = await render(t, [make('backend.started', { session_id: null, project_id: null, provider: null, actor: 'system', data: {} })])
    assert.equal(onlyControls(instance).length, 0)
    assert.equal(descendants(instance, (n) => n.type === 'button').length, 0)
})

test('the "Only this session" CSS: a native button reset, never copied, hidden until hover or focus only with a hover pointer', () => {
    const row = readFileSync(new URL('./TimelineEventRow.vue', import.meta.url), 'utf8')
    const style = row.slice(row.indexOf('<style'))
    const control = declarationsOf(style, '.timeline-row-only')
    // Web Awesome's native.css makes every <button> a form control: reset like the error toggle.
    assert.deepEqual(['appearance', 'border', 'background', 'padding', 'height', 'flex'].map((name) => control.get(name)),
        ['none', 'none', 'none', 'var(--wa-space-3xs)', 'auto', '0 0 auto'])
    // Visible by default (a touch screen has no hover): never hidden outside the hover media query.
    assert.ok(!control.has('opacity') && !control.has('visibility') && control.get('display') !== 'none')
    assert.ok(!/\n\.timeline-row-only[^{]*\{[^}]*opacity:\s*0[;\s]/.test(style.slice(0, style.indexOf('@media (hover: hover)'))))
    // A copy of the row never gets its label.
    assert.deepEqual([control.get('-webkit-user-select'), control.get('user-select')], ['none', 'none'])
    // With a hover pointer: hidden until the header is hovered or the control has the keyboard focus (or is pressed).
    const start = style.indexOf('@media (hover: hover) {')
    assert.notEqual(start, -1)
    const media = style.slice(start, style.indexOf('\n}', start)).replace(/\n {4}/g, '\n')
    assert.equal(declarationsOf(media, '.timeline-row-only').get('opacity'), '0')
    const shown = declarationsOf(media, '.timeline-row-header:hover .timeline-row-only,\n.timeline-row-only:focus-visible,\n.timeline-row-only[aria-pressed="true"]')
    assert.equal(shown.get('opacity'), '1')
    assert.equal(declarationsOf(style, '.timeline-row-only:focus-visible').get('outline'), 'var(--wa-focus-ring)')
    // The hidden text stays in the flow (no position): the positioned pattern is blockified.
    const text = declarationsOf(style, '.timeline-row-only-text')
    assert.deepEqual(['display', 'width', 'height', 'overflow', 'clip-path', 'white-space'].map((name) => text.get(name)),
        ['inline-block', '1px', '1px', 'hidden', 'inset(50%)', 'nowrap'])
    assert.ok(!text.has('position'))
})

test('current state icons precede the header title without changing session links', async (t) => {
    const stateIcons = root => descendants(byClass(root, 'timeline-row-header')[0], n => n.type === 'wa-icon'
        && ['box-archive', 'bell-slash', 'thumbtack'].includes(n.props.name))
    const hidden = await render(t, [make('turn.started', { session_id: 'secret', provider: 'claude_code' })])
    assert.equal(sessionLinks(hidden).length, 0)
    assert.equal(textOf(byClass(hidden, 'timeline-session-title--plain')[0]), 'Hidden one')
    assert.deepEqual(stateIcons(hidden).map(n => n.props.name), ['box-archive'])
    const current = { s1: { ...sessions.s1, archived: true, mute_on_user_turn: true, pinned: 'workspace' } }
    const root = await render(t, [make('turn.started')], { sessionTable: current })
    assert.equal(sessionLinks(root).length, 1)
    assert.deepEqual(stateIcons(root).map(n => [n.props.name, n.props.label]),
        [['box-archive', 'Archived'], ['bell-slash', 'Muted'], ['thumbtack', 'Pinned']])
    const [mention] = byClass(root, 'timeline-session')
    const elements = mention.children.filter(n => !String(n.type).startsWith('#'))
    assert.ok(elements.indexOf(byClass(root, 'timeline-session-states')[0]) < elements.indexOf(sessionLinks(root)[0]))
})

test('header state follows live session changes while the historical event stays unchanged', async (t) => {
    loadedSessions.s1 = { archived: false, mute_on_user_turn: false, pinned: null }
    t.after(() => { delete loadedSessions.s1 })
    const root = await render(t, [make('archived.started')], {
        sessionTable: { s1: { ...sessions.s1, archived: true } },
    })
    const headerIcons = () => byClass(byClass(root, 'timeline-row-header')[0], 'session-state-icon')
    const eventLine = byClass(root, 'timeline-event-line')[0]
    assert.equal(headerIcons().length, 0, 'loaded current state wins over an older response')
    const originalText = textOf(eventLine)
    assert.equal(byClass(eventLine, 'timeline-row-icon')[0].props.name, 'box-archive')
    Object.assign(loadedSessions.s1, { archived: true, mute_on_user_turn: true, pinned: 'all' })
    await flush()
    assert.equal(headerIcons().length, 3)
    Object.assign(loadedSessions.s1, { archived: false, mute_on_user_turn: false, pinned: null })
    await flush()
    assert.equal(headerIcons().length, 0)
    assert.equal(textOf(eventLine), originalText)
    assert.equal(byClass(eventLine, 'timeline-row-icon')[0].props.name, 'box-archive')
})

test('the header shows the live process state after the title', async (t) => {
    const indicators = root => byClass(byClass(root, 'timeline-row-header')[0], 'timeline-session-process')
    t.after(() => { delete processStates.s1; delete pendingRequests.s1 })
    const root = await render(t, [make('turn.started')])
    assert.equal(indicators(root).length, 0, 'no process, nothing to show')
    processStates.s1 = { state: 'assistant_turn' }
    await flush()
    const [indicator] = indicators(root)
    assert.equal(indicator.props['data-state'], 'assistant_turn')
    const [mention] = byClass(root, 'timeline-session')
    const elements = mention.children.filter(n => !String(n.type).startsWith('#'))
    assert.ok(elements.indexOf(sessionLinks(root)[0]) < elements.indexOf(indicator))
    pendingRequests.s1 = [{}]
    await flush()
    assert.equal(indicators(root)[0].props.name, 'hand')
    delete pendingRequests.s1
    processStates.s1 = { state: 'dead' }
    await flush()
    assert.equal(indicators(root).length, 0, 'a dead process shows nothing')
})

test('a cut title is a ScrollableText, a plain mention title is not', async (t) => {
    const root = await render(t, [make('turn.started')])
    const [header] = byClass(root, 'timeline-row-header')
    assert.equal(textOf(byClass(byClass(header, 'timeline-session-title')[0], 'scrollable-text')[0]), 'Fix the build')
})

test('a session with no entry shows its id as plain text', async (t) => {
    const root = await render(t, [make('turn.started', { session_id: 'purged-session-id' })], { sessionTable: {} })
    assert.equal(sessionLinks(root).length, 0)
    assert.equal(textOf(byClass(root, 'timeline-session-title')[0]), 'purged-session-id')
})

test('the project name: a link on a global page, plain text for an unknown project, absent on a worktree page', async (t) => {
    const global = await render(t, [make('turn.started')])
    const links = descendants(global, (n) => n.type === 'a')
    assert.equal(JSON.parse(links[1].props['data-to']).params.projectId, 'p1')
    assert.equal(sessionLinks(global).length, 1)
    assert.equal(descendants(global, (n) => n.type === 'b')[0].text, 'p1')
    assert.equal(byClass(byClass(global, 'timeline-row-header')[0], 'timeline-project').length, 1, 'the project is on the header line')
    const unknown = await render(t, [make('turn.started', { project_id: 'gone' })])
    assert.equal(descendants(unknown, (n) => n.type === 'a').length, 1, 'the session link only')
    assert.equal(textOf(byClass(unknown, 'timeline-project--plain')[0]), 'gone')
    const worktree = await render(t, [make('turn.started')], { scope: { kind: 'worktree', projectId: 'p1' } })
    assert.equal(byClass(worktree, 'timeline-project').length, 0)
    assert.equal(byClass(worktree, 'timeline-row-header').length, 1, 'the header stays, without the project')
})

test('the author label follows the wording, and an agent label links its session', async (t) => {
    const root = await render(t, [make('archived.started', { actor: 'agent', via: 'cli', actor_ref: 's1' })])
    assert.equal(textOf(byClass(root, 'timeline-author')[0]), 'by Fix the build (CLI)')
    assert.equal(descendants(byClass(root, 'timeline-author')[0], (n) => n.type === 'a').length, 1)
    assert.equal(byClass(root, 'timeline-row-header').length, 1)
})

test('no marker anywhere: the session of an author label and a parent carry none either', async (t) => {
    // The actor is a hidden AND archived session; the parent of session.created is archived too.
    const table = { ...sessions, parent: { ...sessions.parent, archived: true } }
    const labelled = await render(t, [make('archived.started', { actor: 'agent', via: 'cli', actor_ref: 'secret' })], { sessionTable: table })
    assert.equal(textOf(byClass(labelled, 'timeline-author')[0]), 'by Hidden one (CLI)')
    assert.equal(byClass(labelled, 'timeline-marker').length, 0)
    const created = await render(t, [make('session.created', { actor: 'user', via: 'ui', data: { origin: 'twicc', spawned_by: 'parent' } })], { sessionTable: table })
    assert.equal(byClass(created, 'timeline-marker').length, 0)
})

test('the parent of session.created is rendered as a session mention with its link', async (t) => {
    const root = await render(t, [make('session.created', { actor: 'user', via: 'ui', data: { origin: 'twicc', spawned_by: 'parent' } })])
    const wording = byClass(root, 'timeline-wording')[0]
    assert.equal(textOf(wording), 'Session created by The parent')
    const link = descendants(wording, (n) => n.type === 'a')[0]
    assert.equal(JSON.parse(link.props['data-to']).params.sessionId, 'parent')
})

test('the source tag, the background-work badge and the estimated time', async (t) => {
    const tag = await render(t, [make('title.changed', { data: { source: 'auto', new: 'T', old: null } })])
    assert.equal(textOf(byClass(tag, 'timeline-tag')[0]), 'automatic')
    const badge = await render(t, [make('turn.ended', { data: { background_work: { subagents: 2, shells: 0, monitors: 0, scheduled_wakeup_at: null, goal: false } } })])
    const [element] = descendants(badge, (n) => n.type === 'wa-badge')
    assert.deepEqual([textOf(element), element.props.variant, element.props.appearance], ['2 subagents', 'warning', 'outlined'])
    const estimated = await render(t, [make('process.ended', { reason: 'lost', precision: 'estimated' })])
    const [time] = byClass(estimated, 'timeline-time')
    assert.equal(textOf(time), '~14:32')
    assert.match(classesOf(time), /timeline-time--estimated/)
})

test('an error shows its first line, with the rest behind an expand control', async (t) => {
    const root = await render(t, [make('process.ended', { reason: 'error', data: { error: 'Boom\nat file.js:1' } })])
    const [firstLine] = byClass(root, 'timeline-error-line')
    assert.equal(firstLine.type, 'span')
    assert.equal(textOf(firstLine), 'Boom')
    assert.equal(byClass(root, 'timeline-error-rest').length, 0)
    const [toggle] = byClass(root, 'timeline-row__expand')
    assert.equal(textOf(toggle), 'Show more')
    assert.equal(toggle.props['aria-expanded'], 'false')
    toggle.props.onClick()
    await flush()
    const expandedToggle = byClass(root, 'timeline-row__expand')[0]
    assert.equal(expandedToggle.props['aria-expanded'], 'true')
    assert.equal(expandedToggle.props['aria-controls'], byClass(root, 'timeline-error-rest')[0].props.id)
    assert.equal(textOf(byClass(root, 'timeline-error-rest')[0]), 'at file.js:1')
    assert.equal(textOf(byClass(root, 'timeline-row__expand')[0]), 'Show less')
})

test('an error with a single line has no expand control', async (t) => {
    const root = await render(t, [make('process.ended', { reason: 'error', data: { error: 'Boom' } })])
    assert.equal(byClass(root, 'timeline-row__expand').length, 0)
    // The only button left is the header's "Only this session".
    assert.deepEqual(descendants(root, (n) => n.type === 'button').map(classesOf), ['timeline-row-only'])
})

test('strings from data are text, never markup', async (t) => {
    const hostile = '<img src=x onerror=alert(1)>'
    const root = await render(t, [
        make('title.changed', { data: { source: 'user', new: hostile, old: null }, actor: 'external', via: 'mcp_external', actor_name: hostile }),
    ])
    assert.equal(descendants(root, (n) => n.type === 'img').length, 0)
    assert.ok(textOf(byClass(root, 'timeline-wording')[0]).includes(hostile))
    assert.ok(textOf(byClass(root, 'timeline-author')[0]).includes(hostile))
    for (const file of ['TimelineEventRow.vue', 'TimelineSessionMention.vue', 'TimelineWordingPart.vue']) {
        assert.ok(!readFileSync(new URL(`./${file}`, import.meta.url), 'utf8').includes('v-html'), file)
    }
})

test('an unknown kind does not break the row', async (t) => {
    const root = await render(t, [make('plan.approved', { data: 'garbage' })])
    assert.equal(textOf(byClass(root, 'timeline-wording')[0]), 'plan.approved')
})

test('the layout CSS: a fixed time column that never wraps, a wrapping text column, a truncating header title', () => {
    const row = readFileSync(new URL('./TimelineEventLine.vue', import.meta.url), 'utf8')
    const line = declarationsOf(row, '.timeline-event-line')
    assert.equal(line.get('display'), 'grid')
    assert.equal(line.get('grid-template-columns'), 'var(--timeline-icon-width) minmax(0, 1fr) auto')
    assert.equal(line.get('align-items'), 'start')
    const time = declarationsOf(row, '.timeline-time')
    assert.equal(time.get('white-space'), 'nowrap')
    assert.equal(time.get('font-variant-numeric'), 'tabular-nums')
    // The width of the locale's widest time on every line (the sizer the panel sets), so the text column ends at the
    // same place: an invisible line of no height after the text (the time keeps the baseline of its text).
    assert.ok(!time.has('min-width'), 'no fixed width in characters: a 12-hour time is wider')
    const sizer = declarationsOf(row, '.timeline-time::after')
    assert.deepEqual(['content', 'display', 'height', 'overflow', 'visibility', 'white-space'].map((name) => sizer.get(name)),
        ['var(--timeline-time-sizer, "")', 'block', '0', 'hidden', 'hidden', 'pre'])
    const indented = declarationsOf(row, '.timeline-event-line--indented')
    assert.equal(indented.get('--timeline-line-indent'), 'var(--timeline-event-indent, calc(var(--timeline-provider-width, 0rem) + var(--timeline-provider-gap, 0rem)))')
    assert.equal(indented.get('padding-inline-start'), 'var(--timeline-line-indent)')
    const mention = readFileSync(new URL('./TimelineSessionMention.vue', import.meta.url), 'utf8')
    const title = declarationsOf(mention, '.timeline-session--truncate .timeline-session-title')
    assert.deepEqual([title.get('display'), title.get('min-width')], ['block', '0'])
})

test('the event icon and the time sit on the first text line, whatever the lines of a button wording', () => {
    const row = readFileSync(new URL('./TimelineEventLine.vue', import.meta.url), 'utf8')
    const icon = declarationsOf(row, '.timeline-row-icon')
    // Not baseline-aligned: a <button> wording is an inline-block, its baseline is its LAST line.
    assert.ok(!icon.has('align-self') || icon.get('align-self') === 'start', icon.get('align-self'))
    assert.ok(!icon.has('height'))
    assert.equal(icon.get('margin-block-start'), 'calc((var(--timeline-first-line) - 1em) / 2)')
    assert.equal(declarationsOf(row, '.timeline-time').get('margin-block-start'), 'calc((var(--timeline-first-line) - 1lh) / 2)')
    // The main column is an inline flow: the badge sits on the text baseline (Web Awesome puts it on `middle`).
    assert.equal(declarationsOf(row, '.timeline-badge').get('vertical-align'), 'baseline')
})

test('the main column CSS: one inline flow, so its real spaces are rendered and copied; the error detail on its own line', () => {
    const row = readFileSync(new URL('./TimelineEventLine.vue', import.meta.url), 'utf8')
    const style = row.slice(row.indexOf('<style'))
    const main = declarationsOf(style, '.timeline-row-main')
    assert.ok(!main.has('display') && !main.has('column-gap'), 'no flex items: a copy would drop the spaces between them')
    assert.equal(main.get('overflow-wrap'), 'anywhere')
    // The old flex gaps, with the real space (about 4px) counted: 12px before the badge, 8px before the error toggle.
    for (const [selector, margin] of [['.timeline-badge', 'var(--wa-space-xs)'], ['.timeline-row__expand', 'var(--wa-space-2xs)']]) {
        assert.equal(declarationsOf(style, selector).get('margin-inline-start'), margin, selector)
    }
    assert.equal(declarationsOf(style, '.timeline-error').get('display'), 'block')
    // The expanded rest keeps the old 8px gap under the first line (the error is a block now, no flex gap).
    assert.match(style, /\n\.timeline-error-rest \{\s*margin: var\(--wa-space-xs\) 0 0;/)
    // The native <button> styles of Web Awesome (inline-flex, form-control height) are reset to an inline box of text.
    const toggle = declarationsOf(style, '.timeline-row__expand')
    assert.deepEqual([toggle.get('display'), toggle.get('vertical-align'), toggle.get('height')], ['inline-block', 'baseline', 'auto'])
})

test('a session row is a part of its block card: the head opens it, the last row closes it; an instance row is no card', async (t) => {
    const three = [
        make('turn.ended', { occurred_at: '2026-10-14T14:32:09.000000Z', data: { background_work: null } }),
        make('turn.started', { occurred_at: '2026-10-14T14:32:08.000000Z' }),
        make('turn.started'),
    ]
    const rowOf = async (events, index) => byClass(await render(t, events, { index }), 'timeline-row')[0]
    const flags = (row) => ['block', 'head', 'last'].filter((flag) => classesOf(row).split(' ').includes(`timeline-row--${flag}`))
    assert.deepEqual(flags(await rowOf(three, 0)), ['block', 'head'])
    assert.deepEqual(flags(await rowOf(three, 1)), ['block'])
    assert.deepEqual(flags(await rowOf(three, 2)), ['block', 'last'])
    assert.deepEqual(flags(await rowOf([make('turn.started')], 0)), ['block', 'head', 'last'], 'a one-row block is head and end at once')
    const instance = await rowOf([make('backend.started', { session_id: null, project_id: null, provider: null, actor: 'system', data: {} })], 0)
    assert.deepEqual(flags(instance), [])
    // The card is one box inside the row: the header line and the event line both sit in it.
    const head = await render(t, three, { index: 0 })
    const [card] = byClass(head, 'timeline-row-card')
    assert.equal(byClass(card, 'timeline-row-header').length, 1)
    assert.equal(byClass(card, 'timeline-event-line').length, 1)
})

test('the block card CSS: the block-card colours, the border and radius of an outlined wa-card, drawn in parts across the rows, without a state border', () => {
    const row = readFileSync(new URL('./TimelineEventRow.vue', import.meta.url), 'utf8')
    const style = row.slice(row.indexOf('<style'))
    // The colours of the block cards (the Orchestration cards, the home's cards); the panel border width, style and
    // radius of an outlined wa-card.
    assert.equal(declarationsOf(style, '.timeline-row').get('--timeline-card-border'),
        'var(--wa-panel-border-width) var(--wa-panel-border-style) var(--block-card-border)')
    const card = declarationsOf(style, '.timeline-row--block .timeline-row-card')
    assert.equal(card.get('background'), 'var(--block-card-bg)')
    assert.equal(card.get('border-inline'), 'var(--timeline-card-border)')
    assert.equal(card.get('padding-inline'), 'var(--timeline-card-padding)')
    const head = declarationsOf(style, '.timeline-row--head .timeline-row-card')
    assert.equal(head.get('border-block-start'), 'var(--timeline-card-border)')
    assert.equal(head.get('border-start-start-radius'), 'var(--wa-panel-border-radius)')
    assert.equal(head.get('border-start-end-radius'), 'var(--wa-panel-border-radius)')
    const last = declarationsOf(style, '.timeline-row--last .timeline-row-card')
    assert.equal(last.get('border-block-end'), 'var(--timeline-card-border)')
    assert.equal(last.get('border-end-start-radius'), 'var(--wa-panel-border-radius)')
    assert.equal(last.get('border-end-end-radius'), 'var(--wa-panel-border-radius)')
    // The gap between two blocks is outside the cards, in the rows the scroller measures, half above the head and half
    // below the end: an instance line (or a day separator) between two blocks has the same space above and below it.
    assert.equal(declarationsOf(style, '.timeline-row--head').get('padding-block-start'), 'calc(var(--timeline-block-gap) / 2)')
    assert.equal(declarationsOf(style, '.timeline-row--last').get('padding-block-end'), 'calc(var(--timeline-block-gap) / 2)')
    const lineStyle = readFileSync(new URL('./TimelineEventLine.vue', import.meta.url), 'utf8')
    const instanceLine = declarationsOf(lineStyle.slice(lineStyle.indexOf('<style')), '.timeline-event-line')
    assert.equal(instanceLine.get('padding-block'), 'var(--wa-space-2xs)', 'the instance line itself is symmetric')
    assert.ok(!/\.timeline-row--instance \{[^}]*padding-block/.test(style), 'no extra space on one side of an instance row')
    // The Orchestration cards carry their state in a thick left border; a session block has no state to show.
    assert.ok(!/border-left|border-inline-start:\s*[2-9]/.test(style))
    // An instance row is no card, but its content lines up with the content of the cards.
    assert.equal(declarationsOf(style, '.timeline-row--instance .timeline-row-card').get('padding-inline'), 'calc(var(--timeline-card-padding) + var(--wa-panel-border-width))')
})

test('the block-card colours are declared once and the Orchestration cards and the home cards read them', () => {
    const surfaces = readFileSync(new URL('../../styles/surfaces.css', import.meta.url), 'utf8')
    const dark = surfaces.slice(surfaces.indexOf('.wa-dark {'))
    const light = surfaces.slice(0, surfaces.indexOf('.wa-dark {'))
    for (const token of ['--block-card-bg:', '--block-card-border:', '--block-card-shadow:']) {
        assert.ok(light.includes(token), `light ${token}`)
        assert.ok(dark.slice(0, dark.indexOf('}')).includes(token), `dark ${token}`)
    }
    const orchestration = readFileSync(new URL('../orchestration/OrchestrationPanel.vue', import.meta.url), 'utf8')
    assert.match(orchestration, /--orch-card-bg: var\(--block-card-bg\);\s*--orch-card-border: var\(--block-card-border\);\s*--orch-card-shadow: var\(--block-card-shadow\);/)
    assert.ok(!orchestration.includes('.wa-dark .orchestration-panel'), 'no second definition of the look')
    const grid = readFileSync(new URL('../home/HomeModuleGrid.vue', import.meta.url), 'utf8')
    const homeCards = declarationsOf(grid.slice(grid.indexOf('<style')), '.home-module-grid :deep(:where(wa-card))')
    assert.equal(homeCards.get('background-color'), 'var(--block-card-bg)')
    assert.equal(homeCards.get('border-color'), 'var(--block-card-border)')
})

test('a rename: the two titles are values of their own, the arrow an icon with a hidden text, the source tag at the end of the wording', async (t) => {
    const root = await render(t, [make('title.changed', { data: { source: 'auto', old: 'Old one', new: 'New one' } })])
    const [wording] = byClass(root, 'timeline-wording')
    assert.ok(!textOf(wording).includes('"') && !textOf(wording).includes('->'), 'no raw quotes, no ASCII arrow')
    const [arrow] = descendants(wording, (n) => n.type === 'wa-icon')
    // No label: Web Awesome hides an unlabelled icon from assistive tech, the hidden text says "to" once.
    assert.deepEqual([arrow.props.name, arrow.props.label, classesOf(arrow)], ['arrow-right-long', undefined, 'timeline-arrow'])
    assert.deepEqual(byClass(wording, 'timeline-arrow-text').map(textOf), ['to'])
    // The copied text of the row is complete: real spaces (a no-break one before the arrow), the word of the arrow,
    // the tag. What a copy gets is the text content: the tag text is selectable (see the CSS test).
    assert.equal(textOf(byClass(root, 'timeline-row-main')[0]), 'Renamed Old one\u00A0to New one automatic')
    // The order of the flow: "Renamed", old, arrow, new, then the tag, all inside the wording; the last word and the
    // tag are glued in one box, so they wrap together.
    const flow = wording.children.filter((n) => n.type !== '#comment' && n.type !== '#text')
    const label = (n) => (n.type === 'wa-icon' ? 'arrow' : n.type === 'wa-tag' ? `tag:${textOf(n)}` : textOf(n))
    // The empty text nodes are the anchors of the tags' fragment.
    const glued = (n) => n.children.filter((c) => c.type !== '#comment' && !(c.type === '#text' && c.text === '')).map(label)
    assert.deepEqual(flow.map((n) => (classesOf(n) === 'timeline-tag-glue' ? glued(n) : label(n))),
        ['Renamed ', 'Old one', 'arrow', 'to', 'New ', ['one', ' ', 'tag:automatic']])
    assert.deepEqual(byClass(wording, 'timeline-value').map(textOf), ['Old one', 'New ', 'one'], 'the glued word keeps the value style')
    const [tag] = descendants(wording, (n) => n.type === 'wa-tag')
    assert.deepEqual([tag.props.size, tag.props.variant, classesOf(tag)], ['small', 'neutral', 'timeline-tag'])
    // No tag left outside the wording flow.
    assert.equal(byClass(byClass(root, 'timeline-row-main')[0], 'timeline-tag').length, 1)
})

test('a first title and a settings change use the same parts: the value, the same arrow icon', async (t) => {
    const titled = await render(t, [make('title.changed', { data: { source: 'user', old: null, new: 'Fresh' } })])
    assert.deepEqual(byClass(titled, 'timeline-value').map(textOf), ['Fresh'])
    assert.equal(byClass(titled, 'timeline-tag').length, 0)
    const settings = await render(t, [make('settings.changed', { data: { changes: { effort: ['low', 'high'] } } })])
    const [settingsWording] = byClass(settings, 'timeline-wording')
    const [arrow] = descendants(settingsWording, (n) => n.type === 'wa-icon')
    assert.deepEqual([arrow.props.name, arrow.props.label], ['arrow-right-long', undefined])
    assert.deepEqual(byClass(settingsWording, 'timeline-value').map(textOf), ['low', 'high'], 'the setting values are values, like titles')
    assert.equal(textOf(settingsWording), 'effort: low\u00A0to high')
})

test('the arrow never starts a line alone: a no-break space glues it to the old value, a normal space follows its word', async (t) => {
    const root = await render(t, [make('title.changed', { data: { source: 'user', old: 'Old', new: 'New' } })])
    const [wording] = byClass(root, 'timeline-wording')
    // The empty text nodes are the anchors of the arrow's fragment.
    const nodes = wording.children.filter((n) => n.type !== '#comment' && !(n.type === '#text' && n.text === ''))
    const at = nodes.findIndex((n) => n.type === 'wa-icon')
    const codePoints = (text) => [...text].map((c) => `U+${c.codePointAt(0).toString(16).toUpperCase().padStart(4, '0')}`).join(' ')
    assert.deepEqual(nodes.slice(at - 2, at + 4).map((n) => (n.type === '#text' ? `text:${codePoints(n.text)}` : textOf(n) || n.type)),
        ['Old', 'text:U+00A0', 'wa-icon', 'to', 'text:U+0020', 'New'])
})

test('the wording CSS: a value is set apart from the prose, the arrow sits on the text, the tag flows inline', () => {
    const row = readFileSync(new URL('./TimelineEventLine.vue', import.meta.url), 'utf8')
    const style = row.slice(row.indexOf('<style'))
    const part = readFileSync(new URL('./TimelineWordingPart.vue', import.meta.url), 'utf8')
    const partStyle = part.slice(part.indexOf('<style'))
    assert.equal(declarationsOf(partStyle, '.timeline-value').get('font-weight'), 'var(--wa-font-weight-bold)')
    const arrow = declarationsOf(partStyle, '.timeline-arrow')
    // Lighter than the bold values around it, so the eye finds the split between the two titles.
    assert.equal(arrow.get('color'), 'var(--wa-color-text-quiet)')
    assert.equal(arrow.get('opacity'), '0.6')
    assert.equal(arrow.get('vertical-align'), '-0.125em')
    assert.equal(arrow.get('margin-inline'), '0.2em', 'a little more room than the spaces alone')
    // Real spaces stay around the arrow and before the tag: a copy or a screen reader gets separate words. A no-break
    // space before the arrow (never alone at the start of a line), its word hidden from the eye after it.
    assert.match(part, /\{\{ '\\u00A0' \}\}<wa-icon name="arrow-right-long" auto-width class="timeline-arrow"><\/wa-icon><span class="timeline-arrow-text">\{\{ part\.label \}\}<\/span>\{\{ ' ' \}\}/)
    // The word is hidden in the flow, not taken out of it (no position): a copy reads it inline, without line breaks.
    const arrowText = declarationsOf(partStyle, '.timeline-arrow-text')
    assert.deepEqual(['display', 'width', 'height', 'overflow', 'clip-path', 'white-space'].map((name) => arrowText.get(name)),
        ['inline-block', '1px', '1px', 'hidden', 'inset(50%)', 'nowrap'])
    assert.ok(!arrowText.has('position'))
    // Web Awesome sets `user-select: none` on the tag and badge hosts; the page rule wins over `:host`, so a copy
    // keeps the source and the background work.
    const tagStyle = readFileSync(new URL('./timelineTag.css', import.meta.url), 'utf8')
    const tag = declarationsOf(tagStyle, '.timeline-tag')
    for (const rule of [tag, declarationsOf(style, '.timeline-badge')]) {
        assert.deepEqual([rule.get('-webkit-user-select'), rule.get('user-select')], ['text', 'text'])
    }
    assert.match(row, /<TimelineWordingPart v-for="\(part, index\) in wording\.last \?\? \[\]" :key="`last-\$\{index\}`" :part="part" \/><template v-for="tag in vm\.tags" :key="tag">\{\{ ' ' \}\}<wa-tag /)
    assert.equal(tag.get('vertical-align'), 'baseline')
    assert.equal(tag.get('font-weight'), 'var(--wa-font-weight-normal)', 'not the semibold of an instance wording')
    assert.ok(!tag.has('display') && !tag.has('flex-basis'), 'never forced onto a line of its own')
    assert.equal(tag.get('margin-inline-start'), '0.25em', 'a little more room before the tag than the space alone')
    assert.equal(tag.get('padding-inline'), '0.5em', 'narrower than the Web Awesome default (0.75em)')
    assert.equal(declarationsOf(style, '.timeline-tag-glue').get('display'), 'inline-block')
    // What makes the glue safe on a narrow screen: a last word longer than the line still breaks inside it.
    assert.equal(declarationsOf(style, '.timeline-row-main').get('overflow-wrap'), 'anywhere')
})

// The text a copy of a whole row gets: every adjacent pair of the row is separated by a real space (the visible
// spaces of the inline flow, and spaces between the flex and grid items, which render nothing).
// The "Only this session" control is not copied (`user-select: none`, pinned in its CSS test).
const copiedText = (node) => (['timeline-row-only', 'app-tooltip'].some((name) => classesOf(node).split(' ').includes(name)) ? '' : node.type === '#comment' ? ''
    : `${node.text ?? ''}${node.children.map(copiedText).join('')}`)
const rowText = (root) => copiedText(byClass(root, 'timeline-row')[0])

test('the copied text of every row variant reads with a space between its pieces', async (t) => {
    const plain = await render(t, [make('process.started', { data: { cause: 'resume', hybrid: true } })])
    assert.equal(rowText(plain), 'Fix the build p1 Process resumed hybrid CLI 14:32')
    const rename = await render(t, [make('title.changed', { data: { source: 'auto', old: 'Old one', new: 'New one' } })])
    assert.equal(rowText(rename), 'Fix the build p1 Renamed Old one to New one automatic 14:32')
    const badge = await render(t, [make('turn.ended', { data: { background_work: { subagents: 2, shells: 0, monitors: 0, scheduled_wakeup_at: null, goal: false } } })])
    assert.match(rowText(badge), /^Fix the build p1 \S.* 2 subagents 14:32$/)
    const author = await render(t, [make('archived.started', { actor: 'agent', via: 'cli', actor_ref: 's1' })])
    assert.match(rowText(author), /^Fix the build p1 \S.* by Fix the build \(CLI\) 14:32$/)
    const error = await render(t, [make('process.ended', { reason: 'error', actor: 'agent', via: 'cli', actor_ref: 's1', data: { error: 'Boom\nat file.js:1' } })])
    assert.match(rowText(error), /^Fix the build p1 \S.* by Fix the build \(CLI\) Boom Show more 14:32$/)
    byClass(error, 'timeline-row__expand')[0].props.onClick()
    await flush()
    assert.match(rowText(error), / Boom Show less at file\.js:1 14:32$/)
    const following = await render(t, [make('turn.ended', { occurred_at: '2026-10-14T14:32:09.000000Z', data: { background_work: null } }), make('turn.started')], { index: 1 })
    assert.match(rowText(following), /^\S.* 14:32$/)
    const instance = await render(t, [make('backend.started', { session_id: null, project_id: null, provider: null, actor: 'system', data: {} })])
    assert.match(rowText(instance), /^\S.* 14:32$/)
    // No double spaces anywhere, and nothing glued to the time.
    for (const root of [plain, rename, badge, author, error, following, instance]) assert.doesNotMatch(rowText(root), / {2}|\S14:32/)
})

test('an automatic row shows an "automatic" tag glued to its wording, not a quiet author label', async (t) => {
    const root = await render(t, [make('process.started', { actor: 'system', via: null, data: { cause: 'resume', hybrid: true } })])
    const [wording] = byClass(root, 'timeline-wording')
    assert.deepEqual(byClass(wording, 'timeline-tag').map(textOf), ['hybrid CLI', 'automatic'])
    assert.equal(byClass(root, 'timeline-author').length, 0)
    assert.equal(textOf(byClass(root, 'timeline-row-main')[0]), 'Process resumed hybrid CLI automatic')
    // The cause says it: no "automatic" after "TwiCC shutdown".
    const stopped = await render(t, [make('process.ended', { actor: 'system', via: null, reason: 'shutdown' })])
    assert.deepEqual(byClass(stopped, 'timeline-tag').map(textOf), ['TwiCC shutdown'])
    assert.equal(byClass(stopped, 'timeline-author').length, 0)
})

test('the version of a TwiCC start is a tag, and several tags follow the last word in order', async (t) => {
    const started = await render(t, [make('backend.started', {
        session_id: null, project_id: null, provider: null, actor: 'system', data: { version: '1.97.0', machine_restarted: true },
    })])
    const [wording] = byClass(started, 'timeline-wording')
    assert.equal(textOf(wording), 'TwiCC started after a machine restart v1.97.0')
    assert.deepEqual(byClass(wording, 'timeline-tag').map(textOf), ['v1.97.0'])
    const titled = await render(t, [make('title.changed', { actor: 'system', via: null, data: { source: 'agent', new: 'B' } })])
    const [glue] = byClass(titled, 'timeline-tag-glue')
    const label = (n) => (n.type === 'wa-tag' ? `tag:${textOf(n)}` : textOf(n))
    assert.deepEqual(glue.children.filter((n) => n.type !== '#comment' && !(n.type === '#text' && n.text === '')).map(label),
        ['B', ' ', 'tag:from the provider', ' ', 'tag:automatic'])
})

test('the tool of a request is a value of the wording, like a title', async (t) => {
    const root = await render(t, [make('awaiting_input.started', { data: { request_type: 'tool_approval', tool_name: 'Bash' } })])
    const [wording] = byClass(root, 'timeline-wording')
    assert.equal(textOf(wording), 'Waiting for approval (Bash)')
    assert.deepEqual(byClass(wording, 'timeline-value').map(textOf), ['Bash'])
    assert.equal(byClass(root, 'timeline-tag').length, 0)
})

test('an author run: the label once, under its last row; a rule joins the rows; another author starts a new run', async (t) => {
    const by = (ref, time) => make('archived.started', { actor: 'agent', via: 'mcp_internal', actor_ref: ref, occurred_at: `2026-10-14T14:32:0${time}.000000Z` })
    // Newest first: rows 0 and 1 by "parent", row 2 by "s1".
    const events = [by('parent', 3), by('parent', 2), by('s1', 1)]
    const labels = []
    const runs = []
    for (const index of [0, 1, 2]) {
        const root = await render(t, events, { index })
        labels.push(byClass(root, 'timeline-author').map(textOf).join(''))
        runs.push(classesOf(byClass(root, 'timeline-event-line')[0]).match(/timeline-event-line--run-(\w+)/)?.[1] ?? null)
    }
    assert.deepEqual(labels, ['', 'by The parent (MCP)', 'by Fix the build (MCP)'])
    assert.deepEqual(runs, ['first', 'last', null])
})

test('the author link CSS: segments between the text lines of a run, an elbow into the author label', () => {
    const line = readFileSync(new URL('./TimelineEventLine.vue', import.meta.url), 'utf8')
    const style = line.slice(line.indexOf('<style'))
    // Under the first letter of the text, drawn in the turn rail's width and color.
    const vars = declarationsOf(style, '.timeline-event-line--run-first,\n.timeline-event-line--run-middle,\n.timeline-event-line--by')
    assert.equal(vars.get('--timeline-run-x'), 'calc(var(--timeline-line-indent) + var(--timeline-icon-width) + var(--wa-space-s) + 0.3rem)')
    assert.match(vars.get('--timeline-run-border'), /var\(--timeline-rail-width, 1px\) solid var\(--timeline-rail-color/)
    // The part above the text (middle, last rows) and below it (first, middle rows).
    // The shared rule comes first; the rules of the parts follow it.
    const parts = style.slice(style.indexOf('/* Above the text'))
    assert.equal(declarationsOf(parts, '.timeline-event-line--run-middle::before,\n.timeline-event-line--run-last::before').get('inset-block-start'), '0')
    assert.equal(declarationsOf(parts, '.timeline-event-line--run-first::after,\n.timeline-event-line--run-middle::after').get('inset-block-end'), '0')
    // The elbow belongs to every row that shows the label, a lone event included, and the label is moved after it.
    const elbow = declarationsOf(style, '.timeline-event-line--by::after')
    assert.equal(elbow.get('border-end-start-radius'), 'var(--timeline-run-elbow-radius)')
    assert.ok(declarationsOf(style, '.timeline-event-line--by .timeline-author').get('margin-inline-start'))
    // The elbow ends on the author line: its height is the line's own height.
    assert.equal(declarationsOf(style, '.timeline-author').get('line-height'), '1.5')
    assert.equal(declarationsOf(style, '.timeline-event-line').get('--timeline-author-height'), 'calc(var(--wa-font-size-xs) * 1.5)')
})


test('message rows expand saved text without navigation, filter actions, or read-state changes', async t => {
    const fetch = t.mock.method(globalThis, 'fetch', () => { throw new Error('Message expansion must not request or update a session') })
    for (const [kind, label] of [['user_message.sent', 'User message'], ['assistant_message.sent', 'Assistant message']]) {
        const emitted = []
        const event = make(kind, { data: { text: '**Saved**\n\n' + 'x'.repeat(500) } })
        const root = await render(t, [event], { emitted, sessionFilterId: 's1' })
        assert.equal(textOf(byClass(root, 'timeline-wording')[0]), label)
        assert.equal(textOf(byClass(root, 'timeline-session-title')[0]), 'Fix the build')
        assert.equal(textOf(byClass(root, 'timeline-time')[0]), '14:32')
        const linksBefore = sessionLinks(root).map(link => link.props['data-to'])
        const [toggle] = byClass(root, 'timeline-message-label')
        assert.ok(toggle, 'the message label is its native toggle control')
        assert.equal(toggle.props.type, 'button', 'native buttons support Enter and Space activation')
        assert.equal(toggle.props.tabindex, undefined, 'the control remains in native keyboard focus order')
        const [chevron] = byClass(toggle, 'timeline-message-chevron')
        assert.ok(chevron, 'the chevron follows the message label inside its toggle')
        assert.equal(chevron.type, 'wa-icon')
        assert.equal(chevron.props.name, 'chevron-down')
        assert.equal(byClass(byClass(root, 'timeline-message-preview')[0], 'timeline-message-chevron').length, 0)
        // A native button dispatches a click with detail 0 for Enter/Space activation.
        const [preview] = byClass(root, 'timeline-message-excerpt')
        assert.equal(preview.type, 'button')
        preview.props.onClick({ detail: 0 })
        await flush()
        assert.equal(toggle.props['aria-expanded'], 'true')
        assert.equal(toggle.focused, true, 'opening from the preview moves focus to the visible label')
        assert.equal(descendants(root, node => node.type === 'article')[0].props['data-markdown-source'], event.data.text)
        assert.deepEqual(emitted, [])
        assert.equal(fetch.mock.callCount(), 0)
        assert.deepEqual(sessionLinks(root).map(link => link.props['data-to']), linksBefore)
        assert.equal(onlyControls(root)[0].props['aria-pressed'], 'true')
        assert.equal(byClass(toggle, 'timeline-message-chevron')[0], chevron)
        assert.equal(chevron.props.name, 'chevron-up')
        toggle.props.onClick()
        await flush()
        assert.equal(toggle.props['aria-expanded'], 'false')
        assert.equal(descendants(root, node => node.type === 'article').length, 0)
        assert.equal(chevron.props.name, 'chevron-down')
        // Clicking the nested icon bubbles to the same persistent native button.
        toggle.props.onClick()
        await flush()
        assert.equal(toggle.props['aria-expanded'], 'true')
        assert.equal(chevron.props.name, 'chevron-up')
        const [close] = byClass(root, 'timeline-message-close')
        assert.equal(textOf(close), 'Close message')
        close.props.onClick()
        await flush()
        assert.equal(toggle.props['aria-expanded'], 'false')
        assert.equal(chevron.props.name, 'chevron-down')
        assert.equal(toggle.focused, true, 'closing returns focus to the label')
        assert.equal(descendants(root, node => node.type === 'article').length, 0)
        for (const node of descendants(root, () => true)) {
            assert.ok(!String(node.props.title ?? '').includes(event.data.text), 'full text stays out of titles')
            assert.ok(!String(node.props['data-to'] ?? '').includes(event.data.text), 'full text stays out of routes')
        }
    }
})


test('short messages have no label chevron, including while expanded', async t => {
    for (const kind of ['user_message.sent', 'assistant_message.sent']) {
        const root = await render(t, [make(kind, { data: { text: 'Short' } })])
        const [toggle] = byClass(root, 'timeline-message-label')
        assert.equal(byClass(root, 'timeline-message-chevron').length, 0)
        toggle.props.onClick()
        await flush()
        assert.equal(toggle.props['aria-expanded'], 'true')
        assert.equal(byClass(root, 'timeline-message-chevron').length, 0)
        assert.equal(descendants(root, node => node.type === 'article').length, 1)
    }
})

test('assistant speech reads the full saved message through the shared service without expanding or navigating', async t => {
    const pinia = createPinia()
    const store = speechModule.useTextToSpeechStore(pinia)
    const fields = { model: 'openai/gpt-4o-mini-tts', voice: 'alloy', response_format: 'mp3', speed: null, instructions: '' }
    store.applyConfig({ config: { active_id: 'voice', configs: [{ id: 'voice', ...fields, validated: fields }] }, key_present: true })
    const player = () => ({ prime() {}, stop() {} })
    setSpeechPlayerFactory(player)
    setPcmStreamPlayerFactory(player)
    t.after(() => {
        store.stop()
        speechModule._resetSpeechForTests()
        setSpeechPlayerFactory(null)
        setPcmStreamPlayerFactory(null)
    })
    const requests = []
    store._openSpeech = (body, signal) => {
        requests.push(body)
        return new Promise((resolve, reject) => signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError'))))
    }
    const emitted = []
    const text = '**Saved reply**\n\n' + 'Complete text. '.repeat(40)
    const root = await render(t, [make('assistant_message.sent', { data: { text } })], { pinia, emitted })
    const [label] = byClass(root, 'timeline-message-label')
    const [speech] = byClass(root, 'timeline-message-speech')
    assert.ok(speech, 'assistant messages expose read aloud beside the label and chevron')
    assert.equal(speech.type, 'wa-button')
    assert.equal(speech.props['aria-label'], 'Read aloud')
    assert.equal(speech.parent, label.parent, 'speech is separate from the expansion button')
    assert.ok(speech.parent.children.indexOf(speech) > speech.parent.children.indexOf(label))
    const links = sessionLinks(root).map(link => link.props['data-to'])
    const pending = speech.props.onClick()
    await flush()
    assert.equal(requests[0].text, text)
    assert.equal(requests[0].cache, true)
    assert.equal(speech.props['aria-label'], 'Cancel the request')
    assert.equal(descendants(speech, node => node.type === 'wa-spinner').length, 1)
    assert.equal(label.props['aria-expanded'], 'false')
    assert.deepEqual(emitted, [])
    assert.deepEqual(sessionLinks(root).map(link => link.props['data-to']), links)
    label.props.onClick()
    await flush()
    assert.equal(speech.props['aria-label'], 'Cancel the request', 'expansion preserves the shared playback')
    await speech.props.onClick()
    await pending
    await flush()
    assert.equal(store.status, 'idle')
    assert.equal(speech.props['aria-label'], 'Read aloud')
    assert.equal(label.props['aria-expanded'], 'true', 'cancelling speech does not close the message')
})

test('speech is absent for user messages, malformed messages, and unavailable service', async t => {
    const pinia = createPinia()
    const store = speechModule.useTextToSpeechStore(pinia)
    // A playback stays controllable even if the service becomes unavailable.
    store.playback = { text: 'Saved', status: 'playing', source: 'message', configId: null }
    for (const [kind, text] of [['user_message.sent', 'Saved'], ['assistant_message.sent', ' '], ['assistant_message.sent', null]]) {
        const root = await render(t, [make(kind, { data: { text } })], { pinia })
        assert.equal(byClass(root, 'timeline-message-speech').length, 0)
    }
    const root = await render(t, [make('assistant_message.sent', { data: { text: 'Saved' } })], { pinia })
    const [speech] = byClass(root, 'timeline-message-speech')
    assert.equal(byClass(root, 'timeline-message-chevron').length, 0, 'short messages still offer speech without a chevron')
    assert.equal(speech?.props['aria-label'], 'Stop reading', 'busy playback remains controllable without service availability')
    await speech.props.onClick()
    await flush()
    assert.equal(byClass(root, 'timeline-message-speech').length, 0)
})

test('a turn trigger with a text: first line, chevron, speech and summary like a message; without a text: a plain line', async t => {
    const pinia = createPinia()
    const store = speechModule.useTextToSpeechStore(pinia)
    const fields = { model: 'openai/gpt-4o-mini-tts', voice: 'alloy', response_format: 'mp3', speed: null, instructions: '' }
    store.applyConfig({ config: { active_id: 'voice', configs: [{ id: 'voice', ...fields, validated: fields }] }, key_present: true })
    t.after(() => speechModule._resetSpeechForTests())
    const text = 'Check the build\n\n' + 'x'.repeat(500)
    const root = await render(t, [make('turn_trigger.received', { actor: 'system', data: { source: 'cron', text } })], { pinia })
    const [toggle] = byClass(root, 'timeline-message-label')
    assert.equal(textOf(toggle), 'Cron started')
    assert.equal(byClass(toggle, 'timeline-message-chevron')[0]?.props.name, 'chevron-down')
    assert.equal(textOf(byClass(root, 'timeline-message-excerpt')[0]), 'Check the build…')
    assert.equal(byClass(root, 'timeline-message-speech').length, 1)
    assert.equal(byClass(root, 'timeline-message-summary').length, 1)

    // A text shorter than the summary threshold: speech, no summary.
    const short = await render(t, [make('turn_trigger.received', { actor: 'system', data: { source: 'background_task', text: 'Done' } })], { pinia })
    assert.equal(byClass(short, 'timeline-message-speech').length, 1)
    assert.equal(byClass(short, 'timeline-message-summary').length, 0)

    const plainRow = await render(t, [make('turn_trigger.received', { actor: 'system', data: { source: 'wakeup' } })], { pinia })
    assert.equal(byClass(plainRow, 'timeline-message-label').length, 0)
    assert.equal(byClass(plainRow, 'timeline-row-message').length, 0)
    assert.equal(byClass(plainRow, 'timeline-message-speech').length, 0)
    assert.equal(byClass(plainRow, 'timeline-message-summary').length, 0)
    assert.equal(textOf(byClass(plainRow, 'timeline-wording')[0]), 'Scheduled wake-up')
})

test('a user message offers no speech nor summary, even with a long text', async t => {
    const pinia = createPinia()
    const store = speechModule.useTextToSpeechStore(pinia)
    const fields = { model: 'openai/gpt-4o-mini-tts', voice: 'alloy', response_format: 'mp3', speed: null, instructions: '' }
    store.applyConfig({ config: { active_id: 'voice', configs: [{ id: 'voice', ...fields, validated: fields }] }, key_present: true })
    t.after(() => speechModule._resetSpeechForTests())
    const root = await render(t, [make('user_message.sent', { data: { text: 'x'.repeat(600) } })], { pinia })
    assert.equal(byClass(root, 'timeline-message-speech').length, 0)
    assert.equal(byClass(root, 'timeline-message-summary').length, 0)
})

test('a recycled timeline row collapses the previous message before it shows the next event', async t => {
    const context = { sessions, labelsFor: () => null, time: { locale: 'en-GB', timeZone: 'UTC' } }
    const rowFor = event => buildTimelineRows([event], { sessions, scope: { kind: 'global' }, dayKeyOf: () => 'd', dayLabelOf: () => 'Day' })
        .find(row => row.type === 'event')
    const row = Vue.ref(rowFor(make('assistant_message.sent', { data: { text: '**First final**' } })))
    const { renderer, root } = makeRenderer()
    const app = renderer.createApp({ render: () => Vue.h(Row, { row: row.value, context }) })
    app.use(createPinia())
    app.mount(root)
    t.after(() => app.unmount())
    await flush()
    const controls = () => descendants(root, node => node.type === 'button' && node.props['aria-expanded'] !== undefined)
    const firstControl = controls()[0]
    firstControl.props.onClick()
    await flush()
    assert.equal(descendants(root, node => node.type === 'article').length, 1)
    row.value = rowFor(make('assistant_message.sent', { data: { text: '**Second final**' } }))
    await flush()
    assert.equal(controls()[0], firstControl, 'the row reuses its existing message component')
    assert.equal(controls()[0].props['aria-expanded'], 'false')
    assert.equal(descendants(root, node => node.type === 'article').length, 0)
    assert.match(textOf(root), /Second final/)
    assert.doesNotMatch(textOf(root), /First final/)
})

test('a compaction shows its text like a message, keeps its tag, and offers no speech nor summary', async (t) => {
    const completed = await render(t, [make('compaction.completed', { data: { trigger: 'manual', text: 'The **summary** so far.' } })])
    const [label] = byClass(completed, 'timeline-message-label')
    assert.match(textOf(label), /^Compaction completed/)
    assert.deepEqual(byClass(completed, 'timeline-tag').map(textOf), ['manual'])
    assert.equal(byClass(completed, 'timeline-row-message').length, 1)
    assert.equal(byClass(completed, 'timeline-message-speech').length, 0)

    const requested = await render(t, [make('compaction.requested', { data: { text: null, source: 'send' } })])
    assert.equal(byClass(requested, 'timeline-message-label').length, 0, 'no instructions: a plain line')
    assert.equal(byClass(requested, 'timeline-row-message').length, 0, 'and no room kept for a text')
    assert.match(textOf(byClass(requested, 'timeline-wording')[0]), /Compaction requested/)
})

const answerEntry = (fields) => ({ id: '1', header: '', question: 'Q?', description: null, status: 'answered', options: [], text: null, value: null, ...fields })
const answerRecord = (fields = {}) => ({
    request_id: 'r1', tool_name: 'AskUserQuestion', outcome: 'partial', answered_at: '2026-10-14T14:32:07Z', answerer: { source: 'widget', session_id: null }, message: null,
    questions: [answerEntry({ header: 'DB', question: 'Database?', options: ['PostgreSQL', 'SQLite'] }), answerEntry({ question: 'Strategy?', text: 'keep both' }),
        answerEntry({ question: 'Deadline?', status: 'skipped' })],
    ...fields,
})

test('an ended question row renders its answers block', async t => {
    // An agent author through the CLI: the row shows its "by ..." label, so the order of the block can be checked.
    const root = await render(t, [make('awaiting_input.ended', { actor: 'agent', via: 'cli', actor_ref: 's1', data: { request_type: 'ask_user_question', answers: [answerRecord()] } })])
    assert.equal(textOf(byClass(root, 'timeline-wording')[0]), 'Question partly answered')
    // Closed by default: the wording is the toggle, with its chevron.
    assert.equal(byClass(root, 'timeline-question-answers').length, 0)
    const [toggle] = byClass(root, 'timeline-answers-toggle')
    assert.equal(toggle.type, 'button')
    assert.equal(toggle.props.type, 'button')
    assert.equal(toggle.props['aria-expanded'], 'false')
    assert.equal(byClass(toggle, 'timeline-answers-chevron')[0].props.name, 'chevron-down')
    toggle.props.onClick()
    await flush()
    assert.equal(toggle.props['aria-expanded'], 'true')
    assert.equal(byClass(toggle, 'timeline-answers-chevron')[0].props.name, 'chevron-up')
    const [block] = byClass(root, 'timeline-question-answers')
    assert.ok(block)
    assert.equal(block.props.id, toggle.props['aria-controls'], 'the toggle points at the block it opens')
    assert.equal(block.props.role, 'group')
    assert.equal(block.props['aria-label'], 'Answers')
    const blockText = textOf(block)
    assert.match(blockText, /Database\?/)
    assert.match(blockText, /PostgreSQL SQLite/, 'a real space between two options')
    assert.deepEqual(byClass(block, 'timeline-question-answers__option').map(textOf), ['PostgreSQL', 'SQLite'])
    assert.deepEqual(byClass(block, 'timeline-question-answers__header').map(textOf), ['DB'])
    assert.match(blockText, /“keep both”/)
    assert.deepEqual(byClass(block, 'timeline-question-answers__free-text-label').map(textOf), ['free text'])
    const muted = byClass(block, 'timeline-question-answers__status')
    assert.deepEqual(muted.map(textOf), ['skipped'])
    // The outcome is in the wording of a single-record question row: no head line.
    assert.equal(byClass(block, 'timeline-question-answers__head').length, 0)
    // After the wording, before the author label: the author elbow assumes the author line is the last one.
    const [main] = byClass(root, 'timeline-row-main')
    const order = main.children.filter(child => child.type !== '#text' && child.type !== '#comment').map(classesOf)
    const blockIndex = order.findIndex(name => name.includes('timeline-question-answers'))
    assert.ok(blockIndex > order.findIndex(name => name.includes('timeline-wording')))
    const authorIndex = order.findIndex(name => name.includes('timeline-author'))
    assert.ok(authorIndex >= 0, 'the row shows its author label')
    assert.ok(blockIndex >= 0 && blockIndex < authorIndex, 'the block comes before the author label')
    assert.equal(authorIndex, order.length - 1, 'the author label stays the last line')
    // A second click closes it again.
    toggle.props.onClick()
    await flush()
    assert.equal(byClass(root, 'timeline-question-answers').length, 0)
})

test('a row without answers has no answers toggle', async t => {
    const root = await render(t, [make('awaiting_input.ended', { data: { request_type: 'ask_user_question' } })])
    assert.equal(byClass(root, 'timeline-answers-toggle').length, 0)
    assert.equal(byClass(root, 'timeline-answers-chevron').length, 0)
    assert.equal(byClass(root, 'timeline-wording')[0].type, 'span')
})

test('an answers block with a cli answerer and several records shows each head line', async t => {
    const answers = [answerRecord({ outcome: 'declined', answerer: { source: 'cli', session_id: 'parent' } }), answerRecord({ outcome: 'answered', message: 'Fill it' })]
    const root = await render(t, [make('awaiting_input.ended', { data: { request_type: 'ask_user_question', answers } })])
    byClass(root, 'timeline-answers-toggle')[0].props.onClick()
    await flush()
    const heads = byClass(root, 'timeline-question-answers__head')
    assert.equal(heads.length, 2)
    assert.match(textOf(heads[0]), /^Declined via the CLI, from The parent$/)
    assert.equal(textOf(heads[1]), 'Answered Fill it')
})

test('an async user message row shows the block and only the typed text', async t => {
    const data = { text: '::: Answers\n\n- Database? PostgreSQL\n:::\n\nmine', answers: [answerRecord()], answers_typed_text: 'mine' }
    const root = await render(t, [make('user_message.sent', { data })])
    // One toggle: the message label opens the typed text and the answers together, and shows its chevron.
    assert.equal(byClass(root, 'timeline-question-answers').length, 0)
    assert.equal(byClass(root, 'timeline-answers-toggle').length, 0)
    const [label] = byClass(root, 'timeline-message-label')
    assert.equal(byClass(label, 'timeline-message-chevron').length, 1)
    label.props.onClick()
    await flush()
    assert.equal(byClass(root, 'timeline-question-answers').length, 1)
    assert.equal(textOf(byClass(root, 'timeline-message-excerpt')[0]), 'mine')
    assert.doesNotMatch(textOf(root), /::: Answers/)
    // Nothing typed: no message text, the line's own toggle opens the block.
    const empty = await render(t, [make('user_message.sent', { data: { ...data, answers_typed_text: '' } })])
    assert.equal(byClass(empty, 'timeline-question-answers').length, 0)
    byClass(empty, 'timeline-answers-toggle')[0].props.onClick()
    await flush()
    assert.equal(byClass(empty, 'timeline-question-answers').length, 1)
    assert.equal(byClass(empty, 'timeline-message-label').length, 0)
    assert.equal(byClass(empty, 'timeline-message-excerpt').length, 0)
    assert.doesNotMatch(textOf(empty), /::: Answers/)
})

const peerMessage = (fields = {}) => make('peer_message.received', {
    session_id: null, project_id: 'p1', provider: null, actor: 'external', via: 'peer', actor_ref: 'pe1', actor_name: 'Alice',
    data: { peer_id: 'pe1', message_pk: 42, message_id: 'm-1', direction: 'in', title: 'Deploy notes', peer_label: 'Alice', peer_claimed: false },
    ...fields,
})

test('a project row is a project block: a card whose header names the project, then the indented line', async (t) => {
    const root = await render(t, [peerMessage()])
    const [row] = byClass(root, 'timeline-row')
    assert.match(classesOf(row), /timeline-row--block/)
    assert.match(classesOf(row), /timeline-row--head/)
    assert.doesNotMatch(classesOf(row), /timeline-row--instance/)
    const [header] = byClass(root, 'timeline-row-header--project')
    assert.ok(header, 'the project header')
    assert.equal(byClass(root, 'timeline-row-only').length, 0, 'no "only this session" button')
    const [link] = descendants(header, (n) => n.type === 'a')
    assert.deepEqual(JSON.parse(link.props['data-to']), { name: 'project', params: { projectId: 'p1' } })
    assert.equal(textOf(link), 'p1')
    const [line] = byClass(root, 'timeline-event-line')
    assert.match(classesOf(line), /timeline-event-line--indented/)
    assert.doesNotMatch(classesOf(line), /timeline-event-line--instance/)
    // The header comes before the event line, in the card.
    const [card] = byClass(root, 'timeline-row-card')
    const order = descendants(card, (n) => ['timeline-row-header', 'timeline-event-line'].some((name) => classesOf(n).split(' ').includes(name)))
    assert.deepEqual(order.map((n) => classesOf(n).split(' ')[0]), ['timeline-row-header', 'timeline-event-line'])
    // The wording names the peer: no "by Alice" repeats it.
    assert.match(textOf(line), /from Alice/)
    assert.doesNotMatch(textOf(line), /by Alice/)
})

test('the header of a project block shows even in its own project; an unknown project is plain text', async (t) => {
    const own = await render(t, [peerMessage()], { scope: { kind: 'project', projectId: 'p1' } })
    assert.equal(byClass(own, 'timeline-row-header--project').length, 1)
    const unknown = await render(t, [peerMessage({ project_id: 'gone' })])
    const [header] = byClass(unknown, 'timeline-row-header--project')
    assert.equal(descendants(header, (n) => n.type === 'a').length, 0)
    assert.equal(textOf(byClass(header, 'timeline-project--plain')[0]), 'gone')
    // An instance row has no header.
    const instance = await render(t, [make('peer.revoked', { session_id: null, project_id: null, provider: null, actor: 'user', data: { peer_id: 'pe1', label: 'Alice', claimed: false } })])
    assert.equal(byClass(instance, 'timeline-row-header--project').length, 0)
})

test('clicking a peer row wording dispatches the action', async (t) => {
    openedActions.length = 0
    const root = await render(t, [make('peer.revoked', { session_id: null, project_id: null, provider: null, actor: 'user', data: { peer_id: 'pe1', label: 'Alice', claimed: false } })])
    const [wording] = byClass(root, 'timeline-wording')
    assert.equal(wording.type, 'button')
    assert.equal(wording.props.type, 'button')
    // The action opens a dialog (the peers manager or the message dialog).
    assert.equal(wording.props['aria-haspopup'], 'dialog')
    assert.match(classesOf(wording), /timeline-wording--action/)
    assert.equal(textOf(wording), 'Relationship with Alice revoked')
    wording.props.onClick({ detail: 1 })
    await flush()
    assert.deepEqual(openedActions, [{ type: 'peers-manager', peerId: 'pe1' }])
    // A message row opens its message, from a session block too.
    const message = await render(t, [peerMessage({ session_id: 's1', provider: 'codex' })])
    const [messageWording] = byClass(message, 'timeline-wording')
    assert.match(classesOf(messageWording), /timeline-wording--action/)
    messageWording.props.onClick({ detail: 1 })
    assert.deepEqual(openedActions.at(-1), { type: 'peer-message', messageId: 42 })
    // Any other row keeps a plain wording.
    const plain = await render(t, [make('turn.started')])
    assert.equal(byClass(plain, 'timeline-wording')[0].type, 'span')
    assert.equal(byClass(plain, 'timeline-wording')[0].props?.['aria-haspopup'], undefined)
})
