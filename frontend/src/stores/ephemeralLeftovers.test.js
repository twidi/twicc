// Browser leftovers of the removed ephemeral sessions (spec 2026-12-07 D5): the
// first load purges the launched entries and every record keyed by them, keeps
// an unsent ephemeral draft as a normal draft, and keeps its failed send.
// data.js cannot be imported by Node: the real actions are sliced out of the
// source and run on a plain state object, over stubbed IndexedDB functions.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { i18n } from '../i18n/index.js'
import { PROCESS_STATE, SYNTHETIC_ITEM } from '../constants.js'
import { retainsAsyncQuestionSend } from '../utils/asyncQuestions.js'
import { isLaunchedEphemeralRecord, serializeDraftSession } from '../utils/draftSessions.js'
import { restorePeerMessageIds } from '../utils/peerDraftLinks.js'

const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
const action = name => {
    const start = source.indexOf(`        ${name}(`)
    assert.notEqual(start, -1, `missing action ${name}`)
    const end = source.indexOf('\n        /**', start)
    assert.ok(end > start, `missing action boundary ${name}`)
    return source.slice(start, end)
}
const ACTIONS = ['async hydrateDraftSessions', 'async hydrateInflightSends', 'async cleanupOrphanDraftSessions',
    '_applySendFailure', '_saveDraftToIndexedDB', 'applyDraftCreationSettings']

// One asynchronous hop: a deletion that is not awaited is still pending after it.
const later = () => new Promise(resolve => setImmediate(resolve))

/**
 * Stubbed IndexedDB stores (maps) and the store under test.
 * Every delete function records its argument and resolves one hop later.
 * ``failures`` maps a call name to the ids whose next deletion rejects (once).
 */
function fixture({ drafts = {}, messages = {}, medias = [], attachments = [], pendingDrafts = [], inflight = {}, failures = {} } = {}) {
    const db = {
        draftSessions: new Map(Object.entries(drafts)),
        draftMessages: new Map(Object.entries(messages)),
        draftMedias: [...medias],
        draftAttachments: [...attachments],
        pendingRequestDrafts: [...pendingDrafts],
        inflightSends: new Map(Object.entries(inflight)),
    }
    const calls = { deleteDraftSession: [], deleteDraftMessage: [], deleteAllDraftMediasForSession: [],
        deleteDraftAttachmentsBySession: [], sweepPendingRequestDrafts: [], deleteInflightSend: [],
        savedDrafts: [], savedInflight: [], fetches: [], releases: [], forgets: [] }
    const failOnce = (name, id) => {
        if (!failures[name]?.has(id)) return
        failures[name].delete(id)
        throw new Error(`${name} failed for ${id}`)
    }
    const deps = {
        i18n, PROCESS_STATE, SYNTHETIC_ITEM, retainsAsyncQuestionSend, isLaunchedEphemeralRecord,
        serializeDraftSession, restorePeerMessageIds,
        INFLIGHT_SEND_TTL_MS: 7 * 86400000,
        // The module-level in-memory registry of data.js.
        inflightSends: new Map(),
        useSettingsStore: () => ({ defaultProvider: 'claude_code' }),
        resolveProjectDefaultProvider: () => null,
        getAllDraftSessions: async () => Object.fromEntries(db.draftSessions),
        deleteDraftSessionFromDb: async id => {
            calls.deleteDraftSession.push(id)
            await later()
            failOnce('deleteDraftSession', id)
            db.draftSessions.delete(id)
        },
        deleteDraftMessage: async id => {
            calls.deleteDraftMessage.push(id)
            await later()
            failOnce('deleteDraftMessage', id)
            db.draftMessages.delete(id)
        },
        deleteAllDraftMediasForSession: async id => {
            calls.deleteAllDraftMediasForSession.push(id)
            await later()
            db.draftMedias = db.draftMedias.filter(media => media.sessionId !== id)
        },
        deleteDraftAttachmentsBySession: async id => {
            calls.deleteDraftAttachmentsBySession.push(id)
            await later()
            db.draftAttachments = db.draftAttachments.filter(record => record.sessionId !== id)
        },
        sweepPendingRequestDrafts: async (liveKeys, savedBefore, sessionId) => {
            calls.sweepPendingRequestDrafts.push([liveKeys.size, savedBefore, sessionId])
            await later()
            db.pendingRequestDrafts = db.pendingRequestDrafts.filter(record => record.sessionId !== sessionId)
        },
        saveDraftSession: async (id, record) => { calls.savedDrafts.push([id, record]) },
        getAllInflightSends: async () => Object.fromEntries(db.inflightSends),
        deleteInflightSend: async id => {
            calls.deleteInflightSend.push(id)
            db.inflightSends.delete(id)
        },
        saveInflightSend: async (id, record) => {
            calls.savedInflight.push([id, record])
            db.inflightSends.set(id, record)
        },
        updateInflightSend: async () => {},
        apiFetch: async (url, options) => {
            calls.fetches.push([url, options?.method])
            return { ok: false }
        },
    }
    const actions = new Function(...Object.keys(deps), `return { ${ACTIONS.map(action).join('\n')} }`)(...Object.values(deps))
    const store = {
        sessions: {},
        projects: {},
        processStates: {},
        localState: { draftAliases: {}, failedSends: {}, optimisticMessages: {}, sendAnchors: {}, pendingPeerDeliveries: {} },
        ...actions,
        _pickAgentSettings: () => ({}),
        _resolveDraftAgentSettings: () => ({}),
        _materializeFailedSendItem: failedSend => ({ line_num: -3000, text: failedSend.text }),
        _removeMidTurnMessage() {},
        _followSendAnchor() {},
        releaseAsyncQuestionSendLock() {},
        lockAsyncQuestionSend() {},
        recomputeVisualItems() {},
        auditAllLoadedInflightSends() {},
        // A purge forgets the staged attachments: a release would reach the server.
        releaseAttachments: async refs => { calls.releases.push(refs) },
        releaseComposerAttachments: async id => { calls.releases.push(id) },
        forgetAttachments: async id => { calls.forgets.push(id) },
        clearAttachmentsForSession: async id => { await deps.deleteAllDraftMediasForSession(id) },
    }
    return { store, db, calls }
}

