import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed, reactive } from 'vue'
import { artifactBookmarkRouteLocation } from '../utils/artifactBookmark.js'

// Same harness as ProjectViewRail.test.js: run the real <script setup> code.
const source = readFileSync(new URL('./ProjectView.vue', import.meta.url), 'utf8')
const script = source.match(/<script setup>([\s\S]*?)<\/script>/)[1]
const body = name => {
    const start = script.indexOf(`function ${name}(`)
    assert.ok(start >= 0, name)
    return script.slice(start, script.indexOf('\n}', start) + 2)
}
const line = prefix => {
    const start = script.indexOf(prefix)
    assert.ok(start >= 0, prefix)
    return script.slice(start, script.indexOf('\n', start))
}
const setup = [
    line('const projectId = computed('),
    line('const isAllProjectsMode = computed('),
    line('const activeWorkspaceId = computed('),
    line('const queryWithWorkspace = '),
    body('switchToArtifacts'),
    body('onArtifactBookmarkSelect'),
].join('\n')

function select(route, bookmark) {
    const pushes = []
    runInNewContext(`${setup}\nonArtifactBookmarkSelect(bookmark)`, {
        computed,
        route: reactive(route),
        // Clone into this realm: objects built in the VM context fail deepStrictEqual.
        router: { push: location => pushes.push(structuredClone(location)) },
        artifactBookmarkRouteLocation,
        bookmark,
    })
    return pushes
}

test('clicking the open bookmark in all-projects mode returns to the board with the workspace', () => {
    const route = { name: 'projects-artifacts', params: { bookmarkId: '5' }, query: { workspace: 'w' } }
    assert.deepEqual(select(route, { id: 5, project_id: 'p' }), [{ name: 'projects-artifacts', query: { workspace: 'w' } }])
})

test('clicking the open bookmark in a project returns to the project board', () => {
    const route = { name: 'project-artifacts', params: { projectId: 'p', bookmarkId: '5' }, query: {} }
    assert.deepEqual(select(route, { id: 5, project_id: 'p' }), [{ name: 'project-artifacts', params: { projectId: 'p' } }])
})

test('clicking another bookmark opens it', () => {
    for (const route of [
        { name: 'projects-artifacts', params: { bookmarkId: '5' }, query: { workspace: 'w' } },
        { name: 'project-artifacts', params: { projectId: 'p', bookmarkId: '5' }, query: {} },
        { name: 'project-artifacts', params: { projectId: 'p' }, query: {} },
    ]) {
        const bookmark = { id: 6, project_id: 'p' }
        assert.deepEqual(select(route, bookmark), [artifactBookmarkRouteLocation(bookmark, route)])
    }
})
