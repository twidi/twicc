import test from 'node:test'
import assert from 'node:assert/strict'

import {
    diffTokenFor,
    indexDiffRecord,
    shouldRefetchIndexDiff,
    splitIndexFilesPayload,
} from './gitIndexDiffRefresh.js'

const URL_A = '/api/projects/p/git-index-file-diff/?path=a.txt&git_dir=%2Frepo'
const URL_B = '/api/projects/p/git-index-file-diff/?path=b.txt&git_dir=%2Frepo'
const TOKEN = '-|modified|1111|10:5:100:100'

test('same token and URL: no fetch', () => {
    assert.equal(shouldRefetchIndexDiff(indexDiffRecord(URL_A, TOKEN), URL_A, TOKEN), false)
})

test('token change: fetch (content, HEAD blob or disk identity moved)', () => {
    const last = indexDiffRecord(URL_A, TOKEN)
    assert.equal(shouldRefetchIndexDiff(last, URL_A, '-|modified|1111|10:5:100:200'), true)
    assert.equal(shouldRefetchIndexDiff(last, URL_A, '-|modified|2222|10:5:100:100'), true)
})

test('status change: fetch', () => {
    const last = indexDiffRecord(URL_A, TOKEN)
    assert.equal(shouldRefetchIndexDiff(last, URL_A, 'modified|-|1111|10:5:100:100'), true)
})

test('other file or other git root: fetch', () => {
    const last = indexDiffRecord(URL_A, TOKEN)
    assert.equal(shouldRefetchIndexDiff(last, URL_B, TOKEN), true)
    assert.equal(shouldRefetchIndexDiff(last, URL_A.replace('%2Frepo', '%2Fother'), TOKEN), true)
})

test('any doubt keeps the periodic fetch', () => {
    // Nothing recorded yet (first refresh, last fetch failed, commit view).
    assert.equal(shouldRefetchIndexDiff(null, URL_A, TOKEN), true)
    // No token now (conflict, uncovered case, payload without tokens).
    assert.equal(shouldRefetchIndexDiff(indexDiffRecord(URL_A, TOKEN), URL_A, null), true)
    // A fetch started without a token records nothing.
    assert.equal(indexDiffRecord(URL_A, null), null)
    assert.equal(shouldRefetchIndexDiff(indexDiffRecord(URL_A, null), URL_A, TOKEN), true)
})

test('splitIndexFilesPayload keeps the tokens out of the rendered data', () => {
    const tree = { name: 'Uncommitted files', type: 'directory', children: [] }
    const { data, diffTokens } = splitIndexFilesPayload({ stats: { modified: 1 }, tree, diff_tokens: { 'a.txt': TOKEN } })
    assert.deepEqual(data, { stats: { modified: 1 }, tree })
    assert.deepEqual(diffTokens, { 'a.txt': TOKEN })
    // Two payloads that differ by tokens only give the same rendered data.
    const other = splitIndexFilesPayload({ stats: { modified: 1 }, tree, diff_tokens: { 'a.txt': 'x' } })
    assert.equal(JSON.stringify(other.data), JSON.stringify(data))
})

test('splitIndexFilesPayload without tokens or without changes', () => {
    assert.deepEqual(splitIndexFilesPayload(null), { data: null, diffTokens: null })
    assert.deepEqual(splitIndexFilesPayload({ stats: {}, tree: {} }), { data: { stats: {}, tree: {} }, diffTokens: null })
})

test('diffTokenFor', () => {
    assert.equal(diffTokenFor({ 'a.txt': TOKEN }, 'a.txt'), TOKEN)
    assert.equal(diffTokenFor({ 'a.txt': TOKEN }, 'b.txt'), null)
    assert.equal(diffTokenFor({ 'a.txt': '' }, 'a.txt'), null)
    assert.equal(diffTokenFor(null, 'a.txt'), null)
    assert.equal(diffTokenFor({ 'a.txt': TOKEN }, null), null)
})
