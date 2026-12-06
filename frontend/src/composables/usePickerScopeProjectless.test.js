// usePickerScope offers the projectless project to the dialogs that validate a
// preset or a selection with `isSelectableProject`. The composable imports the
// stores and vue-router, which plain `node --test` cannot load: strip the
// imports and evaluate the source with injected stubs.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed } from 'vue'
import { isProjectlessProjectId } from '../utils/projectless.js'
import { PROJECTLESS_PROJECT_ID } from '../constants.js'

const source = readFileSync(new URL('./usePickerScope.js', import.meta.url), 'utf8')
const project = (id, fields = {}) => ({ id, name: id, archived: false, stale: false, ...fields })

function setup(projects) {
    const byId = Object.fromEntries(projects.map(p => [p.id, p]))
    const store = {
        // Like the real getter: the projectless project is never listed.
        getListableProjects: projects.filter(p => !p.worktree_of && p.id !== PROJECTLESS_PROJECT_ID),
        getProject: id => byId[id],
        isSessionTargetProject: p => !!p && p.projectless_root !== true,
    }
    const usePickerScope = runInNewContext(
        `${source.replace(/^import .*$/gm, '').replace('export function', 'function')}; usePickerScope`,
        {
            computed, isProjectlessProjectId, isWorkspaceProjectId: () => false, extractWorkspaceId: () => null,
            ALL_PROJECTS_ID: '__all__',
            useDataStore: () => store,
            useWorkspacesStore: () => ({ getWorkspaceById: () => null }),
            useRoute: () => ({ params: {}, query: {} }),
        },
    )
    return usePickerScope()
}

test('the projectless project is selectable', () => {
    const scope = setup([project('plain'), project(PROJECTLESS_PROJECT_ID)])
    assert.equal(scope.isSelectableProject(PROJECTLESS_PROJECT_ID), true)
})

test('the projectless project is selectable before the home data loads it', () => {
    const scope = setup([project('plain')])
    assert.equal(scope.isSelectableProject(PROJECTLESS_PROJECT_ID), true)
})

test('an unknown, archived or stale project stays unselectable; a listed one stays selectable', () => {
    const scope = setup([project('plain'), project('archived', { archived: true }), project('stale', { stale: true }),
        project('wt', { worktree_of: 'plain' })])
    assert.equal(scope.isSelectableProject('unknown'), false)
    assert.equal(scope.isSelectableProject('archived'), false)
    assert.equal(scope.isSelectableProject('stale'), false)
    assert.equal(scope.isSelectableProject('plain'), true)
    assert.equal(scope.isSelectableProject('wt'), true)
})

test('the projectless project is not added to the selectable list itself', () => {
    const scope = setup([project('plain'), project(PROJECTLESS_PROJECT_ID)])
    assert.deepEqual(scope.selectableProjects.value.map(p => p.id), ['plain'])
})

test('the new-session helpers drop the project at the projectless root and keep projectless', () => {
    const scope = setup([project('plain'), project('root', { projectless_root: true }), project(PROJECTLESS_PROJECT_ID),
        project('wt', { worktree_of: 'plain' })])
    assert.deepEqual(scope.newSessionProjects.value.map(p => p.id), ['plain'])
    assert.equal(scope.isSelectableProject('root'), true)
    assert.equal(scope.isNewSessionProject('root'), false)
    assert.equal(scope.isNewSessionProject(PROJECTLESS_PROJECT_ID), true)
    assert.equal(scope.isNewSessionProject('plain'), true)
    assert.equal(scope.isNewSessionProject('wt'), true)
    assert.equal(scope.isNewSessionProject('unknown'), false)
})
