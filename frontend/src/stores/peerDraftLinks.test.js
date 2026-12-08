// Peer messages delivered to a draft (design 6.7b): the draft keeps a LIST of
// message ids, and each one is linked to the real session once it exists.
// The real store actions run on a plain state object, with `apiFetch` stubbed.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { addPeerMessageLink, removePeerMessageLink, restorePeerMessageIds } from '../utils/peerDraftLinks.js'
import { isLaunchedEphemeralRecord, serializeDraftSession } from '../utils/draftSessions.js'
import { moveSessionKeyed } from '../utils/sendAnchor.js'

const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
const action = name => {
    const start = source.indexOf(`        ${name}(`)
    assert.notEqual(start, -1, `missing action ${name}`)
    return source.slice(start, source.indexOf('        /**', start))
}

function fixture({ drafts = {} } = {}) {
    const posts = []
    const saved = new Map()
    const deps = {
        addPeerMessageLink, removePeerMessageLink, restorePeerMessageIds, moveSessionKeyed,
        apiFetch: async (url, options) => {
            posts.push({ url, body: JSON.parse(options.body) })
            return { ok: true }
        },
        // hydrateDraftSessions (its ephemeral leftover purge: ephemeralLeftovers.test.js)
        getAllDraftSessions: async () => drafts,
        isLaunchedEphemeralRecord,
        deleteDraftSessionFromDb: async () => {},
        deleteDraftMessage: async () => {},
        deleteAllDraftMediasForSession: async () => {},
        deleteDraftAttachmentsBySession: async () => {},
        sweepPendingRequestDrafts: async () => 0,
        useSettingsStore: () => ({ defaultProvider: 'claude_code', isClaudeHybridEnabled: false }),
        resolveProjectDefaultProvider: () => null,
        // bindDraftSession: its lazy router import, stubbed.
        importRouter: async () => ({ router: { currentRoute: { value: { params: {} } } } }),
    }
    const body = ['setDraftPeerMessage', 'releasePeerMessageLinks', '_tryLinkPeerDelivery', 'async bindDraftSession', 'async hydrateDraftSessions']
        .map(action).join('')
        .replace("await import('../router')", 'await importRouter()')
    const actions = new Function(...Object.keys(deps), `return { ${body} }`)(...Object.values(deps))
    const store = {
        sessions: {},
        processStates: {},
        projects: {},
        localState: {
            pendingPeerDeliveries: {}, pendingDraftBindings: {},
            optimisticMessages: {}, titleSuggestions: {}, draftAliases: {},
        },
        ...actions,
        _saveDraftToIndexedDB(id) { saved.set(id, JSON.parse(JSON.stringify(serializeDraftSession(this.sessions[id])))) },
        _pickAgentSettings: () => ({}),
        _resolveDraftAgentSettings: () => ({}),
        recomputeVisualItems() {},
        rebindDraftAttachments: async () => {},
        rekeyMruSession() {},
        deleteDraftSession(id) {
            delete this.localState.pendingPeerDeliveries[id]
            delete this.sessions[id]
        },
    }
    return { store, posts, saved }
}

const draft = id => ({ id, project_id: 'p', provider: 'claude_code', draft: true })

test('two messages on one draft are both linked once the session exists', async () => {
    const { store, posts, saved } = fixture()
    store.sessions.d = draft('d')
    store.setDraftPeerMessage('d', 1)
    store.setDraftPeerMessage('d', 2)
    // The second delivery does not overwrite the first one.
    assert.deepEqual(store.sessions.d.peerMessageIds, [1, 2])
    assert.deepEqual(store.localState.pendingPeerDeliveries.d, [1, 2])
    assert.deepEqual(saved.get('d').peerMessageIds, [1, 2])

    // Still a draft: nothing to link yet.
    store._tryLinkPeerDelivery(store.sessions.d)
    assert.equal(posts.length, 0)

    // The server row lands (same id: the provider kept the draft id).
    store.sessions.d.draft = false
    store._tryLinkPeerDelivery(store.sessions.d)
    assert.deepEqual(posts, [
        { url: '/api/peer-messages/1/link-session/', body: { session_id: 'd' } },
        { url: '/api/peer-messages/2/link-session/', body: { session_id: 'd' } },
    ])
    assert.equal('d' in store.localState.pendingPeerDeliveries, false)

    // Drained: a later update posts nothing more.
    store._tryLinkPeerDelivery(store.sessions.d)
    assert.equal(posts.length, 2)
})

test('the link moves with the bound draft', async () => {
    const { store, posts } = fixture()
    store.sessions.d = draft('d')
    store.setDraftPeerMessage('d', 1)
    store.setDraftPeerMessage('d', 2)
    // The provider minted another id, and its session is already in the store.
    store.sessions.c = { id: 'c', project_id: 'p', provider: 'codex', draft: false }
    await store.bindDraftSession('d', 'c')
    assert.deepEqual(posts, [
        { url: '/api/peer-messages/1/link-session/', body: { session_id: 'c' } },
        { url: '/api/peer-messages/2/link-session/', body: { session_id: 'c' } },
    ])
    assert.deepEqual(store.localState.pendingPeerDeliveries, {})
})

