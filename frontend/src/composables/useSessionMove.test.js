import test from 'node:test'
import assert from 'node:assert/strict'
import { useSessionMove } from './useSessionMove.js'

const session = { id: 's', project_id: 'src', provider: 'codex' }
const storage = () => {
    const data = new Map()
    return { getItem: key => data.get(key) || null, setItem: (key, value) => data.set(key, value) }
}
function setup(saved = storage(), overrides = {}) {
    const sent = [], successes = [], held = []
    const move = useSessionMove({
        storage: saved,
        send: frame => {
            if (frame.receipt) {
                const records = JSON.parse(saved.getItem('twicc.sessionMoves'))
                assert.ok(records.some(record => record.request_id === frame.request_id && record.receipt === frame.receipt))
            }
            sent.push(frame)
            return true
        },
        onSuccess: id => successes.push(id),
        onHeld: (id, entries) => held.push([id, entries]),
        ...overrides,
    })
    function reply(body, request = sent.at(-1)) {
        move.receiveMoveResult({ type: 'session_move_result', session_id: request.session_id, request_id: request.request_id, ...body })
    }
    function targets() {
        move.open(session)
        assert.equal(move.canSubmit, false)
        reply({ phase: 'targets', source_id: 'src', target_ids: ['a', 'b'], held_sends: [] })
        assert.equal(move.state.destination, '')
    }
    function preview(overrides = {}) {
        move.selectDestination('a')
        reply(previewFrame(overrides))
    }
    return { move, sent, successes, held, reply, targets, preview, saved }
}
function previewFrame(overrides = {}) {
    return { phase: 'preview', provider: 'codex', source_id: 'src', destination_id: 'a', preview_id: 'p',
        source_trust: { state: true }, destination_trust: { state: true }, inherited_trust: { state: null },
        trusted: true, propagation: false, allows_edit: false, busy: false, ...overrides }
}

for (const provider of ['claude_code', 'codex']) {
    for (const source of [true, false, null]) {
        for (const destination of [true, false, null]) {
            test(`${provider} source ${source}, destination ${destination}`, () => {
                const { move, sent, targets, preview } = setup()
                targets()
                const fields = destination !== true && (provider === 'claude_code' || source === true)
                preview({ provider, source_trust: { state: source }, destination_trust: { state: destination },
                    trusted: destination, allows_edit: fields })
                assert.equal(move.showTrustFields, fields)
                assert.equal(move.trustNotice, destination === true
                    ? (source === true ? null : 'enterTrusted')
                    : (fields ? (provider === 'codex' ? 'leaveTrusted' : 'requiresTrust') : null))
                const requiresEdit = provider === 'claude_code' && destination !== true
                assert.equal(move.canSubmit, !requiresEdit)
                if (requiresEdit) move.state.choice = 'trusted'
                if (requiresEdit) assert.equal(move.trustNotice, source === true ? null : 'enterTrusted')
                assert.equal(move.canSubmit, true)
                move.submit()
                const frame = sent.at(-1)
                assert.match(frame.receipt, /^[0-9a-f]{64}$/)
                assert.deepEqual(frame, { type: 'session_move_start', session_id: 's', request_id: frame.request_id,
                    receipt: frame.receipt, preview_id: 'p', after_turn: false,
                    ...(requiresEdit ? { edit: { trusted: true, propagation: false } } : {}) })
                assert.equal(move.canSubmit, false)
                move.submit()
                assert.equal(sent.at(-1), frame)
            })
        }
    }
}

test('the trust notice follows the trust fields choice', () => {
    const { move, targets, preview } = setup()
    targets()
    preview({ provider: 'codex', source_trust: { state: true }, destination_trust: { state: false },
        inherited_trust: { state: true }, trusted: false, allows_edit: true })
    assert.equal(move.trustNotice, 'leaveTrusted')
    move.state.choice = 'trusted'
    assert.equal(move.trustNotice, null)
    move.state.choice = 'inherit'
    assert.equal(move.trustNotice, null)
    move.state.choice = 'untrusted'
    assert.equal(move.trustNotice, 'leaveTrusted')
})

test('selection replaces a stale preview and cancel sends no trust edit', () => {
    const { move, targets, sent, reply } = setup()
    targets()
    move.selectDestination('a')
    const old = sent.at(-1)
    move.selectDestination('b')
    reply(previewFrame(), old)
    assert.equal(move.canSubmit, false)
    const lookup = sent.at(-1)
    reply(previewFrame({ destination_id: 'b', allows_edit: true, trusted: false }))
    move.state.choice = 'trusted'
    move.cancel()
    assert.deepEqual(sent.at(-1), { type: 'session_move_cancel', session_id: 's', request_id: lookup.request_id })
    move.open(session)
    reply(previewFrame({ destination_id: 'b' }), old)
    assert.equal(move.state.destination, '')
    assert.equal(move.canSubmit, false)
})

test('busy from another tab refreshes the preview and requires new after-turn consent', () => {
    const { move, sent, targets, preview, reply } = setup()
    targets()
    preview()
    move.submit()
    const first = sent.at(-1)
    reply({ phase: 'changed', settled: true, code: 'move_busy', destination_id: 'a',
        preview: previewFrame({ busy: true, preview_id: 'p2' }) })
    assert.equal(move.canSubmit, true)
    move.submit()
    const second = sent.at(-1)
    assert.notEqual(second.request_id, first.request_id)
    assert.notEqual(second.receipt, first.receipt)
    assert.equal(second.preview_id, 'p2')
    assert.equal(second.after_turn, true)
    reply({ phase: 'waiting', destination_id: 'a', queued_count: 2, requires_response: true })
    assert.equal(move.state.progress.requires_response, true)
    assert.equal(move.state.progress.queued_count, 2)
    assert.equal(move.canSubmit, false)
    move.cancel()
    assert.deepEqual(sent.at(-1), { type: 'session_move_cancel', session_id: 's', request_id: second.request_id })
    reply({ phase: 'cancelled', settled: true, destination_id: 'a' })
    assert.equal(move.state.visible, false)
})

test('failed move retains selection, re-reads saved trust and exposes original held ticket', () => {
    const { move, sent, targets, preview, reply, held } = setup()
    targets()
    preview({ allows_edit: true, trusted: false, destination_trust: { state: false } })
    move.state.choice = 'trusted'
    move.submit()
    const entry = { ticket_id: 'q', request_id: 'original', origin: 'browser' }
    reply({ phase: 'failed', settled: true, destination_id: 'a', edit_saved: true, held_sends: [entry],
        code: 'move_failed', ui_message: { key: 'backend.sessionMove.failed' } })
    assert.equal(move.state.visible, true)
    assert.equal(move.state.destination, 'a')
    assert.equal(sent.at(-1).type, 'session_move_targets')
    reply({ phase: 'targets', target_ids: ['a'], source_id: 'src', held_sends: [entry] })
    assert.equal(sent.at(-1).type, 'session_move_preview')
    reply(previewFrame())
    assert.equal(move.state.choice, 'trusted')
    assert.equal(move.state.error.code, 'move_failed')
    assert.deepEqual(held.at(-1), ['s', [entry]])
    move.releaseSend('q', 'src')
    const request = sent.at(-1)
    assert.deepEqual(request, { type: 'session_move_release_send', session_id: 's', request_id: request.request_id,
        project_id: 'src', ticket_id: 'q' })
    move.releaseSend('q', 'src')
    assert.equal(sent.at(-1), request)
    reply({ phase: 'released', held_sends: [] })
    assert.deepEqual(move.state.held, [])
})

