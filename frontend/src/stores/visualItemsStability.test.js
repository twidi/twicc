import { normalizeChatTimestamp, placeSessionEvents } from '../utils/chatEvents/placement.js'
import { projectEventSegments } from '../utils/chatEvents/segments.js'
import { createVisualItemsViews } from '../utils/visualItemsViews.js'
import { mergeSessionEventRows, insertEventDaySeparators } from '../utils/chatEvents/rows.js'
import { jsonValuesEqual } from '../utils/jsonValuesEqual.js'
import { orderCompactItems } from '../utils/chatEvents/placement.js'
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createPinia, defineStore } from 'pinia'
import { computed, watch, nextTick, toRaw } from 'vue'
import { DISPLAY_LEVEL, DISPLAY_MODE, PROCESS_STATE, SYNTHETIC_ITEM } from '../constants.js'
import { computeVisualItems, visualItemEqual, insertDaySeparators, makeBackgroundWorkStatusItem, markLiveTimestampAnchor } from '../utils/visualItems.js'
import { lastAssistantTextBlock, markMessageBlocks, sameTextBlockRole, visualTurnIndex } from '../utils/chatBlocks.js'
import { getParsedContent, setParsedContent } from '../utils/parsedContent.js'
import { buildBackgroundWorkStatusLines } from '../utils/backgroundWork.js'
import { isBufferActive } from '../utils/streamingBuffer.js'

const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
function section(startText, endText) {
    const start = source.indexOf(startText)
    const end = source.indexOf(endText, start)
    assert.ok(start >= 0 && end > start)
    return source.slice(start, end)
}
const helperSource = section('function computeLastToolVisible(', '\n/**') + section('function getStreamingItemMetadata(', '\n/**')
const actionSource = section('        recomputeVisualItems(sessionId)', '\n        /**')
const toggleSource = section('        toggleSessionDebug(sessionId)', '\n        /**')
let id = 0
function fixture({ working = false, items = [message(1)], sessions = {}, extraItems = {} } = {}) {
    const settings = { getDisplayMode: DISPLAY_MODE.NORMAL, areMessageTimestampsShown: false }
    const deps = { placeSessionEvents, projectEventSegments, mergeSessionEventRows, insertEventDaySeparators, jsonValuesEqual, useSettingsStore: () => settings, DISPLAY_LEVEL, DISPLAY_MODE, PROCESS_STATE, SYNTHETIC_ITEM,
        computeVisualItems, visualItemEqual, insertDaySeparators, makeBackgroundWorkStatusItem, markLiveTimestampAnchor, markMessageBlocks, sameTextBlockRole, visualTurnIndex, orderCompactItems,
        getParsedContent, setParsedContent, buildBackgroundWorkStatusLines, isBufferActive,
        isLaunchedEphemeral: () => false, toRaw, normalizeChatTimestamp, debugAppendSafeSessions: new Set(),
        visualItemsViews: createVisualItemsViews({ document: null }) }
    const actions = new Function(...Object.keys(deps), `${helperSource}\nreturn { ${actionSource}\n${toggleSource} }`)(...Object.values(deps))
    const store = defineStore(`visual-stability-${++id}`, {
        state: () => ({ sessions: { main: { id: 'main', provider: 'claude_code' }, ...sessions }, sessionItems: { main: items, ...extraItems },
            processStates: working ? { main: { state: PROCESS_STATE.ASSISTANT_TURN, label: 'working', tools: [] } } : {},
            localState: { sessionEventSegments: {}, sessionEventRetired: {}, sessionInternalExpandedGroups: {}, sessionEventHistory: {}, failedSends: {}, optimisticMessages: {}, sessionDebugOverride: {}, sessionExpandedGroups: {},
                sessionDetailedBlocks: {}, streamingBlocks: {}, sessionVisualItems: {}, visualItemCache: {}, workingToolVisibility: {} } }), actions,
    })(createPinia())
    store.recomputeVisualItems('main')
    return { store, settings, rows: () => store.localState.sessionVisualItems.main }
}
function message(line, extra = {}) {
    return { line_num: line, kind: 'assistant_message', display_level: DISPLAY_LEVEL.ALWAYS,
        content: JSON.stringify({ type: 'assistant', message: { role: 'assistant', content: [{ type: 'text', text: `Message ${line}` }] } }), ...extra }
}

test('same-content recompute preserves the visual list and its subscribers', async () => {
    const f = fixture(), before = f.rows()
    const rows = computed(() => f.rows())
    let updates = 0
    const stop = watch(rows, () => updates++)
    try {
        f.store.recomputeVisualItems('main')
        await nextTick()
        assert.strictEqual(f.rows(), before)
        assert.equal(updates, 0)
    } finally { stop() }
})

