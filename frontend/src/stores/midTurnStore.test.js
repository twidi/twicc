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
import { matchMidTurnBubbles, MID_TURN_NOT_TAKEN_CODE, midTurnLineNum, showsMidTurnBubble } from '../utils/midTurnBubbles.js'
import { matchableUserMessage } from '../utils/attachmentStrip.js'
import { clearParsedContent, getParsedContent, setParsedContent } from '../utils/parsedContent.js'
import { i18n } from '../i18n/index.js'
import { carriesAsyncQuestionAnswers } from '../utils/asyncQuestions.js'

// data.js cannot be imported by Node: slice the real actions out of the source.
const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
function action(name) {
    const start = source.indexOf(`        ${name}(`)
    assert.ok(start >= 0, `Missing production action ${name}`)
    const end = source.indexOf('\n        /**', start)
    assert.ok(end > start, `Missing production action boundary ${name}`)
    return source.slice(start, end)
}
const ACTIONS = ['addMidTurnMessage', '_removeMidTurnMessage', 'resolveMidTurnMessages', 'registerOutgoingSend',
    'cancelStagedOutgoingSend', '_applySendFailure', 'updateSessionItemsContent', '_scheduleMidTurnOrphanCheck',
    '_convertMidTurnOrphans']
// The apiErrorRecovery getter: `(state) => (sessionId, lineNum) => ...`.
function getter(name) {
    const start = source.indexOf(`        ${name}: (state) =>`)
    assert.ok(start >= 0, `Missing production getter ${name}`)
    const end = source.indexOf('\n        /**', start)
    return source.slice(start + `        ${name}: `.length, end).trim().replace(/,$/, '')
}

