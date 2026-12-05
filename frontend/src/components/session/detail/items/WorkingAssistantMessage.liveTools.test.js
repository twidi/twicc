// The working line reads the running tools from the store's copy (getWorkingTools), not from
// the working row: a `process_tools` message updates this line only, never the visual item
// list (front re-render report, subject 2, option A). The copy stays frozen while the list is
// deferred, as the row did. These tests drive the real pieces together: the `process_tools`
// case cut out of useWebSocket.js, recomputeVisualItems and the store getters cut out of
// stores/data.js, and the compiled WorkingAssistantMessage.vue.

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import * as Vue from 'vue'
import { createPinia, defineStore } from 'pinia'
import { compileComponent, makeRenderer, flush } from '../../../../../tests/helpers/scrollerComponentHarness.js'
import * as remoteMessages from '../../../../i18n/remoteMessages.js'
import * as uiMessages from '../../../../i18n/uiMessages.js'
import * as browserTime from '../../../../i18n/browserTime.js'
import * as toolStatusDelay from '../../../../utils/toolStatusDelay.js'
import * as ephemeralSessions from '../../../../utils/ephemeralSessions.js'
import { normalizeChatTimestamp, placeSessionEvents, orderCompactItems } from '../../../../utils/chatEvents/placement.js'
import { projectEventSegments } from '../../../../utils/chatEvents/segments.js'
import { createVisualItemsViews } from '../../../../utils/visualItemsViews.js'
import { mergeSessionEventRows, insertEventDaySeparators } from '../../../../utils/chatEvents/rows.js'
import { jsonValuesEqual } from '../../../../utils/jsonValuesEqual.js'
import { DISPLAY_LEVEL, DISPLAY_MODE, PROCESS_STATE, SYNTHETIC_ITEM } from '../../../../constants.js'
import { computeVisualItems, visualItemEqual, insertDaySeparators, makeBackgroundWorkStatusItem, markLiveTimestampAnchor } from '../../../../utils/visualItems.js'
import { markMessageBlocks, sameTextBlockRole, visualTurnIndex } from '../../../../utils/chatBlocks.js'
import { getParsedContent, setParsedContent } from '../../../../utils/parsedContent.js'
import { buildBackgroundWorkStatusLines } from '../../../../utils/backgroundWork.js'
import { isBufferActive } from '../../../../utils/streamingBuffer.js'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const dataSource = read('../../../../stores/data.js')
const wsSource = read('../../../../composables/useWebSocket.js')
function slice(source, startText, endText) {
    const start = source.indexOf(startText), end = source.indexOf(endText, start + startText.length)
    assert.ok(start >= 0 && end > start, startText)
    return source.slice(start, end)
}
const helperSource = slice(dataSource, 'function computeLastToolVisible(', '\n/**') + slice(dataSource, 'function getStreamingItemMetadata(', '\n/**')
const recomputeSource = slice(dataSource, '        recomputeVisualItems(sessionId) {', '\n        /**')
const gettersSource = slice(dataSource, '        getProcessState: (state) =>', '\n\n        // Effective context max')
const viewActionsSource = ['syncWorkingTools(', 'registerVisualItemsView(', 'unregisterVisualItemsView(', 'flushDeferredVisualItems(', 'flushShownVisualItems(']
    .map(name => slice(dataSource, `        ${name}`, '\n        /**')).join('\n')
const processToolsCase = slice(wsSource, "case 'process_tools':", "            case '")

// The status line's provider wording is not under test: a fixed label and two verbs.
const toolHelpers = {
    getVerb: name => ({ Read: 'reading', Bash: 'running' })[name] || null,
    computeToolSummary: (_name, input) => ({ inline: input?.file_path ?? input?.command ?? null }),
}
let current = null
const Working = compileComponent(new URL('./WorkingAssistantMessage.vue', import.meta.url), {
    '../../../../i18n/remoteMessages.js': remoteMessages,
    '../../../../i18n/uiMessages.js': uiMessages,
    '../../../../i18n/browserTime.js': browserTime,
    '../../../../stores/data': { useDataStore: () => current },
    '../../../../providers': { getProviderLabel: () => 'Claude', getToolHelpers: () => toolHelpers },
    '../../../ui/ProcessIndicator.vue': { render: () => null },
    './AgentStatusLine.vue': { setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) },
    '../../../../utils/toolStatusDelay': toolStatusDelay,
})

