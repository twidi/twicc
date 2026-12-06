// A projectless session hides its session folder: the header shows no directory,
// and before the folder exists (a draft) the session shows the Chat tab only.
// The computeds are extracted from the SFC sources and run in a small scope.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed, reactive } from 'vue'
import { isProjectlessSession } from '../../../utils/projectless.js'

const header = readFileSync(new URL('./SessionHeader.vue', import.meta.url), 'utf8')
const view = readFileSync(new URL('../../../views/SessionView.vue', import.meta.url), 'utf8')

function headerDirectory(row, project = { directory: '/repo', git_root: '/repo' }) {
    const code = header.match(/const displayDirectory = computed\([^]*?\n\}\)\n/)?.[0]
    assert.ok(code, 'the header computes its directory')
    const parts = header.match(/const displayDirectoryParts = computed\([^]*?\n\}\)\n/)?.[0]
    assert.ok(parts, 'the header splits its directory')
    const session = computed(() => row)
    const store = { getProject: () => project }
    return runInNewContext(`${code}${parts}; ({ displayDirectory, displayDirectoryParts })`,
        { computed, session, store, isProjectlessSession })
}

test('the header shows no directory for a projectless session, draft or not', () => {
    const projectless = { project_id: 'projectless', projectless_folder: '/data/projectless/abc123', cwd: '/data/projectless/abc123' }
    assert.equal(headerDirectory(projectless).displayDirectory.value, null)
    assert.equal(headerDirectory({ ...projectless, draft: true, cwd: null }).displayDirectory.value, null)
    assert.equal(headerDirectory({ ...projectless, git_directory: '/data/projectless/abc123/repo' }).displayDirectory.value, null)
    // The template shows the row only with a directory or a branch.
    assert.match(header, /<span v-if="displayDirectory" [^>]*class="git-info-item git-directory"/)
})

test('any other session keeps its directory, with the last folder emphasized', () => {
    const { displayDirectory, displayDirectoryParts } = headerDirectory({ project_id: 'p', cwd: '/home/dev/app' })
    assert.equal(displayDirectory.value, '/home/dev/app')
    assert.equal(displayDirectoryParts.value.head, '/home/dev/')
    assert.equal(displayDirectoryParts.value.last, 'app')
    assert.equal(headerDirectory({ project_id: 'p', draft: true }).displayDirectory.value, '/repo')
    assert.doesNotMatch(header, /ProjectlessPathText/)
})

test('a projectless session without its folder shows the Chat tab only', () => {
    const code = view.match(/const isChatOnly = computed\([^\n]*\n/)?.[0]
    assert.ok(code, 'the view computes the chat-only state')
    const row = reactive({ project_id: 'projectless', draft: true, projectless_folder: null })
    const session = computed(() => row)
    const { isChatOnly } = runInNewContext(`${code}; ({ isChatOnly })`, { computed, session, isProjectlessSession })
    assert.equal(isChatOnly.value, true)
    // The row update that brings the folder restores the tool tabs.
    row.projectless_folder = '/data/projectless/abc123'
    assert.equal(isChatOnly.value, false)
    row.project_id = 'p'
    row.projectless_folder = null
    assert.equal(isChatOnly.value, false)

    // Every tool tab's presence goes through the chat-only gate, and the always-present
    // tabs mount their panel only when present.
    assert.match(view, /\]\.map\(\(tab\) => \(\{ \.\.\.tab, present: \(\) => !isChatOnly\.value && tab\.present\(\) \}\)\)/)
    for (const tab of ['files', 'terminal', 'browser']) {
        assert.ok(view.includes(`<Teleport v-if="isToolTabPresent('${tab}')"`), `${tab} panel gated`)
        assert.ok(view.includes(`<wa-tab-panel v-if="isToolTabPresent('${tab}') && showInCenter('${tab}')"`), `${tab} tab gated`)
    }
    assert.doesNotMatch(view, /noFolderYet|tool-empty-state/)
})

test('a chat-only session hides the layout menu next to the tabs', () => {
    // The fixed nav cluster holds the LayoutMenu and the maximize button. It is the only place
    // that renders LayoutMenu, and it shares the chat-only gate of the tool tabs, so it comes
    // back with them once the session has its folder.
    const cluster = view.match(/<div\s+v-if="([^"]*)"\s+ref="layoutNavClusterEl"[^]*?<\/div>/)
    assert.ok(cluster, 'the view renders the layout nav cluster')
    assert.equal(cluster[1], '!layoutTabsMode && !isChatOnly')
    assert.ok(cluster[0].includes('<LayoutMenu '), 'the layout menu sits in the gated cluster')
    assert.equal(view.match(/<LayoutMenu /g)?.length, 1)
})
