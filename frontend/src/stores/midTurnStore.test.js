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
import { carriesAsyncQuestionAnswers, retainsAsyncQuestionSend } from '../utils/asyncQuestions.js'
import { createSendFailureActions } from '../utils/sendFailureActions.js'
import { failedSendHealsWith } from '../utils/midTurnBubbles.js'
import { hasContent } from '../utils/parsedContent.js'
import { createSendAnchor, followSendAnchor, moveSessionKeyed } from '../utils/sendAnchor.js'
import { normalizeChatTimestamp, placeSessionEvents, orderCompactItems } from '../utils/chatEvents/placement.js'
import { projectEventSegments } from '../utils/chatEvents/segments.js'
import { createVisualItemsViews } from '../utils/visualItemsViews.js'
import { mergeSessionEventRows, insertEventDaySeparators } from '../utils/chatEvents/rows.js'
import { jsonValuesEqual } from '../utils/jsonValuesEqual.js'
import { DISPLAY_MODE } from '../constants.js'
import { computeVisualItems, visualItemEqual, insertDaySeparators, makeBackgroundWorkStatusItem, markLiveTimestampAnchor } from '../utils/visualItems.js'
import { markMessageBlocks, sameTextBlockRole, visualTurnIndex } from '../utils/chatBlocks.js'
import { buildBackgroundWorkStatusLines } from '../utils/backgroundWork.js'
import { isBufferActive } from '../utils/streamingBuffer.js'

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
    '_convertMidTurnOrphans', '_followSendAnchor']
// With realAnchor: the other anchor transitions, sliced too.
const ANCHOR_ACTIONS = ['addSessionItems', 'resolveInflightSends', 'removeFailedSend',
    'clearAllSendAnchors', 'endSendAnchor', 'retainMoveSends', 'setMoveSendFailure', 'resumeBrowserSends',
    'async checkSharedSend', 'async hydrateInflightSends']
// The module-level matcher of data.js (API loads), for the actions that call it.
const userMessageMatchesOptimisticSource = source.slice(source.indexOf('function userMessageMatchesOptimistic('),
    source.indexOf('\n}\n', source.indexOf('function userMessageMatchesOptimistic(')) + 3)
// The apiErrorRecovery getter: `(state) => (sessionId, lineNum) => ...`.
function getter(name) {
    const start = source.indexOf(`        ${name}: (state) =>`)
    assert.ok(start >= 0, `Missing production getter ${name}`)
    const end = source.indexOf('\n        /**', start)
    return source.slice(start + `        ${name}: `.length, end).trim().replace(/,$/, '')
}

