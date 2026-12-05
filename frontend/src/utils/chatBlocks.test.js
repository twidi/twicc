// frontend/src/utils/chatBlocks.test.js
//
// Run with:  node --test src/utils/chatBlocks.test.js   (from the frontend dir)

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { DISPLAY_LEVEL, DISPLAY_MODE, SYNTHETIC_ITEM } from '../constants.js'
import { computeVisualItems } from './visualItems.js'
import { setParsedContent } from './parsedContent.js'
import {
    BLOCK_REACHED_TOLERANCE_PX,
    blockTargets,
    lastAssistantTextBlock,
    markMessageBlocks,
    nextBlockTarget,
    prevBlockTarget,
    textBlockTargets,
} from './chatBlocks.js'

// Shorthand builders: `s` = block start, `i` = inner item, `d` = day separator.
const s = () => ({ isBlockStart: true })
const i = () => ({})
const d = () => ({ isDaySeparator: true })

// A transcript whose blocks start at these scroll offsets.
const TARGETS = [0, 1, 4, 5]
const TOPS = { 0: 0, 1: 100, 4: 900, 5: 1400 }
const topOf = (index) => TOPS[index]

test('blockTargets picks every block start', () => {
    // user | assistant×3 | user | assistant×2
    const items = [s(), s(), i(), i(), s(), s(), i()]
    assert.deepEqual(blockTargets(items), [0, 1, 4, 5])
})

test('blockTargets prefers the day separator introducing a block', () => {
    const items = [s(), i(), d(), s(), i()]
    assert.deepEqual(blockTargets(items), [0, 2])
})

test('blockTargets tolerates empty and sparse input', () => {
    assert.deepEqual(blockTargets([]), [])
    assert.deepEqual(blockTargets(null), [])
    assert.deepEqual(blockTargets([undefined, s()]), [1])
})

test('nextBlockTarget returns the first block below the viewport top', () => {
    assert.equal(nextBlockTarget(TARGETS, topOf, 0), 1)
    assert.equal(nextBlockTarget(TARGETS, topOf, 100), 4)
    assert.equal(nextBlockTarget(TARGETS, topOf, 500), 4)
    assert.equal(nextBlockTarget(TARGETS, topOf, 900), 5)
})

test('nextBlockTarget skips a block the scroller undershot', () => {
    // Landed a few pixels short of the block at 900: it counts as reached, so
    // the next press moves on instead of re-targeting it (the dead click).
    assert.equal(nextBlockTarget(TARGETS, topOf, 900 - 3), 5)
    assert.equal(nextBlockTarget(TARGETS, topOf, 900 - BLOCK_REACHED_TOLERANCE_PX + 1), 5)
})

test('nextBlockTarget keeps a block that is genuinely below the fold', () => {
    assert.equal(nextBlockTarget(TARGETS, topOf, 900 - BLOCK_REACHED_TOLERANCE_PX - 1), 4)
})

test('nextBlockTarget returns null inside the last block', () => {
    assert.equal(nextBlockTarget(TARGETS, topOf, 1400), null)
    assert.equal(nextBlockTarget(TARGETS, topOf, 3000), null)
    assert.equal(nextBlockTarget([], topOf, 0), null)
})

test('prevBlockTarget re-aligns the current block before leaving it', () => {
    // Deep inside the block that starts at 100.
    assert.equal(prevBlockTarget(TARGETS, topOf, 500), 1)
    // Scrolled a little past a block start: still that block.
    assert.equal(prevBlockTarget(TARGETS, topOf, 900 + BLOCK_REACHED_TOLERANCE_PX + 1), 4)
})

test('prevBlockTarget leaves for the previous block once aligned', () => {
    assert.equal(prevBlockTarget(TARGETS, topOf, 900), 1)
    assert.equal(prevBlockTarget(TARGETS, topOf, 100), 0)
    // An overshoot within the tolerance still counts as aligned.
    assert.equal(prevBlockTarget(TARGETS, topOf, 900 + 3), 1)
})

