import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createPinia, defineStore } from 'pinia'
import { computed, toRaw } from 'vue'
import {
    buildProjectActivityIndex,
    computeProjectDisplayName,
    createProjectActivityComparator,
    createProjectListComparator,
} from '../utils/projectActivity.js'
import { getProjectLists } from '../utils/projectLists.js'

// Execute the real project getters with Pinia. The full store has browser-only
// dependencies and extensionless imports that Node cannot load.
const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
const start = source.indexOf('        // Data getters')
const end = source.indexOf('        // Session scope of a project:', start)
assert.ok(start >= 0 && end > start)
// The project order setting, read by the getters through useSettingsStore().
const sortSetting = { isSortProjectsAlphabetically: false }
const getters = new Function(
    'buildProjectActivityIndex', 'createProjectActivityComparator', 'createProjectListComparator', 'useSettingsStore',
    'getProjectLists',
    `return { ${source.slice(start, end)} }`,
)(buildProjectActivityIndex, createProjectActivityComparator, createProjectListComparator, () => sortSetting,
    getProjectLists)
const useProjectStore = defineStore('project-activity-test', {
    state: () => ({ projects: {} }),
    getters,
})
const makeStore = projects => {
    const store = useProjectStore(createPinia())
    store.projects = Object.fromEntries(projects.map(project => [project.id, project]))
    return store
}
const ids = projects => projects.map(project => project.id)
// The activity order compares whole minutes: fixtures put distinct activities in distinct minutes.
const MINUTE = 60

// Ignoring worktree activity must fail this test, including archived children.
test('recent cached worktree lifts its older parent in global ordering', () => {
    const store = makeStore([
        { id: 'parent', mtime: 10 * MINUTE },
        { id: 'other', mtime: 20 * MINUTE },
        { id: 'child', mtime: 30 * MINUTE, worktree_of: 'parent', archived: true },
    ])
    assert.deepEqual(ids(store.getListableProjects), ['parent', 'other'])
    assert.deepEqual(ids(store.getProjects), ['child', 'parent', 'other'])
})

test('parent own activity wins over older worktrees and unrelated worktrees', () => {
    const store = makeStore([
        { id: 'parent', mtime: 50 * MINUTE },
        { id: 'other', mtime: 20 * MINUTE },
        { id: 'child', mtime: 30 * MINUTE, worktree_of: 'parent' },
        { id: 'other-child', mtime: 40 * MINUTE, worktree_of: 'other' },
    ])
    assert.equal(store.getProjectActivity('parent'), 50 * MINUTE)
    assert.equal(store.getProjectActivity('other'), 40 * MINUTE)
    assert.equal(store.getProjectActivity('child'), 30 * MINUTE)
    assert.deepEqual(ids(store.getListableProjects), ['parent', 'other'])
})

test('sorting preserves raw project objects and timestamps', () => {
    const parent = Object.freeze({ id: 'parent', mtime: 10 * MINUTE })
    const child = Object.freeze({ id: 'child', mtime: 30 * MINUTE, worktree_of: 'parent' })
    const projects = Object.freeze([parent, child])
    const store = makeStore(projects)
    assert.equal(store.getProjectActivity('parent'), 30 * MINUTE)
    assert.equal(toRaw(store.getListableProjects[0]), parent)
    assert.equal(toRaw(store.getWorktreesOf('parent')[0]), child)
    assert.deepEqual(ids(store.getProjects), ['child', 'parent'])
    assert.equal(parent.mtime, 10 * MINUTE)
    assert.equal(child.mtime, 30 * MINUTE)
    assert.deepEqual(projects, [parent, child])
})

test('missing parents and missing activity have deterministic ID ties', () => {
    const store = makeStore([
        { id: 'z', mtime: null },
        { id: 'b', mtime: 10 * MINUTE },
        { id: 'a', mtime: 10 * MINUTE },
        { id: 'orphan', mtime: 20 * MINUTE, worktree_of: 'missing' },
        { id: 'c' },
        { id: 'invalid', mtime: NaN },
    ])
    assert.deepEqual(ids(store.getListableProjects), ['a', 'b', 'c', 'invalid', 'z'])
    assert.deepEqual(ids(store.getProjects), ['orphan', 'a', 'b', 'c', 'invalid', 'z'])
    assert.equal(store.getProjectActivity('missing'), 0)
    assert.deepEqual(store.getWorktreesOf('absent'), [])
})

test('worktree rows retain their own activity and recent-first child ordering', () => {
    const store = makeStore([
        { id: 'parent', mtime: 10 * MINUTE },
        { id: 'older', mtime: 20 * MINUTE, worktree_of: 'parent' },
        { id: 'newer', mtime: 40 * MINUTE, worktree_of: 'parent' },
        { id: 'nested', mtime: 60 * MINUTE, worktree_of: 'older' },
    ])
    assert.equal(store.getProjectActivity('older'), 20 * MINUTE)
    assert.equal(store.getProjectActivity('parent'), 40 * MINUTE)
    assert.deepEqual(ids(store.getWorktreesOf('parent')), ['newer', 'older'])
})