const user = line => ({ line_num: line, kind: 'user_message', display_level: DISPLAY_LEVEL.ALWAYS,
    content: JSON.stringify({ type: 'user', message: { role: 'user', content: 'Go' } }) })
const text = line => ({ line_num: line, kind: 'assistant_message', display_level: DISPLAY_LEVEL.ALWAYS,
    content: JSON.stringify({ type: 'assistant', message: { role: 'assistant', content: [{ type: 'text', text: `Text ${line}` }] } }) })
const toolUse = (line, id, extra = {}) => ({ line_num: line, kind: 'assistant_message', display_level: DISPLAY_LEVEL.ALWAYS,
    content: JSON.stringify({ type: 'assistant', message: { role: 'assistant', content: [{ type: 'tool_use', id, name: 'Read', input: {} }] } }), ...extra })
const read1 = (extra = {}) => ({ id: 't1', name: 'Read', input: { file_path: '/w/a.txt' }, streaming: false, ...extra })
const bash2 = (extra = {}) => ({ id: 't2', name: 'Bash', input: { command: 'ls' }, streaming: false, ...extra })

let serial = 0
function setup(t, { mode = DISPLAY_MODE.NORMAL, items = [user(1), text(2)], sessions = {}, liveTools = true } = {}) {
    t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 })
    // A real view registry: the list of `main` is shown (registered), and can be hidden (KeepAlive
    // off screen: unregistered) or have its page hidden (document.hidden).
    const page = { hidden: false, addEventListener() {} }
    const views = createVisualItemsViews({ document: page })
    const settings = { getDisplayMode: mode, areMessageTimestampsShown: false }
    const deps = { placeSessionEvents, projectEventSegments, mergeSessionEventRows, insertEventDaySeparators, jsonValuesEqual,
        useSettingsStore: () => settings, DISPLAY_LEVEL, DISPLAY_MODE, PROCESS_STATE, SYNTHETIC_ITEM, computeVisualItems, visualItemEqual,
        insertDaySeparators, makeBackgroundWorkStatusItem, markLiveTimestampAnchor, markMessageBlocks, sameTextBlockRole, visualTurnIndex, orderCompactItems, getParsedContent, setParsedContent,
        buildBackgroundWorkStatusLines, isBufferActive, isLaunchedEphemeral: ephemeralSessions.isLaunchedEphemeral, toRaw: Vue.toRaw,
        normalizeChatTimestamp, debugAppendSafeSessions: new Set(), visualItemsViews: views }
    const built = new Function(...Object.keys(deps), `${helperSource}\nreturn { actions: { ${recomputeSource}\n${viewActionsSource} }, getters: { ${gettersSource} } }`)(...Object.values(deps))
    let recomputes = 0
    const store = defineStore(`working-live-tools-${++serial}`, {
        state: () => ({
            sessions: { main: { id: 'main', provider: 'claude_code', cwd: '/w' }, ...sessions },
            sessionItems: { main: items, other: [user(1)] },
            processStates: {
                main: { state: PROCESS_STATE.ASSISTANT_TURN, label: null, tools: [], lastStartedToolId: null },
                other: { state: PROCESS_STATE.ASSISTANT_TURN, label: null, tools: [], lastStartedToolId: null },
            },
            localState: { sessionEventSegments: {}, sessionEventRetired: {}, sessionInternalExpandedGroups: {}, sessionEventHistory: {},
                failedSends: {}, optimisticMessages: {}, sessionDebugOverride: {}, sessionExpandedGroups: {}, sessionDetailedBlocks: {},
                streamingBlocks: {}, sessionVisualItems: {}, visualItemCache: {}, workingToolVisibility: {}, workingTools: {} },
        }),
        getters: { getSession: state => id => state.sessions[id], getPendingRequests: () => () => [], ...built.getters },
        actions: { ...built.actions, recomputeVisualItems(sessionId) { recomputes++; return built.actions.recomputeVisualItems.call(this, sessionId) } },
    })(createPinia())
    current = store
    store.recomputeVisualItems('main')
    store.recomputeVisualItems('other')
    const view = {}
    store.registerVisualItemsView('main', view)
    const hide = () => store.unregisterVisualItemsView('main', view)
    const show = () => store.registerVisualItemsView('main', view)
    const hidePage = () => { page.hidden = true }
    const showPage = () => { page.hidden = false; store.flushShownVisualItems() }

    const dispatch = new Function('store', 'isLaunchedEphemeral', 'msg', `switch (msg.type) { ${processToolsCase} }`)
    const sendTools = (tools, last, sessionId = 'main') => dispatch(store, ephemeralSessions.isLaunchedEphemeral,
        { type: 'process_tools', session_id: sessionId, tools, last_started_id: last })

    const props = Vue.reactive({ sessionId: 'main', liveTools })
    const { renderer, root } = makeRenderer()
    const app = renderer.createApp({ render: () => Vue.h(Working, { ...props }) })
    app.mount(root)
    t.after(() => { app.unmount(); current = null })
    const textOf = node => node.type === '#comment' ? '' : `${node.text || ''}${node.children.map(textOf).join('')}`
    const line = () => textOf(root).replace(/\s+/g, ' ').trim()
    const elapse = async ms => { await flush(); t.mock.timers.tick(ms); await flush() }
    const rows = () => store.localState.sessionVisualItems.main
    return { store, settings, props, sendTools, line, elapse, rows, recomputes: () => recomputes, hide, show, hidePage, showPage }
}