let serial = 0
function fixture({ state = PROCESS_STATE.ASSISTANT_TURN, itemsLength = 7, lastLine = 9, stubFailure = false, anchorOn = false,
    realAnchor = false, records = new Map() } = {}) {
    const calls = { follow: [], anchor: [], optimistic: [], recompute: 0, clearedOptimistic: 0, failures: [], saved: [], inflightAtFailure: [] }
    const helpers = { buildOptimisticUserMessageContent: text => ({ text }), extractUserMessageText: parsed => parsed?.text }
    const settings = anchorOn ? { isAnchorSentMessageEnabled: true } : {}
    const inflightSends = new Map()
    const deps = {
        SYNTHETIC_ITEM, DISPLAY_LEVEL, PROCESS_STATE, midTurnLineNum, matchMidTurnBubbles, showsMidTurnBubble, matchableUserMessage,
        userMessageMatchKey: (h, parsed) => parsed?.text ? 't:' + parsed.text : null,
        getProviderHelpers: () => helpers, getParsedContent, setParsedContent,
        optimisticAttachmentFields: () => ({}), snapshotAttachments: attachments => attachments,
        useSettingsStore: () => settings, inflightSends,
        i18n, clearParsedContent, toRaw, MID_TURN_ORPHAN_GRACE_MS: 0,
        MID_TURN_NOT_TAKEN_CODE, carriesAsyncQuestionAnswers,
        saveInflightSend: async (id, entry) => { calls.saved.push([id, entry]); records.set(id, entry) },
        updateInflightSend: async (id, info) => { if (records.has(id)) Object.assign(records.get(id), info) },
        getAllInflightSends: async () => Object.fromEntries(records), INFLIGHT_SEND_TTL_MS: 7 * 86400000,
        reconcileStoredInflightSend: async (id, sentAt, canDiscard) => {
            const record = records.get(id)
            if (record && canDiscard() && record.sentAt === sentAt && !record.moveSend) records.delete(id)
            return records.get(id)
        },
        followSendAnchor, createSendAnchor, moveSessionKeyed,
        hasContent, debugAppendSafeSessions: new Set(), failedSendHealsWith, retainsAsyncQuestionSend,
        inflightSendMatchKey: entry => entry?.text ? 't:' + entry.text : null,
        deleteInflightSend: async id => { records.delete(id) },
    }
    const names = realAnchor ? [...ACTIONS, ...ANCHOR_ACTIONS] : ACTIONS
    const actions = new Function(...Object.keys(deps),
        `${userMessageMatchesOptimisticSource}
        let midTurnSeq = 0; let sendAnchorSeq = 0; const midTurnOrphanTimers = new Map(); return { ${names.map(action).join('\n')} }`)(...Object.values(deps))
    // The real anchor follow, with a recompute that only runs the anchor safety net
    // over the rows the store shows: real lines, failed bubbles, idle bubble, mid-turn bubbles.
    const anchorStubs = realAnchor ? {
        recomputeVisualItems() {
            calls.recompute++
            const { optimisticMessages, midTurnMessages, failedSends, sendAnchors } = this.localState
            const lineNums = [
                ...this.sessionItems.s.map(item => item.line_num),
                ...Object.values(failedSends.s ?? {}).map(failedSend => failedSend.item.line_num),
                ...(optimisticMessages.s ? [SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum] : []),
                ...(midTurnMessages.s ?? []).map(item => item.line_num),
            ]
            if (sendAnchors.s && !lineNums.includes(sendAnchors.s.rowLineNum)) delete sendAnchors.s
        },
        _materializeFailedSendItem() { return { line_num: -3000 } },
        _dropInflightSend(id) { inflightSends.delete(id) },
        ensureSessionItemsCoverage: async () => true,
    } : { _followSendAnchor(...args) { calls.follow.push(args) } }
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
            localState: { midTurnMessages: {}, optimisticMessages: {}, failedSends: {}, draftAliases: {}, sendAnchors: {} },
        }),
        actions: {
            ...actions,
            getSession(id) { return this.sessions[id] },
            recomputeVisualItems() { calls.recompute++ },
            _setSendAnchor(...args) { calls.anchor.push(args) },
            setOptimisticMessage(...args) { calls.optimistic.push(args) },
            setProcessState() {},
            registerInflightSend(id, snapshot) { inflightSends.set(id, { ...snapshot, sentAt: 1 }) },
            clearOptimisticMessage() { calls.clearedOptimistic++ },
            clearOptimisticMessageIfMatched() {},
            _retireStreamingBlocks() {},
            releaseAsyncQuestionSendLock() {},
            lockAsyncQuestionSend() {},
            _dropInflightSend(id) { calls.dropped = [...(calls.dropped ?? []), id]; inflightSends.delete(id) },
            _materializeFailedSendItem(failedSend) { return { failedSend } },
            ...(stubFailure ? failureStub : {}),
            ...anchorStubs,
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

test('noLineExpected is set only for a Claude SDK send during an assistant turn', () => {
    const cases = [
        { name: 'Claude SDK in turn', provider: 'claude_code', hybrid: false, state: PROCESS_STATE.ASSISTANT_TURN, expected: true },
        { name: 'Claude hybrid in turn', provider: 'claude_code', hybrid: true, state: PROCESS_STATE.ASSISTANT_TURN, expected: false },
        { name: 'Codex in turn', provider: 'codex', hybrid: false, state: PROCESS_STATE.ASSISTANT_TURN, expected: false },
        { name: 'Claude SDK idle', provider: 'claude_code', hybrid: false, state: PROCESS_STATE.USER_TURN, expected: false },
        { name: 'Claude SDK without process', provider: 'claude_code', hybrid: false, state: null, expected: false },
    ]
    for (const { name, provider, hybrid, state, expected } of cases) {
        const f = fixture({ state })
        Object.assign(f.store.sessions.s, { provider, hybrid })
        f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'hello' })
        assert.equal(f.inflightSends.get('r1').noLineExpected, expected, name)
    }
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
    f.store.localState.optimisticMessages.s = { line_num: SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum }
    const entry = f.inflightSends.get('r1')
    const recomputes = f.calls.recompute
    f.store._applySendFailure('r1', entry, { code: 'send_failed', message: 'Failed' })
    assert.equal(f.store.localState.failedSends.s.r1.midTurnSendPoint, null)
    assert.equal(f.store.localState.optimisticMessages.s, undefined, 'the idle bubble goes')
    assert.equal(f.calls.clearedOptimistic, 0, 'without its own recompute')
    assert.equal(f.calls.recompute, recomputes + 1, 'one final recompute')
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


// The send anchor (spec §B2, §B3): it follows the sent message's row.

test('bindDraftSession carries sendAnchors and midTurnMessages', () => {
    const start = source.indexOf('        async bindDraftSession(')
    const body = source.slice(start, source.indexOf('\n        /**', start))
    const recompute = body.indexOf('this.recomputeVisualItems(sessionId)')
    const anchors = body.indexOf('moveSessionKeyed(this.localState.sendAnchors, draftId, sessionId)')
    const bubbles = body.indexOf('moveSessionKeyed(this.localState.midTurnMessages, draftId, sessionId)')
    assert.ok(recompute > 0)
    assert.ok(anchors > 0 && anchors < recompute, 'the anchor moves before the canonical recompute')
    assert.ok(bubbles > 0 && bubbles < recompute, 'the mid-turn bubbles move before the canonical recompute')
    assert.ok(anchors > body.indexOf('if (draftId === sessionId)'), 'only when the id changes')
})

const anchorAt = (rowLineNum, requestId = 'r1') => createSendAnchor(1, rowLineNum, requestId)

test('a failed send keeps its anchor on the failed row', () => {
    const f = fixture({ state: PROCESS_STATE.USER_TURN, realAnchor: true })
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'hello' })
    f.store.localState.optimisticMessages.s = { line_num: SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum }
    f.store.localState.sendAnchors.s = anchorAt(-2000)
    f.store._applySendFailure('r1', f.inflightSends.get('r1'), { code: 'send_failed', message: 'Failed' })
    assert.equal(f.store.localState.optimisticMessages.s, undefined)
    assert.deepEqual(f.store.localState.sendAnchors.s, { ...anchorAt(-3000), preservePosition: false })
})