// A launched entry as the removed feature stored it: rekeyed to its canonical id,
// with the id of the draft it was launched from.
const LAUNCHED = {
    projectId: 'p', provider: 'claude_code', draft: false, ephemeral: true, ephemeralPhase: 'done',
    ephemeralDraftId: 'launched-draft', ephemeralPrompt: { text: 'Private prompt' }, ephemeralResult: { text: 'Private answer' },
    selected_model: null,
}
// An unsent ephemeral draft: typed, never launched (or recovered after a failed launch).
const UNSENT = { projectId: 'p', provider: 'claude_code', draft: true, ephemeral: true, title: 'Kept', selected_model: null }
const recent = () => Date.now() - 1000

test('the launched-entry rule reads only the raw stored fields', () => {
    assert.equal(isLaunchedEphemeralRecord({ ephemeral: true, draft: false }), true)
    assert.equal(isLaunchedEphemeralRecord({ ephemeral: true, draft: true, ephemeralPhase: 'running' }), true)
    assert.equal(isLaunchedEphemeralRecord({ draft: true, ephemeralPhase: 'lost' }), true)
    assert.equal(isLaunchedEphemeralRecord({ ephemeral: true, draft: true }), false)
    assert.equal(isLaunchedEphemeralRecord({ ephemeral: true }), false, 'a record without a draft flag is a draft')
    assert.equal(isLaunchedEphemeralRecord({ draft: false }), false)
    assert.equal(isLaunchedEphemeralRecord({ projectId: 'p' }), false)
    assert.equal(isLaunchedEphemeralRecord(null), false)
})

test('a launched entry and all its keyed records are purged at hydration', async () => {
    const ids = ['launched', 'launched-draft']
    const { store, db, calls } = fixture({
        drafts: { launched: LAUNCHED },
        messages: { launched: { message: 'Private prompt' }, 'launched-draft': { message: 'Private prompt' } },
        medias: ids.map(id => ({ id: `media-${id}`, sessionId: id })),
        attachments: ids.map(id => ({ id: `attachment-${id}`, sessionId: id, bucket: id })),
        pendingDrafts: ids.map(id => ({ sessionId: id, requestId: 'r', savedAt: 1 })),
    })
    await store.hydrateDraftSessions()

    // The entry is classified before the draft normalization: it never reaches the store.
    assert.equal('launched' in store.sessions, false)
    assert.equal('launched-draft' in store.sessions, false)
    for (const name of ['deleteDraftMessage', 'deleteAllDraftMediasForSession', 'deleteDraftAttachmentsBySession']) {
        assert.deepEqual([...calls[name]].sort(), ids, name)
    }
    // Only the launched entry has a draft-session record: the launch draft id holds none.
    assert.deepEqual(calls.deleteDraftSession, ['launched'])
    assert.deepEqual(calls.sweepPendingRequestDrafts.map(([live, before, id]) => [live, before, id]).sort(),
        [[0, Infinity, 'launched'], [0, Infinity, 'launched-draft']])
    // Every deletion completed before hydrateDraftSessions returned.
    assert.equal(db.draftSessions.size, 0)
    assert.equal(db.draftMessages.size, 0)
    assert.deepEqual(db.draftMedias, [])
    assert.deepEqual(db.draftAttachments, [])
    assert.deepEqual(db.pendingRequestDrafts, [])
    // Staged attachments are forgotten, never released.
    assert.deepEqual(calls.releases, [])
    assert.deepEqual(calls.fetches, [])
    assert.deepEqual([...store._purgedLaunchedIds].sort(), ids)
})