let serial = 0
function fixture({ state = PROCESS_STATE.ASSISTANT_TURN, itemsLength = 7, lastLine = 9, stubFailure = false } = {}) {
    const calls = { follow: [], anchor: [], optimistic: [], recompute: 0, clearedOptimistic: 0, failures: [], saved: [], inflightAtFailure: [] }
    const helpers = { buildOptimisticUserMessageContent: text => ({ text }), extractUserMessageText: parsed => parsed?.text }
    const settings = {}
    const inflightSends = new Map()
    const deps = {
        SYNTHETIC_ITEM, DISPLAY_LEVEL, PROCESS_STATE, midTurnLineNum, matchMidTurnBubbles, showsMidTurnBubble, matchableUserMessage,
        userMessageMatchKey: (h, parsed) => parsed?.text ? 't:' + parsed.text : null,
        getProviderHelpers: () => helpers, getParsedContent, setParsedContent,
        optimisticAttachmentFields: () => ({}), snapshotAttachments: attachments => attachments,
        useSettingsStore: () => settings, inflightSends,
        i18n, isLaunchedEphemeral: () => false, clearParsedContent, toRaw, MID_TURN_ORPHAN_GRACE_MS: 0,
        MID_TURN_NOT_TAKEN_CODE, carriesAsyncQuestionAnswers,
        saveInflightSend: async (...args) => { calls.saved.push(args) },
    }
    const actions = new Function(...Object.keys(deps),
        `let midTurnSeq = 0; const midTurnOrphanTimers = new Map(); return { ${ACTIONS.map(action).join('\n')} }`)(...Object.values(deps))
    // Records the conversion calls; removes the bubble like the real action.
    const failureStub = {
        _applySendFailure(requestId, entry, info) {
            calls.failures.push([requestId, { ...entry }, info])
            calls.inflightAtFailure.push(inflightSends.has(requestId))
            this._removeMidTurnMessage(entry.sessionId, requestId)
        },
    }
    const store = defineStore(`mid-turn-${++serial}`, {
        state: () => ({
            sessions: { s: { id: 's', provider: 'codex', last_line: lastLine } },
            sessionItems: { s: Array.from({ length: itemsLength }, (_, i) => ({ line_num: i + 1 })) },
            processStates: { s: { state } },
            localState: { midTurnMessages: {}, optimisticMessages: {}, failedSends: {}, draftAliases: {} },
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
            clearOptimisticMessage() { calls.clearedOptimistic++ },
            clearOptimisticMessageIfMatched() {},
            _retireStreamingBlocks() {},
            dropDiscardedSendFailure() { return false },
            releaseAsyncQuestionSendLock() {},
            lockAsyncQuestionSend() {},
            _materializeFailedSendItem(failedSend) { return { failedSend } },
            ...(stubFailure ? failureStub : {}),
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

// Removal paths of a mid-turn bubble (spec §A4, §A5).

/** Two mid-turn sends, r1 then r2, through the real registerOutgoingSend. */
function twoMidTurnSends() {
    const f = fixture({ itemsLength: 9, lastLine: 9 })
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'one' })
    f.store.registerOutgoingSend('s', 'p', 'r2', { text: 'two' })
    assert.deepEqual(f.bubbles().map(item => item._midTurn.requestId), ['r1', 'r2'])
    return f
}

test('cancelStagedOutgoingSend removes only that request\'s mid-turn bubble', () => {
    const f = twoMidTurnSends()
    const recomputes = f.calls.recompute
    f.store.cancelStagedOutgoingSend('s', 'r1')
    assert.deepEqual(f.bubbles().map(item => item._midTurn.requestId), ['r2'])
    assert.equal(f.calls.recompute, recomputes + 1, 'the removed row leaves the list at once')
    assert.equal(f.inflightSends.has('r1'), false)
    assert.equal(f.calls.clearedOptimistic, 0, 'the idle bubble is not touched')
})

test('_applySendFailure removes only that request\'s mid-turn bubble and keeps its send point', () => {
    const f = twoMidTurnSends()
    const entry = f.inflightSends.get('r2')
    f.inflightSends.delete('r2')
    const recomputes = f.calls.recompute
    f.store._applySendFailure('r2', entry, { code: 'send_failed', message: 'Failed' })
    assert.deepEqual(f.bubbles().map(item => item._midTurn.requestId), ['r1'])
    const failed = f.store.localState.failedSends.s.r2
    assert.equal(failed.midTurnSendPoint, 9)
    assert.equal(failed.sentAt, 1)
    assert.equal(f.calls.recompute, recomputes + 1)
    assert.equal(f.calls.clearedOptimistic, 0, 'the idle bubble is not touched')
})

test('_applySendFailure of an idle send sets no send point', () => {
    const f = fixture({ state: PROCESS_STATE.USER_TURN })
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'hello' })
    const entry = f.inflightSends.get('r1')
    f.store._applySendFailure('r1', entry, { code: 'send_failed', message: 'Failed' })
    assert.equal(f.store.localState.failedSends.s.r1.midTurnSendPoint, null)
    assert.equal(f.calls.clearedOptimistic, 1)
})

test('an API content load with a matching line after the send point removes the bubble', () => {
    const f = twoMidTurnSends()
    // Metadata-only lines, as an API load finds them before their content arrives.
    f.store.sessionItems.s.push({ line_num: 10, kind: 'user_message' }, { line_num: 11, kind: 'user_message' })
    f.store.updateSessionItemsContent('s', [
        { line_num: 5, kind: 'user_message', content: JSON.stringify({ text: 'two' }) },
        { line_num: 10, kind: 'user_message', content: JSON.stringify({ text: 'one' }) },
    ])
    assert.deepEqual(f.bubbles().map(item => item._midTurn.requestId), ['r2'], 'an older identical line (5) never clears a bubble')
    assert.deepEqual(f.calls.follow.map(args => args.slice(0, 3)), [['s', -2001, 10]])
    f.store.updateSessionItemsContent('s', [{ line_num: 11, kind: 'user_message', content: JSON.stringify({ text: 'two' }) }])
    assert.deepEqual(f.bubbles(), [])
})

test('apiErrorRecovery offers nothing while a mid-turn bubble exists', () => {
    const apiErrorRecovery = new Function('PROCESS_STATE', 'DISPLAY_LEVEL', `return ${getter('apiErrorRecovery')}`)(PROCESS_STATE, DISPLAY_LEVEL)
    const state = {
        localState: { optimisticMessages: {}, failedSends: {}, midTurnMessages: {} },
        processStates: { s: { state: PROCESS_STATE.USER_TURN } },
        sessionItems: { s: [
            { line_num: 1, kind: 'user_message', display_level: DISPLAY_LEVEL.ALWAYS },
            { line_num: 2, kind: 'api_error', display_level: DISPLAY_LEVEL.ALWAYS },
        ] },
    }
    assert.equal(apiErrorRecovery(state)('s', 2), 'resend')
    state.localState.midTurnMessages.s = [{ line_num: -2001 }]
    assert.equal(apiErrorRecovery(state)('s', 2), null)
    state.localState.midTurnMessages.s = []
    assert.equal(apiErrorRecovery(state)('s', 2), 'resend')
    delete state.localState.midTurnMessages
    assert.equal(apiErrorRecovery(state)('s', 2), 'resend', 'a state without the map still works')
})

test('a pre-persisted mid-turn send saves its registry entry again', () => {
    const f = fixture()
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'answer', prePersisted: true, status: 'staged' })
    const entry = f.inflightSends.get('r1')
    assert.deepEqual(f.calls.saved, [['r1', entry]], 'the stored record gains midTurnShown and the send point')
    assert.equal(entry.midTurnShown, true)
    assert.equal(entry.midTurnSendPoint, 9)
    assert.equal(entry.status, 'staged')
})