test('a failed mid-turn send keeps its anchor on the failed row', () => {
    const f = fixture({ realAnchor: true })
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'hello' })
    f.store.localState.sendAnchors.s = anchorAt(-2001)
    f.store._applySendFailure('r1', f.inflightSends.get('r1'), { code: 'send_failed', message: 'Failed' })
    assert.deepEqual(f.bubbles(), [])
    assert.deepEqual(f.store.localState.sendAnchors.s, { ...anchorAt(-3000), preservePosition: false })
})

test('a failed send never carries the anchor of another send', () => {
    const f = fixture({ realAnchor: true })
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'one' })
    f.store.registerOutgoingSend('s', 'p', 'r2', { text: 'two' })
    f.store.localState.sendAnchors.s = anchorAt(-2002, 'r2')
    f.store._applySendFailure('r1', f.inflightSends.get('r1'), { code: 'send_failed', message: 'Failed' })
    assert.deepEqual(f.store.localState.sendAnchors.s, anchorAt(-2002, 'r2'), 'r2 keeps its bubble and its anchor')
})

test('registerOutgoingSend sets the anchor only with the setting on', () => {
    const idle = fixture({ state: PROCESS_STATE.USER_TURN, anchorOn: true })
    idle.store.registerOutgoingSend('s', 'p', 'r1', { text: 'hello' })
    assert.deepEqual(idle.calls.anchor, [['s', SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum, 'r1']])
    const midTurn = fixture({ anchorOn: true })
    midTurn.store.registerOutgoingSend('s', 'p', 'r1', { text: 'hello' })
    assert.deepEqual(midTurn.calls.anchor, [['s', -2001, 'r1']], 'the bubble line from addMidTurnMessage')
    const command = fixture({ anchorOn: true })
    command.store.registerOutgoingSend('s', 'p', 'r1', { text: '/x' })
    assert.deepEqual(command.calls.anchor, [], 'a mid-turn / command shows no bubble')
    const idleCommand = fixture({ state: PROCESS_STATE.USER_TURN, anchorOn: true })
    idleCommand.store.registerOutgoingSend('s', 'p', 'r1', { text: '/x' })
    assert.deepEqual(idleCommand.calls.anchor, [['s', SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum, 'r1']], 'an idle / command shows the idle bubble')
    for (const state of [PROCESS_STATE.USER_TURN, PROCESS_STATE.ASSISTANT_TURN]) {
        const off = fixture({ state })
        off.store.registerOutgoingSend('s', 'p', 'r1', { text: 'hello' })
        assert.deepEqual(off.calls.anchor, [], 'setting off')
    }
})

