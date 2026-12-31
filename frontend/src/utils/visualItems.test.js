// Run with: node --test src/utils/visualItems.test.js (from the frontend dir)
import test from 'node:test'
import assert from 'node:assert/strict'

import { DISPLAY_LEVEL, DISPLAY_MODE, SYNTHETIC_ITEM } from '../constants.js'
import { getParsedContent } from './parsedContent.js'
import { computeVisualItems, makeBackgroundWorkStatusItem, markLiveTimestampAnchor, visualItemEqual } from './visualItems.js'

function makeItem(lineNum, displayLevel, groupHead = null) {
    return {
        line_num: lineNum,
        content: JSON.stringify({
            type: 'assistant',
            message: { content: [{ type: 'thinking', thinking: 'Working…' }] },
        }),
        kind: displayLevel === DISPLAY_LEVEL.ALWAYS ? 'assistant_message' : 'content_items',
        display_level: displayLevel,
        group_head: groupHead,
        group_tail: null,
    }
}

test('simplified visual items identify every externally grouped item', () => {
    const items = [
        makeItem(1, DISPLAY_LEVEL.COLLAPSIBLE, 1),
        makeItem(2, DISPLAY_LEVEL.COLLAPSIBLE, 1),
        makeItem(3, DISPLAY_LEVEL.ALWAYS),
    ]

    const visualItems = computeVisualItems(items, DISPLAY_MODE.SIMPLIFIED, [1])

    assert.deepEqual(
        visualItems.map(item => [item.lineNum, item.externallyGrouped]),
        [[1, true], [2, true], [3, false]],
    )
    assert.equal(visualItems[0].isGroupHead, true)
})

test('background work status item: none without lines', () => {
    assert.equal(makeBackgroundWorkStatusItem([], { kind: 'assistant_message' }), null)
    assert.equal(makeBackgroundWorkStatusItem(null, null), null)
})

test('background work status item: synthetic, last-row flags, lines in parsed content', () => {
    const lines = [{ kind: 'shells', text: '1 background shell still running' }]
    const item = makeBackgroundWorkStatusItem(lines, { kind: 'assistant_message', isBlockEnd: true })

    assert.equal(item.lineNum, SYNTHETIC_ITEM.BACKGROUND_WORK_STATUS.lineNum)
    assert.equal(item.syntheticKind, SYNTHETIC_ITEM.BACKGROUND_WORK_STATUS.kind)
    assert.equal(item.isBlockStart, false)
    assert.equal(item.isBlockEnd, true)
    assert.deepEqual(getParsedContent(item).lines, lines)

    // Right after a user message (or with nothing above), it opens its own card.
    assert.equal(makeBackgroundWorkStatusItem(lines, { kind: 'user_message' }).isBlockStart, true)
    assert.equal(makeBackgroundWorkStatusItem(lines, null).isBlockStart, true)
})

test('background work status item: the stabilizer sees a count change', () => {
    const one = [{ kind: 'shells', text: '1 background shell still running' }]
    const two = [{ kind: 'shells', text: '2 background shells still running' }]
    const previous = { kind: 'assistant_message' }

    assert.equal(visualItemEqual(makeBackgroundWorkStatusItem(one, previous), makeBackgroundWorkStatusItem(one, previous)), true)
    assert.equal(visualItemEqual(makeBackgroundWorkStatusItem(one, previous), makeBackgroundWorkStatusItem(two, previous)), false)
})

function vi(lineNum, kind = 'assistant_message', extra = {}) {
    return { lineNum, kind, isBlockStart: false, isBlockEnd: false, ...extra }
}

function anchors(items) {
    return items.filter(item => item.isLiveTimestampAnchor).map(item => item.lineNum)
}

test('live timestamp anchor: last real item before the working placeholder', () => {
    const working = SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE
    const items = [
        vi(1, 'user_message', { isBlockStart: true, isBlockEnd: true }),
        vi(2, 'assistant_message', { isBlockStart: true }),
        vi(3),
        vi(working.lineNum, 'assistant_message', { syntheticKind: working.kind, isBlockEnd: true }),
    ]
    markLiveTimestampAnchor(items)
    assert.deepEqual(anchors(items), [3])
})

test('live timestamp anchor: a streaming block carries the time', () => {
    const streaming = SYNTHETIC_ITEM.STREAMING_BLOCK
    const items = [
        vi(2, 'assistant_message', { isBlockStart: true }),
        vi(3, 'content_items', { isGroupHead: true, isExpanded: false }),
        vi(streaming.baseLineNum, 'assistant_message', { syntheticKind: streaming.kind, isBlockEnd: true }),
    ]
    markLiveTimestampAnchor(items)
    assert.deepEqual(anchors(items), [streaming.baseLineNum])
})

test('live timestamp anchor: skips collapsed group heads', () => {
    const working = SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE
    const items = [
        vi(2, 'assistant_message', { isBlockStart: true }),
        vi(3, 'content_items', { isGroupHead: true, isExpanded: false }),
        vi(working.lineNum, 'assistant_message', { syntheticKind: working.kind, isBlockEnd: true }),
    ]
    markLiveTimestampAnchor(items)
    assert.deepEqual(anchors(items), [2])
})

test('live timestamp anchor: an expanded group head can carry the time', () => {
    const working = SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE
    const items = [
        vi(2, 'assistant_message', { isBlockStart: true }),
        vi(3, 'content_items', { isGroupHead: true, isExpanded: true }),
        vi(working.lineNum, 'assistant_message', { syntheticKind: working.kind, isBlockEnd: true }),
    ]
    markLiveTimestampAnchor(items)
    assert.deepEqual(anchors(items), [3])
})

