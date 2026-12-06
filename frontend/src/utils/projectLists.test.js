import test from 'node:test'
import assert from 'node:assert/strict'
import { paletteProjects, sessionTargetProjects } from './projectLists.js'
import { PROJECTLESS_PROJECT_ID } from '../constants.js'

const project = (id, fields = {}) => ({ id, name: id, archived: false, ...fields })
const ids = projects => projects.map(p => p.id)

function fixture() {
    return [
        project('plain'),
        project(PROJECTLESS_PROJECT_ID),
        project('root', { projectless_root: true }),
        project('archived', { archived: true }),
        project('worktree', { worktree_of: 'plain' }),
    ]
}

test('paletteProjects drops only the projectless project', () => {
    assert.deepEqual(ids(paletteProjects(fixture())), ['plain', 'root', 'archived', 'worktree'])
})

test('sessionTargetProjects also drops the project at the projectless root', () => {
    assert.deepEqual(ids(sessionTargetProjects(fixture())), ['plain', 'archived', 'worktree'])
})

test('both helpers keep the input order and never mutate the input', () => {
    const input = fixture()
    const copy = [...input]
    paletteProjects(input)
    sessionTargetProjects(input)
    assert.deepEqual(input, copy)
    assert.deepEqual(ids(paletteProjects([])), [])
    assert.deepEqual(ids(sessionTargetProjects([])), [])
})