// The real recomputeVisualItems, sliced like sessionEvents.integration.test.js.
function recomputeFixture({ bubble }) {
    const section = (startText, endText) => {
        const start = source.indexOf(startText), end = source.indexOf(endText, start)
        assert.ok(start >= 0 && end > start); return source.slice(start, end)
    }
    const settings = { getDisplayMode: DISPLAY_MODE.SIMPLIFIED, areMessageTimestampsShown: false }
    const deps = { placeSessionEvents, orderCompactItems, projectEventSegments, mergeSessionEventRows, insertEventDaySeparators,
        jsonValuesEqual, useSettingsStore: () => settings, DISPLAY_LEVEL, DISPLAY_MODE, PROCESS_STATE, SYNTHETIC_ITEM,
        computeVisualItems, visualItemEqual, insertDaySeparators, makeBackgroundWorkStatusItem, markLiveTimestampAnchor, markMessageBlocks, sameTextBlockRole, visualTurnIndex,
        getParsedContent, setParsedContent, buildBackgroundWorkStatusLines, isBufferActive,
        getProviderHelpers: () => ({}), toRaw, normalizeChatTimestamp,
        debugAppendSafeSessions: new Set(), visualItemsViews: createVisualItemsViews({ document: null }) }
    const helpers = section('function computeLastToolVisible(', '\n/**') + section('function getStreamingItemMetadata(', '\n/**')
    const actions = new Function(...Object.keys(deps),
        `${helpers}; return { ${section('        recomputeVisualItems(', '\n        /**')} }`)(...Object.values(deps))
    const midTurn = { line_num: -2001, content: null, kind: 'user_message', syntheticKind: SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE.kind,
        display_level: DISPLAY_LEVEL.ALWAYS, group_head: null, group_tail: null }
    setParsedContent(midTurn, { type: 'user', message: { role: 'user', content: 'hello' } })
    return defineStore(`mid-turn-recompute-${++serial}`, {
        state: () => ({
            sessions: { s: { id: 's', provider: 'codex', last_line: 1 } },
            sessionItems: { s: [userLine(1, 'first')] },
            processStates: {},
            localState: { sessionEventSegments: {}, sessionEventRetired: {}, sessionInternalExpandedGroups: {}, sessionEventHistory: {},
                failedSends: {}, optimisticMessages: {}, midTurnMessages: bubble ? { s: [midTurn] } : {}, sessionDebugOverride: {},
                sessionExpandedGroups: {}, sessionDetailedBlocks: {}, streamingBlocks: {}, sessionVisualItems: {}, visualItemCache: {},
                workingToolVisibility: {}, sendAnchors: { s: createSendAnchor(1, -2001, 'r1') } },
        }),
        actions: { ...actions, getSession(id) { return this.sessions[id] } },
    })(createPinia())
}

test('an anchored row missing after a recompute ends the anchor', () => {
    const missing = recomputeFixture({ bubble: false })
    missing.recomputeVisualItems('s')
    assert.ok(missing.localState.sessionVisualItems.s.some(row => row.lineNum === 1), 'the recompute ran')
    assert.equal(missing.localState.sendAnchors.s, undefined)
    const present = recomputeFixture({ bubble: true })
    present.recomputeVisualItems('s')
    assert.ok(present.localState.sessionVisualItems.s.some(row => row.lineNum === -2001))
    assert.deepEqual(present.localState.sendAnchors.s, createSendAnchor(1, -2001, 'r1'))
    present.localState.midTurnMessages.s = []
    present.recomputeVisualItems('s')
    assert.equal(present.localState.sendAnchors.s, undefined, 'a row only in the previous cache is gone')
    const empty = recomputeFixture({ bubble: false })
    empty.sessionItems.s = []
    empty.recomputeVisualItems('s')
    assert.equal(empty.localState.sendAnchors.s, undefined, 'the early empty path ends it too')
})

// Every anchor transition, through the sliced actions (spec §B3).