test('live timestamp anchor: never crosses the user message', () => {
    const starting = SYNTHETIC_ITEM.STARTING_ASSISTANT_MESSAGE
    const items = [
        vi(1, 'user_message', { isBlockStart: true, isBlockEnd: true }),
        vi(starting.lineNum, 'assistant_message', { syntheticKind: starting.kind, isBlockStart: true, isBlockEnd: true }),
    ]
    markLiveTimestampAnchor(items)
    assert.deepEqual(anchors(items), [])
})

test('live timestamp anchor: none when the block ends with a real item', () => {
    const items = [
        vi(2, 'assistant_message', { isBlockStart: true }),
        vi(3, 'assistant_message', { isBlockEnd: true }),
    ]
    markLiveTimestampAnchor(items)
    assert.deepEqual(anchors(items), [])
})

// Mid-turn bubbles sit between the live placeholders and the working row
// (docs/plans/2026-12-04-anchor-sent-message-design.md §A2).
const midTurnBubble = (lineNum, extra = {}) => vi(lineNum, 'user_message', { syntheticKind: SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE.kind, ...extra })

test('live timestamp anchor skips trailing mid-turn bubbles and the working row', () => {
    const { STREAMING_BLOCK: streaming, WORKING_ASSISTANT_MESSAGE: working } = SYNTHETIC_ITEM
    const items = [
        vi(5, 'assistant_message', { isBlockStart: true }),
        vi(streaming.baseLineNum, 'assistant_message', { syntheticKind: streaming.kind, isBlockEnd: true }),
        midTurnBubble(-2001, { isBlockStart: true }),
        midTurnBubble(-2002, { isBlockEnd: true }),
        vi(working.lineNum, 'assistant_message', { syntheticKind: working.kind, isBlockStart: true, isBlockEnd: true }),
    ]
    markLiveTimestampAnchor(items)
    assert.deepEqual(anchors(items), [streaming.baseLineNum])
})

test('live timestamp anchor skips a trailing bubble when the working row is hidden', () => {
    const streaming = SYNTHETIC_ITEM.STREAMING_BLOCK
    const items = [
        vi(5, 'assistant_message', { isBlockStart: true }),
        vi(streaming.baseLineNum, 'assistant_message', { syntheticKind: streaming.kind, isBlockEnd: true }),
        midTurnBubble(-2001, { isBlockStart: true, isBlockEnd: true }),
    ]
    markLiveTimestampAnchor(items)
    assert.deepEqual(anchors(items), [streaming.baseLineNum])
})

test('live timestamp anchor: none when a real item precedes the trailing bubbles', () => {
    const working = SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE
    const items = [
        vi(4, 'assistant_message', { isBlockStart: true }),
        vi(5, 'content_items', { isBlockEnd: true }),
        midTurnBubble(-2001, { isBlockStart: true, isBlockEnd: true }),
        vi(working.lineNum, 'assistant_message', { syntheticKind: working.kind, isBlockStart: true, isBlockEnd: true }),
    ]
    markLiveTimestampAnchor(items)
    assert.deepEqual(anchors(items), [])
})

test('idle bubble before the working row keeps today\'s result', () => {
    const { OPTIMISTIC_USER_MESSAGE: optimistic, WORKING_ASSISTANT_MESSAGE: working } = SYNTHETIC_ITEM
    const items = [
        vi(5, 'assistant_message', { isBlockStart: true, isBlockEnd: true }),
        vi(optimistic.lineNum, 'user_message', { syntheticKind: optimistic.kind, isBlockStart: true, isBlockEnd: true }),
        vi(working.lineNum, 'assistant_message', { syntheticKind: working.kind, isBlockStart: true, isBlockEnd: true }),
    ]
    markLiveTimestampAnchor(items)
    assert.deepEqual(anchors(items), [])
})

function conversationTurn() {
    const row = (line, kind, level) => ({ line_num: line, kind, display_level: level, content: '{}', group_head: null, group_tail: null })
    return [
        row(1, 'user_message', DISPLAY_LEVEL.ALWAYS),
        row(2, 'tool_use', DISPLAY_LEVEL.COLLAPSIBLE),
        row(3, 'image', DISPLAY_LEVEL.ALWAYS),
        row(4, 'assistant_message', DISPLAY_LEVEL.ALWAYS),
        row(5, 'assistant_message', DISPLAY_LEVEL.ALWAYS),
    ]
}

test('conversation mode shows a generated image in a collapsed turn', () => {
    const items = conversationTurn()
    const rows = computeVisualItems(items, DISPLAY_MODE.CONVERSATION, [], false, new Set())
    assert.deepEqual(rows.map(row => row.lineNum), [1, 3, 5])
    assert.equal(rows[1].collapsedTurn, true)
})

test('conversation mode shows a generated image of the open turn', () => {
    const items = conversationTurn()
    const rows = computeVisualItems(items, DISPLAY_MODE.CONVERSATION, [], true, new Set())
    assert.deepEqual(rows.map(row => row.lineNum), [1, 3])
})

test('a detailed conversation turn renders its image in full', () => {
    const items = conversationTurn()
    const rows = computeVisualItems(items, DISPLAY_MODE.CONVERSATION, [], false, new Set([1]))
    assert.deepEqual(rows.map(row => row.lineNum), [1, 2, 3, 4, 5])
    assert.equal(rows[2].collapsedTurn, undefined)
})
