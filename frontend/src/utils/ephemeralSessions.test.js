import test from 'node:test'
import assert from 'node:assert/strict'
import { createEphemeralActions, createSendFailureActions, ephemeralFields, serializeDraftSession, isLaunchedEphemeral, summarizeEphemeralAttachments } from './ephemeralSessions.js'
import { ephemeralPromptText } from '../providers/ephemeralContent.js'

function fixture(overrides = {}) {
    const saved = new Map(), controls = new Map(), stopped = []
    const store = {
        sessions: { draft: { id: 'draft', project_id: 'p', provider: 'codex', draft: true, ephemeral: true } },
        processStates: {}, sessionItems: {},
        localState: { ephemeralControls: {}, draftAliases: {}, optimisticMessages: {}, failedSends: {} },
        _saveDraftToIndexedDB(id) { saved.set(id, ephemeralFields(this.sessions[id])) },
        recomputeVisualItems() {}, rekeyMruSession() {}, removeMruSession() {},
        _rekeyEphemeralInflight() {}, _clearEphemeralInflight() {},
        ...createEphemeralActions({
            uuid: () => "retry-draft",
            saveControl: async (id, value) => controls.set(id, value),
            deleteControl: async id => controls.delete(id),
            deleteSession: async id => saved.delete(id),
            clearContent: async () => {},
            stop: async id => stopped.push(id),
            navigate: async () => {},
            buildPrompt: (session, prompt) => ({ prompt }),
            collectAttachmentRefs: async () => [],
            releaseAttachmentRefs: async () => {},
            ...overrides,
        }),
    }
    return { store, saved, controls, stopped }
}

test('unsent mode stays a draft in serialized state', () => {
    const { store } = fixture()
    assert.equal(isLaunchedEphemeral(store.sessions.draft), false)
    assert.equal(ephemeralFields(store.sessions.draft).draft, true)
})

test('promotion, binding and result retain prompt and ignore late result after discard', async () => {
    const { store, saved } = fixture()
    store.promoteEphemeralSession('draft', { text: 'hello', medias: [{ name: 'a.png', mimeType: 'image/png', type: 'image', data: 'secret' }] })
    assert.equal(store.sessions.draft.ephemeralPrompt.attachments[0].data, undefined)
    await store.bindEphemeralSession('draft', 'canonical')
    assert.equal(store.sessions.draft, undefined)
    assert.equal(saved.get('canonical').draft, false)
    store.receiveEphemeralResult({ session_id: 'canonical', status: 'done', text: 'answer' })
    assert.equal(store.sessions.canonical.ephemeralResult.text, 'answer')
    await store.discardEphemeralSession('canonical')
    store.receiveEphemeralResult({ session_id: 'canonical', status: 'done', text: 'late' })
    assert.equal(store.sessions.canonical, undefined)
    assert.equal(store.isEphemeralSessionId('canonical'), true)
})

test('discard before bind stops canonical without resurrecting content', async () => {
    const { store, stopped } = fixture()
    store.promoteEphemeralSession('draft', { text: 'hello' })
    await store.discardEphemeralSession('draft')
    await store.bindEphemeralSession('draft', 'canonical')
    assert.deepEqual(stopped, ['canonical'])
    assert.deepEqual(store.sessions, {})
})

test('pending admissions survive snapshot and failure settles replacement socket', async () => {
    const { store } = fixture()
    store.promoteEphemeralSession('draft', { text: 'hello' })
    await store.reconcileEphemeralProcesses([], [{ draft_session_id: 'draft' }])
    assert.equal(store.sessions.draft.ephemeralPhase, 'running')
    store.failEphemeralAdmission({ draft_session_id: 'draft', error: 'could not start' })
    assert.equal(store.sessions.draft.ephemeralPhase, 'error')
})