test('empty recomputes preserve the empty visual list', () => {
    const f = fixture({ items: [] }), before = f.rows()
    f.store.recomputeVisualItems('main')
    assert.strictEqual(f.rows(), before)
})

test('insertion deletion and order changes replace the visual list', () => {
    const f = fixture(), before = f.rows()
    f.store.sessionItems.main.push(message(2))
    f.store.recomputeVisualItems('main')
    assert.notStrictEqual(f.rows(), before)
    assert.deepEqual(f.rows().map(r => r.lineNum), [1, 2])
    const inserted = f.rows()
    f.store.sessionItems.main.reverse()
    f.store.recomputeVisualItems('main')
    assert.notStrictEqual(f.rows(), inserted)
    assert.deepEqual(f.rows().map(r => r.lineNum), [2, 1])
    f.store.sessionItems.main.pop()
    f.store.recomputeVisualItems('main')
    assert.deepEqual(f.rows().map(r => r.lineNum), [2])
})

test('display mode and group expansion still change visible rows', () => {
    const f = fixture({ items: [message(1), message(2, { display_level: DISPLAY_LEVEL.DEBUG_ONLY })] })
    assert.deepEqual(f.rows().map(r => r.lineNum), [1])
    // The debug view is only the per-session override (no global debug mode).
    f.store.localState.sessionDebugOverride.main = true
    f.store.recomputeVisualItems('main')
    assert.deepEqual(f.rows().map(r => r.lineNum), [1, 2])
    delete f.store.localState.sessionDebugOverride.main
    f.settings.getDisplayMode = DISPLAY_MODE.SIMPLIFIED
    f.store.sessionItems.main = [message(1, { display_level: DISPLAY_LEVEL.COLLAPSIBLE, group_head: 1, group_tail: 2 }),
        message(2, { display_level: DISPLAY_LEVEL.COLLAPSIBLE, group_head: 1, group_tail: 2 })]
    f.store.recomputeVisualItems('main')
    assert.deepEqual(f.rows().map(r => r.lineNum), [1])
    f.store.localState.sessionExpandedGroups.main = [1]
    f.store.recomputeVisualItems('main')
    assert.deepEqual(f.rows().map(r => r.lineNum), [1, 2])
})

test('unchanged working status preserves parsed content', () => {
    const f = fixture({ working: true }), before = f.rows(), row = before.at(-1), parsed = getParsedContent(row)
    f.store.processStates.main.tools = []
    f.store.recomputeVisualItems('main')
    assert.strictEqual(f.rows(), before)
    assert.strictEqual(getParsedContent(f.rows().at(-1)), parsed)
})

test('working label changes remain visible', () => {
    const f = fixture({ working: true })
    for (const change of [
        { label: 'waiting for sub-agent' },
        { label: 'compacting' },
        { label_ui_message: { key: 'session.working.compacting' } },
    ]) {
        const before = f.rows().at(-1)
        Object.assign(f.store.processStates.main, change)
        f.store.recomputeVisualItems('main')
        assert.notStrictEqual(f.rows().at(-1), before)
        const parsed = getParsedContent(f.rows().at(-1))
        assert.deepEqual([parsed.label, parsed.labelUiMessage], [f.store.processStates.main.label, f.store.processStates.main.label_ui_message ?? null])
    }
})

test('working tools stay out of the row: a tools or target change keeps the list and its working row', () => {
    // WorkingAssistantMessage reads the store's copy of the tools (getWorkingTools), so they must not churn the list.
    const f = fixture({ working: true })
    for (const change of [
        { tools: [{ id: 'read', name: 'Read', input: { file_path: '/fixture/file' } }] },
        { lastStartedToolId: 'read' },
        { tools: [] },
    ]) {
        const before = f.rows(), row = before.at(-1)
        Object.assign(f.store.processStates.main, change)
        f.store.recomputeVisualItems('main')
        assert.strictEqual(f.rows(), before)
        assert.strictEqual(f.rows().at(-1), row)
        const parsed = getParsedContent(row)
        for (const key of ['tools', 'lastStartedToolId', 'lastToolVisible']) assert.equal(Object.hasOwn(parsed, key), false, key)
    }
})