test('lost first reply recovers with a receipt and a replacement socket cannot cancel a waiting move', () => {
    const owner = setup()
    owner.targets()
    owner.preview({ busy: true })
    owner.move.submit()
    const start = owner.sent.at(-1)
    const next = setup(owner.saved)
    next.move.open(session)
    assert.deepEqual(next.sent, [{ type: 'session_move_status', session_id: 's', request_id: start.request_id,
        destination_id: 'a', receipt: start.receipt }])
    next.reply({ phase: 'waiting', destination_id: 'a', queued_count: 1 })
    next.move.cancel()
    assert.equal(next.sent.length, 1)
    assert.equal(next.move.state.visible, false)
    next.move.open(session)
    next.reply({ phase: 'moving', destination_id: 'a' })
    next.reply({ phase: 'awaiting_observation', settled: true, destination_id: 'a' })
    next.move.dismiss()
    assert.equal(next.move.state.visible, false)
    next.move.open(session)
    assert.equal(next.sent.at(-1).type, 'session_move_status')
    next.reply({ phase: 'succeeded', settled: true, destination_id: 'a' })
    next.reply({ phase: 'succeeded', settled: true, destination_id: 'a' })
    assert.deepEqual(next.successes, ['a'])
    assert.equal(next.move.state.visible, false)
})

test('explicit policy repair uses a new receipt and never repeats the provider move', () => {
    const { move, targets, preview, reply, sent } = setup()
    targets()
    preview()
    move.submit()
    const first = sent.at(-1)
    reply({ phase: 'awaiting_observation', settled: true, destination_id: 'a' })
    move.checkStatus()
    reply({ phase: 'awaiting_observation', settled: true, destination_id: 'a', busy: true,
        can_reconcile: true, reconciliation_id: 'offer' })
    assert.equal(sent.at(-1).type, 'session_move_status')
    move.submit()
    const frame = sent.at(-1)
    assert.deepEqual(frame, { type: 'session_move_reconcile', session_id: 's', request_id: frame.request_id,
        destination_id: 'a', receipt: frame.receipt, confirm_policy: true, after_turn: true, reconciliation_id: 'offer' })
    assert.notEqual(frame.receipt, first.receipt)
    assert.equal(move.canSubmit, false)
})

test('native trust challenge collects explicit consent with fresh preview and no trust edit', () => {
    const { move, targets, preview, reply, sent } = setup()
    targets()
    preview({ provider: 'claude_code' })
    move.submit()
    const attempt = sent.at(-1)
    reply({ phase: 'needs_trust', settled: true, destination_id: 'a', directory: '/exact/one [ä]',
        trust_root: '/exact', challenge_id: 'challenge' })
    assert.equal(sent.at(-1).type, 'session_move_preview')
    reply(previewFrame({ provider: 'claude_code', preview_id: 'new' }))
    assert.equal(move.state.challenge.directory, '/exact/one [ä]')
    move.submit()
    const frame = sent.at(-1)
    assert.notEqual(frame.request_id, attempt.request_id)
    assert.deepEqual(frame, { type: 'session_move_start', request_id: frame.request_id, session_id: 's',
        after_turn: false, receipt: frame.receipt, preview_id: 'new', challenge_id: 'challenge' })
})

test('authoritative source change discards draft edits and requires a fresh selection', () => {
    const { move, targets, preview, reply, sent } = setup()
    targets()
    preview()
    move.rowChanged('other')
    assert.equal(move.canSubmit, false)
    assert.equal(sent.at(-1).type, 'session_move_targets')
    reply({ phase: 'targets', source_id: 'other', target_ids: ['a'], held_sends: [] })
    assert.equal(move.state.destination, '')
})


test('a duplicate gate status preserves the snapshot and blocks Retry, Edit and Delete', async () => {
    const { readFileSync } = await import('node:fs')
    const { asyncQuestionRetryState } = await import('../utils/asyncQuestions.js')
    const storeSource = readFileSync(new URL('../stores/data.js', import.meta.url), 'utf8')
    const start = storeSource.indexOf('        retainMoveSends(')
    assert.notEqual(start, -1, 'store handles gate-owned messages')
    const body = storeSource.slice(start, storeSource.indexOf('\n        },', start) + 10)
    const snapshot = { requestId: 'original', sessionId: 's', text: 'queued', attachments: [{ bucket: 'b', id: 'a' }] }
    const updates = []
    const store = { ...new Function('return {' + body + '}')(), setMoveSendFailure(sessionId, id, info) {
        assert.equal(id, 'original')
        assert.equal(sessionId, 's')
        Object.assign(snapshot, info)
        updates.push(info)
    } }
    store.retainMoveSends('s', [{ origin: 'browser', request_id: 'original' }, { origin: 'drop', request_id: 'other' }])
    assert.equal(updates.length, 1)
    assert.equal(asyncQuestionRetryState(snapshot, null).canRetry, false)
    assert.equal(snapshot.code, 'send_uncertain')
    assert.deepEqual(snapshot.attachments, [{ bucket: 'b', id: 'a' }])
    const ws = readFileSync(new URL('./useWebSocket.js', import.meta.url), 'utf8')
    const gateStatus = ws.slice(ws.indexOf("case 'session_move_send_status':"), ws.indexOf('break', ws.indexOf("case 'session_move_send_status':")))
    assert.match(gateStatus, /retainMoveSends/)
})

// Spec 2026-12-08 D4 (browser side): a failed send stored before the hybrid removal can
// carry `switchToHybrid: true`. Retry and Edit ignore it. The Retry case also pins the
// reuse of the request ID and the attachment refs of an unconfirmed ordinary send.
test('a legacy failed send retries without the hybrid switch', async () => {
    const { readFileSync } = await import('node:fs')
    const source = readFileSync(new URL('../components/session/detail/items/FailedSendBanner.vue', import.meta.url), 'utf8')
    const body = source.slice(source.indexOf('async function retry()'), source.indexOf('/** Put the message back'))
    const entry = { code: 'delivery_unconfirmed', requestId: 'original', text: 'message', switchToHybrid: true, attachments: [{ id: 'a', bucket: 'b' }] }
    const frames = [], removed = [], snapshots = []
    const store = { getSession: () => session, applyDraftCreationSettings() {},
        registerOutgoingSend(sessionId, projectId, requestId, snapshot) { snapshots.push(snapshot) },
        removeFailedSend(...args) { removed.push(args) } }
    const deps = { getEntry: () => entry, retryState: { value: { canRetry: true, text: entry.text } }, store,
        props: { sessionId: 's', projectId: 'src' }, generateUUID: () => 'new',
        snapshotAttachmentRefs: value => value.attachments, mediasToSdkFormat: () => ({ images: [], documents: [] }),
        sendWsMessage: frame => { frames.push(frame); return true }, toast: { error() {} }, t: key => key }
    await new Function(...Object.keys(deps), body + '; return retry()')(...Object.values(deps))
    assert.equal(frames[0].request_id, 'original')
    assert.equal('switch_to_hybrid' in frames[0], false)
    assert.deepEqual(frames[0].attachments, entry.attachments)
    assert.equal(snapshots.length, 1)
    assert.equal('switchToHybrid' in snapshots[0], false)
    assert.deepEqual(removed, [['s', 'original', { preserveSnapshot: true }]])
})