test('snapshot binds before marking loss; received answers survive empty snapshots', async () => {
    const { store } = fixture()
    store.promoteEphemeralSession('draft', { text: 'hello' })
    await store.reconcileEphemeralProcesses([{ session_id: 'canonical', extra: { ephemeral: true, ephemeral_draft_id: 'draft' } }], [])
    assert.equal(store.sessions.canonical.ephemeralPhase, 'running')
    store.receiveEphemeralResult({ session_id: 'canonical', status: 'done', text: 'answer' })
    await store.reconcileEphemeralProcesses([], [])
    assert.equal(store.sessions.canonical.ephemeralPhase, 'done')
})

test('preparation preserves draft when socket sends nothing and excludes layout', () => {
    const { store } = fixture()
    const payload = store.applyCreationSendMode({ session_id: 'draft', layout: { tabs: [] } })
    assert.equal(payload.ephemeral, true)
    assert.equal('layout' in payload, false)
    assert.equal(store.sessions.draft.draft, true)
})

test('Stop before binding survives serialization and resumes against canonical id', async () => {
    const { store, controls, stopped } = fixture()
    store.promoteEphemeralSession('draft', { text: 'hello' })
    await store.stopEphemeralSession('draft')
    assert.equal(stopped.length, 0)
    const reloaded = fixture()
    reloaded.store.sessions.draft = { id: 'draft', ...structuredClone(ephemeralFields(store.sessions.draft)) }
    reloaded.store.localState.ephemeralControls = Object.fromEntries(controls)
    await reloaded.store.reconcileEphemeralProcesses([{ session_id: 'canonical', extra: { ephemeral: true, ephemeral_draft_id: 'draft' } }])
    assert.deepEqual(reloaded.stopped, ['canonical'])
})

test('settled absence loses a running run and cleans its pending controls', async () => {
    const { store, controls } = fixture()
    store.promoteEphemeralSession('draft', { text: 'hello' })
    await store.stopEphemeralSession('draft')
    await store.reconcileEphemeralProcesses([], [])
    assert.equal(store.sessions.draft.ephemeralPhase, 'lost')
    assert.equal(controls.size, 0)
})

test('mode toggling leaves ordinary draft settings available', () => {
    const { store } = fixture()
    store.sessions.draft.hybrid = true
    store.setDraftEphemeral('draft', true)
    assert.equal(store.sessions.draft.hybrid, false)
    store.setDraftEphemeral('draft', false)
    assert.equal(store.sessions.draft.draft, true)
})


test('a projectless draft becomes ephemeral unless it joins a folder', () => {
    const { store } = fixture()
    // Case A: a new projectless draft runs in a new temporary folder.
    store.sessions.projectless = { id: 'projectless', project_id: 'projectless', provider: 'codex', draft: true, ephemeral: false, hybrid: true }
    store.setDraftEphemeral('projectless', true)
    assert.equal(store.sessions.projectless.ephemeral, true)
    assert.equal(store.sessions.projectless.hybrid, false)
    store.setDraftEphemeral('projectless', false)
    assert.equal(store.sessions.projectless.ephemeral, false)
    // A draft that joins an existing folder (plan implementation) never becomes ephemeral.
    store.sessions.joined = { id: 'joined', project_id: 'projectless', provider: 'codex', draft: true, ephemeral: false, projectless_folder: '/home/dev/.twicc/projectless/ab12cd' }
    store.setDraftEphemeral('joined', true)
    assert.equal(store.sessions.joined.ephemeral, false)
    store.sessions.draft.ephemeral = false
    store.setDraftEphemeral('draft', true)
    assert.equal(store.sessions.draft.ephemeral, true)
})

test('an ephemeral projectless draft sends ephemeral and no folder', () => {
    const { store } = fixture()
    store.sessions.projectless = { id: 'projectless', project_id: 'projectless', provider: 'codex', draft: true, ephemeral: false, layout: { panes: 1 } }
    store.setDraftEphemeral('projectless', true)
    const payload = store.applyCreationSendMode({ session_id: 'projectless' })
    assert.equal(payload.ephemeral, true)
    assert.equal('projectless_folder' in payload, false)
    assert.equal('layout' in payload, false)
})