test('a stored draft with a hybrid flag hydrates as a normal draft without the flag', async () => {
    // Spec 2026-12-08 D4 (browser side): a record saved before the hybrid removal keeps `hybrid: true`.
    const stored = { projectId: 'p', provider: 'claude_code', draft: true, hybrid: true, title: 'Old draft', selected_model: null }
    const { store, calls } = fixture({ drafts: { old: stored } })
    await store.hydrateDraftSessions()
    const draft = store.sessions.old
    assert.ok(draft, 'the draft is kept')
    assert.equal(draft.draft, true)
    assert.equal(draft.title, 'Old draft')
    assert.equal('hybrid' in draft, false)
    assert.deepEqual(calls.deleteDraftSession, [])
})

test('an entry with only a phase or only draft: false is a launched entry too', async () => {
    const { store, calls } = fixture({
        drafts: {
            phased: { projectId: 'p', provider: 'codex', draft: true, ephemeralPhase: 'running', ephemeralDraftId: 'phased-draft' },
            unbound: { projectId: 'p', provider: 'codex', draft: false, ephemeral: true },
        },
    })
    await store.hydrateDraftSessions()
    assert.deepEqual(store.sessions, {})
    assert.deepEqual([...calls.deleteDraftSession].sort(), ['phased', 'unbound'])
    assert.deepEqual([...calls.deleteDraftMessage].sort(), ['phased', 'phased-draft', 'unbound'])
})

test('a failed content deletion keeps the launched entry for the next load', async () => {
    const failures = { deleteDraftMessage: new Set(['launched-draft']) }
    const { store, db, calls } = fixture({
        drafts: { launched: LAUNCHED },
        messages: { launched: { message: 'Private prompt' }, 'launched-draft': { message: 'Private prompt' } },
        failures,
    })
    const warnings = []
    const warn = console.warn
    console.warn = (...args) => warnings.push(args)
    try {
        await store.hydrateDraftSessions()
    } finally {
        console.warn = warn
    }

    // The draft-session record stays: it is the only record a load classifies.
    assert.deepEqual(calls.deleteDraftSession, [])
    assert.ok(db.draftSessions.has('launched'))
    assert.ok(db.draftMessages.has('launched-draft'))
    assert.equal('launched' in store.sessions, false)
    assert.equal(warnings.length, 1)
    assert.match(String(warnings[0][1]), /deleteDraftMessage failed for launched-draft/)

    // The next load finds the entry again and finishes the purge.
    await store.hydrateDraftSessions()
    assert.deepEqual(calls.deleteDraftSession, ['launched'])
    assert.equal(db.draftSessions.size, 0)
    assert.equal(db.draftMessages.size, 0)
    assert.deepEqual([...store._purgedLaunchedIds].sort(), ['launched', 'launched-draft'])
})

test('a failed draft-session deletion keeps the launched entry for the next load', async () => {
    const { store, db, calls } = fixture({
        drafts: { launched: LAUNCHED },
        messages: { launched: { message: 'Private prompt' } },
        failures: { deleteDraftSession: new Set(['launched']) },
    })
    const warn = console.warn
    console.warn = () => {}
    try {
        await store.hydrateDraftSessions()
    } finally {
        console.warn = warn
    }
    assert.ok(db.draftSessions.has('launched'))
    assert.equal(db.draftMessages.size, 0)

    await store.hydrateDraftSessions()
    assert.deepEqual(calls.deleteDraftSession, ['launched', 'launched'])
    assert.equal(db.draftSessions.size, 0)
})

test('an unsent ephemeral draft becomes a normal draft', async () => {
    const { store, db, calls } = fixture({
        drafts: { kept: UNSENT },
        messages: { kept: { message: 'Typed text, never sent' } },
    })
    await store.hydrateDraftSessions()
    assert.equal(store.sessions.kept.draft, true)
    assert.equal(store.sessions.kept.title, 'Kept')
    assert.equal('ephemeral' in store.sessions.kept, false)
    // Its text is intact: nothing of it was deleted.
    assert.deepEqual(db.draftMessages.get('kept'), { message: 'Typed text, never sent' })
    for (const name of ['deleteDraftSession', 'deleteDraftMessage', 'deleteAllDraftMediasForSession',
        'deleteDraftAttachmentsBySession', 'sweepPendingRequestDrafts']) {
        assert.deepEqual(calls[name], [], name)
    }
    // The next write of the draft drops the old flag.
    store._saveDraftToIndexedDB('kept')
    const [[id, record]] = calls.savedDrafts
    assert.equal(id, 'kept')
    assert.equal(record.draft, true)
    assert.equal('ephemeral' in record, false)
})