test('the debug override of a session applies to its subagents at any level', () => {
    const items = () => [message(1), message(2, { display_level: DISPLAY_LEVEL.DEBUG_ONLY })]
    const f = fixture({
        sessions: { sub: { id: 'sub', parent_session_id: 'main' }, deep: { id: 'deep', parent_session_id: 'sub' }, other: { id: 'other' } },
        extraItems: { sub: items(), deep: items(), other: items() },
    })
    const lines = id => (f.store.localState.sessionVisualItems[id] || []).map(r => r.lineNum)
    for (const id of ['sub', 'deep', 'other']) f.store.recomputeVisualItems(id)
    assert.deepEqual(['main', 'sub', 'deep', 'other'].map(id => lines(id).length), [1, 1, 1, 1])
    f.store.toggleSessionDebug('main')
    assert.deepEqual(['main', 'sub', 'deep', 'other'].map(id => lines(id).length), [1, 2, 2, 1])
    assert.equal(f.store.localState.sessionDebugOverride.sub, undefined)
    f.store.toggleSessionDebug('main')
    assert.deepEqual(['sub', 'deep'].map(id => lines(id).length), [1, 1])
})

test('events-only sessions retain stable event rows without source messages', () => {
    const f = fixture({ items: [] })
    f.store.localState.sessionEventHistory = { main: { snapshot: { events: [{ id: 7, occurred_at: '2026-10-27T00:00:00.000000Z' }], sessions: {} } } }
    f.store.recomputeVisualItems('main'); assert.deepEqual(f.rows().map(r => r.lineNum), ['event:7'])
    const first = f.rows(); f.store.recomputeVisualItems('main'); assert.strictEqual(f.rows(), first)
})
test('events preserve logical flags and the retained conversation response across display modes', () => {
    const f = fixture({ items: [{ ...message(1), kind: 'user_message', timestamp: '2026-10-27T00:00:00Z' },
        message(2, { timestamp: '2026-10-27T00:00:02Z' }), message(3, { timestamp: '2026-10-27T00:00:04Z' })] })
    f.store.localState.sessionEventHistory = { main: { snapshot: { events: [{ id: 7, occurred_at: '2026-10-27T00:00:03.000000Z' }], sessions: {} } } }
    for (const mode of ['normal', 'debug', 'simplified', 'conversation']) {
        f.settings.getDisplayMode = mode; f.store.recomputeVisualItems('main')
        assert.equal(f.rows().filter(r => r.isSessionEvent).length, 1)
        const event = f.rows().find(r => r.isSessionEvent)
        assert.equal(event.isBlockStart, undefined); assert.equal(event.detailToggleFor, undefined)
        if (mode === 'conversation') assert.deepEqual(f.rows().filter(r => !r.isSessionEvent).map(r => r.lineNum), [1, 3])
        const items = toRaw(f.rows())
        const turn = visualTurnIndex.get(items)
        const block = lastAssistantTextBlock(items, turn)
        assert.deepEqual([turn.userLine, items[block.first].lineNum, items[block.last].lineNum], [1, mode === 'conversation' ? 3 : 2, 3])
        const old = f.rows(); f.store.recomputeVisualItems('main'); assert.strictEqual(f.rows(), old)
    }
})
test('working status follows the displayed event segment containing its last tool', () => {
    const tool = line => message(line, { timestamp: `2026-10-27T00:00:0${line}Z`, display_level: DISPLAY_LEVEL.COLLAPSIBLE, group_head: 2, group_tail: 4,
        content: JSON.stringify({ message: { content: [{ type: 'tool_use', id: `tool-${line}`, name: 'Read' }] } }) })
    const f = fixture({ working: true, items: [message(1, { kind: 'user_message', timestamp: '2026-10-27T00:00:01Z' }), tool(2), tool(3), tool(4)] })
    f.settings.getDisplayMode = DISPLAY_MODE.SIMPLIFIED
    f.store.processStates.main.lastStartedToolId = 'tool-4'
    f.store.localState.sessionEventHistory.main = { snapshot: { events: [{ id: 7, occurred_at: '2026-10-27T00:00:03Z' }], sessions: {} } }
    f.store.recomputeVisualItems('main')
    f.store.localState.sessionEventSegments.main = f.store.localState.sessionEventSegments.main.map(segment => ({ ...segment, expanded: segment.head === 3 }))
    f.store.recomputeVisualItems('main')
    assert.ok(f.rows().some(row => row.syntheticKind === SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE.kind))
    assert.equal(f.store.localState.workingToolVisibility.main('tool-4'), true)
    // tool-2 sits in the collapsed segment.
    assert.equal(f.store.localState.workingToolVisibility.main('tool-2'), false)
})