test('a legacy failed question send retries without the hybrid switch', async () => {
    const { readFileSync } = await import('node:fs')
    const source = readFileSync(new URL('../components/session/detail/items/FailedSendBanner.vue', import.meta.url), 'utf8')
    const body = source.slice(source.indexOf('async function retry()'), source.indexOf('/** Put the message back'))
    const asyncQuestions = { batch_ids: ['q1'], answers: { q1: 'yes' } }
    const entry = { code: 'send_failed', requestId: 'original', text: 'message', switchToHybrid: true, asyncQuestions,
        attachments: [{ id: 'a', bucket: 'b' }] }
    const sends = [], errors = []
    const store = { getSession: () => session, applyDraftCreationSettings() {},
        async sendAsyncQuestionMessage(sessionId, projectId, requestId, payload, snapshot, options) {
            sends.push({ requestId, payload, options })
        },
        registerOutgoingSend() { assert.fail('a question send uses the staged action') },
        removeFailedSend() { assert.fail('the staged action owns the failed entry') } }
    const deps = { getEntry: () => entry, retryState: { value: { canRetry: true, text: entry.text, asyncQuestions } }, store,
        props: { sessionId: 's', projectId: 'src' }, generateUUID: () => 'new',
        snapshotAttachmentRefs: value => value.attachments, mediasToSdkFormat: () => ({ images: [], documents: [] }),
        resizeMediasForSend: async values => values, getProviderHelpers: () => ({}), getProviderStore: () => ({}),
        sendWsMessage: () => assert.fail('a question send uses the staged action'),
        toast: { error: message => errors.push(message) }, t: key => key }
    await new Function(...Object.keys(deps), body + '; return retry()')(...Object.values(deps))
    assert.deepEqual(errors, [])
    assert.equal(sends.length, 1)
    assert.equal('switch_to_hybrid' in sends[0].payload, false)
    assert.deepEqual(sends[0].payload.async_questions, asyncQuestions)
    assert.deepEqual(sends[0].payload.attachments, entry.attachments)
    assert.equal(sends[0].requestId, 'new')
    assert.equal(sends[0].options.retryRequestId, 'original')
})

test('a legacy failed send is edited without a staged hybrid switch', async () => {
    const { readFileSync } = await import('node:fs')
    const source = readFileSync(new URL('../components/session/detail/items/FailedSendBanner.vue', import.meta.url), 'utf8')
    const body = source.slice(source.indexOf('async function edit()'), source.indexOf('/** Delete the failed message'))
    const entry = { code: 'send_failed', requestId: 'original', text: 'message', switchToHybrid: true, attachments: [{ id: 'a', bucket: 'b' }] }
    const inserted = [], restored = [], removed = [], errors = [], expanded = []
    // The store of today: no staged hybrid switch exists any more.
    const store = {
        async restoreDraftAttachmentRefs(...args) { restored.push(args) },
        removeFailedSend(...args) { removed.push(args) },
    }
    const deps = { getEntry: () => entry, insertTextAtCursor: text => inserted.push(text), uncertain: { value: false },
        store, props: { sessionId: 's', projectId: 'src' },
        document: { querySelector: () => ({ dispatchEvent: event => expanded.push(event.type) }) },
        CustomEvent: class { constructor(type) { this.type = type } },
        toast: { error: message => errors.push(message) }, t: key => key }
    await new Function(...Object.keys(deps), body + '; return edit()')(...Object.values(deps))
    assert.deepEqual(errors, [])
    assert.deepEqual(inserted, ['message'])
    assert.deepEqual(expanded, ['twicc:expand-composer'])
    assert.deepEqual(restored, [['s', entry.attachments]])
    assert.deepEqual(removed, [['s', 'original']])
})

test('recovered trust challenge permits another selection and never reuses a connection-bound challenge', () => {
    const owner = setup()
    owner.targets()
    owner.preview({ provider: 'claude_code' })
    owner.move.submit()
    const next = setup(owner.saved)
    next.move.open(session)
    next.reply({ phase: 'needs_trust', destination_id: 'a', settled: true, directory: '/exact', trust_root: '/' })
    assert.equal(next.sent.at(-1).type, 'session_move_targets')
    next.reply({ phase: 'targets', source_id: 'src', target_ids: ['a', 'b'], held_sends: [] })
    next.reply(previewFrame())
    assert.equal(next.move.state.challenge.trust_root, '/')
    next.move.selectDestination('b')
    assert.equal(next.move.state.destination, 'b')
    assert.equal(next.move.state.challenge, null)
})

test('disconnect discards a connection-bound preview and never cancels a waiting move on the new socket', () => {
    const { move, targets, preview, reply, sent } = setup()
    targets()
    preview()
    move.disconnect()
    assert.equal(move.canSubmit, false)
    move.reconnect()
    assert.equal(sent.at(-1).type, 'session_move_targets')
    reply({ phase: 'targets', source_id: 'src', target_ids: ['a'], held_sends: [] })
    reply(previewFrame({ busy: true }))
    move.submit()
    reply({ phase: 'waiting', destination_id: 'a', queued_count: 0 })
    move.disconnect()
    const previous = sent.length
    move.cancel()
    assert.equal(sent.length, previous)
    assert.equal(move.state.visible, false)
    move.reconnect()
    assert.equal(sent.at(-1).type, 'session_move_status')
})

test('an ineligible target cannot submit and a missing target leaves Cancel available', () => {
    const { move, targets, reply, sent } = setup()
    targets()
    move.selectDestination('a')
    reply({ phase: 'failed', code: 'invalid_target', settled: true })
    assert.equal(sent.at(-1).type, 'session_move_targets')
    reply({ phase: 'targets', source_id: 'src', target_ids: [], held_sends: [] })
    assert.equal(move.state.destination, '')
    assert.equal(move.canSubmit, false)
    move.cancel()
    assert.equal(move.state.visible, false)
})

test('a failed policy repair keeps the proof for the original unconfirmed location', () => {
    const { move, targets, preview, reply, sent, saved } = setup()
    targets()
    preview()
    move.submit()
    const original = sent.at(-1)
    reply({ phase: 'awaiting_observation', settled: true, destination_id: 'a', busy: false,
        can_reconcile: true, reconciliation_id: 'one-use' })
    move.submit()
    const recovered = setup(saved)
    recovered.move.open(session)
    assert.equal(recovered.sent.at(-1).request_id, sent.at(-1).request_id)
    recovered.reply({ phase: 'failed', settled: true, code: 'invalid_move' })
    assert.deepEqual(recovered.sent.at(-1), { type: 'session_move_status', session_id: 's',
        destination_id: 'a', request_id: original.request_id, receipt: original.receipt })
})

test('a renamed or removed destination invalidates its trust draft before submission', () => {
    const { move, targets, preview, reply, sent } = setup()
    targets()
    preview({ allows_edit: true, trusted: false, destination_trust: { state: false } })
    move.state.choice = 'trusted'
    move.destinationChanged()
    assert.equal(move.canSubmit, false)
    assert.equal(sent.at(-1).type, 'session_move_targets')
    reply({ phase: 'targets', source_id: 'src', target_ids: ['b'], held_sends: [] })
    assert.equal(move.state.destination, '')
    const length = sent.length
    move.cancel()
    assert.equal(sent.length, length)
})

test('temporary status lookup failure keeps proof and never starts a replacement move', () => {
    const owner = setup()
    owner.targets()
    owner.preview()
    owner.move.submit()
    const next = setup(owner.saved)
    next.move.open(session)
    const lookup = next.sent.at(-1)
    next.reply({ phase: 'failed', settled: true, code: 'move_recovery_unavailable' })
    next.move.cancel()
    next.move.open(session)
    assert.deepEqual(next.sent.at(-1), lookup)
    assert.equal(next.move.canSubmit, false)
})

test('trust revoked during a fresh challenge preview requires a new ordinary trust decision', () => {
    const { move, targets, preview, reply, sent } = setup()
    targets()
    preview({ provider: 'claude_code' })
    move.submit()
    reply({ phase: 'needs_trust', settled: true, destination_id: 'a', directory: '/exact', challenge_id: 'expired' })
    reply(previewFrame({ provider: 'claude_code', trusted: false, destination_trust: { state: false }, allows_edit: true }))
    assert.equal(move.showTrustFields, true)
    assert.equal(move.canSubmit, false)
    move.state.choice = 'trusted'
    move.submit()
    assert.equal(sent.at(-1).challenge_id, undefined)
    assert.deepEqual(sent.at(-1).edit, { trusted: true, propagation: false })
})