test('a reload re-arms the links of a draft, a legacy scalar included', async () => {
    const { store, posts } = fixture({
        drafts: {
            legacy: { projectId: 'p', provider: 'claude_code', draft: true, peerMessageId: 3 },
            list: { projectId: 'p', provider: 'claude_code', draft: true, peerMessageIds: [4, 5] },
            none: { projectId: 'p', provider: 'claude_code', draft: true },
        },
    })
    await store.hydrateDraftSessions()
    assert.deepEqual(store.sessions.legacy.peerMessageIds, [3])
    assert.deepEqual(store.sessions.list.peerMessageIds, [4, 5])
    assert.deepEqual(store.localState.pendingPeerDeliveries, { legacy: [3], list: [4, 5] })

    // A legacy draft that receives one more message keeps both.
    store.setDraftPeerMessage('legacy', 6)
    store.sessions.legacy.draft = false
    store._tryLinkPeerDelivery(store.sessions.legacy)
    assert.deepEqual(posts.map(post => post.url), [
        '/api/peer-messages/3/link-session/',
        '/api/peer-messages/6/link-session/',
    ])
})

test('a redelivery to another draft moves the link: the first draft never links it', () => {
    const { store, posts, saved } = fixture()
    store.sessions.a = draft('a')
    store.sessions.b = draft('b')
    store.setDraftPeerMessage('a', 1)
    store.setDraftPeerMessage('a', 2)
    // Message 1 is redelivered to draft b.
    store.setDraftPeerMessage('b', 1)
    assert.deepEqual(store.sessions.a.peerMessageIds, [2])
    assert.deepEqual(store.localState.pendingPeerDeliveries, { a: [2], b: [1] })
    assert.deepEqual(saved.get('a').peerMessageIds, [2])

    // Draft a is sent first: it links only what it still holds.
    store.sessions.a.draft = false
    store._tryLinkPeerDelivery(store.sessions.a)
    assert.deepEqual(posts.map(post => post.url), ['/api/peer-messages/2/link-session/'])
})

test('a redelivery to an existing session drops every draft link of that message', () => {
    const { store, posts, saved } = fixture()
    store.sessions.a = draft('a')
    store.setDraftPeerMessage('a', 1)
    store.releasePeerMessageLinks(1)
    assert.deepEqual(store.sessions.a.peerMessageIds, [])
    assert.deepEqual(store.localState.pendingPeerDeliveries, {})
    assert.deepEqual(saved.get('a').peerMessageIds, [])
    store.sessions.a.draft = false
    store._tryLinkPeerDelivery(store.sessions.a)
    assert.equal(posts.length, 0)
})

test('mid-turn bubbles alone move with the bound draft and recompute the real session', async () => {
    const { store } = fixture()
    const recomputed = []
    store.recomputeVisualItems = id => recomputed.push(id)
    const bubble = { line_num: -2001 }
    const anchor = { seq: 1, rowLineNum: -2001, requestId: 'r1', preservePosition: true }
    store.localState.midTurnMessages = { d: [bubble] }
    store.localState.sendAnchors = { d: anchor }
    store.sessions.d = draft('d')
    store.sessions.c = { id: 'c', project_id: 'p', provider: 'codex', draft: false }
    await store.bindDraftSession('d', 'c')
    assert.deepEqual(store.localState.midTurnMessages, { c: [bubble] })
    assert.deepEqual(store.localState.sendAnchors, { c: anchor })
    assert.deepEqual(recomputed, ['c'], 'no optimistic message: the bubbles alone recompute')
})

test('a bound draft without bubble or optimistic message does not recompute', async () => {
    const { store } = fixture()
    const recomputed = []
    store.recomputeVisualItems = id => recomputed.push(id)
    store.sessions.d = draft('d')
    store.sessions.c = { id: 'c', project_id: 'p', provider: 'codex', draft: false }
    await store.bindDraftSession('d', 'c')
    assert.deepEqual(recomputed, [])
})

test('a hydrated record is a normal draft, even without a draft flag or with an old ephemeral flag', async () => {
    const { store } = fixture({
        drafts: {
            noflag: { projectId: 'p', provider: 'claude_code' },
            // An unsent ephemeral draft stored before the removal stays a normal draft (D5).
            flagged: { projectId: 'p', provider: 'claude_code', draft: true, ephemeral: true },
        },
    })
    await store.hydrateDraftSessions()
    assert.equal(store.sessions.noflag.draft, true)
    assert.equal(store.sessions.flagged.draft, true)
    assert.equal('ephemeral' in store.sessions.flagged, false)
})