/** An idle bubble at -2000, sent at `createdAtMs`, with its anchor. */
function idleAnchored(text = 'hello', createdAtMs = Date.parse('2026-12-04T10:00:00Z')) {
    const f = fixture({ state: PROCESS_STATE.USER_TURN, realAnchor: true, itemsLength: 9, lastLine: 9 })
    const optimistic = { line_num: SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum, kind: 'user_message', _optimisticCreatedAtMs: createdAtMs }
    setParsedContent(optimistic, { text })
    f.store.localState.optimisticMessages.s = optimistic
    f.store.localState.sendAnchors.s = anchorAt(-2000)
    return f
}

/** A live user_message line with a timestamp in its parsed content. */
function timedUserLine(lineNum, text, timestamp) {
    const item = { line_num: lineNum, kind: 'user_message', display_level: DISPLAY_LEVEL.ALWAYS }
    setParsedContent(item, { text, timestamp })
    return item
}

test('a live matching line moves the idle anchor to the real line', () => {
    const f = idleAnchored()
    f.store.addSessionItems('s', [userLine(10, 'hello')])
    assert.equal(f.store.localState.optimisticMessages.s, undefined)
    assert.deepEqual(f.store.localState.sendAnchors.s, anchorAt(10))
})

test('a live matching line moves the idle anchor whatever the clocks say', () => {
    // The agent host's clock is behind the browser's: the line looks older than the bubble.
    const createdAtMs = Date.parse('2026-12-04T10:00:00Z')
    const f = idleAnchored('hello', createdAtMs)
    f.store.addSessionItems('s', [timedUserLine(10, 'hello', new Date(createdAtMs - 60000).toISOString())])
    assert.deepEqual(f.store.localState.sendAnchors.s, anchorAt(10))
})

test('a live batch with an older identical line moves the idle anchor to the newest one', () => {
    // Lines missed during a WebSocket gap arrive with the new one.
    const f = idleAnchored('ok')
    f.store.addSessionItems('s', [userLine(5, 'ok'), userLine(12, 'ok')])
    assert.deepEqual(f.store.localState.sendAnchors.s, anchorAt(12))
})

test('a live unrelated line ends the idle anchor', () => {
    const f = idleAnchored()
    f.store.addSessionItems('s', [userLine(10, 'from another device')])
    assert.equal(f.store.localState.optimisticMessages.s, undefined, 'unchanged idle rule')
    assert.equal(f.store.localState.sendAnchors.s, undefined)
})

/** A failed bubble at -3000 for request r1, with its failed-send anchor. */
function failedAnchored({ midTurnSendPoint = null } = {}) {
    const f = fixture({ state: PROCESS_STATE.USER_TURN, realAnchor: true, itemsLength: 9, lastLine: 9 })
    f.store.localState.failedSends.s = { r1: { requestId: 'r1', sessionId: 's', text: 'hello', midTurnSendPoint, item: { line_num: -3000 } } }
    f.store.localState.sendAnchors.s = { ...anchorAt(-3000), preservePosition: false }
    return f
}

test('a healed failed send moves its anchor to the real line without applying it again', () => {
    const f = failedAnchored()
    // Live: addSessionItems places the line, then resolveInflightSends heals the bubble.
    f.store.addSessionItems('s', [userLine(10, 'hello')])
    assert.equal(f.store.localState.failedSends.s, undefined)
    assert.deepEqual(f.store.localState.sendAnchors.s, { ...anchorAt(10), preservePosition: false })
})

test('removing a failed send ends its anchor', () => {
    const f = failedAnchored()
    f.store.removeFailedSend('s', 'r1')
    assert.equal(f.store.localState.sendAnchors.s, undefined)
})

test('clearAllSendAnchors empties the map and endSendAnchor ends one', () => {
    const f = fixture({ realAnchor: true })
    f.store.localState.sendAnchors.s = createSendAnchor(1, -2001, 'r1')
    f.store.localState.sendAnchors.t = createSendAnchor(2, -2000, 'r2')
    f.store.endSendAnchor('t')
    assert.deepEqual(Object.keys(f.store.localState.sendAnchors), ['s'])
    f.store.clearAllSendAnchors()
    assert.deepEqual(f.store.localState.sendAnchors, {})
})

