// The creation payload of a draft: the real `applyDraftCreationSettings`
// store action runs on a plain state object.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
const action = name => {
    const start = source.indexOf(`        ${name}(`)
    assert.notEqual(start, -1, `missing action ${name}`)
    return source.slice(start, source.indexOf('        /**', start))
}

function fixture() {
    const actions = new Function(`return { ${action('applyDraftCreationSettings')} }`)()
    const store = {
        sessions: { draft: { id: 'draft', project_id: 'p', provider: 'codex', draft: true } },
        ...actions,
    }
    return { store }
}

test('a creation frame keeps the folder of a projectless draft', () => {
    const { store } = fixture()
    const folder = '/home/dev/.twicc/projectless/ab12cd'
    store.sessions.joined = { id: 'joined', project_id: 'projectless', provider: 'codex', draft: true, projectless_folder: folder }
    assert.equal(store.applyDraftCreationSettings({ session_id: 'joined' }).projectless_folder, folder)
    store.sessions.fresh = { id: 'fresh', project_id: 'projectless', provider: 'codex', draft: true, projectless_folder: null }
    assert.equal('projectless_folder' in store.applyDraftCreationSettings({ session_id: 'fresh' }), false)
    assert.equal('projectless_folder' in store.applyDraftCreationSettings({ session_id: 'draft' }), false)
})

test('a creation frame carries the layout and the title of the draft', () => {
    const { store } = fixture()
    Object.assign(store.sessions.draft, { provider: 'claude_code', title: 'Original title', layout: { panes: 2 } })
    const payload = store.applyDraftCreationSettings({ session_id: 'draft' })
    assert.equal(payload.title, 'Original title')
    assert.deepEqual(payload.layout, { panes: 2 })

    // No title leaves the payload without one.
    store.sessions.plain = { id: 'plain', project_id: 'p', provider: 'claude_code', draft: true }
    const plain = store.applyDraftCreationSettings({ session_id: 'plain' })
    assert.equal('title' in plain, false)
    assert.deepEqual(plain.layout, {})
})

test('a frame for a session that is not a draft stays unchanged', () => {
    const { store } = fixture()
    store.sessions.real = { id: 'real', project_id: 'p', provider: 'codex', draft: false, title: 'Title' }
    const payload = { session_id: 'real' }
    assert.equal(store.applyDraftCreationSettings(payload), payload)
    assert.deepEqual(payload, { session_id: 'real' })
})

test('a creation frame always carries the draft layout', () => {
    const { store } = fixture()
    Object.assign(store.sessions.draft, { layout: { panes: 3 } })
    const payload = store.applyDraftCreationSettings({ session_id: 'draft' })
    assert.deepEqual(payload.layout, { panes: 3 })

    store.sessions.plain = { id: 'plain', project_id: 'p', provider: 'codex', draft: true, layout: { panes: 1 } }
    const plain = store.applyDraftCreationSettings({ session_id: 'plain' })
    assert.deepEqual(plain.layout, { panes: 1 })
})
