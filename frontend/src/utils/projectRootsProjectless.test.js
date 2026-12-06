import assert from 'node:assert/strict'
import test from 'node:test'

import { PROJECTLESS_PROJECT_ID } from '../constants.js'
import { deriveFileRoots, fileRootsFromStore } from './projectRoots.js'

const FOLDER = '/home/dev/.twicc/projectless/ab12cd'
const PROJECTLESS = { id: PROJECTLESS_PROJECT_ID, directory: null, git_root: null, worktree_of: null }

function storeWith(...projects) {
    const byId = Object.fromEntries(projects.map((project) => [project.id, project]))
    return { getProject: (id) => byId[id] ?? null }
}

test('the session folder is the first root, with its own key and label', () => {
    const roots = deriveFileRoots({ projectlessFolder: FOLDER, cwd: `${FOLDER}/src`, gitDirectory: null })
    assert.deepEqual(roots.map((root) => root.key), ['projectless-folder', 'session'])
    assert.equal(roots[0].path, FOLDER)
    assert.equal(roots[0].label, 'Session folder')
    assert.equal(roots[1].path, `${FOLDER}/src`)
})

test('a cwd or a git root equal to the session folder merges into the folder root', () => {
    const roots = deriveFileRoots({ projectlessFolder: FOLDER, cwd: FOLDER, gitDirectory: FOLDER })
    assert.equal(roots.length, 1)
    assert.equal(roots[0].key, 'projectless-folder')
    assert.equal(roots[0].label, 'Session folder')
})

test('a different git root and cwd follow the session folder', () => {
    const roots = deriveFileRoots({ projectlessFolder: FOLDER, cwd: '/tmp/work', gitDirectory: `${FOLDER}/repo` })
    assert.deepEqual(roots.map((root) => root.path), [FOLDER, `${FOLDER}/repo`, '/tmp/work'])
})

test('fileRootsFromStore reads the folder of a projectless session', () => {
    const session = { id: 's1', project_id: PROJECTLESS_PROJECT_ID, projectless_folder: FOLDER, cwd: FOLDER, git_directory: null }
    const roots = fileRootsFromStore(PROJECTLESS, session, storeWith(PROJECTLESS))
    assert.deepEqual(roots.map((root) => [root.key, root.path]), [['projectless-folder', FOLDER]])
})

test('a projectless draft with no folder yet has no root', () => {
    const draft = { id: 'd1', project_id: PROJECTLESS_PROJECT_ID, draft: true, projectless_folder: null, cwd: null, git_directory: null }
    assert.deepEqual(fileRootsFromStore(PROJECTLESS, draft, storeWith(PROJECTLESS)), [])
})

test('a normal session keeps its roots unchanged', () => {
    const project = { id: '-home-dev-app', directory: '/home/dev/app', git_root: '/home/dev/app', worktree_of: null }
    const session = { id: 's2', project_id: project.id, projectless_folder: null, cwd: '/home/dev/app/sub', git_directory: null }
    const roots = fileRootsFromStore(project, session, storeWith(project))
    assert.deepEqual(roots.map((root) => [root.key, root.path, root.label]), [
        ['project', '/home/dev/app', 'Project directory (Git root)'],
        ['session', '/home/dev/app/sub', 'Working directory'],
    ])
    assert.ok(roots.every((root) => !root.roles.includes('session_folder')))
})