test('temporary status failure on the owner socket also retains the receipt', () => {
    const { move, targets, preview, reply, sent } = setup()
    targets()
    preview()
    move.submit()
    reply({ phase: 'awaiting_observation', settled: true, destination_id: 'a' })
    move.checkStatus()
    const lookup = sent.at(-1)
    reply({ phase: 'failed', settled: true, code: 'move_recovery_unavailable' })
    move.checkStatus()
    assert.deepEqual(sent.at(-1), lookup)
})

test('a background reload keeps a recovered failure available when the sidebar dialog reopens', () => {
    const owner = setup()
    owner.targets()
    owner.preview()
    owner.move.submit()
    const next = setup(owner.saved)
    next.move.reconnect()
    const status = next.sent.at(-1)
    next.reply({ phase: 'failed', settled: true, destination_id: 'a', code: 'move_failed' })
    next.move.open(session)
    assert.deepEqual(next.sent.at(-1), status)
    next.reply({ phase: 'failed', settled: true, destination_id: 'a', code: 'move_failed' })
    assert.equal(next.move.state.destination, 'a')
    assert.equal(next.move.state.error.code, 'move_failed')
    assert.equal(next.sent.at(-1).type, 'session_move_targets')
})

test('confirmed success identifies the exact row for a missed watcher update', () => {
    const saved = storage()
    const requests = [], confirm = []
    const move = useSessionMove({ storage: saved, send: frame => requests.push(frame),
        onSuccess: (...args) => confirm.push(args), onHeld() {} })
    const reply = body => move.receiveMoveResult({ ...body, type: 'session_move_result',
        session_id: session.id, request_id: requests.at(-1).request_id })
    move.open(session)
    reply({ phase: 'targets', source_id: 'src', target_ids: ['a'] })
    move.selectDestination('a')
    reply(previewFrame())
    move.submit()
    reply({ phase: 'succeeded', settled: true, destination_id: 'a' })
    assert.deepEqual(confirm, [['a', 's', null]])
})

test('same socket: a hidden trust challenge preserves the choice of another destination', () => {
    const { move, targets, preview, reply, sent } = setup()
    targets()
    preview({ provider: 'claude_code' })
    move.submit()
    const operation = sent.at(-1)
    reply({ phase: 'moving', destination_id: 'a' })
    move.dismiss()
    const challenge = { phase: 'needs_trust', destination_id: 'a', settled: true, directory: '/exact', challenge_id: 'token' }
    reply(challenge, operation)
    move.open(session)
    reply(challenge)
    reply(previewFrame({ provider: 'claude_code' }))
    assert.deepEqual(move.state.targets, ['a', 'b'])
    move.selectDestination('b')
    assert.equal(move.state.challenge, null)
    assert.equal(sent.at(-1).destination_id, 'b')
})

test('refresh discards the native trust capability that the targets lookup invalidates', () => {
    const { move, targets, preview, reply, sent } = setup()
    targets()
    preview({ provider: 'claude_code' })
    move.submit()
    reply({ phase: 'needs_trust', destination_id: 'a', settled: true, directory: '/exact', challenge_id: 'token' })
    move.refresh()
    assert.equal(sent.at(-1).type, 'session_move_targets')
    assert.equal(move.state.challenge?.challenge_id, undefined)
})

test('dialog badge and held-send action use the confirmed source while the row refresh is pending', async t => {
    const { readFileSync } = await import('node:fs')
    const { compileComponent, makeRenderer, descendants, flush } = await import('../../tests/helpers/scrollerComponentHarness.js')
    const { h } = await import('vue')
    const stale = { id: 's', project_id: 'old', title: 'Source test', provider: 'codex' }
    const refreshed = [], sent = []
    const store = { projects: {}, getProject: () => null, getSession: () => stale, getFailedSend: () => null,
        getProjectDisplayName: id => id, retainMoveSends() {}, refreshSessionRecord: id => refreshed.push(id) }
    const appSource = readFileSync(new URL('../App.vue', import.meta.url), 'utf8')
    const init = appSource.slice(appSource.indexOf('\n', appSource.indexOf('const SessionMoveDialog =')), appSource.indexOf('function openSessionMove'))
    const move = new Function('useSessionMove', 'dataStore', 'sessionStorage', 'sendWsMessage', init + '; return sessionMove')(
        useSessionMove, store, storage(), frame => { sent.push(frame); return true })
    move.open(stale)
    move.receiveMoveResult({ type: 'session_move_result', session_id: 's', request_id: sent.at(-1).request_id,
        phase: 'targets', source_id: 'actual', target_ids: [], held_sends: [{ ticket_id: 'ticket', request_id: 'original', origin: 'browser' }] })
    const stub = { render: () => null }
    const component = compileComponent(new URL('../components/session/SessionMoveDialog.vue', import.meta.url), {
        '../../stores/data': { useDataStore: () => store },
        '../../composables/usePickerScope': { usePickerScope: () => ({}) },
        '../../i18n/remoteMessages.js': await import('../i18n/remoteMessages.js'),
        '../../i18n/uiMessages.js': await import('../i18n/uiMessages.js'),
        '../../utils/sessionTitle': { getSessionDisplayName: row => row.title },
        '../project/ProjectBadge.vue': { props: ['projectId'], render() { return h('badge', this.projectId) } },
        '../../utils/sessionMoveEligibility.js': await import('../utils/sessionMoveEligibility.js'),
        '../project/NewSessionProjectPicker.vue': stub, '../project/ProjectTrustFields.vue': stub,
        '../project/ProjectEditDialog.vue': stub, '../project/WorktreeDialog.vue': stub,
        './SessionMoveCopySection.vue': stub,
        '../project/sessionMoveOptions.js': await import('../components/project/sessionMoveOptions.js'),
    })
    const { renderer, root } = makeRenderer(140, el => { el.setAttribute = (key, value) => { el.props[key] = value } })
    const app = renderer.createApp(component, { move })
    app.mount(root)
    t.after(() => app.unmount())
    await flush()
    assert.equal(descendants(root, el => el.type === 'badge')[0].text, 'actual')
    const release = descendants(root, el => el.type === 'wa-button' && el.text.includes('Send from actual'))[0]
    assert.ok(release)
    release.props.onClick()
    assert.equal(sent.at(-1).project_id, 'actual')
    assert.deepEqual(refreshed, ['s'])
})

test('only a durable native release acknowledges the original browser request', () => {
    const sent = [], acknowledged = []
    const move = useSessionMove({ send: frame => sent.push(frame), storage: storage(), onHeld() {},
        onReleased: (sessionId, requestId) => acknowledged.push([sessionId, requestId]) })
    const reply = body => move.receiveMoveResult({ ...body, type: 'session_move_result', session_id: 's', request_id: sent.at(-1).request_id })
    move.open(session)
    const buffered = { origin: 'browser', ticket_id: 'buffered', request_id: 'req-1' }
    const native = { origin: 'browser', ticket_id: 'journal-ticket', request_id: 'req-2', delivery_state: 'uncertain' }
    reply({ phase: 'targets', source_id: 'src', target_ids: [], held_sends: [buffered, native] })
    move.releaseSend('buffered', 'src')
    reply({ phase: 'released', held_sends: [native] })
    assert.deepEqual(acknowledged, [], 'granting the lane is not an ACK')
    move.releaseSend('journal-ticket', 'src')
    reply({ phase: 'released', held_sends: [] })
    assert.deepEqual(acknowledged, [['s', 'req-2']])
})

