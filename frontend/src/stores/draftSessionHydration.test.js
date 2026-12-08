// Draft sessions restored from IndexedDB at load, and the periodic check of
// stored drafts against the backend.
// data.js cannot be imported by Node: the real actions are sliced out of the
// source and run on a plain state object, over stubbed IndexedDB functions.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { restorePeerMessageIds } from '../utils/peerDraftLinks.js'

const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
const action = name => {
    const start = source.indexOf(`        ${name}(`)
    assert.notEqual(start, -1, `missing action ${name}`)
    const end = source.indexOf('\n        /**', start)
    assert.ok(end > start, `missing action boundary ${name}`)
    return source.slice(start, end)
}
const ACTIONS = ['async hydrateDraftSessions', 'async cleanupOrphanDraftSessions']

function fixture({ drafts = {}, existing = new Set() } = {}) {
    const stored = new Map(Object.entries(drafts))
    const calls = { deleteDraftSession: [], fetches: [] }
    const deps = {
        restorePeerMessageIds,
        useSettingsStore: () => ({ defaultProvider: 'claude_code' }),
        resolveProjectDefaultProvider: () => null,
        getAllDraftSessions: async () => Object.fromEntries(stored),
        deleteDraftSessionFromDb: async id => {
            calls.deleteDraftSession.push(id)
            stored.delete(id)
        },
        apiFetch: async (url, options) => {
            calls.fetches.push([url, options?.method])
            return { ok: [...existing].some(id => url.endsWith(`/sessions/${id}/`)) }
        },
    }
    const actions = new Function(...Object.keys(deps), `return { ${ACTIONS.map(action).join('\n')} }`)(...Object.values(deps))
    const store = {
        sessions: {},
        projects: {},
        localState: { pendingPeerDeliveries: {} },
        ...actions,
        _pickAgentSettings: () => ({}),
        _resolveDraftAgentSettings: () => ({}),
        clearAttachmentsForSession: async () => {},
        forgetAttachments: async () => {},
    }
    return { store, stored, calls }
}

test('a hydrated draft keeps its known fields and drops any other stored field', async () => {
    const record = { projectId: 'p', provider: 'claude_code', draft: true, unknownField: true, title: 'Old draft', selected_model: null }
    const { store, calls } = fixture({ drafts: { old: record } })
    await store.hydrateDraftSessions()
    const draft = store.sessions.old
    assert.ok(draft, 'the draft is kept')
    assert.equal(draft.draft, true)
    assert.equal(draft.title, 'Old draft')
    assert.equal('unknownField' in draft, false)
    assert.deepEqual(calls.deleteDraftSession, [])
})

test('cleanupOrphanDraftSessions keeps a draft the backend does not know and drops one it knows', async () => {
    const draft = { projectId: 'p', provider: 'claude_code', draft: true, selected_model: null }
    const { store, stored, calls } = fixture({ drafts: { kept: draft, saved: draft }, existing: new Set(['saved']) })
    await store.hydrateDraftSessions()
    await store.cleanupOrphanDraftSessions()
    assert.deepEqual(calls.fetches, [['/api/projects/p/sessions/kept/', 'HEAD'], ['/api/projects/p/sessions/saved/', 'HEAD']])
    assert.deepEqual(calls.deleteDraftSession, ['saved'])
    assert.deepEqual([...stored.keys()], ['kept'])
    assert.equal(store.sessions.kept.draft, true)
    assert.equal('saved' in store.sessions, false)
})