test('reactive child updates recalculate parent activity and global order', () => {
    const store = makeStore([
        { id: 'parent', mtime: 10 * MINUTE },
        { id: 'other', mtime: 20 * MINUTE },
        { id: 'child', mtime: 15 * MINUTE, worktree_of: 'parent' },
    ])
    const order = computed(() => ids(store.getListableProjects))
    const activity = computed(() => store.getProjectActivity('parent'))
    assert.deepEqual(order.value, ['other', 'parent'])
    assert.equal(activity.value, 15 * MINUTE)
    store.projects.child.mtime = 30 * MINUTE
    assert.equal(activity.value, 30 * MINUTE)
    assert.deepEqual(order.value, ['parent', 'other'])
    assert.equal(store.projects.parent.mtime, 10 * MINUTE)
    store.projects.child.mtime = 5 * MINUTE
    assert.equal(activity.value, 10 * MINUTE)
    assert.deepEqual(order.value, ['other', 'parent'])
})


test('alphabetical order uses display names, case-insensitive and natural', () => {
    sortSetting.isSortProjectsAlphabetically = true
    try {
        const store = makeStore([
            { id: '-a', name: 'seer10', mtime: 50 * MINUTE },
            { id: '-b', name: 'Seer2', mtime: 40 * MINUTE },
            { id: '-c', name: 'seer', mtime: 30 * MINUTE },
            { id: '-d', name: null, directory: '/home/me/Alpha', mtime: 20 * MINUTE },
            { id: '-e', name: 'Émile', mtime: 10 * MINUTE },
        ])
        assert.deepEqual(ids(store.getListableProjects), ['-d', '-e', '-c', '-b', '-a'])
        // Activity is still available for the "recent" views.
        assert.deepEqual([...store.getListableProjects].sort(store.projectActivityComparator).map(p => p.id),
            ['-a', '-b', '-c', '-d', '-e'])
    } finally {
        sortSetting.isSortProjectsAlphabetically = false
    }
})

test('alphabetical order applies to worktrees, ties broken by id', () => {
    sortSetting.isSortProjectsAlphabetically = true
    try {
        const store = makeStore([
            { id: 'parent', name: 'Main', mtime: 1 * MINUTE },
            { id: 'wt-2', directory: '/x/feature', worktree_of: 'parent', mtime: 9 * MINUTE },
            { id: 'wt-1', directory: '/y/feature', worktree_of: 'parent', mtime: 5 * MINUTE },
            { id: 'wt-0', directory: '/z/bugfix', worktree_of: 'parent', mtime: 3 * MINUTE },
        ])
        assert.deepEqual(ids(store.getWorktreesOf('parent')), ['wt-0', 'wt-1', 'wt-2'])
    } finally {
        sortSetting.isSortProjectsAlphabetically = false
    }
})

test('display name rule: name, then directory basename, then id tail', () => {
    assert.equal(computeProjectDisplayName({ id: '-x', name: 'Named', directory: '/a/b' }), 'Named')
    assert.equal(computeProjectDisplayName({ id: '-x', name: null, directory: '/a/b' }), 'b')
    assert.equal(computeProjectDisplayName({ id: '-home-me-proj', name: null, directory: null }), 'proj')
})

// The activity order compares whole minutes. `BASE` is the first second of a minute.
const BASE = 28_000_000 * MINUTE
const orderOf = (activities, projectIds = Object.keys(activities)) => {
    const comparator = createProjectActivityComparator(new Map(Object.entries(activities)))
    return projectIds.map(id => ({ id })).sort(comparator).map(project => project.id)
}

test('two activities in the same minute keep the id order whatever their seconds', () => {
    for (const [a, b] of [[0, 59], [59, 0], [1, 58], [30, 30], [0, 1], [59, 58]]) {
        assert.deepEqual(orderOf({ a: BASE + a, b: BASE + b }), ['a', 'b'], `a=+${a}s b=+${b}s`)
        assert.deepEqual(orderOf({ b: BASE + b, a: BASE + a }), ['a', 'b'], `a=+${a}s b=+${b}s, reversed input`)
    }
})

test('an activity in a later minute comes first, even one second later', () => {
    assert.deepEqual(orderOf({ a: BASE, b: BASE + MINUTE }), ['b', 'a'])
    assert.deepEqual(orderOf({ a: BASE - 1, b: BASE }), ['b', 'a'])
    assert.deepEqual(orderOf({ a: BASE + MINUTE - 1, b: BASE + MINUTE }), ['b', 'a'])
    assert.deepEqual(orderOf({ a: BASE + 5 * MINUTE + 59, b: BASE + 6 * MINUTE }), ['b', 'a'])
})

test('the minute boundary is exact: 59 seconds stay in the minute, 60 seconds start the next one', () => {
    assert.deepEqual(orderOf({ a: BASE, b: BASE + 59 }), ['a', 'b'])
    assert.deepEqual(orderOf({ a: BASE, b: BASE + 60 }), ['b', 'a'])
    assert.deepEqual(orderOf({ a: BASE + 60, b: BASE + 119 }), ['a', 'b'])
    assert.deepEqual(orderOf({ a: BASE + 60, b: BASE + 120 }), ['b', 'a'])
})

test('missing and invalid activity sort last with id ties, after any real minute', () => {
    const activityById = buildProjectActivityIndex([
        { id: 'z', mtime: NaN },
        { id: 'y' },
        { id: 'x', mtime: null },
        { id: 'w', mtime: Infinity },
        { id: 'm', mtime: BASE + 59 },
        { id: 'n', mtime: BASE },
    ])
    const comparator = createProjectActivityComparator(activityById)
    const sorted = ['z', 'absent', 'y', 'x', 'w', 'n', 'm'].map(id => ({ id })).sort(comparator)
    assert.deepEqual(sorted.map(project => project.id), ['m', 'n', 'absent', 'w', 'x', 'y', 'z'])
})