test('a draft that carries the launch id of a purged entry is never purged', async () => {
    const keptSend = { sessionId: 'launched-draft', text: 'Typed again', sentAt: recent(),
        failed: { code: 'send_failed', message: 'x' } }
    const { store, db, calls } = fixture({
        drafts: { launched: LAUNCHED, 'launched-draft': UNSENT },
        messages: { 'launched-draft': { message: 'Typed again' } },
        inflight: { keptSend },
    })
    await store.hydrateDraftSessions()
    assert.equal(store.sessions['launched-draft'].draft, true)
    assert.deepEqual(calls.deleteDraftSession, ['launched'])
    assert.deepEqual(calls.deleteDraftMessage, ['launched'])
    assert.deepEqual(calls.deleteAllDraftMediasForSession, ['launched'])
    assert.deepEqual(calls.deleteDraftAttachmentsBySession, ['launched'])
    assert.deepEqual(calls.sweepPendingRequestDrafts.map(([, , id]) => id), ['launched'])
    assert.deepEqual(db.draftMessages.get('launched-draft'), { message: 'Typed again' })

    // Its in-flight record is not a purged entry's: it survives with its bubble.
    await store.hydrateInflightSends()
    assert.deepEqual(calls.deleteInflightSend, [])
    assert.ok(db.inflightSends.has('keptSend'))
    assert.ok(store.localState.failedSends['launched-draft']?.keptSend)
})

test('a kept draft keeps its flagged failed send', async () => {
    const failed = { code: 'send_failed', message: 'Not delivered', messageKey: null }
    const record = { sessionId: 'kept', text: 'Failed prompt', ephemeral: true, sentAt: recent(), failed }
    const { store, db, calls } = fixture({ drafts: { kept: UNSENT }, inflight: { request: record } })
    await store.hydrateDraftSessions()
    await store.hydrateInflightSends()

    assert.deepEqual(calls.deleteInflightSend, [])
    assert.ok(db.inflightSends.has('request'))
    const bubble = store.localState.failedSends.kept?.request
    assert.ok(bubble, 'the failed bubble is restored')
    assert.equal(bubble.text, 'Failed prompt')
    assert.equal(bubble.code, 'send_failed')
    assert.equal(store._purgedLaunchedIds, null, 'the purged set lives for one load only')

    // Retry from the bubble: the creation frame of the draft carries no ephemeral flag.
    const payload = store.applyDraftCreationSettings({ type: 'send_message', session_id: 'kept', text: bubble.text, request_id: 'retry' })
    assert.equal('ephemeral' in payload, false)
    assert.equal('hybrid' in payload, false)
})

test('an in-flight record of a purged entry is deleted', async () => {
    const flagged = (sessionId, extra = {}) => ({ sessionId, text: 'Private prompt', ephemeral: true, sentAt: recent(), ...extra })
    const { store, db, calls } = fixture({
        drafts: { launched: LAUNCHED, kept: UNSENT },
        inflight: {
            byId: flagged('launched'),
            byDraftId: flagged('launched-draft', { failed: { code: 'send_failed', message: 'x' } }),
            keptSend: flagged('kept', { failed: { code: 'send_failed', message: 'x' } }),
        },
    })
    await store.hydrateDraftSessions()
    await store.hydrateInflightSends()
    assert.deepEqual([...calls.deleteInflightSend].sort(), ['byDraftId', 'byId'])
    assert.deepEqual([...db.inflightSends.keys()], ['keptSend'])
    assert.equal('launched' in store.localState.failedSends, false)
    assert.equal('launched-draft' in store.localState.failedSends, false)
    assert.ok(store.localState.failedSends.kept.keptSend)
})

test('in-flight hydration without a draft hydration first keeps every record', async () => {
    const record = { sessionId: 's', text: 'Text', ephemeral: true, sentAt: recent(), failed: { code: 'send_failed', message: 'x' } }
    const { store, calls } = fixture({ inflight: { request: record } })
    await store.hydrateInflightSends()
    assert.deepEqual(calls.deleteInflightSend, [])
    assert.ok(store.localState.failedSends.s.request)
})

test('cleanupOrphanDraftSessions no longer skips ephemeral drafts', async () => {
    const { store, calls } = fixture({ drafts: { kept: UNSENT } })
    await store.cleanupOrphanDraftSessions()
    assert.deepEqual(calls.fetches, [['/api/projects/p/sessions/kept/', 'HEAD']])
})
