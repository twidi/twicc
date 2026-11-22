import { test } from 'node:test'
import assert from 'node:assert/strict'
import { shareFileStripItems } from './androidShareStrip.js'

const UNNAMED = 'Unnamed file'

test('maps each shared file to a read-only strip item', () => {
    const files = [
        { name: 'photo.jpg', size: 10, mimeType: 'image/jpeg' },
        { name: 'report.pdf', size: 20, mimeType: 'application/pdf' },
        { name: 'notes.txt', size: 30, mimeType: 'text/plain' },
        { name: 'clip.mp4', size: 40, mimeType: 'video/mp4' },
        { name: 'archive.zip', size: 50, mimeType: 'application/zip' },
    ]
    assert.deepEqual(shareFileStripItems(files, {}, UNNAMED), [
        { id: 'share-file-0', name: 'photo.jpg', kind: 'image', mode: null, canOpenArtifact: false },
        { id: 'share-file-1', name: 'report.pdf', kind: 'PDF', mode: null, canOpenArtifact: false },
        { id: 'share-file-2', name: 'notes.txt', kind: 'text', mode: null, canOpenArtifact: false },
        { id: 'share-file-3', name: 'clip.mp4', kind: 'video', mode: null, canOpenArtifact: false },
        { id: 'share-file-4', name: 'archive.zip', kind: 'other', mode: null, canOpenArtifact: false },
    ])
})

test('a ready preview becomes the tile source', () => {
    const files = [
        { name: 'a.jpg', size: 1, mimeType: 'image/jpeg' },
        { name: 'b.png', size: 2, mimeType: 'image/png' },
    ]
    const items = shareFileStripItems(files, { 1: 'data:image/png;base64,iVBO' }, UNNAMED)
    assert.equal('src' in items[0], false)
    assert.equal(items[1].src, 'data:image/png;base64,iVBO')
})

test('an unnamed file gets the unnamed label, its kind from the mime type', () => {
    const items = shareFileStripItems([{ name: null, size: null, mimeType: 'image/heic' }, { name: '', mimeType: null }], {}, UNNAMED)
    assert.equal(items[0].name, UNNAMED)
    assert.equal(items[0].kind, 'image')
    assert.equal(items[1].name, UNNAMED)
    assert.equal(items[1].kind, 'other')
})

test('without a mime type, the kind comes from the name', () => {
    const items = shareFileStripItems([{ name: 'photo.jpg', size: 1 }, { name: 'a.pdf', mimeType: null }], {}, UNNAMED)
    assert.deepEqual(items.map(item => item.kind), ['image', 'PDF'])
})

test('missing or malformed input gives an empty strip', () => {
    assert.deepEqual(shareFileStripItems(null, {}, UNNAMED), [])
    assert.deepEqual(shareFileStripItems(undefined, undefined, UNNAMED), [])
    assert.deepEqual(shareFileStripItems('files', null, UNNAMED), [])
    // A malformed entry still shows as an unnamed file, and a missing preview map is no preview.
    assert.deepEqual(shareFileStripItems([null], null, UNNAMED), [
        { id: 'share-file-0', name: UNNAMED, kind: 'other', mode: null, canOpenArtifact: false },
    ])
})
