// GitPanel wiring of the diff refresh decision. The functions are extracted
// from GitPanel.vue's source and run against a fake apiFetch, with the module
// state (lastDiffTokens, lastIndexDiff) shared between them as in the component.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { diffTokenFor, indexDiffRecord, shouldRefetchIndexDiff, splitIndexFilesPayload } from './gitIndexDiffRefresh.js'

const SOURCE = readFileSync(new URL('../components/git/GitPanel.vue', import.meta.url), 'utf8')

function extract(name) {
    const marker = SOURCE.includes(`async function ${name}(`) ? `async function ${name}(` : `function ${name}(`
    const start = SOURCE.indexOf(marker)
    const end = SOURCE.indexOf('\n}', start) + 2
    assert.ok(start >= 0 && end > start, `${name} not found in GitPanel.vue`)
    return SOURCE.slice(start, end)
}

const FUNCTIONS = ['indexFilesUrl', 'indexFileDiffUrl', 'currentDiffToken', 'fetchIndexFiles', 'refreshIndexFiles', 'fetchDiff']

const FILE = 'a.txt'
const TREE = { name: 'Uncommitted files', type: 'directory', children: [{ name: FILE, type: 'file', unstaged_status: 'modified' }] }

/** Build the panel functions with a fake backend. `index` and `diff` are swappable responders. */
function makePanel() {
    const backend = {
        tokens: { [FILE]: 'T1' },
        indexResponse: null,   // null → normal response built from `tokens`
        diffGate: null,        // a promise the next diff response waits for
        diffRequests: [],
        diffPlan: [],          // per-request steps: { gate, fail }
    }
    const ref = value => ({ value })
    const deps = {
        apiPrefix: ref('/api/projects/p'),
        appendGitDir: url => url,
        apiFetch: async (url) => {
            if (url.includes('/git-index-files/')) {
                if (backend.indexResponse) return backend.indexResponse()
                const body = { stats: { modified: 1 }, tree: TREE }
                if (url.includes('diff_tokens=1')) body.diff_tokens = { ...backend.tokens }
                return { ok: true, json: async () => body }
            }
            backend.diffRequests.push(url)
            const gate = backend.diffGate
            if (gate) await gate
            const step = backend.diffPlan.shift()
            if (step?.gate) await step.gate
            if (step?.fail) throw new Error('network')
            return { ok: true, json: async () => ({ original: 'a', modified: 'b', binary: false, error: null }) }
        },
        indexFilesData: ref(null), commitFilesLoading: ref(false),
        selectedFile: ref(FILE), selectedFilePath: ref(`/repo/${FILE}`), selectedCommit: ref(null),
        fileTreePanelRef: ref(null), nextTick: async () => {},
        diffData: ref(null), diffLoading: ref(false), diffError: ref(null), diffTooLarge: ref(false),
        isViewingIndex: ref(true),
        remoteUiMessage: (data, fallback) => fallback, localUiMessage: key => key,
        splitIndexFilesPayload, diffTokenFor, indexDiffRecord, shouldRefetchIndexDiff,
    }
    const body = `let lastDiffTokens = null\nlet lastIndexDiff = null\n${FUNCTIONS.map(extract).join('\n')}\n`
        + `return { ${FUNCTIONS.join(', ')}, state: () => ({ lastDiffTokens, lastIndexDiff }) }`
    const panel = new Function(...Object.keys(deps), body)(...Object.values(deps))
    return { panel, backend }
}

/** Let a fire-and-forget fetchDiff settle. */
const settle = () => new Promise(resolve => setTimeout(resolve, 0))

async function poll(panel, options) {
    await panel.refreshIndexFiles({ silent: true, ...options })
    await settle()
}

test('an unchanged token skips the diff; a changed token fetches it', async () => {
    const { panel, backend } = makePanel()
    await poll(panel)
    assert.equal(backend.diffRequests.length, 1)  // nothing recorded yet
    await poll(panel)
    await poll(panel)
    assert.equal(backend.diffRequests.length, 1)
    backend.tokens[FILE] = 'T2'
    await poll(panel)
    assert.equal(backend.diffRequests.length, 2)
    assert.equal(panel.state().lastIndexDiff.token, 'T2')
})

test('the record holds the token from before the diff request, not after', async () => {
    const { panel, backend } = makePanel()
    await poll(panel)  // tokens T1 known, diff fetched with T1
    // The file changes while a diff request is in flight: the index fetch
    // learns T2 before the (older) diff response arrives.
    let release
    backend.diffGate = new Promise(resolve => { release = resolve })
    const inFlight = panel.fetchDiff(FILE)
    backend.tokens[FILE] = 'T2'
    await panel.fetchIndexFiles({ withDiffTokens: true })
    release()
    await inFlight
    backend.diffGate = null
    assert.equal(panel.state().lastIndexDiff.token, 'T1')
    const before = backend.diffRequests.length
    await poll(panel)
    assert.equal(backend.diffRequests.length, before + 1)  // T2 ≠ T1: fetched again
})

test('forceDiff always fetches, and user actions pass it', async () => {
    const { panel, backend } = makePanel()
    await poll(panel)
    await poll(panel)
    assert.equal(backend.diffRequests.length, 1)
    await poll(panel, { forceDiff: true })
    assert.equal(backend.diffRequests.length, 2)
    // Refresh button and stage/unstage/discard.
    assert.match(SOURCE, /@refresh="refreshIndexFiles\(\{ forceDiff: true \}\)"/)
    assert.match(extract('handleGitAction'), /await refreshIndexFiles\(\{ forceDiff: true \}\)/)
})

test('a failed index fetch forgets the tokens, so the diff is fetched as before', async () => {
    for (const failure of [
        () => ({ ok: false, json: async () => ({}) }),
        () => { throw new Error('network') },
    ]) {
        const { panel, backend } = makePanel()
        await poll(panel)
        await poll(panel)
        assert.equal(backend.diffRequests.length, 1)
        backend.indexResponse = failure
        await poll(panel)
        assert.equal(panel.state().lastDiffTokens, null)
        assert.equal(backend.diffRequests.length, 2)
    }
})

test('a failed diff fetch is retried on the next poll, even after a concurrent success', async () => {
    const { panel, backend } = makePanel()
    await poll(panel)
    assert.equal(backend.diffRequests.length, 1)
    // Two overlapping diff fetches: the first succeeds, then the second fails.
    let releaseFirst, releaseSecond
    backend.diffPlan = [
        { gate: new Promise(resolve => { releaseFirst = resolve }) },
        { gate: new Promise(resolve => { releaseSecond = resolve }), fail: true },
    ]
    const first = panel.fetchDiff(FILE)
    const second = panel.fetchDiff(FILE)
    await settle()
    releaseFirst()
    await first
    releaseSecond()
    await second
    // The pane shows the error: nothing may claim a fresh diff.
    assert.equal(panel.state().lastIndexDiff, null)
    await poll(panel)
    assert.equal(backend.diffRequests.length, 4)
})
