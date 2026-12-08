import test from 'node:test'
import assert from 'node:assert/strict'
import { serializeDraftSession } from './draftSessions.js'

const draft = () => ({
    id: 'draft', project_id: 'p', provider: 'claude_code', draft: true,
    title: 'Original title', layout: { panes: 2 }, peerMessageIds: [4, 5],
    selected_model: 'model', permission_mode: 'plan', effort: 'high', thinking_enabled: true,
    claude_in_chrome: false, fast_mode: true, context_max: '1m',
})

test('the writer field list survives JSON', () => {
    const stored = JSON.parse(JSON.stringify(serializeDraftSession(draft())))
    assert.equal(stored.draft, true)
    assert.equal(stored.projectId, 'p')
    assert.equal(stored.title, 'Original title')
    assert.equal(stored.provider, 'claude_code')
    assert.equal('hybrid' in stored, false)
    assert.deepEqual(stored.layout, { panes: 2 })
    assert.deepEqual(stored.peerMessageIds, [4, 5])
    assert.equal(stored.selected_model, 'model')
    assert.equal(stored.permission_mode, 'plan')
    assert.equal(stored.effort, 'high')
    assert.equal(stored.thinking_enabled, true)
    assert.equal(stored.claude_in_chrome, false)
    assert.equal(stored.fast_mode, true)
    assert.equal(stored.context_max, '1m')
})

test('the writer stores null for an agent setting the draft does not have', () => {
    const { selected_model: _model, context_max: _context, ...session } = draft()
    const stored = serializeDraftSession(session)
    assert.equal(stored.selected_model, null)
    assert.equal(stored.context_max, null)
})

test('the writer field list includes the peer message links', () => {
    const session = draft()
    const stored = JSON.parse(JSON.stringify(serializeDraftSession(session)))
    assert.deepEqual(stored.peerMessageIds, [4, 5])
    // The legacy scalar is no longer written: the list replaces it.
    assert.equal('peerMessageId' in stored, false)
})

test('a serialized record is always a draft and never carries an ephemeral field', () => {
    // A draft stored before the removal can still hold the old fields: the next write drops them.
    const session = { ...draft(), ephemeral: true, ephemeralPhase: 'running', ephemeralPrompt: { text: 'x' } }
    const stored = JSON.parse(JSON.stringify(serializeDraftSession(session)))
    assert.equal(stored.draft, true)
    assert.deepEqual(Object.keys(stored).filter(key => key.startsWith('ephemeral')), [])

    const { draft: _flag, ...withoutFlag } = draft()
    assert.equal(serializeDraftSession(withoutFlag).draft, true)
})

test('the writer never stores a hybrid flag', () => {
    // A draft hydrated before the hybrid removal can hold the flag in memory: the next write drops it.
    const stored = JSON.parse(JSON.stringify(serializeDraftSession({ ...draft(), hybrid: true })))
    assert.equal('hybrid' in stored, false)
})
