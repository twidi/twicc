import test from 'node:test'
import assert from 'node:assert/strict'
import { useSessionMove } from './useSessionMove.js'

const session = { id: 's', project_id: 'src', provider: 'codex' }
const storage = () => {
    const data = new Map()
    return { getItem: key => data.get(key) || null, setItem: (key, value) => data.set(key, value) }
}
function setup(saved = storage()) {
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

test('retry of an unconfirmed ordinary send preserves its request ID and attachment refs', async () => {
    const { readFileSync } = await import('node:fs')
    const source = readFileSync(new URL('../components/session/detail/items/FailedSendBanner.vue', import.meta.url), 'utf8')
    const body = source.slice(source.indexOf('async function retry()'), source.indexOf('/** Put the message back'))
    const entry = { code: 'delivery_unconfirmed', requestId: 'original', text: 'message', switchToHybrid: true, attachments: [{ id: 'a', bucket: 'b' }] }
    const frames = [], removed = []
    const store = { getSession: () => session, applyCreationSendMode() {}, registerOutgoingSend() {},
        removeFailedSend(...args) { removed.push(args) } }
    const deps = { getEntry: () => entry, retryState: { value: { canRetry: true, text: entry.text } }, store,
        props: { sessionId: 's', projectId: 'src' }, generateUUID: () => 'new',
        snapshotAttachmentRefs: value => value.attachments, mediasToSdkFormat: () => ({ images: [], documents: [] }),
        sendWsMessage: frame => { frames.push(frame); return true }, toast: { error() {} }, t: key => key }
    await new Function(...Object.keys(deps), body + '; return retry()')(...Object.values(deps))
    assert.equal(frames[0].request_id, 'original')
    assert.equal(frames[0].switch_to_hybrid, true)
    assert.deepEqual(frames[0].attachments, entry.attachments)
    assert.deepEqual(removed, [['s', 'original', { preserveSnapshot: true }]])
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
    assert.deepEqual(confirm, [['a', 's']])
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
        '../project/ProjectTargetSelect.vue': stub, '../project/ProjectTrustFields.vue': stub,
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
        localState: { draftAliases: {}, failedSends: {} }, isEphemeralDiscarded: () => false,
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