test('a pre-persisted send without a mid-turn bubble is not saved again', () => {
    const idle = fixture({ state: PROCESS_STATE.USER_TURN })
    idle.store.registerOutgoingSend('s', 'p', 'r1', { text: 'answer', prePersisted: true })
    const command = fixture()
    command.store.registerOutgoingSend('s', 'p', 'r2', { text: '/x', prePersisted: true })
    assert.deepEqual(idle.calls.saved, [])
    assert.deepEqual(command.calls.saved, [])
})

// Orphan mid-turn bubbles (spec §A5): the turn ends and no real line arrives.

const nextTimers = () => new Promise(resolve => setTimeout(resolve, 0))
const NOT_TAKEN = { code: 'mid_turn_not_taken', messageKey: 'session.sendFailure.midTurnNotTaken' }

test('orphan check converts after the grace delay', async () => {
    const f = fixture({ stubFailure: true })
    f.store.addMidTurnMessage('s', 'r1', { sessionId: 's', text: 'go', midTurnSendPoint: 9 })
    f.store.processStates.s.state = PROCESS_STATE.USER_TURN
    f.store._scheduleMidTurnOrphanCheck('s')
    assert.deepEqual(f.calls.failures, [], 'nothing before the grace delay')
    await nextTimers()
    assert.deepEqual(f.bubbles(), [])
    assert.deepEqual(f.calls.failures, [['r1', { sessionId: 's', text: 'go', midTurnShown: true, midTurnSendPoint: 9 }, NOT_TAKEN]])
})

test('orphan check converts every bubble in send order', async () => {
    const f = fixture({ stubFailure: true })
    f.store.addMidTurnMessage('s', 'r1', { sessionId: 's', text: 'one', midTurnSendPoint: 9 })
    f.store.addMidTurnMessage('s', 'r2', { sessionId: 's', text: 'two', midTurnSendPoint: 9 })
    f.store.processStates.s.state = PROCESS_STATE.USER_TURN
    f.store._scheduleMidTurnOrphanCheck('s')
    f.store._scheduleMidTurnOrphanCheck('s')
    await nextTimers()
    assert.deepEqual(f.calls.failures.map(([requestId]) => requestId), ['r1', 'r2'], 'a re-schedule replaces the timer')
    assert.deepEqual(f.bubbles(), [])
})