test('prevBlockTarget returns null at the very first block', () => {
    assert.equal(prevBlockTarget(TARGETS, topOf, 0), null)
    assert.equal(prevBlockTarget(TARGETS, topOf, 10), null)
    assert.equal(prevBlockTarget([], topOf, 500), null)
})

test('text navigation joins adjacent text across timeline events and splits at tools', () => {
    const user = { kind: 'user_message' }
    const assistant = { kind: 'assistant_message' }
    const items = [user, user, assistant, { isSessionEvent: true }, assistant,
        { kind: 'tool_use' }, { kind: 'reasoning' }, assistant, user]
    assert.deepEqual(textBlockTargets(items), [0, 2, 7, 8])
})

test('a collapsed tool suffix splits assistant text, but reasoning and statuses do not', () => {
    const assistant = { kind: 'assistant_message' }
    const items = [{ ...assistant, hasToolSuffix: true }, { isSessionEvent: true },
        assistant, { kind: 'reasoning' }, assistant,
        { ...assistant, syntheticKind: 'working-assistant-message' }]
    assert.deepEqual(textBlockTargets(items), [0, 2])
})

test('simplified text navigation sees tools hidden by a collapsed group', () => {
    const text = line_num => ({ line_num, kind: 'assistant_message', display_level: DISPLAY_LEVEL.ALWAYS })
    const middle = kind => ({ line_num: 2, kind, display_level: DISPLAY_LEVEL.COLLAPSIBLE, group_head: 1 })
    const project = item => computeVisualItems([{ ...text(1), group_tail: 2 }, item, text(3)], DISPLAY_MODE.SIMPLIFIED)
    assert.deepEqual(textBlockTargets(project(middle('tool_use'))), [0, 1])
    assert.deepEqual(textBlockTargets(project(middle('reasoning'))), [0])
    const thinking = middle('content_items')
    setParsedContent(thinking, { message: { content: [{ type: 'thinking' }] } })
    assert.deepEqual(textBlockTargets(project(thinking)), [0])
})

test('tool-only turns do not add a destination between consecutive user messages', () => {
    assert.deepEqual(textBlockTargets([
        { kind: 'user_message' }, { kind: 'tool_use' }, { kind: 'user_message' }, { kind: 'assistant_message' },
    ]), [0, 3])
})

test('the last assistant block keeps visible text across events and stops on the correct side of tools', () => {
    const user = { kind: 'user_message', lineNum: 1 }
    const text = { kind: 'assistant_message' }
    const live = { ...text, syntheticKind: SYNTHETIC_ITEM.STREAMING_BLOCK.kind }
    setParsedContent(live, { message: { content: [{ type: 'text', text: 'live' }] } })
    const status = { ...text, syntheticKind: SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE.kind }
    const tail = [{ isSessionEvent: true, hasToolGroup: true }, live, status, { kind: 'tool_use' }]
    for (const [middle, first] of [
        [{ ...text, hasToolPrefix: true }, 2], [{ ...text, hasToolSuffix: true }, 4],
        [{ kind: 'reasoning' }, 1], [{ kind: 'content_items' }, 4],
    ]) {
        const rows = [user, text, middle, ...tail]
        const block = lastAssistantTextBlock(rows, markMessageBlocks(rows))
        assert.deepEqual([block.first, block.last], [first, 4])
        assert.equal(textBlockTargets(rows).at(-1), first)
    }
    const rows = [text, user, status]
    assert.equal(lastAssistantTextBlock(rows, markMessageBlocks(rows)), null)
})

test('extending past a cached text with a collapsed tool suffix starts a new block', () => {
    const rows = [{ kind: 'user_message', lineNum: 1 }, { kind: 'assistant_message', hasToolSuffix: true }]
    const known = lastAssistantTextBlock(rows, markMessageBlocks(rows))
    rows.push({ isSessionEvent: true }, { kind: 'assistant_message' })
    const turn = markMessageBlocks(rows)
    turn.block = known
    assert.deepEqual(lastAssistantTextBlock(rows, turn), { boundary: 1, first: 3, last: 3 })
})