test('a creation frame keeps the folder of a projectless draft', () => {
    const { store } = fixture()
    const folder = '/home/dev/.twicc/projectless/ab12cd'
    store.sessions.joined = { id: 'joined', project_id: 'projectless', provider: 'codex', draft: true, ephemeral: false, projectless_folder: folder }
    assert.equal(store.applyCreationSendMode({ session_id: 'joined' }).projectless_folder, folder)
    store.sessions.fresh = { id: 'fresh', project_id: 'projectless', provider: 'codex', draft: true, ephemeral: false, projectless_folder: null }
    assert.equal('projectless_folder' in store.applyCreationSendMode({ session_id: 'fresh' }), false)
    assert.equal('projectless_folder' in store.applyCreationSendMode({ session_id: 'draft' }), false)
})

test('failure recovery creates a fresh ephemeral draft and leaves sent ids readonly', () => {
    const { store } = fixture()
    store.sessions.draft.title = 'Original title'
    store.sessions.draft.selected_model = 'model'
    store.promoteEphemeralSession('draft', { text: 'hello' })
    const id = store.recoverEphemeralDraft('draft')
    assert.equal(id, 'retry-draft')
    assert.equal(store.sessions.draft, undefined)
    assert.equal(store.sessions[id].ephemeral, true)
    assert.equal(store.sessions[id].draft, true)
    assert.equal(store.sessions[id].ephemeralPhase, undefined)
    assert.equal(store.sessions[id].selected_model, 'model')
    assert.equal(store.sessions[id].title, 'Original title')
    const payload = store.applyCreationSendMode({ session_id: id })
    assert.equal(payload.ephemeral, true)
})

test('production writer field list survives JSON and restores explicit launch state', () => {
    const { store } = fixture()
    assert.equal(serializeDraftSession(store.sessions.draft).draft, true)
    store.promoteEphemeralSession('draft', { text: 'prompt' })
    store.receiveEphemeralResult({ session_id: 'draft', status: 'done', text: 'answer', cost_usd: 0.1 })
    const stored = JSON.parse(JSON.stringify(serializeDraftSession(store.sessions.draft)))
    const restored = ephemeralFields(stored)
    assert.equal(restored.draft, false)
    assert.deepEqual(restored.ephemeralPrompt, { text: 'prompt', attachments: [] })
    assert.equal(restored.ephemeralResult.text, 'answer')
    assert.equal(restored.ephemeralResult.cost_usd, 0.1)
    assert.equal(stored.projectId, 'p')
    assert.equal(stored.provider, 'codex')
    assert.equal(ephemeralFields({}).draft, true)
})


test('the writer field list includes the peer message links', () => {
    const { store } = fixture()
    store.sessions.draft.peerMessageIds = [4, 5]
    const stored = JSON.parse(JSON.stringify(serializeDraftSession(store.sessions.draft)))
    assert.deepEqual(stored.peerMessageIds, [4, 5])
    // The legacy scalar is no longer written: the list replaces it.
    assert.equal('peerMessageId' in stored, false)
})

test('Stop retries on STARTING after an early binding before registration', async () => {
    const { store, stopped } = fixture()
    store.promoteEphemeralSession('draft', { text: 'hello' })
    await store.discardEphemeralSession('draft')
    await store.bindEphemeralSession('draft', 'canonical')
    // process_state uses this same production action after agent registration.
    await store.bindEphemeralSession('draft', 'canonical')
    assert.deepEqual(stopped, ['canonical', 'canonical'])
    assert.equal(store.localState.ephemeralControls.draft.discard, true)
    store.clearEphemeralControl('canonical')
    assert.deepEqual(store.localState.ephemeralControls, {})
})


test('bound Discard removes content before deferred Stop and drops a late failed-send snapshot', async () => {
    let releaseStop
    const stopWait = new Promise(resolve => { releaseStop = resolve })
    const { store } = fixture({ stop: () => stopWait })
    const inflight = new Map(), disk = new Map()
    Object.assign(store, createSendFailureActions(inflight))
    store._dropInflightSend = id => { inflight.delete(id); disk.delete(id) }
    store._applySendFailure = () => assert.fail('Discard cannot recover a draft')
    store.promoteEphemeralSession('draft', { text: 'private' })
    await store.bindEphemeralSession('draft', 'canonical')
    const discarded = store.discardEphemeralSession('canonical')
    assert.equal(store.sessions.canonical, undefined)
    // An already-consumed or hydrated snapshot may arrive under the canonical id.
    const snapshot = { sessionId: 'canonical', ephemeral: true, text: 'private' }
    inflight.set('late', snapshot)
    disk.set('late', snapshot)
    assert.equal(store.failInflightSend('late', { message: 'late rejection' }), true)
    assert.equal(disk.size, 0)
    assert.equal(inflight.size, 0)
    assert.equal(store.sessions['retry-draft'], undefined)
    releaseStop()
    await discarded
})

