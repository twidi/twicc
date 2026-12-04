// Run with: node --test src/stores/midTurnStore.test.js (from the frontend dir)
// Mid-turn bubbles in the data store: a message sent while the agent works shows
// at once, until its real user_message line arrives
// (docs/plans/2026-12-04-anchor-sent-message-design.md §5, Part A).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createPinia, defineStore } from 'pinia'
import { toRaw } from 'vue'
import { DISPLAY_LEVEL, PROCESS_STATE, SYNTHETIC_ITEM } from '../constants.js'
import { matchMidTurnBubbles, midTurnLineNum, showsMidTurnBubble } from '../utils/midTurnBubbles.js'
import { matchableUserMessage } from '../utils/attachmentStrip.js'
import { getParsedContent, setParsedContent } from '../utils/parsedContent.js'

// data.js cannot be imported by Node: slice the real actions out of the source.
const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
function action(name) {
    const start = source.indexOf(`        ${name}(`)
    assert.ok(start >= 0, `Missing production action ${name}`)
    const end = source.indexOf('\n        /**', start)
    assert.ok(end > start, `Missing production action boundary ${name}`)
    return source.slice(start, end)
}
const ACTIONS = ['addMidTurnMessage', '_removeMidTurnMessage', 'resolveMidTurnMessages', 'registerOutgoingSend']

let serial = 0
function fixture({ state = PROCESS_STATE.ASSISTANT_TURN, itemsLength = 7, lastLine = 9 } = {}) {
    const helpers = { buildOptimisticUserMessageContent: text => ({ text }), extractUserMessageText: parsed => parsed?.text }
    const settings = {}
    const inflightSends = new Map()
    const deps = {
        SYNTHETIC_ITEM, DISPLAY_LEVEL, PROCESS_STATE, midTurnLineNum, matchMidTurnBubbles, showsMidTurnBubble, matchableUserMessage,
        userMessageMatchKey: (h, parsed) => parsed?.text ? 't:' + parsed.text : null,
        getProviderHelpers: () => helpers, getParsedContent, setParsedContent,
        optimisticAttachmentFields: () => ({}), snapshotAttachments: attachments => attachments,
        useSettingsStore: () => settings, inflightSends,
    }
    const actions = new Function(...Object.keys(deps), `let midTurnSeq = 0; return { ${ACTIONS.map(action).join('\n')} }`)(...Object.values(deps))
    const calls = { follow: [], anchor: [], optimistic: [], recompute: 0 }
    const store = defineStore(`mid-turn-${++serial}`, {
        state: () => ({
            sessions: { s: { id: 's', provider: 'codex', last_line: lastLine } },
            sessionItems: { s: Array.from({ length: itemsLength }, (_, i) => ({ line_num: i + 1 })) },
            processStates: { s: { state } },
            localState: { midTurnMessages: {}, optimisticMessages: {} },
        }),
        actions: {
            ...actions,
            getSession(id) { return this.sessions[id] },
            recomputeVisualItems() { calls.recompute++ },
            _followSendAnchor(...args) { calls.follow.push(args) },
            _setSendAnchor(...args) { calls.anchor.push(args) },
            promoteEphemeralSession() { return false },
            setOptimisticMessage(...args) { calls.optimistic.push(args) },
            setProcessState() {},
            registerInflightSend(id, snapshot) { inflightSends.set(id, { ...snapshot, sentAt: 1 }) },
        },
    })(createPinia())
    return { store, calls, inflightSends, bubbles: () => store.localState.midTurnMessages.s ?? [] }
}

/** A real user_message item with parsed text. */
function userLine(lineNum, text) {
    const item = { line_num: lineNum, kind: 'user_message', display_level: DISPLAY_LEVEL.ALWAYS }
    setParsedContent(item, { text })
    return item
}

test('addMidTurnMessage records the send point and keeps send order', () => {
    const f = fixture()
    const first = f.store.addMidTurnMessage('s', 'r1', { text: 'one', midTurnSendPoint: 9, sentAt: 5 })
    const second = f.store.addMidTurnMessage('s', 'r2', { text: 'two', midTurnSendPoint: 9, sentAt: 6 })
    assert.equal(first, -2001)
    assert.equal(second, -2002)
    assert.deepEqual(f.bubbles().map(item => item.line_num), [-2001, -2002])
    const [bubble] = f.bubbles()
    assert.equal(bubble._midTurn.sendPoint, 9)
    assert.equal(bubble._midTurn.requestId, 'r1')
    assert.equal(bubble._midTurn.matchKey, 't:one')
    assert.equal(bubble._midTurn.text, 'one')
    assert.equal(bubble._midTurn.entry.sentAt, 5)
    assert.equal(bubble.kind, 'user_message')
    assert.equal(bubble.syntheticKind, SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE.kind)
    assert.equal(bubble.display_level, DISPLAY_LEVEL.ALWAYS)
    assert.deepEqual(getParsedContent(bubble), { text: 'one' })
    assert.equal(f.calls.recompute, 2, 'each bubble shows at once')
})