test('tool appends retain the followed text block until its grouping or owner changes', () => {
    const tool = line => message(line, { kind: 'tool_use' })
    const user = line => message(line, { kind: 'user_message' })
    const f = fixture({ items: [user(1), message(2), tool(3), message(4), message(5)] })
    const turn = () => visualTurnIndex.get(toRaw(f.rows()))
    const block = () => lastAssistantTextBlock(toRaw(f.rows()), turn())
    const original = block()
    assert.deepEqual(original, { boundary: 2, first: 3, last: 4 })

    f.store.sessionItems.main.push(tool(6))
    f.store.recomputeVisualItems('main')
    assert.strictEqual(turn().block, original)
    f.store.sessionItems.main.push(...Array.from({ length: 1000 }, (_, i) => tool(i + 7)))
    f.store.recomputeVisualItems('main')
    assert.equal(turn().userLine, 1)
    assert.strictEqual(turn().block, original)

    f.store.sessionItems.main[2] = message(3)
    f.store.recomputeVisualItems('main')
    assert.equal(block().first, 1)
    f.store.sessionItems.main.push(user(1007), tool(1008))
    f.store.recomputeVisualItems('main')
    assert.equal(turn().userLine, 1007)
    assert.equal(block(), null)
})

test('hydrating a retained content row can split a followed block', () => {
    const content = types => ({ message: { content: types.map(type => ({ type })) } })
    const middle = message(3, { kind: 'content_items', content: null })
    setParsedContent(middle, content(['thinking']))
    const f = fixture({ items: [message(1, { kind: 'user_message' }), message(2), middle, message(4)] })
    const before = toRaw(f.rows())
    assert.equal(lastAssistantTextBlock(before, visualTurnIndex.get(before)).first, 1)
    setParsedContent(f.store.sessionItems.main[2], content(['thinking', 'tool_use']))
    f.store.recomputeVisualItems('main')
    const after = toRaw(f.rows())
    assert.notStrictEqual(after, before)
    assert.strictEqual(after[2], before[2])
    assert.equal(lastAssistantTextBlock(after, visualTurnIndex.get(after)).first, 3)
})

test('extending a followed block reads only the new text and the previous endpoint', () => {
    const f = fixture({ items: [message(1, { kind: 'user_message' }),
        ...Array.from({ length: 1000 }, (_, i) => message(i + 2))] })
    const before = toRaw(f.rows())
    assert.equal(lastAssistantTextBlock(before, visualTurnIndex.get(before)).first, 1)
    f.store.sessionItems.main.push(message(1002))
    f.store.recomputeVisualItems('main')
    const after = toRaw(f.rows())
    const reads = []
    const counted = new Proxy(after, { get(items, key) {
        if (/^\d+$/.test(key)) reads.push(Number(key))
        return items[key]
    } })
    const block = lastAssistantTextBlock(counted, visualTurnIndex.get(after))
    assert.deepEqual(block, { boundary: 0, first: 1, last: 1001 })
    assert.deepEqual(reads, [1001, 1000])

    f.store.sessionItems.main.push(message(1003, { kind: 'tool_use' }), message(1004))
    f.store.recomputeVisualItems('main')
    const split = toRaw(f.rows())
    assert.deepEqual(lastAssistantTextBlock(split, visualTurnIndex.get(split)), { boundary: 1002, first: 1003, last: 1003 })
})

test('confirming the last streaming text keeps its known block when the endpoint stays in place', () => {
    const f = fixture({ items: [message(1, { kind: 'user_message' }), message(2)] })
    f.store.localState.streamingBlocks.main = {
        messageId: 'live', blocks: [{ blockType: 'text', blockIndex: 0, text: 'Reply' }],
    }
    f.store.recomputeVisualItems('main')
    const live = toRaw(f.rows())
    assert.equal(live.at(-1).syntheticKind, SYNTHETIC_ITEM.STREAMING_BLOCK.kind)
    const block = lastAssistantTextBlock(live, visualTurnIndex.get(live))
    assert.deepEqual(block, { boundary: 0, first: 1, last: 2 })

    delete f.store.localState.streamingBlocks.main
    f.store.sessionItems.main.push(message(3))
    f.store.recomputeVisualItems('main')
    const confirmed = toRaw(f.rows())
    assert.equal(confirmed.at(-1).lineNum, 3)
    assert.strictEqual(lastAssistantTextBlock(confirmed, visualTurnIndex.get(confirmed)), block)
})

// The anchored mode docks the live row under the chat (SessionItemsList.vue): the last
// transcript row must then close its block, or the CSS leaves its card open.
test('a docked live row does not keep the transcript block open', () => {
    for (const state of [PROCESS_STATE.ASSISTANT_TURN, PROCESS_STATE.STARTING]) {
        for (const anchored of [false, true]) {
            const f = fixture()
            f.settings.isAnchorSentMessageEnabled = anchored
            f.store.processStates.main = { state, tools: [] }
            f.store.recomputeVisualItems('main')
            const [last, live] = f.rows()
            assert.ok(live.syntheticKind, state)
            assert.equal(last.isBlockEnd, anchored, `${state}, anchored: ${anchored}`)
            assert.equal(live.isBlockEnd, true)
        }
    }
})