test('a same-socket challenge without cached options can discard the capability and reload destinations', () => {
    const saved = storage()
    saved.setItem('twicc.sessionMoves', JSON.stringify([{ session_id: 'other', destination_id: 'elsewhere',
        request_id: 'other-operation', receipt: 'ab'.repeat(32) }]))
    const { move, targets, preview, reply, sent } = setup(saved)
    targets()
    preview({ provider: 'claude_code' })
    move.submit()
    const first = sent.at(-1)
    reply({ phase: 'moving', destination_id: 'a' })
    move.dismiss()
    move.open({ id: 'other', project_id: 'another' })
    assert.equal(sent.at(-1).type, 'session_move_status')
    move.cancel()
    move.open(session)
    reply({ phase: 'needs_trust', destination_id: 'a', settled: true, directory: '/exact', challenge_id: 'owner' }, first)
    reply(previewFrame({ provider: 'claude_code' }))
    move.chooseAnother()
    assert.equal(move.state.destination, '')
    assert.equal(move.state.challenge, null)
    reply({ phase: 'targets', source_id: 'src', target_ids: ['b'] })
    move.selectDestination('b')
    assert.equal(sent.at(-1).destination_id, 'b')
})

test('reload keeps an old move-held snapshot and its refs until request-specific settlement', async () => {
    const { readFileSync } = await import('node:fs')
    const source = readFileSync(new URL('../stores/data.js', import.meta.url), 'utf8')
    const start = source.indexOf('        async hydrateInflightSends()')
    const body = source.slice(start, source.indexOf('\n        /**', start))
    const entry = { sessionId: 's', attachments: [{ bucket: 'b', id: 'a' }], sentAt: 1, moveSend: true,
        failed: { code: 'send_uncertain', messageKey: 'session.move.heldSnapshot' } }
    const deleted = [], restored = []
    const deps = { getAllInflightSends: async () => ({ original: entry }), INFLIGHT_SEND_TTL_MS: 100,
        deleteInflightSend: async id => { deleted.push(id) }, retainsAsyncQuestionSend: () => false }
    const store = { ...new Function(...Object.keys(deps), 'return {' + body + '}')(...Object.values(deps)),
        localState: { draftAliases: {}, failedSends: {} },
        _applySendFailure: (id, value) => restored.push([id, value.attachments]), auditAllLoadedInflightSends() {} }
    await store.hydrateInflightSends()
    assert.deepEqual(restored, [['original', entry.attachments]])
    assert.deepEqual(deleted, [])
})

test('shared snapshot lookups serialize exact request IDs and ignore unrelated replies', async () => {
    const { readFileSync } = await import('node:fs')
    const source = readFileSync(new URL('./useWebSocket.js', import.meta.url), 'utf8')
    const begin = source.indexOf('let sharedSendLookup ='), end = source.indexOf('\n/**', begin)
    const frames = [], events = new EventTarget()
    const lookup = new Function('window', 'generateUUID', 'sendWsMessage',
        source.slice(begin, end).replace('export ', '') + ';return readSharedSendState')(events,
        () => 'lookup-' + frames.length, (frame, options) => { frames.push([frame, options]); return true })
    const one = lookup('s', 'one'), two = lookup('s', 'two')
    await Promise.resolve()
    assert.deepEqual(frames, [[{ type: 'session_move_check_send', session_id: 's', request_id: 'lookup-0', send_id: 'one' },
        { buffer: false }]])
    const reply = (id, state) => events.dispatchEvent(new CustomEvent('twicc:session-move-result',
        { detail: { request_id: id, session_id: 's', send_state: state } }))
    reply('unrelated', 'accepted')
    reply('lookup-0', 'held')
    assert.equal(await one, 'held')
    await Promise.resolve()
    assert.equal(frames[1][0].send_id, 'two')
    reply('lookup-1', 'accepted')
    assert.equal(await two, 'accepted')
})

test('a confirmed cancellation leaves the mounted dialog outside its waiting phase', () => {
    const { targets, preview, move, reply } = setup()
    targets()
    preview({ busy: true })
    move.submit()
    reply({ phase: 'waiting', destination_id: 'a', queued_count: 1 })
    move.cancel()
    reply({ phase: 'cancelled', destination_id: 'a', settled: true })
    assert.equal(move.state.visible, false)
    assert.notEqual(move.state.phase, 'waiting')
})

test('fresh tab confirms the current policy with its own operation receipt', () => {
    const { move, sent, reply } = setup()
    move.open(session)
    reply({ phase: 'awaiting_observation', destination_id: 'src', settled: true,
        can_reconcile: true, reconciliation_id: 'offer', busy: false })
    assert.equal(move.canSubmit, true)
    move.checkStatus()
    assert.equal(sent.at(-1).type, 'session_move_targets')
    assert.equal(move.canSubmit, false)
    reply({ phase: 'awaiting_observation', destination_id: 'src', settled: true,
        can_reconcile: true, reconciliation_id: 'offer', busy: false })
    move.submit()
    const frame = sent.at(-1)
    assert.equal(frame.type, 'session_move_reconcile')
    assert.equal(frame.destination_id, 'src')
    assert.equal(frame.reconciliation_id, 'offer')
    assert.equal(frame.confirm_policy, true)
    assert.match(frame.receipt, /^[0-9a-f]{64}$/)
})

test('creation from empty targets validates the exact ID before preview and trust confirmation', () => {
    const { move, sent, reply, saved } = setup()
    move.open(session)
    assert.equal(move.canCreateDestination, false)
    reply({ phase: 'targets', source_id: 'src', target_ids: [], worktree_parent_ids: ['src'] })
    assert.deepEqual(move.state.worktreeParentIds, ['src'])
    const token = move.beginCreation()
    assert.ok(token)
    assert.equal(move.state.creationToken, token)
    move.resolveCreation(token, 'created')
    assert.equal(move.state.creationToken, null)
    assert.equal(move.state.pendingCreatedId, 'created')
    assert.equal(move.canSubmit, false)
    assert.equal(saved.getItem('twicc.sessionMoves'), null)
    const validation = sent.at(-1)
    assert.equal(validation.type, 'session_move_targets')
    move.resolveCreation(token, 'duplicate')
    assert.equal(sent.at(-1), validation)
    reply({ phase: 'targets', source_id: 'src', target_ids: ['a', 'created'] }, validation)
    const request = sent.at(-1)
    assert.equal(request.type, 'session_move_preview')
    assert.equal(request.destination_id, 'created')
    assert.equal(move.canSubmit, false)
    reply(previewFrame({ destination_id: 'created', provider: 'claude_code', trusted: false,
        destination_trust: { state: false }, allows_edit: true }), request)
    assert.equal(move.state.pendingCreatedId, null)
    assert.equal(move.canSubmit, false)
    move.state.choice = 'trusted'
    assert.equal(move.canSubmit, true)
    assert.deepEqual(sent.map(frame => frame.type), ['session_move_targets', 'session_move_targets', 'session_move_preview'])
})

for (const failure of ['refresh', 'absent', 'ineligible', 'preview']) {
    test(`created destination retries after ${failure} failure`, () => {
        let eligible = failure !== 'ineligible'
        const { move, sent, reply, targets } = setup(storage(), { isEligible: id => id !== 'created' || eligible })
        targets()
        move.resolveCreation(move.beginCreation(), 'created')
        const validation = sent.at(-1)
        if (failure === 'refresh') reply({ phase: 'failed', code: 'move_recovery_unavailable' }, validation)
        else reply({ phase: 'targets', source_id: 'src', target_ids: failure === 'absent' ? ['b'] : ['created', 'b'] }, validation)
        if (failure === 'preview') {
            assert.equal(sent.at(-1).type, 'session_move_preview')
            reply({ phase: 'failed', code: 'invalid_target' })
            assert.equal(sent.length, 3)
        } else assert.equal(sent.length, 2)
        assert.equal(move.state.retryableCreatedId, 'created')
        assert.equal(move.canRetryCreatedDestination, true)
        assert.equal(move.state.destination, '')
        assert.ok(move.state.error)
        assert.equal(move.canSubmit, false)
        eligible = true
        move.retryCreatedDestination()
        const retry = sent.at(-1)
        assert.equal(retry.type, 'session_move_targets')
        assert.notEqual(retry.request_id, validation.request_id)
        reply({ phase: 'targets', source_id: 'src', target_ids: ['created'] }, retry)
        assert.equal(sent.at(-1).destination_id, 'created')
        reply(previewFrame({ destination_id: 'created' }))
        assert.equal(move.canSubmit, true)
        assert.ok(sent.every(frame => frame.type !== 'session_move_start'))
    })
}