test('the Codex request limit label is a complete sentence', async t => {
    const v = setup(t)
    v.props.label = 'waiting after reaching a request limit, retrying around 09:23'
    v.props.labelUiMessage = { key: 'backend.codex.retryAfterRequestLimit', params: { time: '09:23' } }
    await v.elapse(0)
    assert.equal(v.line(), 'Codex reports a request limit. Retrying around 09:23')
})

test('a process_tools message updates the line without rebuilding the visual item list', async t => {
    const v = setup(t)
    const rows = v.rows(), working = rows.at(-1), recomputes = v.recomputes()
    assert.equal(working.syntheticKind, SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE.kind)
    v.sendTools([read1()], 't1')
    await v.elapse(500)
    assert.equal(v.line(), 'Claude is reading')
    assert.equal(v.recomputes(), recomputes, 'no recompute')
    assert.strictEqual(v.rows(), rows, 'same list instance')
    assert.strictEqual(v.rows().at(-1), working, 'same working row')
    assert.equal(Object.hasOwn(getParsedContent(working), 'tools'), false)
})

test('the status text over a tool sequence: 500 ms delay, streaming input, a second tool, ends', async t => {
    const v = setup(t)
    const seen = async (ms, expected, label) => { await v.elapse(ms); assert.equal(v.line(), expected, label) }
    await seen(0, 'Claude is thinking', 'start')
    v.sendTools([read1({ streaming: true, input: {} })], 't1')
    await seen(0, 'Claude is thinking', 'a new tool waits 500 ms')
    v.sendTools([read1({ streaming: true })], 't1')
    await seen(200, 'Claude is thinking', 'still under 500 ms after a delta')
    await seen(300, 'Claude is reading (/w/a.txt)', 'the timer shows it; streaming keeps the target')
    v.sendTools([read1()], 't1')
    await seen(0, 'Claude is reading', 'input done: the card above names the target')
    v.sendTools([read1(), bash2({ streaming: true })], 't2')
    await seen(0, 'Claude is reading (/w/a.txt)', 'the second tool waits; t1 is no longer the latest')
    v.sendTools([read1(), bash2()], 't2')
    await seen(499, 'Claude is reading (/w/a.txt)', 'one ms short')
    await seen(1, 'Claude is reading (/w/a.txt) and running (ls)', 'both settled')
    v.sendTools([bash2()], 't2')
    await seen(0, 'Claude is running', 't1 done: the latest alone, its card above')
    v.sendTools([], null)
    await seen(0, 'Claude is thinking', 'no tool left')
    v.sendTools([bash2({ id: 't3' })], 't3')
    await seen(0, 'Claude is thinking', 'a tool seen again is new again')
})

