import test from 'node:test'
import assert from 'node:assert/strict'
import { effectScope, reactive } from 'vue'
import { createScopedArtifactBookmarks, NO_BOOKMARKS, scopedBookmarkListArgs, scopedBookmarkListKey } from './scopedArtifactBookmarks.js'

test('the key is the scope; every "Show all" consumer shares one key', () => {
    const key = scopedBookmarkListKey
    assert.equal(key({ effectiveProjectId: 'p', activeWorkspaceId: 'w', showAll: false }),
        key({ effectiveProjectId: 'p', activeWorkspaceId: 'w', showAll: false }))
    assert.notEqual(key({ effectiveProjectId: 'p', activeWorkspaceId: null, showAll: false }),
        key({ effectiveProjectId: 'q', activeWorkspaceId: null, showAll: false }))
    assert.notEqual(key({ effectiveProjectId: 'ws:w', activeWorkspaceId: 'w', showAll: false }),
        key({ effectiveProjectId: 'ws:w', activeWorkspaceId: 'v', showAll: false }))
    assert.equal(key({ effectiveProjectId: 'p', activeWorkspaceId: undefined, showAll: false }),
        key({ effectiveProjectId: 'p', activeWorkspaceId: null, showAll: false }))
    assert.notEqual(key({ effectiveProjectId: 'p', activeWorkspaceId: null, showAll: true }),
        key({ effectiveProjectId: 'p', activeWorkspaceId: null, showAll: false }))
    assert.equal(key({ effectiveProjectId: 'p', activeWorkspaceId: 'w', showAll: true }),
        key({ effectiveProjectId: null, activeWorkspaceId: null, showAll: 1 }))
})

test('the list arguments map a worktree to its main repository', () => {
    const dataStore = { artifactBookmarks: { 1: { id: 1 } }, getMainRepoProjectId: id => `main:${id}` }
    const workspacesStore = { name: 'workspaces' }
    const args = scopedBookmarkListArgs({ dataStore, workspacesStore, effectiveProjectId: 'wt', activeWorkspaceId: 'w', showAll: 0 })
    assert.deepEqual(args, {
        bookmarks: dataStore.artifactBookmarks, workspaces: workspacesStore,
        effectiveProjectId: 'wt', activeWorkspaceId: 'w', mainProjectId: 'main:wt', showAll: false,
    })
    assert.equal(args.bookmarks, dataStore.artifactBookmarks)
    assert.equal(args.workspaces, workspacesStore)
})

test('consumers of one scope share one list computation; "Show all" consumers share across scopes', () => {
    const calls = []
    const dataStore = reactive({ artifactBookmarks: { 1: { id: 1 } }, getMainRepoProjectId: id => id })
    const use = createScopedArtifactBookmarks(args => {
        calls.push(args)
        return Object.values(args.bookmarks)
    })
    const scope = effectScope(true)
    const [a, b, c, d] = scope.run(() => [
        use(() => ({ dataStore, workspacesStore: {}, effectiveProjectId: 'p', activeWorkspaceId: null, showAll: false })),
        use(() => ({ dataStore, workspacesStore: {}, effectiveProjectId: 'p', activeWorkspaceId: null, showAll: false })),
        use(() => ({ dataStore, workspacesStore: {}, effectiveProjectId: 'p', activeWorkspaceId: null, showAll: true })),
        use(() => ({ dataStore, workspacesStore: {}, effectiveProjectId: 'q', activeWorkspaceId: 'w', showAll: true })),
    ])
    assert.equal(a.value, b.value)
    assert.equal(c.value, d.value)
    assert.equal(calls.length, 2)
    scope.stop()
    assert.equal(a.value.length, 1, 'the last value after disposal')
    assert.ok(Object.isFrozen(NO_BOOKMARKS) && NO_BOOKMARKS.length === 0)
})