test('reload purges both ids after a crash following Discard tombstone persistence', async () => {
    const content = new Map([['draft', 'draft media'], ['canonical', 'prompt and media']])
    const { store } = fixture({ clearContent: async id => content.delete(id) })
    store.localState.ephemeralControls.draft = { draftId: 'draft', canonicalId: 'canonical', discard: true }
    store.sessions.canonical = { id: 'canonical', ephemeral: true, ephemeralDraftId: 'draft', draft: false }
    assert.equal(store.isEphemeralDiscarded('draft'), true)
    assert.equal(store.isEphemeralDiscarded('canonical'), true)
    await store.purgeEphemeralContent(['draft', 'canonical'])
    assert.equal(content.size, 0)
    assert.equal(store.sessions.canonical, undefined)
    assert.equal(store.localState.ephemeralControls.draft.discard, true)
})

test('a pre-binding Discard does not consume an unrelated normal send failure', () => {
    const { store } = fixture()
    const inflight = new Map([['normal-request', { sessionId: 'normal', text: 'normal prompt' }]])
    Object.assign(store, createSendFailureActions(inflight))
    store.localState.ephemeralControls.draft = { draftId: 'draft', discard: true }
    store.sessions.normal = { id: 'normal', draft: false }
    let applied = false
    store._dropInflightSend = () => assert.fail('Unrelated snapshot must not be discarded')
    store._applySendFailure = (id, entry) => { applied = id === 'normal-request' && entry.sessionId === 'normal' }
    assert.equal(store.isEphemeralDiscarded('normal'), false)
    assert.equal(store.isEphemeralDiscarded('unrelated-ephemeral'), false)
    assert.equal(store.failInflightSend('normal-request', { message: 'rejected' }), true)
    assert.equal(applied, true)
})


test('Discard collects attachment refs before any snapshot or map removal, then releases them', async () => {
    const order = []
    const { store } = fixture({
        collectAttachmentRefs: ids => {
            order.push(['collect', ids, !!store.sessions.canonical, store.cleared.length])
            return Promise.resolve([{ bucket: 'draft', id: 'a' }])
        },
        releaseAttachmentRefs: async refs => order.push(['release', refs]),
        clearContent: async id => order.push(['clear', id]),
    })
    store.cleared = []
    store._clearEphemeralInflight = id => store.cleared.push(id)
    store.promoteEphemeralSession('draft', { text: 'hello' })
    await store.bindEphemeralSession('draft', 'canonical')
    await store.discardEphemeralSession('canonical')
    assert.deepEqual(order[0], ['collect', ['canonical', 'draft'], true, 0])
    assert.deepEqual(order[1], ['release', [{ bucket: 'draft', id: 'a' }]])
    assert.deepEqual(order.slice(2).map(entry => entry[0]), ['clear', 'clear'])
})

test('a default purge neither collects nor releases attachment refs', async () => {
    const calls = []
    const { store } = fixture({
        collectAttachmentRefs: () => { calls.push('collect'); return Promise.resolve([]) },
        releaseAttachmentRefs: async () => calls.push('release'),
    })
    await store.purgeEphemeralContent(['draft'])
    assert.deepEqual(calls, [])
    assert.equal(store.sessions.draft, undefined)
})