for (const phase of ['targets', 'preview']) {
    test(`a manual choice supersedes delayed creation ${phase}`, () => {
        const { move, sent, reply, targets } = setup()
        targets()
        move.resolveCreation(move.beginCreation(), 'created')
        const validation = sent.at(-1)
        const found = { phase: 'targets', source_id: 'src', target_ids: ['created', 'b'] }
        if (phase === 'preview') reply(found, validation)
        const stale = sent.at(-1)
        move.selectDestination('b')
        reply(previewFrame({ destination_id: 'b', preview_id: 'b', allows_edit: true }))
        move.state.choice = 'untrusted'
        reply(phase === 'targets' ? found : previewFrame({ destination_id: 'created' }), stale)
        if (phase === 'targets') reply({ phase: 'awaiting_observation', destination_id: 'src' }, stale)
        assert.equal(move.state.destination, 'b')
        assert.equal(move.state.preview.preview_id, 'b')
        assert.equal(move.state.choice, 'untrusted')
        assert.equal(move.state.pendingCreatedId, null)
        assert.equal(sent.length, phase === 'targets' ? 3 : 4)
    })
}

test('cancelled child preserves an ordinary preview and trust draft', () => {
    const { move, sent, reply, targets } = setup()
    targets()
    move.selectDestination('a')
    const lookup = sent.at(-1)
    const token = move.beginCreation()
    reply(previewFrame({ allows_edit: true }), lookup)
    move.state.choice = 'untrusted'
    move.state.propagation = true
    move.cancelCreation(token)
    move.resolveCreation(token, 'late')
    assert.equal(move.state.destination, 'a')
    assert.equal(move.state.preview.preview_id, 'p')
    assert.equal(move.state.choice, 'untrusted')
    assert.equal(move.state.propagation, true)
    assert.equal(sent.length, 2)
})

for (const transition of ['same session', 'another session', 'row change', 'targets source change', 'eligibility loss', 'server ineligibility']) {
    test(`creation ownership expires on ${transition}`, () => {
        const { move, sent, reply, targets } = setup()
        targets()
        const invocation = move.state.invocationId
        const token = move.beginCreation()
        if (transition.endsWith('session')) {
            move.cancel()
            move.open(transition === 'same session' ? session : { ...session, id: 'other' })
            assert.notEqual(move.state.invocationId, invocation)
        } else if (transition === 'row change') move.rowChanged('other')
        else if (transition === 'eligibility loss') move.invalidateCreation()
        else {
            move.refresh()
            reply(transition === 'targets source change'
                ? { phase: 'targets', source_id: 'other', target_ids: ['b'] }
                : { phase: 'failed', code: 'session_hybrid' })
        }
        const count = sent.length
        move.resolveCreation(token, 'late')
        assert.equal(move.state.creationToken, null)
        assert.equal(move.state.pendingCreatedId, null)
        assert.equal(move.state.destination, '')
        assert.equal(sent.length, count)
        if (transition.includes('change')) assert.equal(move.state.source, 'other')
    })
}

for (const transition of ['targets source change', 'eligibility loss', 'recovery']) {
    test(`pending creation is discarded on ${transition}`, () => {
        const { move, sent, reply, targets } = setup()
        targets()
        move.resolveCreation(move.beginCreation(), 'created')
        const lookup = sent.at(-1)
        if (transition === 'eligibility loss') move.invalidateCreation()
        if (transition === 'recovery') {
            reply({ phase: 'awaiting_observation', destination_id: 'src', can_reconcile: true }, lookup)
            assert.equal(move.state.phase, 'awaiting_observation')
            assert.equal(move.canSubmit, true)
        }
        reply({ phase: 'targets', source_id: transition === 'targets source change' ? 'other' : 'src',
            target_ids: ['created'] }, lookup)
        if (transition === 'targets source change') assert.equal(move.state.source, 'other')
        assert.equal(move.state.pendingCreatedId, null)
        assert.equal(move.state.retryableCreatedId, null)
        assert.equal(move.canRetryCreatedDestination, false)
        assert.equal(sent.length, 2)
    })
}

for (const dismiss of [false, true]) {
    test(`child POST resolves offline with dismissal set to ${dismiss}`, () => {
        const { move, sent, reply, targets } = setup()
        targets()
        const token = move.beginCreation()
        move.disconnect()
        assert.equal(move.state.creationToken, token)
        assert.equal(move.canCreateDestination, false)
        if (dismiss) move.dismiss()
        move.resolveCreation(token, 'created')
        assert.equal(move.state.pendingCreatedId, dismiss ? null : 'created')
        assert.equal(sent.length, 1)
        move.reconnect()
        if (dismiss) {
            assert.equal(sent.length, 1)
            assert.equal(move.state.destination, '')
        } else {
            const validation = sent.at(-1)
            assert.equal(validation.type, 'session_move_targets')
            assert.equal(sent.length, 2)
            reply({ phase: 'targets', source_id: 'src', target_ids: ['created'] }, validation)
            assert.equal(sent.length, 3)
            assert.equal(sent.at(-1).type, 'session_move_preview')
            assert.equal(sent.at(-1).destination_id, 'created')
        }
    })
}

test('reconnect discards the old created preview and discovers targets again', () => {
    const { move, sent, targets, reply } = setup()
    targets()
    move.resolveCreation(move.beginCreation(), 'created')
    const found = { phase: 'targets', source_id: 'src', target_ids: ['created'] }
    reply(found)
    const stale = sent.at(-1)
    move.disconnect()
    move.reconnect()
    assert.equal(sent.at(-1).type, 'session_move_targets')
    reply(previewFrame({ destination_id: 'created' }), stale)
    assert.equal(move.canSubmit, false)
    reply(found)
    assert.equal(sent.length, 5)
    assert.equal(sent.at(-1).type, 'session_move_preview')
    assert.equal(sent.at(-1).destination_id, 'created')
})

test('a newer child supersedes unresolved creation without reusing its token or lookup', () => {
    const { move, sent, reply, targets } = setup()
    targets()
    const first = move.beginCreation()
    move.resolveCreation(first, 'first')
    const stale = sent.at(-1)
    const second = move.beginCreation()
    assert.ok(second)
    assert.notEqual(second, first)
    move.cancelCreation(first)
    reply({ phase: 'targets', source_id: 'src', target_ids: ['first'] }, stale)
    assert.equal(move.state.creationToken, second)
    assert.equal(move.state.destination, '')
    assert.equal(sent.length, 2)
    move.resolveCreation(second, 'second')
    reply({ phase: 'targets', source_id: 'src', target_ids: ['first', 'second'] })
    assert.equal(sent.length, 4)
    assert.equal(sent.at(-1).type, 'session_move_preview')
    assert.equal(sent.at(-1).destination_id, 'second')
})

test('held sends remain available during creation validation and keep their request ownership', () => {
    const { move, sent, reply, held } = setup()
    move.open(session)
    const ticket = { ticket_id: 'held', request_id: 'original', origin: 'browser' }
    reply({ phase: 'targets', source_id: 'src', target_ids: ['b'], held_sends: [ticket] })
    move.resolveCreation(move.beginCreation(), 'created')
    const validation = sent.at(-1)
    assert.deepEqual(move.state.held, [ticket])
    move.releaseSend('held', 'src')
    const release = sent.at(-1)
    assert.equal(release.type, 'session_move_release_send')
    assert.equal(move.beginCreation(), null)
    reply({ phase: 'targets', source_id: 'src', target_ids: ['created'], held_sends: [ticket] }, validation)
    const preview = sent.at(-1)
    assert.equal(preview.type, 'session_move_preview')
    reply(previewFrame({ destination_id: 'created' }), preview)
    assert.equal(move.canSubmit, false)
    reply({ phase: 'released', held_sends: [] }, release)
    assert.deepEqual(move.state.held, [])
    assert.deepEqual(held.at(-1), ['s', []])
    assert.equal(move.canSubmit, true)
    assert.equal(sent.length, 4)
})

