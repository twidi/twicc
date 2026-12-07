import test from 'node:test'
import assert from 'node:assert/strict'

import { draftPreview, sortDraftsByRecency, userDrafts } from './homeComposer.js'

test('userDrafts keeps the real drafts, not the virtual one nor the sessions', () => {
    const sessions = [
        { id: 'a', draft: true },
        { id: 'b', draft: true, virtual: true },
        { id: 'c' },
        { id: 'd', draft: false },
    ]
    assert.deepEqual(userDrafts(sessions).map(session => session.id), ['a'])
})

test('sortDraftsByRecency puts the most recent first, without touching its input', () => {
    const drafts = [{ id: 'old', mtime: 1 }, { id: 'new', mtime: 3 }, { id: 'none' }, { id: 'mid', mtime: 2 }]
    assert.deepEqual(sortDraftsByRecency(drafts).map(draft => draft.id), ['new', 'mid', 'old', 'none'])
    assert.deepEqual(drafts.map(draft => draft.id), ['old', 'new', 'none', 'mid'])
})

test('draftPreview gives the first non-blank line, trimmed', () => {
    assert.equal(draftPreview('\n  \n  Fix the login  \nsecond line'), 'Fix the login')
    assert.equal(draftPreview(''), '')
    assert.equal(draftPreview(null), '')
    assert.equal(draftPreview('   \n\t'), '')
})