test('a matched bubble drops its in-flight send, merged lines included; a question answer stays', () => {
    const f = fixture({ itemsLength: 7, lastLine: 9 })
    f.store.registerOutgoingSend('s', 'p', 'r1', { text: 'one' })
    f.store.registerOutgoingSend('s', 'p', 'r2', { text: 'two' })
    f.store.registerOutgoingSend('s', 'p', 'r3', { text: 'answer', async_questions: { batch_ids: ['q1'], answers: [] } })
    f.store.registerOutgoingSend('s', 'p', 'r4', { text: 'later' })
    assert.deepEqual([...f.inflightSends.keys()], ['r1', 'r2', 'r3', 'r4'])
    // One merged line carries both plain messages (another key than each of them); the answer arrives too.
    f.store.resolveMidTurnMessages('s', [userLine(10, 'one\n\ntwo'), userLine(11, 'answer')])
    assert.deepEqual(f.bubbles().map(item => item._midTurn.requestId), ['r4'])
    assert.deepEqual(f.calls.dropped, ['r1', 'r2'], 'the merged line resolves both sends')
    assert.deepEqual([...f.inflightSends.keys()], ['r3', 'r4'], 'question evidence governs r3; r4 is still pending')
})

test('a chat line cannot settle either of two identical move-held requests', () => {
    const f = fixture({ realAnchor: true })
    const info = { code: 'send_uncertain', messageKey: 'session.move.heldSnapshot', moveSend: true }
    const attachments = [{ bucket: 'b', id: 'file' }]
    for (const id of ['one', 'two']) {
        f.store.registerOutgoingSend('s', 'p', id, { text: 'repeat', attachments })
        const entry = f.inflightSends.get(id)
        f.inflightSends.delete(id)
        f.store._applySendFailure(id, entry, info)
    }
    f.store.resolveInflightSends('s', [userLine(10, 'repeat')])
    assert.deepEqual(Object.keys(f.store.localState.failedSends.s || {}), ['one', 'two'])
    const deleted = []
    const sendActions = createSendFailureActions(f.inflightSends, { deleteInflight: id => deleted.push(id) })
    const ack = { ...sendActions, localState: f.store.localState, removeFailedSend: f.store.removeFailedSend }
    ack.confirmInflightSend('s', 'one')
    assert.deepEqual(deleted, ['one'])
    assert.deepEqual(Object.keys(f.store.localState.failedSends.s), ['two'])
    assert.deepEqual(f.store.localState.failedSends.s.two.attachments, attachments)
    const persisted = f.calls.saved.at(-1)[1]
    assert.equal(persisted.moveSend, true)
    // Reload after loss of the volatile ticket. Retry is now available, and
    // the already-delivered twin's text still cannot consume this snapshot.
    const next = fixture({ realAnchor: true })
    next.store._applySendFailure('two', persisted, { code: 'delivery_unconfirmed', messageKey: 'session.sendFailure.unconfirmed' })
    next.store.resolveInflightSends('s', [userLine(10, 'repeat')])
    assert.deepEqual(next.store.localState.failedSends.s.two.attachments, attachments)
})

test('the sending tab protects its own live snapshots after a move in another tab', () => {
    const records = new Map()
    const owner = fixture({ realAnchor: true, records })
    const sender = fixture({ realAnchor: true, records })
    for (const tab of [owner, sender]) {
        Object.assign(tab.store, createSendFailureActions(tab.inflightSends, { deleteInflight: id => records.delete(id) }))
        tab.store.getFailedSend = (session, id) => tab.store.localState.failedSends[session]?.[id]
    }
    const tickets = ['one', 'two'].map(request_id => ({ origin: 'browser', request_id }))
    for (const { request_id } of tickets) {
        sender.store.registerOutgoingSend('s', 'p', request_id, {
            text: 'repeat', attachments: [{ bucket: 'b', id: request_id }],
        })
        records.set(request_id, { ...sender.inflightSends.get(request_id) })
    }
    owner.store.retainMoveSends('s', tickets, 'failed')
    assert.ok(records.get('two').moveSend)
    assert.equal(sender.inflightSends.get('two').moveSend, undefined)
    // Each private session_move_send_status reaches the original sender before
    // its socket delivers either the released request's chat line or its ACK.
    for (const ticket of tickets) sender.store.retainMoveSends('s', [ticket])
    sender.store.resolveMidTurnMessages('s', [userLine(10, 'repeat')])
    sender.store.resolveInflightSends('s', [userLine(10, 'repeat')])
    sender.store.confirmInflightSend('s', 'one')
    assert.deepEqual([...records.keys()], ['two'])
    assert.deepEqual(records.get('two').attachments, [{ bucket: 'b', id: 'two' }])
    assert.equal(sender.store.getFailedSend('s', 'two').code, 'send_uncertain')
})

