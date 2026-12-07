import { test } from 'node:test'
import assert from 'node:assert/strict'
import { groupHomeBookmarks } from './homeArtifactGroups.js'

const projects = {
    p1: { name: 'One' },
    p2: { name: 'Two' },
    wt: { name: 'Worktree', worktree_of: 'p1' },
    old: { name: 'Old', archived: true },
}
const workspaces = [{ id: 'w1', name: 'First', projectIds: ['p2'] }, { id: 'w2', name: 'Second', projectIds: ['p2', 'p1'] }]
const context = {
    mainProjectId: id => projects[id]?.worktree_of || id,
    isArchivedProject: id => !!projects[id]?.archived,
    workspaces,
    workspaceContainsProject: (wsId, projectId) => {
        const ws = workspaces.find(w => w.id === wsId)
        const main = projects[projectId]?.worktree_of || projectId
        return ws.projectIds.includes(projectId) || ws.projectIds.includes(main)
    },
    projectName: id => projects[id]?.name ?? id,
    everywhereLabel: 'Everywhere',
}
const shape = groups => groups.map(g => [g.key, g.label, g.bookmarks.map(b => b.id)])

test('every scope has its group: "Everywhere" first, then by newest bookmark', () => {
    const bookmarks = [
        { id: 1, project_id: 'p2', scope: 'project' },
        { id: 2, project_id: 'p1', scope: 'all' },
        { id: 3, project_id: 'p2', scope: 'workspace' },
        { id: 4, project_id: 'p1', scope: 'project' },
        { id: 5, project_id: 'p2', scope: 'project' },
    ]
    assert.deepEqual(shape(groupHomeBookmarks(bookmarks, context)), [
        ['all', 'Everywhere', [2]],
        ['project:p2', 'Two', [1, 5]],
        ['workspace:w1', 'First', [3]],
        ['project:p1', 'One', [4]],
    ])
})

test('a workspace bookmark goes to the first workspace that holds its project, else to its project', () => {
    const bookmarks = [
        { id: 1, project_id: 'p1', scope: 'workspace' },
        { id: 2, project_id: 'lone', scope: 'workspace' },
    ]
    assert.deepEqual(shape(groupHomeBookmarks(bookmarks, context)), [
        ['workspace:w2', 'Second', [1]],
        ['project:lone', 'lone', [2]],
    ])
})

test('a worktree bookmark joins its main repository; an archived project is left out', () => {
    const bookmarks = [
        { id: 1, project_id: 'wt', scope: 'project' },
        { id: 2, project_id: 'old', scope: 'all' },
        { id: 3, project_id: 'p1', scope: 'project' },
    ]
    assert.deepEqual(shape(groupHomeBookmarks(bookmarks, context)), [['project:p1', 'One', [1, 3]]])
})

test('each group carries the icon of its kind: a workspace and a project can share a name', () => {
    const bookmarks = [
        { id: 1, project_id: 'p2', scope: 'workspace' },
        { id: 2, project_id: 'p2', scope: 'project' },
        { id: 3, project_id: 'p2', scope: 'all' },
    ]
    assert.deepEqual(groupHomeBookmarks(bookmarks, context).map(g => [g.key, g.icon]), [
        ['all', 'globe'],
        ['workspace:w1', 'layer-group'],
        ['project:p2', 'folder'],
    ])
})