test('cancelled child keeps a ready trust draft while a held send release settles', () => {
    const { move, sent, reply, preview } = setup()
    const ticket = { ticket_id: 'held', request_id: 'original', origin: 'browser' }
    move.open(session)
    reply({ phase: 'targets', source_id: 'src', target_ids: ['a'], held_sends: [ticket] })
    preview({ allows_edit: true })
    move.state.choice = 'untrusted'
    move.state.propagation = true
    const token = move.beginCreation()
    assert.ok(token)
    move.releaseSend('held', 'src')
    const release = sent.at(-1)
    move.cancelCreation(token)
    reply({ phase: 'released', held_sends: [] }, release)
    move.resolveCreation(token, 'late')
    assert.equal(move.state.destination, 'a')
    assert.equal(move.state.preview.preview_id, 'p')
    assert.equal(move.state.choice, 'untrusted')
    assert.equal(move.state.propagation, true)
    assert.equal(move.canSubmit, true)
    assert.equal(sent.length, 3)
})

test('superseded creation targets can recover a move after an alternative preview was requested', () => {
    const { move, sent, reply, targets } = setup()
    targets()
    move.resolveCreation(move.beginCreation(), 'created')
    const superseded = sent.at(-1)
    move.selectDestination('b')
    const alternative = sent.at(-1)
    const awaiting = { phase: 'awaiting_observation', destination_id: 'src', can_reconcile: true,
        reconciliation_id: 'superseded-offer' }
    reply(awaiting, superseded)
    const recovery = sent.at(-1)
    assert.equal(recovery.type, 'session_move_targets')
    assert.notEqual(recovery.request_id, superseded.request_id)
    assert.equal(move.state.phase, 'checking')
    assert.equal(move.canSubmit, false)
    move.selectDestination('a')
    reply(previewFrame({ destination_id: 'b' }), alternative)
    reply(awaiting, superseded)
    assert.equal(move.state.destination, '')
    assert.equal(move.state.preview, null)
    assert.equal(move.canSubmit, false)
    assert.equal(sent.length, 4)
    reply({ ...awaiting, reconciliation_id: 'fresh-offer' }, recovery)
    assert.equal(move.state.phase, 'awaiting_observation')
    assert.equal(move.state.progress.reconciliation_id, 'fresh-offer')
    assert.equal(move.canSubmit, true)
    assert.equal(sent.length, 4)
})

for (const transition of ['row source change', 'targets source change', 'dismissal', 'disconnect']) {
    test(`superseded creation recovery cannot outlive ${transition}`, () => {
        const { move, sent, reply, targets } = setup()
        targets()
        move.resolveCreation(move.beginCreation(), 'created')
        const superseded = sent.at(-1)
        move.selectDestination('b')
        if (transition === 'row source change') move.rowChanged('other')
        if (transition === 'targets source change') {
            move.refresh()
            reply({ phase: 'targets', source_id: 'other', target_ids: ['b'] })
        }
        if (transition === 'dismissal') {
            move.dismiss()
            move.open(session)
        }
        if (transition === 'disconnect') move.reconnect()
        const current = sent.at(-1)
        reply({ phase: 'awaiting_observation', destination_id: 'src', can_reconcile: true }, superseded)
        assert.equal(sent.length, 4)
        assert.equal(move.state.phase, transition === 'targets source change' ? 'choosing' : 'loading')
        assert.equal(sent.at(-1), current)
    })
}

// --- File copy of a projectless session ---

const copyEntries = [
    { path: 'README.md', kind: 'file', status: 'conflict', reason: null },
    { path: 'notes.md', kind: 'file', status: 'new', reason: null },
    { path: 'src', kind: 'directory', status: 'new', reason: null },
    { path: 'src/app.js', kind: 'file', status: 'conflict', reason: null },
    { path: '.git', kind: 'directory', status: 'excluded', reason: 'vcs' },
]
function copyAnswer(overrides = {}) {
    return { phase: 'copy_preview', destination_id: 'a', target: null, entries: copyEntries,
        new_count: 1, truncated: false, ...overrides }
}
const copyFailure = { phase: 'failed', settled: true, code: 'copy_target_outside',
    ui_message: { key: 'backend.sessionMove.outside' } }
function copySetup(overrides) {
    const fixture = setup(storage(), overrides)
    fixture.targets()
    fixture.preview({ copy: { available: true } })
    return fixture
}

test('copy availability comes from the preview, and an unavailable copy never blocks the move', () => {
    const { move, sent, reply, targets, preview } = setup()
    targets()
    preview()
    assert.equal(move.state.copy.available, false)
    move.setCopyEnabled(true)
    assert.equal(move.state.copy.enabled, false)
    assert.equal(sent.at(-1).type, 'session_move_preview')

    move.selectDestination('b')
    reply(previewFrame({ destination_id: 'b', copy: { available: true } }))
    assert.equal(move.state.copy.available, true)
    move.setCopyEnabled(true)
    const request = sent.at(-1)
    assert.equal(request.type, 'session_move_copy_preview')
    assert.equal(move.canSubmit, false)

    // The source changes while the dialog is open: a hidden checkbox never blocks the move.
    move.selectDestination('b')
    reply(previewFrame({ destination_id: 'b', copy: { available: false } }))
    assert.equal(move.state.copy.available, false)
    assert.equal(move.state.copy.enabled, false)
    assert.equal(move.state.copy.loading, false)
    assert.equal(move.state.copy.error, null)
    assert.equal(sent.at(-1).type, 'session_move_preview')
    assert.equal(move.canSubmit, true)
    reply(copyAnswer({ destination_id: 'b' }), request)
    assert.deepEqual(move.state.copy.entries, [])
})

test('the copy preview has its own request id and its answer fills the entries', () => {
    const { move, sent, reply } = copySetup()
    const lookup = sent.at(-1)
    move.setCopyEnabled(true)
    const request = sent.at(-1)
    assert.notEqual(request.request_id, lookup.request_id)
    assert.deepEqual(request, { type: 'session_move_copy_preview', session_id: 's', request_id: request.request_id,
        destination_id: 'a', target: null })
    assert.equal(move.state.copy.loading, true)
    assert.equal(move.state.phase, 'ready')
    reply(copyAnswer({ new_count: 2500, truncated: true }))
    assert.equal(move.state.copy.loading, false)
    assert.deepEqual(move.state.copy.entries, copyEntries)
    assert.equal(move.state.copy.newCount, 2500)
    assert.equal(move.state.copy.truncated, true)
    assert.equal(move.state.phase, 'ready')
    assert.equal(move.canSubmit, true)
})

test('a failed copy preview sets the copy error and leaves the move phase unchanged', () => {
    const { move, reply } = copySetup()
    move.setCopyEnabled(true)
    reply(copyAnswer())
    move.setCopyTarget('../outside')
    reply(copyFailure)
    assert.equal(move.state.copy.error.code, 'copy_target_outside')
    assert.deepEqual(move.state.copy.entries, [])
    assert.equal(move.state.copy.loading, false)
    assert.equal(move.state.phase, 'ready')
    assert.equal(move.state.error, null)
    assert.equal(move.state.destination, 'a')
    assert.equal(move.canSubmit, false)
    // A failed copy preview for a session that went away still never closes the dialog flow.
    move.setCopyTarget('docs')
    reply({ ...copyFailure, code: 'session_not_found', ui_message: { key: 'backend.sessionMove.unavailable' } })
    assert.equal(move.state.phase, 'ready')
    assert.equal(move.state.error, null)
})