test('resolveMidTurnMessages removes only matching bubbles after the send point', () => {
    const f = fixture()
    f.store.addMidTurnMessage('s', 'r1', { text: 'ok', midTurnSendPoint: 9 })
    f.store.resolveMidTurnMessages('s', [userLine(5, 'ok')])
    assert.deepEqual(f.bubbles().map(item => item.line_num), [-2001], 'an older identical line never clears it')
    assert.deepEqual(f.calls.follow, [])
    f.store.resolveMidTurnMessages('s', [userLine(5, 'ok'), userLine(10, 'ok')])
    assert.deepEqual(f.bubbles(), [])
    assert.deepEqual(f.calls.follow.map(args => args.slice(0, 3)), [['s', -2001, 10]])
})

test('resolveMidTurnMessages matches items in source order, whatever their array order', () => {
    const f = fixture()
    f.store.addMidTurnMessage('s', 'r1', { text: 'ok', midTurnSendPoint: 9 })
    f.store.resolveMidTurnMessages('s', [userLine(12, 'ok'), userLine(10, 'ok')])
    assert.deepEqual(f.calls.follow.map(args => args.slice(0, 3)), [['s', -2001, 10]])
})

test('an unrelated user_message does not clear a mid-turn bubble', () => {
    const f = fixture()
    f.store.addMidTurnMessage('s', 'r1', { text: 'mine', midTurnSendPoint: 9 })
    f.store.resolveMidTurnMessages('s', [userLine(10, 'from another device')])
    assert.deepEqual(f.bubbles().map(item => item.line_num), [-2001])
    assert.deepEqual(f.calls.follow, [])
})

test('resolveMidTurnMessages does nothing for a session without bubbles', () => {
    const f = fixture()
    f.store.resolveMidTurnMessages('s', [userLine(10, 'ok')])
    f.store.resolveMidTurnMessages('other', [userLine(10, 'ok')])
    assert.deepEqual(f.calls.follow, [])
    assert.equal(f.calls.recompute, 0)
})

test('_removeMidTurnMessage removes only its request', () => {
    const f = fixture()
    f.store.addMidTurnMessage('s', 'r1', { text: 'one', midTurnSendPoint: 9 })
    f.store.addMidTurnMessage('s', 'r2', { text: 'two', midTurnSendPoint: 9 })
    const recomputes = f.calls.recompute
    assert.equal(f.store._removeMidTurnMessage('s', 'r1'), -2001)
    assert.deepEqual(f.bubbles().map(item => item._midTurn.requestId), ['r2'])
    assert.equal(f.store._removeMidTurnMessage('s', 'unknown'), null)
    assert.equal(f.store._removeMidTurnMessage('other', 'r2'), null)
    assert.equal(f.calls.recompute, recomputes, 'callers recompute')
})

test('a mid-turn send records midTurnShown and the send point', () => {
    const f = fixture({ itemsLength: 7, lastLine: 9 })
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'hello' })
    const entry = f.inflightSends.get('r1')
    assert.equal(entry.midTurnShown, true)
    assert.equal(entry.midTurnSendPoint, 9)
    assert.equal(entry.optimisticShown, false)
    assert.deepEqual(f.calls.optimistic, [])
    const [bubble] = f.bubbles()
    assert.equal(bubble._midTurn.requestId, 'r1')
    assert.equal(bubble._midTurn.sendPoint, 9)
    assert.strictEqual(toRaw(bubble._midTurn.entry), entry, 'the bubble keeps the registry entry')
    assert.equal(bubble._midTurn.entry.sentAt, 1)
})

test('the send point is the loaded length when it exceeds last_line', () => {
    const f = fixture({ itemsLength: 12, lastLine: 9 })
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'hello' })
    assert.equal(f.inflightSends.get('r1').midTurnSendPoint, 12)
})

test('a mid-turn / command shows no bubble', () => {
    const f = fixture()
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: '/x' })
    const entry = f.inflightSends.get('r1')
    assert.equal(entry.midTurnShown, false)
    assert.equal(entry.midTurnSendPoint, null)
    assert.deepEqual(f.bubbles(), [])
    assert.deepEqual(f.calls.optimistic, [])
})

test('an idle send keeps the idle bubble path', () => {
    const f = fixture({ state: PROCESS_STATE.USER_TURN })
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'hello' })
    const entry = f.inflightSends.get('r1')
    assert.equal(entry.optimisticShown, true)
    assert.equal(entry.midTurnShown, false)
    assert.equal(entry.midTurnSendPoint, null)
    assert.deepEqual(f.bubbles(), [])
    assert.equal(f.calls.optimistic.length, 1)
})