test('binding and recovery leave attachment records to their own rebind, then rekey the old draft', async () => {
    const order = []
    let finishRebind
    const { store } = fixture({
        rekeySession: async (oldId, newId) => order.push(['rekey', oldId, newId]),
    })
    const record = { id: 'a', sessionId: 'draft', bucket: 'draft', position: 0 }
    store.localState.attachmentRecords = { draft: { a: record } }
    store.localState.attachmentRuntime = { draft: 'not a session map' }
    store.rebindDraftAttachments = (oldId, newId) => {
        order.push(['rebind', oldId, newId])
        return new Promise(resolve => { finishRebind = resolve })
    }
    store.promoteEphemeralSession('draft', { text: 'hello' })
    await store.bindEphemeralSession('draft', 'canonical')
    // The generic per-session map move never touches attachment state.
    assert.deepEqual(store.localState.attachmentRecords, { draft: { a: record } })
    assert.equal(store.localState.attachmentRuntime.draft, 'not a session map')
    assert.deepEqual(order, [['rebind', 'draft', 'canonical']])
    finishRebind()
    await new Promise(resolve => setImmediate(resolve))
    assert.deepEqual(order, [['rebind', 'draft', 'canonical'], ['rekey', 'draft', 'canonical']])

    order.length = 0
    store.localState.attachmentRecords = { canonical: { a: record } }
    const recovered = store.recoverEphemeralDraft('canonical')
    assert.deepEqual(store.localState.attachmentRecords, { canonical: { a: record } })
    assert.deepEqual(order, [['rebind', 'canonical', recovered]])
    finishRebind()
    await new Promise(resolve => setImmediate(resolve))
    assert.deepEqual(order.at(-1), ['rekey', 'canonical', recovered])
})

test('ephemeral summaries read the attachment metadata: name, MIME type and display kind, no bytes', () => {
    const records = [
        { id: 'a', sessionId: 'draft', bucket: 'draft', position: 0, name: 'chart.png', size: 9, mimeType: 'image/png', kind: 'image' },
        { id: 'b', sessionId: 'draft', bucket: 'draft', position: 1, name: 'spec.pdf', size: 9, mimeType: 'application/pdf', kind: 'PDF' },
        { id: 'c', sessionId: 'draft', bucket: 'draft', position: 2, name: 'notes.md', size: 9, mimeType: '', kind: 'text' },
        { id: 'd', sessionId: 'draft', bucket: 'draft', position: 3, name: 'clip.mov', size: 9, mimeType: 'video/quicktime', kind: 'video' },
        { id: 'e', sessionId: 'draft', bucket: 'draft', position: 4, name: 'song.mp3', size: 9, mimeType: 'audio/mpeg', kind: 'audio' },
        { id: 'f', sessionId: 'draft', bucket: 'draft', position: 5, name: 'x.zip', size: 9, mimeType: 'application/zip', kind: 'other', previewUrl: 'blob:secret' },
    ]
    assert.deepEqual(summarizeEphemeralAttachments(records), [
        { name: 'chart.png', media_type: 'image/png', kind: 'image' },
        { name: 'spec.pdf', media_type: 'application/pdf', kind: 'PDF' },
        { name: 'notes.md', media_type: '', kind: 'text' },
        { name: 'clip.mov', media_type: 'video/quicktime', kind: 'video' },
        { name: 'song.mp3', media_type: 'audio/mpeg', kind: 'audio' },
        { name: 'x.zip', media_type: 'application/zip', kind: 'other' },
    ])
    // Legacy medias (old snapshots) keep their summary.
    assert.deepEqual(summarizeEphemeralAttachments([
        { name: 'a.png', mimeType: 'image/png', type: 'image', data: 'secret' },
        { name: 'b.pdf', mimeType: 'application/pdf', type: 'pdf', data: 'secret' },
    ]), [
        { name: 'a.png', media_type: 'image/png', kind: 'image' },
        { name: 'b.pdf', media_type: 'application/pdf', kind: 'document' },
    ])
})