test('a stale copy answer is dropped', () => {
    const { move, sent, reply } = copySetup()
    move.setCopyEnabled(true)
    const first = sent.at(-1)
    move.setCopyTarget('docs')
    const second = sent.at(-1)
    assert.equal(second.target, 'docs')
    assert.notEqual(second.request_id, first.request_id)
    reply(copyAnswer(), first)
    assert.deepEqual(move.state.copy.entries, [])
    assert.equal(move.state.copy.loading, true)
    reply(copyFailure, first)
    assert.equal(move.state.copy.error, null)
    reply(copyAnswer({ target: 'docs' }), second)
    assert.deepEqual(move.state.copy.entries, copyEntries)
    assert.equal(move.state.copy.loading, false)
    // The same target again sends nothing.
    move.setCopyTarget('docs')
    assert.equal(sent.at(-1), second)
})

test('overwrite toggles and select-all, and a new answer clears the choices', () => {
    const { move, reply } = copySetup()
    move.setCopyEnabled(true)
    reply(copyAnswer())
    move.toggleOverwrite('src/app.js')
    move.toggleOverwrite('notes.md')
    assert.deepEqual(move.state.copy.overwrite, ['src/app.js'])
    move.toggleOverwrite('src/app.js')
    assert.deepEqual(move.state.copy.overwrite, [])
    move.selectAllOverwrite()
    assert.deepEqual(move.state.copy.overwrite, ['README.md', 'src/app.js'])
    move.clearOverwrite()
    assert.deepEqual(move.state.copy.overwrite, [])
    move.selectAllOverwrite()
    move.setCopyTarget('docs')
    reply(copyAnswer({ target: 'docs' }))
    assert.deepEqual(move.state.copy.overwrite, [])
})

test('a destination change resets the copy target and requests a new copy preview', () => {
    const { move, sent, reply } = copySetup()
    move.setCopyEnabled(true)
    move.setCopyTarget('docs')
    reply(copyAnswer({ target: 'docs' }))
    move.selectDestination('b')
    assert.equal(sent.at(-1).type, 'session_move_preview')
    reply(previewFrame({ destination_id: 'b', copy: { available: true } }))
    const request = sent.at(-1)
    assert.deepEqual(request, { type: 'session_move_copy_preview', session_id: 's', request_id: request.request_id,
        destination_id: 'b', target: null })
    assert.equal(move.state.copy.target, '')
    assert.equal(move.state.copy.enabled, true)
    assert.deepEqual(move.state.copy.entries, [])
})

test('start carries the copy request and reconcile never does', () => {
    const { move, sent, reply } = copySetup()
    move.setCopyEnabled(true)
    move.setCopyTarget('docs')
    reply(copyAnswer({ target: 'docs' }))
    move.toggleOverwrite('README.md')
    move.submit()
    const start = sent.at(-1)
    assert.equal(start.type, 'session_move_start')
    assert.deepEqual(start.copy, { target: 'docs', overwrite: ['README.md'] })
    reply({ phase: 'awaiting_observation', settled: true, destination_id: 'a', can_reconcile: true,
        reconciliation_id: 'offer', busy: false })
    move.submit()
    const reconcile = sent.at(-1)
    assert.equal(reconcile.type, 'session_move_reconcile')
    assert.equal('copy' in reconcile, false)

    const root = copySetup()
    root.move.setCopyEnabled(true)
    root.reply(copyAnswer())
    root.move.submit()
    assert.deepEqual(root.sent.at(-1).copy, { target: null, overwrite: [] })

    const none = copySetup()
    none.move.submit()
    assert.equal('copy' in none.sent.at(-1), false)
})

test('the move waits for the copy preview, and unchecking the copy releases it', () => {
    const { move, reply } = copySetup()
    assert.equal(move.canSubmit, true)
    move.setCopyEnabled(true)
    assert.equal(move.canSubmit, false)
    reply(copyAnswer())
    assert.equal(move.canSubmit, true)
    move.setCopyTarget('../outside')
    assert.equal(move.canSubmit, false)
    reply(copyFailure)
    assert.equal(move.canSubmit, false)
    move.setCopyEnabled(false)
    assert.equal(move.canSubmit, true)
    move.setCopyEnabled(true)
    assert.equal(move.canSubmit, false)
    move.setCopyEnabled(false)
    assert.equal(move.state.copy.loading, false)
    assert.equal(move.canSubmit, true)
})

test('disconnect clears the copy lookup and drops its late answer', () => {
    const { move, sent, reply } = copySetup()
    move.setCopyEnabled(true)
    const request = sent.at(-1)
    move.disconnect()
    assert.equal(move.state.copy.loading, false)
    reply(copyAnswer(), request)
    assert.deepEqual(move.state.copy.entries, [])
    assert.equal(move.state.copy.enabled, true)
})

test('every return to ready with the copy enabled requests a new copy preview', () => {
    const { move, sent, reply } = copySetup()
    move.setCopyEnabled(true)
    reply(copyAnswer())
    move.toggleOverwrite('README.md')
    move.submit()
    const start = sent.at(-1)
    reply({ phase: 'changed', settled: true, code: 'move_busy', destination_id: 'a',
        preview: previewFrame({ busy: true, preview_id: 'p2', copy: { available: true } }) }, start)
    assert.equal(move.state.phase, 'ready')
    const request = sent.at(-1)
    assert.equal(request.type, 'session_move_copy_preview')
    assert.equal(request.destination_id, 'a')
    assert.equal(move.state.copy.loading, true)
    // The same destination keeps the chosen target.
    move.setCopyTarget('docs')
    move.selectDestination('a')
    reply(previewFrame({ copy: { available: true } }))
    assert.equal(sent.at(-1).type, 'session_move_copy_preview')
    assert.equal(sent.at(-1).target, 'docs')
})

test('the copy report of a failed move reaches the state', () => {
    const { move, sent, reply } = copySetup()
    move.setCopyEnabled(true)
    reply(copyAnswer())
    move.submit()
    const start = sent.at(-1)
    reply({ phase: 'moving', destination_id: 'a' }, start)
    assert.equal(move.state.copy.report, null)
    const report = { copied: ['notes.md'], copied_count: 250, overwritten: [], overwritten_count: 0,
        skipped: ['README.md'], skipped_count: 1, excluded: ['.git'], excluded_count: 1 }
    reply({ phase: 'failed', settled: true, destination_id: 'a', code: 'copy_failed',
        ui_message: { key: 'backend.sessionMove.copy' }, copy_report: report }, start)
    assert.deepEqual(move.state.copy.report, report)
    assert.equal(move.state.error.code, 'copy_failed')
})

test('onSuccess receives the copy report after the dialog is dismissed', () => {
    const calls = []
    let fixture = null
    fixture = copySetup({ onSuccess: (...args) => calls.push([...args, fixture.move.state.visible]) })
    const { move, sent, reply } = fixture
    move.setCopyEnabled(true)
    reply(copyAnswer())
    move.submit()
    const report = { copied: ['notes.md'], copied_count: 1, overwritten: [], overwritten_count: 0,
        skipped: [], skipped_count: 0, excluded: [], excluded_count: 0 }
    reply({ phase: 'succeeded', settled: true, destination_id: 'a', copy_report: report }, sent.at(-1))
    assert.deepEqual(calls, [['a', 's', report, false]])

    const plain = []
    const other = setup(storage(), { onSuccess: (...args) => plain.push(args) })
    other.targets()
    other.preview()
    other.move.submit()
    other.reply({ phase: 'succeeded', settled: true, destination_id: 'a' })
    assert.deepEqual(plain, [['a', 's', null]])
})