test('a reconnect audit keeps both snapshots until the sender resumes its request-specific receipts', () => {
    const records = new Map()
    const sender = fixture({ realAnchor: true, records })
    const store = sender.store
    Object.assign(store, createSendFailureActions(sender.inflightSends, { deleteInflight: id => records.delete(id) }))
    store.getFailedSend = (session, id) => store.localState.failedSends[session]?.[id]
    store.acknowledgeInflightSend = async (...args) => store.confirmInflightSend(...args)
    store.auditInflightSends = () => store.resolveInflightSends('s', [userLine(10, 'repeat')])
    for (const id of ['one', 'two']) {
        store.registerOutgoingSend('s', 'p', id, { text: 'repeat', attachments: [{ bucket: 'b', id }] })
        records.set(id, { ...sender.inflightSends.get(id) })
    }
    // The failed move notifies another page while this page is offline.
    // Its in-memory entries have never received the private status.
    store.localState.awaitingSendResume = true
    store.resolveMidTurnMessages('s', [userLine(10, 'repeat')])
    store.auditInflightSends()
    assert.deepEqual([...records.keys()], ['one', 'two'])
    store.resumeBrowserSends([
        { session_id: 's', request_id: 'two', state: 'held' },
        { session_id: 's', request_id: 'one', state: 'accepted' },
    ])
    assert.equal(store.localState.awaitingSendResume, false)
    store.resolveMidTurnMessages('s', [userLine(10, 'repeat')])
    store.auditInflightSends()
    assert.deepEqual([...records.keys()], ['two'])
    assert.deepEqual(store.getFailedSend('s', 'two').attachments, [{ bucket: 'b', id: 'two' }])
})

test('a reload before move failure protects hydrated sends before the first socket reply', async () => {
    const records = new Map(['one', 'two'].map(id => [id, {
        sessionId: 's', text: 'repeat', attachments: [{ bucket: 'b', id }], sentAt: Date.now(),
    }]))
    const { store, inflightSends } = fixture({ realAnchor: true, records })
    Object.assign(store, createSendFailureActions(inflightSends, { deleteInflight: id => records.delete(id) }))
    store.getFailedSend = (session, id) => store.localState.failedSends[session]?.[id]
    store.auditInflightSends = () => store.resolveInflightSends('s', [userLine(10, 'repeat')])
    store.auditAllLoadedInflightSends = store.auditInflightSends
    const boot = readFileSync(new URL('../main.js', import.meta.url), 'utf8')
    const guard = boot.indexOf('dataStore.localState.awaitingSendResume = true')
    assert.ok(guard >= 0 && guard < boot.indexOf('dataStore.hydrateInflightSends()'))
    store.localState.awaitingSendResume = true
    await store.hydrateInflightSends()
    assert.deepEqual([...inflightSends.keys()], ['one', 'two'])
    store.resumeBrowserSends(['one', 'two'].map(id => ({ session_id: 's', request_id: id, state: 'pending' })))
    assert.equal(store.shouldAuditInflightSend('two'), false)
    assert.deepEqual([...records.keys()], ['one', 'two'])
    for (const id of ['one', 'two']) store.retainMoveSends('s', [{ origin: 'browser', request_id: id }])
    store.auditInflightSends()
    store.confirmInflightSend('s', 'one')
    assert.deepEqual([...records.keys()], ['two'])
    assert.deepEqual(store.getFailedSend('s', 'two').attachments, [{ bucket: 'b', id: 'two' }])
})

