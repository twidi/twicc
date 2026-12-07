import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'

// Execute the production action, in the style of projectlessStore.test.js.
// The full store requires the browser.
const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')

/** One `name(…) { … },` member of the store, by bracket balance. */
function member(name) {
    const start = source.search(new RegExp(`\\n        ${name}[:(]`))
    assert.ok(start >= 0, `missing store member ${name}`)
    let depth = 0
    for (let i = start + 1; i < source.length; i++) {
        const char = source[i]
        if (char === '(' || char === '{' || char === '[') depth++
        else if (char === ')' || char === '}' || char === ']') depth--
        else if (char === ',' && depth === 0) return source.slice(start + 1, i + 1)
    }
    throw new Error(`unterminated store member ${name}`)
}

const { moveDraftToProject } = runInNewContext(`({ ${member('moveDraftToProject')} })`, {})

/** A store whose new-draft fields for any project are Claude Code in hybrid mode. */
function makeStore(session) {
    const saved = []
    return {
        saved,
        sessions: { d1: session },
        _resolveDraftFields: () => ({ provider: 'claude_code', hybrid: true, layout: {}, model: 'opus' }),
        _saveDraftToIndexedDB(id) { saved.push(id) },
        moveDraftToProject,
    }
}

test('a moved draft takes the new project fields and is saved', () => {
    const store = makeStore({ id: 'd1', draft: true, project_id: '-a', provider: 'codex', hybrid: false })
    store.moveDraftToProject('d1', '-b')
    assert.equal(store.sessions.d1.project_id, '-b')
    assert.equal(store.sessions.d1.provider, 'claude_code')
    assert.equal(store.sessions.d1.hybrid, true)
    assert.deepEqual(store.saved, ['d1'])
})

test('a moved ephemeral draft stays out of hybrid mode: the two modes exclude each other', () => {
    const store = makeStore({ id: 'd1', draft: true, project_id: '-a', ephemeral: true, hybrid: false })
    store.moveDraftToProject('d1', 'projectless')
    assert.equal(store.sessions.d1.ephemeral, true)
    assert.equal(store.sessions.d1.hybrid, false)
})

test('a sent session or the same project is left alone', () => {
    const store = makeStore({ id: 'd1', draft: false, project_id: '-a' })
    store.moveDraftToProject('d1', '-b')
    store.sessions.d1.draft = true
    store.moveDraftToProject('d1', '-a')
    assert.equal(store.sessions.d1.project_id, '-a')
    assert.deepEqual(store.saved, [])
})
