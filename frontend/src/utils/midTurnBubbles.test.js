// Run with: node --test src/utils/midTurnBubbles.test.js (from the frontend dir)
// Mid-turn optimistic bubbles (docs/plans/2026-12-04-anchor-sent-message-design.md):
// line-number range, visibility rule, text matching and bubble/real-line pairing.
import test from 'node:test'
import assert from 'node:assert/strict'

import {
    carriesText,
    failedSendHealsWith,
    isMidTurnLineNum,
    isOptimisticUserLineNum,
    matchMidTurnBubbles,
    midTurnLineNum,
    showsMidTurnBubble,
} from './midTurnBubbles.js'

/** A real user_message item. */
const item = (line, text) => ({ line_num: line, kind: 'user_message', text })
const keyOf = (realItem) => `t:${realItem.text}`
const textOf = (realItem) => realItem.text

/** A mid-turn bubble sent in position `seq`, after real line `sendPoint`. */
const bubble = (seq, text, sendPoint = 0) => ({
    lineNum: midTurnLineNum(seq),
    sendPoint,
    matchKey: `t:${text}`,
    text,
})

test('midTurnLineNum stays inside -2001..-2998', () => {
    assert.equal(midTurnLineNum(0), -2001)
    assert.equal(midTurnLineNum(997), -2998)
    assert.equal(midTurnLineNum(998), -2001)
    assert.ok([0, 5, 997, 998, 5000].every(seq => isMidTurnLineNum(midTurnLineNum(seq))))
    assert.equal(isMidTurnLineNum(-2000), false)
    assert.equal(isMidTurnLineNum(-3000), false)
    assert.equal(isOptimisticUserLineNum(-2000), true)
})

test('showsMidTurnBubble only mid-turn and never for a / command', () => {
    assert.equal(showsMidTurnBubble({ state: 'assistant_turn', text: 'go on' }), true)
    assert.equal(showsMidTurnBubble({ state: 'assistant_turn', text: '  /review' }), false)
    assert.equal(showsMidTurnBubble({ state: 'assistant_turn', text: '' }), true) // attachments only
    assert.equal(showsMidTurnBubble({ state: 'user_turn', text: 'go on' }), false)
    assert.equal(showsMidTurnBubble({ state: undefined, text: 'go on' }), false)
})

test('carriesText matches whole lines only', () => {
    assert.equal(carriesText('ok', 'ok'), true)
    assert.equal(carriesText('first\nok', 'ok'), true)
    assert.equal(carriesText('look\nok', 'ok'), true)
    assert.equal(carriesText('a\nok\nb', 'ok'), true)
    assert.equal(carriesText('look', 'ok'), false)
    assert.equal(carriesText('ok then', 'ok'), false)
    assert.equal(carriesText('anything', ''), false)
})

test('matchMidTurnBubbles matches in send order', () => {
    const result = matchMidTurnBubbles({
        bubbles: [bubble(0, 'a'), bubble(1, 'b')],
        items: [item(10, 'a'), item(11, 'b')],
        keyOf,
        textOf,
    })
    assert.deepEqual(result, [
        { bubbleLineNum: -2001, lineNum: 10 },
        { bubbleLineNum: -2002, lineNum: 11 },
    ])
})

test('matchMidTurnBubbles ignores lines at or before the send point', () => {
    const result = matchMidTurnBubbles({
        bubbles: [bubble(0, 'ok', 9)],
        items: [item(5, 'ok')],
        keyOf,
        textOf,
    })
    assert.deepEqual(result, [])
})

test('matchMidTurnBubbles ignores non user_message items', () => {
    const result = matchMidTurnBubbles({
        bubbles: [bubble(0, 'ok')],
        items: [{ line_num: 10, kind: 'assistant_message', text: 'ok' }],
        keyOf,
        textOf,
    })
    assert.deepEqual(result, [])
})

test('matchMidTurnBubbles lets one merged line carry several bubbles', () => {
    const result = matchMidTurnBubbles({
        bubbles: [bubble(0, 'a'), bubble(1, 'b')],
        items: [item(12, 'a\nb')],
        keyOf,
        textOf,
    })
    assert.deepEqual(result, [
        { bubbleLineNum: -2001, lineNum: 12 },
        { bubbleLineNum: -2002, lineNum: 12 },
    ])
})

test('matchMidTurnBubbles consumes a line in pass 1 so equal texts pair in order', () => {
    const result = matchMidTurnBubbles({
        bubbles: [bubble(0, 'ok', 5), bubble(1, 'ok', 5)],
        items: [item(10, 'ok'), item(11, 'ok')],
        keyOf,
        textOf,
    })
    assert.deepEqual(result, [
        { bubbleLineNum: -2001, lineNum: 10 },
        { bubbleLineNum: -2002, lineNum: 11 },
    ])
})

test('matchMidTurnBubbles falls back in pass 2 onto a line consumed in pass 1', () => {
    // Bubble 1 consumes line 12 by exact key; line 12 also carries bubble 2's text.
    const result = matchMidTurnBubbles({
        bubbles: [bubble(0, 'a\nb'), bubble(1, 'b')],
        items: [item(12, 'a\nb')],
        keyOf,
        textOf,
    })
    assert.deepEqual(result, [
        { bubbleLineNum: -2001, lineNum: 12 },
        { bubbleLineNum: -2002, lineNum: 12 },
    ])
})

test('matchMidTurnBubbles returns an empty list without bubbles, without a scan', () => {
    const items = [item(10, 'a')]
    const scan = () => { throw new Error('items scanned') }
    items.filter = scan
    items.find = scan
    items[Symbol.iterator] = scan
    const result = matchMidTurnBubbles({ bubbles: [], items, keyOf, textOf })
    assert.deepEqual(result, [])
})

test('matchMidTurnBubbles leaves unmatched bubbles out', () => {
    const result = matchMidTurnBubbles({
        bubbles: [bubble(0, 'a'), bubble(1, 'b')],
        items: [item(10, 'a')],
        keyOf,
        textOf,
    })
    assert.deepEqual(result, [{ bubbleLineNum: -2001, lineNum: 10 }])
})

test('failedSendHealsWith ignores lines at or before the send point', () => {
    assert.equal(failedSendHealsWith({ midTurnSendPoint: 9 }, { line_num: 9 }), false)
    assert.equal(failedSendHealsWith({ midTurnSendPoint: 9 }, { line_num: 10 }), true)
    assert.equal(failedSendHealsWith({ midTurnSendPoint: null }, { line_num: 1 }), true)
    assert.equal(failedSendHealsWith({}, { line_num: 1 }), true, 'an idle failed send has no send point')
})
