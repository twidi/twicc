import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createPinia, defineStore } from 'pinia'
import { computed, effect, reactive, toRaw, watch, nextTick } from 'vue'
import {
    buildProjectActivityIndex,
    createProjectActivityComparator,
    createProjectListComparator,
} from '../utils/projectActivity.js'
import { getProjectLists } from '../utils/projectLists.js'

// Identity of the ordered project lists (`getProjects`, `getListableProjects`,
// `getWorktreesOf`). An activity update that does not move a project must keep
// the same array, so the consumers (closed dialogs, pickers, the project view)
// do not re-render. Executes the real getters of stores/data.js with Pinia: the
// full store has browser-only dependencies that Node cannot load.
const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
const start = source.indexOf('        // Data getters')
const end = source.indexOf('        // Session scope of a project:', start)
assert.ok(start >= 0 && end > start)
const sortSetting = reactive({ isSortProjectsAlphabetically: false })
const getters = new Function(
    'buildProjectActivityIndex', 'createProjectActivityComparator', 'createProjectListComparator',
    'useSettingsStore', 'getProjectLists',
    `return { ${source.slice(start, end)} }`,
)(buildProjectActivityIndex, createProjectActivityComparator, createProjectListComparator,
    () => sortSetting, getProjectLists)
const useProjectStore = defineStore('project-list-stability-test', {
    state: () => ({ projects: {} }),
    getters,
})
const makeStore = projects => {
    const store = useProjectStore(createPinia())
    store.projects = Object.fromEntries(projects.map(project => [project.id, project]))
    return store
}
const ids = projects => projects.map(project => project.id)
const fixture = () => makeStore([
    { id: 'a', name: 'A', mtime: 30, sessions_count: 1, archived: false },
    { id: 'b', name: 'B', mtime: 20, sessions_count: 2, archived: false },
    { id: 'c', name: 'C', mtime: 10, sessions_count: 3, archived: false },
    { id: 'a-wt1', name: 'A wt1', mtime: 5, worktree_of: 'a' },
    { id: 'a-wt2', name: 'A wt2', mtime: 4, worktree_of: 'a' },
])

test('an activity update that keeps the order keeps every list instance', () => {
    const store = fixture()
    const all = store.getProjects
    const listable = store.getListableProjects
    const worktreesOf = store.getWorktreesOf
    const worktrees = store.getWorktreesOf('a')
    assert.deepEqual(ids(all), ['a', 'b', 'c', 'a-wt1', 'a-wt2'])
    assert.deepEqual(ids(worktrees), ['a-wt1', 'a-wt2'])
    // Newer activity for the first project of each list: the order does not move.
    store.projects.a.mtime = 40
    store.projects['a-wt1'].mtime = 6
    assert.strictEqual(store.getProjects, all)
    assert.strictEqual(store.getListableProjects, listable)
    assert.strictEqual(store.getWorktreesOf, worktreesOf)
    assert.strictEqual(store.getWorktreesOf('a'), worktrees)
})

test('a worktree reorder gives a new full list but keeps the listable list', () => {
    const store = fixture()
    const all = store.getProjects
    const listable = store.getListableProjects
    store.projects['a-wt2'].mtime = 7  // above a-wt1, still below its parent
    assert.notStrictEqual(store.getProjects, all)
    assert.deepEqual(ids(store.getProjects), ['a', 'b', 'c', 'a-wt2', 'a-wt1'])
    assert.strictEqual(store.getListableProjects, listable)
})

test('a project object replaced under the same id is the one the lists hold', () => {
    const store = fixture()
    const all = store.getProjects
    const listable = store.getListableProjects
    const worktrees = store.getWorktreesOf('a')
    const freshProject = { id: 'b', name: 'B2', mtime: 20, sessions_count: 2, archived: false }
    const freshWorktree = { id: 'a-wt1', name: 'A wt1 bis', mtime: 5, worktree_of: 'a' }
    store.projects.b = freshProject
    store.projects['a-wt1'] = freshWorktree
    // Same ids in the same order, but other objects: new arrays that hold the new objects.
    assert.notStrictEqual(store.getProjects, all)
    assert.notStrictEqual(store.getListableProjects, listable)
    assert.notStrictEqual(store.getWorktreesOf('a'), worktrees)
    assert.strictEqual(toRaw(store.getProjects.find(p => p.id === 'b')), freshProject)
    assert.strictEqual(toRaw(store.getListableProjects.find(p => p.id === 'b')), freshProject)
    assert.strictEqual(toRaw(store.getWorktreesOf('a').find(p => p.id === 'a-wt1')), freshWorktree)
    assert.deepEqual(ids(store.getListableProjects), ['a', 'b', 'c'])
    assert.deepEqual(ids(store.getWorktreesOf('a')), ['a-wt1', 'a-wt2'])
})

test('a change in the worktrees of one parent keeps the worktree list of another', () => {
    const store = fixture()
    store.projects['b-wt1'] = { id: 'b-wt1', mtime: 3, worktree_of: 'b' }
    const ofA = store.getWorktreesOf('a')
    const ofB = store.getWorktreesOf('b')
    store.projects['b-wt2'] = { id: 'b-wt2', mtime: 2, worktree_of: 'b' }
    assert.notStrictEqual(store.getWorktreesOf('b'), ofB)
    assert.deepEqual(ids(store.getWorktreesOf('b')), ['b-wt1', 'b-wt2'])
    assert.strictEqual(store.getWorktreesOf('a'), ofA)
})