test('orphan check is cancelled by a new assistant turn', async () => {
    const f = fixture({ stubFailure: true })
    f.store.addMidTurnMessage('s', 'r1', { sessionId: 's', text: 'go', midTurnSendPoint: 9 })
    f.store.processStates.s.state = PROCESS_STATE.USER_TURN
    f.store._scheduleMidTurnOrphanCheck('s')
    f.store.processStates.s.state = PROCESS_STATE.ASSISTANT_TURN
    await nextTimers()
    assert.deepEqual(f.calls.failures, [])
    assert.deepEqual(f.bubbles().map(item => item._midTurn.requestId), ['r1'])
})

test('orphan check without bubbles does nothing', async () => {
    const f = fixture({ stubFailure: true, state: PROCESS_STATE.USER_TURN })
    f.store._scheduleMidTurnOrphanCheck('s')
    f.store._scheduleMidTurnOrphanCheck('other')
    await nextTimers()
    assert.deepEqual(f.calls.failures, [])
    assert.equal(f.calls.recompute, 0)
})

test('conversion consumes the in-flight entry', async () => {
    const f = fixture({ stubFailure: true })
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'go' })
    assert.ok(f.inflightSends.has('r1'))
    f.store.processStates.s.state = PROCESS_STATE.DEAD
    f.store._scheduleMidTurnOrphanCheck('s')
    await nextTimers()
    assert.equal(f.inflightSends.has('r1'), false, 'a late error frame or the audit cannot fail it twice')
    assert.deepEqual(f.calls.inflightAtFailure, [false], 'consumed before the failure applies')
    assert.deepEqual(f.calls.failures.map(([requestId, , info]) => [requestId, info]), [['r1', NOT_TAKEN]])
})

test('an orphan becomes a failed bubble with the dedicated reason and its send point', async () => {
    const f = fixture()
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'go' })
    delete f.store.processStates.s
    f.store._scheduleMidTurnOrphanCheck('s')
    await nextTimers()
    assert.deepEqual(f.bubbles(), [])
    const failed = f.store.localState.failedSends.s.r1
    assert.equal(failed.code, 'mid_turn_not_taken')
    assert.equal(failed.messageKey, 'session.sendFailure.midTurnNotTaken')
    assert.equal(failed.message, i18n.global.t('session.sendFailure.midTurnNotTaken'))
    assert.notEqual(failed.message, 'session.sendFailure.midTurnNotTaken', 'the catalog carries the reason')
    assert.equal(failed.midTurnSendPoint, 9)
    assert.equal(failed.text, 'go')
})

test('an async-question answer stays pending after its turn ended', async () => {
    const f = fixture({ stubFailure: true })
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'answer', async_questions: { batch_ids: ['q1'], answers: [] } })
    f.store.registerOutgoingSend('s', 'p', 'r2', { text: 'plain' })
    f.store.processStates.s.state = PROCESS_STATE.USER_TURN
    f.store._scheduleMidTurnOrphanCheck('s')
    await nextTimers()
    assert.deepEqual(f.calls.failures.map(([requestId]) => requestId), ['r2'], 'question resolution governs the answer')
    assert.deepEqual(f.bubbles().map(item => item._midTurn.requestId), ['r1'])
    assert.ok(f.inflightSends.has('r1'), 'its in-flight entry is not consumed')
})

test('an acknowledged plain mid-turn send still converts after its turn ended', async () => {
    const f = fixture({ stubFailure: true })
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'plain' })
    // An ack in a session with an async-question draft (markInflightSendAccepted).
    Object.assign(f.inflightSends.get('r1'), { status: 'accepted', acceptancePending: true })
    f.store.processStates.s.state = PROCESS_STATE.USER_TURN
    f.store._scheduleMidTurnOrphanCheck('s')
    await nextTimers()
    assert.deepEqual(f.calls.failures.map(([requestId]) => requestId), ['r1'], 'whatever the ack state (spec §A5)')
    assert.deepEqual(f.bubbles(), [])
    assert.equal(f.inflightSends.has('r1'), false)
})