test('promotion summarizes the composer attachments of the send, else its legacy medias', () => {
    const { store } = fixture()
    store.promoteEphemeralSession('draft', {
        text: 'hello',
        attachments: [{ bucket: 'draft', id: 'a', name: 'clip.mov', size: 1, mimeType: 'video/quicktime', kind: 'video', previewUrl: 'blob:x' }],
        medias: [],
    })
    const prompt = store.sessions.draft.ephemeralPrompt
    assert.deepEqual(prompt.attachments, [{ name: 'clip.mov', media_type: 'video/quicktime', kind: 'video' }])
    assert.equal(JSON.stringify(prompt).includes('blob:'), false)
    assert.equal(ephemeralPromptText(prompt.text, prompt.attachments), 'hello\n\nAttachment: clip.mov (video/quicktime)')

    const legacy = fixture().store
    legacy.promoteEphemeralSession('draft', { text: '', medias: [{ name: 'a.png', mimeType: 'image/png', type: 'image', data: 'secret' }] })
    assert.deepEqual(legacy.sessions.draft.ephemeralPrompt.attachments, [{ name: 'a.png', media_type: 'image/png', kind: 'image' }])
})


test('admission fallback stores a presentation key and preserves backend error text', () => {
    const fallback = fixture().store
    fallback.promoteEphemeralSession('draft', { text: 'hello' })
    fallback.failEphemeralAdmission({ draft_session_id: 'draft' })
    assert.equal(fallback.sessions.draft.ephemeralResult.error, null)
    assert.equal(fallback.sessions.draft.ephemeralResult.error_key, 'session.ephemeral.startFailed')
    assert.equal(serializeDraftSession(fallback.sessions.draft).ephemeralResult.error_key, 'session.ephemeral.startFailed')

    const external = fixture().store
    external.promoteEphemeralSession('draft', { text: 'hello' })
    external.failEphemeralAdmission({ draft_session_id: 'draft', error: 'Provider detail: unchanged' })
    assert.equal(external.sessions.draft.ephemeralResult.error, 'Provider detail: unchanged')
    assert.equal(Object.hasOwn(external.sessions.draft.ephemeralResult, 'error_key'), false)
})

test('nameless attachment fallback adds presentation metadata without changing the compatibility name', () => {
    const [missing, named] = summarizeEphemeralAttachments([{}, { name: 'Attachment' }])
    assert.equal(missing.name, 'Attachment')
    assert.equal(missing.name_key, 'session.messages.attachmentFile')
    assert.equal(named.name, 'Attachment')
    assert.equal(Object.hasOwn(named, 'name_key'), false)
})

// A late ack after a mid-turn orphan conversion (spec §A5): only the real line heals it.

/** A store whose `r` send became the failed bubble `code`, its in-flight entry consumed. */
function failedSendStore(code) {
    const { store } = fixture()
    const inflight = new Map(), deleted = []
    Object.assign(store, createSendFailureActions(inflight, { deleteInflight: async id => deleted.push(id) }))
    store.localState.failedSends.s = { r: { requestId: 'r', sessionId: 's', text: 'go', code } }
    store.removeFailedSend = (sessionId, requestId) => { delete store.localState.failedSends[sessionId][requestId] }
    return { store, inflight, deleted }
}

test('a late ack keeps a mid-turn message the agent did not take', () => {
    const { store, deleted } = failedSendStore('mid_turn_not_taken')
    store.confirmInflightSend('s', 'r')
    assert.ok(store.localState.failedSends.s.r, 'the failed bubble stays')
    assert.deepEqual(deleted, [], 'its stored snapshot stays: it survives a reload')
    store.markInflightSendAccepted('s', 'r')
    assert.ok(store.localState.failedSends.s.r, 'an async acceptance does not revive it either')
})

test('a late ack still removes any other failed send', () => {
    const { store, deleted } = failedSendStore('delivery_unconfirmed')
    store.confirmInflightSend('s', 'r')
    assert.equal(store.localState.failedSends.s.r, undefined)
    assert.deepEqual(deleted, ['r'])
})

test('an ack with a live in-flight entry confirms it even beside a not-taken failure', () => {
    const { store, inflight, deleted } = failedSendStore('mid_turn_not_taken')
    inflight.set('r', { sessionId: 's', text: 'go' })
    store.confirmInflightSend('s', 'r')
    assert.equal(inflight.has('r'), false)
    assert.deepEqual(deleted, ['r'])
})