test('a parent without worktrees gets one shared empty list', () => {
    const store = fixture()
    const none = store.getWorktreesOf('c')
    assert.deepEqual(none, [])
    assert.strictEqual(store.getWorktreesOf('absent'), none)
    store.projects.a.mtime = 99
    assert.strictEqual(store.getWorktreesOf('c'), none)
})

test('a field change that keeps the order keeps the list instance', () => {
    const store = fixture()
    const listable = store.getListableProjects
    store.projects.b.name = 'Renamed'
    store.projects.b.archived = true
    store.projects.b.sessions_count = 9
    assert.strictEqual(store.getListableProjects, listable)
})

test('an order change gives a new list', () => {
    const store = fixture()
    const all = store.getProjects
    const listable = store.getListableProjects
    const worktrees = store.getWorktreesOf('a')
    store.projects.c.mtime = 50
    assert.notStrictEqual(store.getProjects, all)
    assert.notStrictEqual(store.getListableProjects, listable)
    assert.deepEqual(ids(store.getListableProjects), ['c', 'a', 'b'])
    store.projects['a-wt2'].mtime = 7
    assert.notStrictEqual(store.getWorktreesOf('a'), worktrees)
    assert.deepEqual(ids(store.getWorktreesOf('a')), ['a-wt2', 'a-wt1'])
})

test('a project added or removed gives a new list', () => {
    const store = fixture()
    const all = store.getProjects
    const listable = store.getListableProjects
    const worktrees = store.getWorktreesOf('a')
    store.projects.d = { id: 'd', name: 'D', mtime: 1 }
    assert.notStrictEqual(store.getProjects, all)
    assert.notStrictEqual(store.getListableProjects, listable)
    assert.deepEqual(ids(store.getListableProjects), ['a', 'b', 'c', 'd'])
    const afterAdd = store.getListableProjects
    delete store.projects.b
    assert.notStrictEqual(store.getListableProjects, afterAdd)
    assert.deepEqual(ids(store.getListableProjects), ['a', 'c', 'd'])
    store.projects['a-wt3'] = { id: 'a-wt3', mtime: 1, worktree_of: 'a' }
    assert.notStrictEqual(store.getWorktreesOf('a'), worktrees)
    assert.deepEqual(ids(store.getWorktreesOf('a')), ['a-wt1', 'a-wt2', 'a-wt3'])
})

test('a project that becomes a worktree leaves the listable list', () => {
    const store = fixture()
    const listable = store.getListableProjects
    const worktrees = store.getWorktreesOf('a')
    store.projects.c.worktree_of = 'a'
    assert.notStrictEqual(store.getListableProjects, listable)
    assert.deepEqual(ids(store.getListableProjects), ['a', 'b'])
    assert.deepEqual(ids(store.getWorktreesOf('a')), ['c', 'a-wt1', 'a-wt2'])
    assert.notStrictEqual(store.getWorktreesOf('a'), worktrees)
})

test('switching to the alphabetical order gives a new list', () => {
    const store = makeStore([
        { id: 'x', name: 'Zed', mtime: 30 },
        { id: 'y', name: 'Alpha', mtime: 20 },
    ])
    const listable = store.getListableProjects
    try {
        sortSetting.isSortProjectsAlphabetically = true
        assert.notStrictEqual(store.getListableProjects, listable)
        assert.deepEqual(ids(store.getListableProjects), ['y', 'x'])
    } finally {
        sortSetting.isSortProjectsAlphabetically = false
    }
})

test('a consumer that does not read activity does not rerun on an activity update', () => {
    const store = fixture()
    let runs = 0
    const selectable = computed(() => {
        runs++
        return store.getListableProjects.filter(project => !project.archived)
    })
    const first = selectable.value
    assert.equal(runs, 1)
    store.projects.a.mtime = 100
    store.projects.b.mtime = 25
    assert.strictEqual(selectable.value, first)
    assert.equal(runs, 1)
})

test('consumers still follow the project fields they read', () => {
    const store = fixture()
    // Same shapes as ProjectDetailHeader / HomeView (sum) and the pickers (archived filter).
    const sessionsCount = computed(() => store.getProjects.reduce((sum, p) => sum + (p.sessions_count || 0), 0))
    const selectable = computed(() => ids(store.getListableProjects.filter(p => !p.archived)))
    let rendered = null
    const runner = effect(() => {
        rendered = store.getListableProjects.map(p => `${p.id}:${p.name}`).join(',')
    })
    assert.equal(sessionsCount.value, 6)
    assert.deepEqual(selectable.value, ['a', 'b', 'c'])
    store.projects.c.sessions_count = 10
    store.projects.b.archived = true
    store.projects.a.name = 'First'
    assert.equal(sessionsCount.value, 13)
    assert.deepEqual(selectable.value, ['a', 'c'])
    assert.equal(rendered, 'a:First,b:B,c:C')
    runner.effect.stop()
})

test('a non-deep watcher on a list fires on order or membership changes only', async () => {
    const store = fixture()
    let fired = 0
    const stop = watch(() => store.getListableProjects, () => { fired++ })
    store.projects.a.mtime = 100  // no move
    await nextTick()
    assert.equal(fired, 0)
    store.projects.c.mtime = 200  // c moves first
    await nextTick()
    assert.equal(fired, 1)
    stop()
})