test('simplified mode: the tool_use item arriving after the process_tools message drops the target', async t => {
    const v = setup(t, { mode: DISPLAY_MODE.SIMPLIFIED })
    v.sendTools([read1()], 't1')
    await v.elapse(500)
    assert.equal(v.line(), 'Claude is reading (/w/a.txt)', 'no card yet: the target shows')
    v.store.sessionItems.main.push(toolUse(3, 't1'))
    v.store.recomputeVisualItems('main')
    await v.elapse(0)
    assert.equal(v.line(), 'Claude is reading', 'the card shows: no target')
})

test('simplified mode: the tool_use item arriving before the process_tools message', async t => {
    const v = setup(t, { mode: DISPLAY_MODE.SIMPLIFIED })
    v.store.sessionItems.main.push(toolUse(3, 't1'))
    v.store.recomputeVisualItems('main')
    const rows = v.rows()
    v.sendTools([read1()], 't1')
    await v.elapse(500)
    assert.equal(v.line(), 'Claude is reading')
    assert.strictEqual(v.rows(), rows)
    // A later tool whose card has not come yet shows its target again, still without a rebuild.
    v.sendTools([bash2()], 't2')
    await v.elapse(500)
    assert.equal(v.line(), 'Claude is running (ls)')
    assert.strictEqual(v.rows(), rows)
})

test('simplified mode: a collapsed group keeps the target, expanding it drops it', async t => {
    const grouped = { display_level: DISPLAY_LEVEL.COLLAPSIBLE, group_head: 3, group_tail: 4 }
    const v = setup(t, { mode: DISPLAY_MODE.SIMPLIFIED, items: [user(1), text(2), toolUse(3, 't0', grouped), toolUse(4, 't1', grouped)] })
    v.sendTools([read1()], 't1')
    await v.elapse(500)
    assert.equal(v.line(), 'Claude is reading (/w/a.txt)')
    v.store.localState.sessionExpandedGroups.main = [3]
    v.store.recomputeVisualItems('main')
    await v.elapse(0)
    assert.equal(v.line(), 'Claude is reading')
    v.store.localState.sessionExpandedGroups.main = []
    v.store.recomputeVisualItems('main')
    await v.elapse(0)
    assert.equal(v.line(), 'Claude is reading (/w/a.txt)')
})

test('display mode changes and the conversation detail toggle follow the rebuilds', async t => {
    const v = setup(t, { mode: DISPLAY_MODE.CONVERSATION, items: [user(1), text(2), toolUse(3, 't1')] })
    v.sendTools([read1()], 't1')
    await v.elapse(500)
    assert.equal(v.line(), 'Claude is reading (/w/a.txt)', 'conversation: the block is hidden')
    v.store.localState.sessionDetailedBlocks.main = [1]
    v.store.recomputeVisualItems('main')
    await v.elapse(0)
    assert.equal(v.line(), 'Claude is reading', 'detailed block: the card shows')
    v.store.localState.sessionDetailedBlocks.main = []
    v.settings.getDisplayMode = DISPLAY_MODE.NORMAL
    v.store.recomputeVisualItems('main')
    await v.elapse(0)
    assert.equal(v.line(), 'Claude is reading', 'normal mode: every card shows')
    v.settings.getDisplayMode = DISPLAY_MODE.CONVERSATION
    v.store.recomputeVisualItems('main')
    await v.elapse(0)
    assert.equal(v.line(), 'Claude is reading (/w/a.txt)')
})

