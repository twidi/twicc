import test from 'node:test'
import assert from 'node:assert/strict'
import { projectIconMimeFromName, PROJECT_ICON_MAX_BYTES } from './projectIconFile.js'

test('supported image names map to a MIME type, case-insensitively', () => {
    assert.equal(projectIconMimeFromName('logo.svg'), 'image/svg+xml')
    assert.equal(projectIconMimeFromName('Logo.PNG'), 'image/png')
    assert.equal(projectIconMimeFromName('a.b.c.jpeg'), 'image/jpeg')
    assert.equal(projectIconMimeFromName('favicon.ico'), 'image/x-icon')
    assert.equal(projectIconMimeFromName('x.webp'), 'image/webp')
    assert.equal(projectIconMimeFromName('x.gif'), 'image/gif')
})

test('other names are not project icons', () => {
    for (const name of ['readme.md', 'logo', 'logo.bmp', '.png.bak', '', null, undefined]) {
        assert.equal(projectIconMimeFromName(name), null, String(name))
    }
})

test('the size limit mirrors the backend (5 MB)', () => {
    assert.equal(PROJECT_ICON_MAX_BYTES, 5 * 1024 * 1024)
})