test('a duplicate tab checks a hydrated request before deleting its shared snapshot', async () => {
    const records = new Map()
    const sender = fixture({ realAnchor: true, records })
    const duplicate = fixture({ realAnchor: true, records })
    for (const tab of [sender, duplicate]) {
        Object.assign(tab.store, createSendFailureActions(tab.inflightSends, { deleteInflight: id => records.delete(id) }))
        tab.store.getFailedSend = (session, id) => tab.store.localState.failedSends[session]?.[id]
        tab.store.auditAllLoadedInflightSends = () => {}
        tab.store.auditInflightSends = () => {}
        tab.store.acknowledgeInflightSend = async (...args) => tab.store.confirmInflightSend(...args)
    }
    for (const id of ['one', 'two']) {
        sender.store.registerOutgoingSend('s', 'p', id, { text: 'repeat', attachments: [{ bucket: 'b', id }] })
        const entry = sender.inflightSends.get(id)
        entry.sentAt = Date.now()
        records.set(id, { ...entry })
    }
    duplicate.store.localState.awaitingSendResume = true
    await duplicate.store.hydrateInflightSends()
    duplicate.store.resumeBrowserSends([])
    for (const id of ['one', 'two']) sender.store.retainMoveSends('s', [{ origin: 'browser', request_id: id }])
    const queries = []
    const accepted = Promise.withResolvers()
    duplicate.store.acknowledgeInflightSend = async (...args) => {
        duplicate.store.confirmInflightSend(...args)
        accepted.resolve()
    }
    duplicate.store.readSharedSendState = async (session, id) => {
        queries.push([session, id])
        if (queries.length === 1) return 'delivering'
        return id === 'one' ? 'accepted' : 'held'
    }
    duplicate.store.resolveInflightSends('s', [userLine(10, 'repeat')])
    await accepted.promise
    assert.deepEqual(queries, [['s', 'one'], ['s', 'two'], ['s', 'one']])
    assert.deepEqual([...records.keys()], ['two'])
    assert.deepEqual(records.get('two').attachments, [{ bucket: 'b', id: 'two' }])
    assert.equal(duplicate.store.getFailedSend('s', 'two').code, 'send_uncertain')
})

test('abandoned shared sends keep recovery while ordinary matches and expired records clear', async () => {
    const records = new Map(['abandoned', 'delivered', 'expired', 'lost-gate'].map(id => [id, {
        sessionId: 's', text: id, sentAt: id === 'expired' ? 1 : Date.now(), attachments: [{ bucket: 'b', id }],
    }]))
    const { store, inflightSends } = fixture({ realAnchor: true, records })
    Object.assign(store, createSendFailureActions(inflightSends, { deleteInflight: id => records.delete(id) }))
    store.getFailedSend = (session, id) => store.localState.failedSends[session]?.[id]
    store.auditAllLoadedInflightSends = () => {}
    store.auditInflightSends = () => {}
    store.readSharedSendState = async () => 'untracked'
    store.localState.awaitingSendResume = true
    await store.hydrateInflightSends()
    // The other page learns that the gate owns this record after hydration.
    records.set('lost-gate', { ...records.get('lost-gate'), moveSend: true })
    store.resumeBrowserSends([])
    store.resolveInflightSends('s', [userLine(10, 'delivered'), userLine(11, 'lost-gate')])
    await store.checkSharedSend('s', 'abandoned', false)
    await new Promise(resolve => setImmediate(resolve))
    assert.deepEqual([...records.keys()], ['abandoned', 'lost-gate'])
    for (const id of ['abandoned', 'lost-gate']) {
        assert.equal(store.getFailedSend('s', id).code, 'delivery_unconfirmed')
        assert.deepEqual(store.getFailedSend('s', id).attachments, [{ bucket: 'b', id }])
    }
})

test('a late held result in another tab cannot recreate a snapshot removed by its sender', async () => {
    const records = new Map([['one', { sessionId: 's', text: 'repeat', sentAt: Date.now() }]])
    const { store, inflightSends } = fixture({ realAnchor: true, records })
    Object.assign(store, createSendFailureActions(inflightSends, { deleteInflight: id => records.delete(id) }))
    store.getFailedSend = (session, id) => store.localState.failedSends[session]?.[id]
    store.auditAllLoadedInflightSends = () => {}
    store.auditInflightSends = () => {}
    store.localState.awaitingSendResume = true
    await store.hydrateInflightSends()
    store.resumeBrowserSends([])
    store.readSharedSendState = async () => { records.delete('one'); return 'held' }
    await store.checkSharedSend('s', 'one', true)
    assert.equal(records.size, 0)
    assert.equal(store.getFailedSend('s', 'one'), undefined)
})

test('a failed send keeps its translated message across a reload', async () => {
    const records = new Map()
    const original = fixture({ realAnchor: true, records })
    const descriptor = { key: 'backend.sessionMove.target', params: {} }
    const error = { code: 'invalid_target', message: 'Select an available destination project.', ui_message: descriptor }
    original.store._applySendFailure('request', { sessionId: 's', text: 'keep', sentAt: Date.now() }, error)
    assert.deepEqual(records.get('request').failed.ui_message, descriptor)

    const reload = fixture({ realAnchor: true, records })
    reload.store.auditAllLoadedInflightSends = () => {}
    await reload.store.hydrateInflightSends()
    const restored = reload.store.localState.failedSends.s.request
    assert.deepEqual(restored.ui_message, descriptor)
    assert.equal(restored.message, error.message)
})