test('a line reused for another session follows that session only', async t => {
    const v = setup(t)
    v.sendTools([read1()], 't1')
    await v.elapse(500)
    assert.equal(v.line(), 'Claude is reading')
    v.sendTools([bash2({ id: 't9' })], 't9', 'other')
    v.props.sessionId = 'other'
    await v.elapse(0)
    assert.equal(v.line(), 'Claude is thinking', 'a tool new to the line waits 500 ms')
    await v.elapse(500)
    assert.equal(v.line(), 'Claude is running')
    v.sendTools([], null)
    await v.elapse(0)
    assert.equal(v.line(), 'Claude is running', 'the previous session no longer drives the line')
})

test('a launched ephemeral session never shows tools', async t => {
    const v = setup(t, { sessions: { main: { id: 'main', provider: 'claude_code', cwd: '/w', ephemeral: true } } })
    v.sendTools([read1()], 't1')
    assert.deepEqual(v.store.processStates.main.tools, [], 'the handler skips the message')
    // Tools can also come with a process state snapshot: the line ignores them too.
    v.store.processStates.main.tools = [read1()]
    v.store.processStates.main.lastStartedToolId = 't1'
    v.store.syncWorkingTools('main')
    v.store.recomputeVisualItems('main')
    await v.elapse(500)
    assert.equal(v.line(), 'Claude is thinking')
})

test('the process ending clears the tools', async t => {
    const v = setup(t)
    v.sendTools([read1()], 't1')
    await v.elapse(500)
    assert.equal(v.line(), 'Claude is reading')
    // setProcessState('dead'): the entry goes, then the rebuild drops the working row and its copy.
    delete v.store.processStates.main
    v.store.recomputeVisualItems('main')
    assert.equal(v.store.localState.workingTools.main, undefined)
    assert.equal(v.store.localState.workingToolVisibility.main, undefined, 'no probe (and its items) without a working row')
    await v.elapse(0)
    assert.equal(v.line(), 'Claude is thinking')
})

test('a line without live tools names none (Codex, as before)', async t => {
    const codex = setup(t, { liveTools: false })
    codex.sendTools([read1()], 't1')
    await codex.elapse(500)
    assert.equal(codex.line(), 'Claude is thinking')
})

for (const [where, hide, show] of [['a list off screen (KeepAlive cache)', 'hide', 'show'], ['a hidden page', 'hidePage', 'showPage']]) {
    test(`${where}: the line stays frozen and a tool that started meanwhile still waits 500 ms on return`, async t => {
        const v = setup(t)
        v.sendTools([read1()], 't1')
        await v.elapse(600)
        assert.equal(v.line(), 'Claude is reading')
        v[hide]()
        const rows = v.rows(), recomputes = v.recomputes()
        v.sendTools([bash2()], 't2')
        await v.elapse(3000)
        assert.equal(v.line(), 'Claude is reading', 'frozen while deferred, as the row was')
        assert.equal(v.recomputes(), recomputes)
        assert.strictEqual(v.rows(), rows)
        v[show]()
        await v.elapse(0)
        assert.equal(v.line(), 'Claude is thinking', 'the catch-up brings t2, new to the line')
        await v.elapse(499)
        assert.equal(v.line(), 'Claude is thinking')
        await v.elapse(1)
        assert.equal(v.line(), 'Claude is running')
    })
}

test('the first tool of a turn starting while the list is off screen waits 500 ms on return', async t => {
    const v = setup(t)
    v.hide()
    v.sendTools([read1()], 't1')
    await v.elapse(3000)
    assert.equal(v.line(), 'Claude is thinking')
    v.show()
    await v.elapse(499)
    assert.equal(v.line(), 'Claude is thinking')
    await v.elapse(1)
    assert.equal(v.line(), 'Claude is reading')
})

test('the Claude working line asks for live tools; the Codex one does not (as before)', () => {
    const claude = read('./claude_code/Message.vue'), codex = read('./codex/Message.vue')
    assert.match(claude, /<WorkingAssistantMessage v-else-if="isWorkingAssistantMessage"[^>]*\blive-tools\b/)
    assert.doesNotMatch(claude, /:tools=|:last-started-tool-id=|:last-tool-visible=/)
    assert.doesNotMatch(codex, /live-tools/)
})
