import test from 'node:test'
import assert from 'node:assert/strict'
import { PROJECTLESS_PROJECT_ID } from '../constants.js'
import {
    isProjectlessProjectId,
    isProjectlessSession,
    projectlessDisplayPath,
    splitProjectlessPath,
} from './projectless.js'
import { formatRelativePath, setProjectlessRoot } from '../providers/utils/path.js'

const ROOT = '/home/dev/.twicc/projectless'

test('the projectless id and sessions are recognized', () => {
    assert.equal(PROJECTLESS_PROJECT_ID, 'projectless')
    assert.equal(isProjectlessProjectId('projectless'), true)
    assert.equal(isProjectlessProjectId('-home-dev-projectless'), false)
    assert.equal(isProjectlessProjectId(null), false)
    assert.equal(isProjectlessSession({ project_id: 'projectless' }), true)
    assert.equal(isProjectlessSession({ project_id: '-home-dev-app' }), false)
    assert.equal(isProjectlessSession(null), false)
})

test('a session folder splits into the prefix and the folder name', () => {
    assert.deepEqual(splitProjectlessPath(`${ROOT}/ab12cd`, ROOT), { prefix: 'projectless/', rest: 'ab12cd' })
    assert.equal(projectlessDisplayPath(`${ROOT}/ab12cd`, ROOT), 'projectless/ab12cd')
})

test('a file inside a session folder keeps its relative part', () => {
    assert.deepEqual(splitProjectlessPath(`${ROOT}/ab12cd/src/main.py`, ROOT), { prefix: 'projectless/', rest: 'ab12cd/src/main.py' })
    assert.equal(projectlessDisplayPath(`${ROOT}/ab12cd/src/main.py`, ROOT), 'projectless/ab12cd/src/main.py')
})

test('the root itself is not split', () => {
    assert.equal(splitProjectlessPath(ROOT, ROOT), null)
    assert.equal(splitProjectlessPath(`${ROOT}/`, ROOT), null)
    assert.equal(projectlessDisplayPath(ROOT, ROOT), null)
})

test('a lookalike sibling of the root is not split', () => {
    assert.equal(splitProjectlessPath('/home/dev/.twicc/projectless-old/ab12cd', ROOT), null)
    assert.equal(splitProjectlessPath('/home/dev/.twicc/projectlessab12cd', ROOT), null)
})

test('an unknown root splits nothing', () => {
    assert.equal(splitProjectlessPath(`${ROOT}/ab12cd`, null), null)
    assert.equal(splitProjectlessPath(`${ROOT}/ab12cd`, undefined), null)
    assert.equal(splitProjectlessPath(null, ROOT), null)
})

test('formatRelativePath shows projectless paths only when a root is set', (t) => {
    t.after(() => setProjectlessRoot(null))
    const folder = `${ROOT}/ab12cd`
    // No root yet (share viewer): absolute, as today.
    assert.equal(formatRelativePath(`${folder}/a.py`, null), `${folder}/a.py`)

    setProjectlessRoot(ROOT)
    // Inside baseDir: relative, as today.
    assert.equal(formatRelativePath(`${folder}/src/a.py`, folder), 'src/a.py')
    // Inside the root, outside baseDir.
    assert.equal(formatRelativePath(`${ROOT}/zz99yy/b.py`, folder), 'projectless/zz99yy/b.py')
    // Inside the root, no baseDir.
    assert.equal(formatRelativePath(`${folder}/a.py`, null), 'projectless/ab12cd/a.py')
    assert.equal(formatRelativePath(`${folder}/a.py`), 'projectless/ab12cd/a.py')
    // Elsewhere: unchanged.
    assert.equal(formatRelativePath('/etc/hosts', folder), '/etc/hosts')
    assert.equal(formatRelativePath('/home/dev/.twicc/projectless-old/x', null), '/home/dev/.twicc/projectless-old/x')
    assert.equal(formatRelativePath('relative/path.py', null), 'relative/path.py')
    assert.equal(formatRelativePath('', folder), '')

    setProjectlessRoot(null)
    assert.equal(formatRelativePath(`${folder}/a.py`, null), `${folder}/a.py`)
})
