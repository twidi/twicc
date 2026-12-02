import assert from 'node:assert/strict'
import test from 'node:test'
import { buildFileLinkDownloadUrl, classifyHref } from './fileLinks.js'

const artifactsDir = '/data/artifacts/session-a'
const context = { artifactsDir, router: { getRoutes: () => [] }, roots: [{ path: '/repo' }] }

test('each supported artifact path is identified for the Artifacts tab', () => {
    for (const href of [
        '/data/artifacts/session-a/report.html:42',
        '/artifacts/session-a/report.html:42',
        './artifacts/session-a/report.html:42',
    ]) {
        assert.deepEqual(classifyHref(href, context), {
            kind: 'artifact',
            candidates: ['/data/artifacts/session-a/report.html'],
            lineNum: 42,
        })
    }
    assert.deepEqual(classifyHref('artifacts/session-b/report.html', context), {
        kind: 'file',
        candidates: ['/repo/artifacts/session-b/report.html'],
        lineNum: null,
    })
})

test('Markdown file downloads use the session endpoint or the confined artifact endpoint', () => {
    const options = { projectId: 'project-a', sessionId: 'session-a', artifactsDir: '/data/artifacts/session-a' }
    assert.equal(buildFileLinkDownloadUrl('/repo/src/../my report.pdf', options),
        '/api/projects/project-a/sessions/session-a/file-raw/repo/my%20report.pdf?download=1')
    assert.equal(buildFileLinkDownloadUrl('/data/artifacts/session-a/report.html', options),
        '/api/file-raw/L2RhdGEvYXJ0aWZhY3RzL3Nlc3Npb24tYQ/data/artifacts/session-a/report.html?download=1')
    assert.equal(buildFileLinkDownloadUrl('/repo/report.pdf', { ...options, sessionId: null }),
        '/api/projects/project-a/file-raw/repo/report.pdf?download=1')
})
