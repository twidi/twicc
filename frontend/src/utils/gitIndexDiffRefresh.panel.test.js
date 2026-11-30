// GitPanel wiring of the diff refresh decision and of the conditional polls
// (docs/plans/2026-11-30-git-panel-cached-polling-design.md). The functions
// are extracted from GitPanel.vue's source and run against a fake backend,
// with the module state (lastDiffTokens, lastIndexDiff, the validators, the
// in-place epoch) shared between them as in the component.
//
// Assertions compare identities and short strings only (night rules): never
// deepEqual on the panel state.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { diffTokenFor, indexDiffRecord, shouldRefetchIndexDiff, splitIndexFilesPayload } from './gitIndexDiffRefresh.js'
import {
    GIT_VALIDATOR_KIND, appliedRecord, canSkipApply, conditionalGitFetch, createGitValidators, validatedBody,
} from './gitConditionalFetch.js'

const SOURCE = readFileSync(new URL('../components/git/GitPanel.vue', import.meta.url), 'utf8')

function extract(name) {
    const marker = SOURCE.includes(`async function ${name}(`) ? `async function ${name}(` : `function ${name}(`
    const start = SOURCE.indexOf(marker)
    const end = SOURCE.indexOf('\n}', start) + 2
    assert.ok(start >= 0 && end > start, `${name} not found in GitPanel.vue`)
    return SOURCE.slice(start, end)
}

const FUNCTIONS = [
    'indexFilesUrl', 'indexFileDiffUrl', 'currentDiffToken', 'applyIndexFilesData', 'fetchIndexFiles',
    'refreshIndexFiles', 'fetchDiff', 'refreshGitLog', 'handleTreeDeletedInPlace',
]

const FILE = 'a.txt'
const UNTRACKED = 'new.txt'
const tree = () => ({
    name: 'Uncommitted files', type: 'directory',
    children: [
        { name: FILE, type: 'file', unstaged_status: 'modified' },
        { name: UNTRACKED, type: 'file', unstaged_status: 'untracked' },
    ],
})

/** A small stable digest of a body text (the fake server's ETag). */
function digest(text) {
    let hash = 5381
    for (let i = 0; i < text.length; i++) hash = ((hash * 33) ^ text.charCodeAt(i)) >>> 0
    return hash.toString(16)
}

/** A fake fetch Response. A 304 has no body: its readers throw. */
function fakeResponse(status, text = null, etag = null) {
    const noBody = () => { throw new Error('a 304 has no body') }
    return {
        ok: status >= 200 && status < 300,
        status,
        headers: { get: name => (name.toLowerCase() === 'etag' ? etag : null) },
        text: text === null ? noBody : async () => text,
        json: text === null ? noBody : async () => JSON.parse(text),
    }
}

/** Build the panel functions with a fake backend. */
function makePanel() {
    const backend = {
        tokens: { [FILE]: 'T1' },
        index: { stats: { modified: 1, untracked: 1 }, tree: tree() },  // null: clean tree
        log: { entries: [{ hash: 'h1', message: 'one' }], branches: ['main'], current_branch: 'main', head_commit_hash: 'h1', has_more: false },
        etags: true,           // false: an old backend (no ETag)
        indexResponse: null,   // a responder that replaces the server for index requests
        indexPlan: [],         // per index request steps: { gate, fail }
        logPlan: [],           // per git-log request steps: { gate, fail }
        diffGate: null,        // a promise the next diff response waits for
        diffRequests: [],
        diffPlan: [],          // per-request steps: { gate, fail }
        indexRequests: [],     // [url, init] of each index request
        logRequests: [],
        parses: 0,             // validated bodies parsed by the panel (304, step 3)
    }
    const ref = value => ({ value })
    const gitDir = ref('')

    /** The fake server: today's body, its ETag, 304 when If-None-Match names it. */
    function serve(body, init) {
        const text = JSON.stringify(body)
        const etag = `W/"g1-${digest(text)}"`
        if (backend.etags && init?.headers?.['If-None-Match'] === etag) return fakeResponse(304, null, etag)
        return fakeResponse(200, text, backend.etags ? etag : null)
    }

    const appendGitDir = url => (gitDir.value ? `${url}${url.includes('?') ? '&' : '?'}git_dir=${gitDir.value}` : url)
    const deps = {
        apiPrefix: ref('/api/projects/p'),
        appendGitDir,
        apiUrl: { get value() { return appendGitDir('/api/projects/p/git-log/') } },
        apiFetch: async (url, init) => {
            if (url.includes('/git-index-files/')) {
                backend.indexRequests.push([url, init])
                const step = backend.indexPlan.shift()
                if (step?.gate) await step.gate
                if (step?.fail) return fakeResponse(500, '{"error":"x"}')
                if (backend.indexResponse) return backend.indexResponse()
                const body = backend.index ? { ...backend.index } : null
                if (body && url.includes('diff_tokens=1')) body.diff_tokens = { ...backend.tokens }
                return serve(body, init)
            }
            if (url.includes('/git-log/')) {
                backend.logRequests.push([url, init])
                const step = backend.logPlan.shift()
                if (step?.gate) await step.gate
                if (step?.fail) return fakeResponse(500, '{"error":"x"}')
                return serve({ ...backend.log, index_files: backend.index }, init)
            }
            backend.diffRequests.push(url)
            const gate = backend.diffGate
            if (gate) await gate
            const step = backend.diffPlan.shift()
            if (step?.gate) await step.gate
            if (step?.fail) throw new Error('network')
            return { ok: true, status: 200, json: async () => ({ original: 'a', modified: 'b', binary: false, error: null }) }
        },
        indexFilesData: ref(null), commitFilesLoading: ref(false),
        entries: ref([]), branches: ref([]), currentBranch: ref(''), headCommitHash: ref(''), hasMore: ref(false),
        refreshing: ref(false),
        selectedFile: ref(FILE), selectedFilePath: ref(`/repo/${FILE}`), selectedCommit: ref(null),
        fileTreePanelRef: ref(null), nextTick: async () => {},
        diffData: ref(null), diffLoading: ref(false), diffError: ref(null), diffTooLarge: ref(false),
        isViewingIndex: ref(true),
        remoteUiMessage: (data, fallback) => fallback, localUiMessage: key => key,
        splitIndexFilesPayload, diffTokenFor, indexDiffRecord, shouldRefetchIndexDiff,
        GIT_VALIDATOR_KIND, appliedRecord, canSkipApply, conditionalGitFetch,
        validatedBody: validator => { backend.parses++; return validatedBody(validator) },
        toRaw: value => value,
    }
    const body = 'let lastDiffTokens = null\nlet lastIndexDiff = null\nlet inPlaceEpoch = 0\nlet gitLogInFlight = false\n'
        + 'const gitValidators = createGitValidators()\n'
        + `${FUNCTIONS.map(extract).join('\n')}\n`
        + `return { ${FUNCTIONS.join(', ')}, state: () => ({ lastDiffTokens, lastIndexDiff, inPlaceEpoch, gitLogInFlight, gitValidators }) }`
    const panel = new Function('createGitValidators', ...Object.keys(deps), body)(createGitValidators, ...Object.values(deps))
    return { panel, backend, deps, gitDir }
}

/** Let a fire-and-forget fetchDiff settle. */
const settle = () => new Promise(resolve => setTimeout(resolve, 0))

async function poll(panel, options) {
    await panel.refreshIndexFiles({ silent: true, ...options })
    await settle()
}

/** A gate for one request, and its release function. */
function gate() {
    let release
    const promise = new Promise(resolve => { release = resolve })
    return { gate: promise, release }
}

/** File names in the panel's index tree. */
const names = data => (data?.tree?.children ?? []).map(child => child.name).join(',')

// ── Diff refresh decision ───────────────────────────────────────────────────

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
        () => fakeResponse(500, '{}'),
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

// ── Conditional requests ────────────────────────────────────────────────────

const PANE = { name: 'pane', run: panel => panel.fetchIndexFiles({ withDiffTokens: true }) }
const LABEL = { name: 'label', run: panel => panel.fetchIndexFiles() }

test('no validator: the first request is unconditional; then If-None-Match is the ETag verbatim', async () => {
    const { panel, backend } = makePanel()
    await PANE.run(panel)
    assert.equal(backend.indexRequests[0][1], undefined)
    const etag = panel.state().gitValidators.paneIndex.etag
    assert.ok(etag.startsWith('W/"g1-'))
    await PANE.run(panel)
    assert.equal(backend.indexRequests[1][1].headers['If-None-Match'], etag)
    assert.equal(backend.indexRequests[1][1].cache, 'no-store')
})

for (const kind of [PANE, LABEL]) {
    test(`${kind.name} 304, fast path: no parse, no change, the state keeps its identity`, async () => {
        const { panel, backend, deps } = makePanel()
        assert.equal(await kind.run(panel), true)
        const data = deps.indexFilesData.value
        assert.equal(await kind.run(panel), false)
        assert.equal(deps.indexFilesData.value, data)
        assert.equal(backend.parses, 0)
    })

    test(`${kind.name} 304 after another writer changed the state applies the validated body`, async () => {
        const { panel, backend, deps } = makePanel()
        await kind.run(panel)
        const expected = JSON.stringify(deps.indexFilesData.value)
        deps.indexFilesData.value = { stats: {}, tree: { name: 'other', children: [] } }  // e.g. a git-log refresh
        assert.equal(await kind.run(panel), true)
        assert.equal(backend.parses, 1)
        assert.equal(JSON.stringify(deps.indexFilesData.value), expected)
        // Recorded: the next 304 takes the fast path.
        const data = deps.indexFilesData.value
        assert.equal(await kind.run(panel), false)
        assert.equal(deps.indexFilesData.value, data)
        assert.equal(backend.parses, 1)
    })

    test(`${kind.name}: overlapping 200 and 304 end on the last response, then on the current validator`, async () => {
        for (const order of ['304 first', '200 first']) {
            const { panel, backend, deps } = makePanel()
            await kind.run(panel)  // V0, body B0
            const b0 = JSON.stringify(deps.indexFilesData.value)
            const r1Gate = gate()
            const r2Gate = gate()
            backend.indexPlan = [r1Gate, r2Gate]
            const r1 = kind.run(panel)  // both leave with V0
            const r2 = kind.run(panel)
            await settle()
            let b1
            if (order === '304 first') {
                r1Gate.release()        // B0 → 304
                await r1
                backend.index = { stats: { modified: 2 }, tree: tree() }
                r2Gate.release()        // B1 → 200
                await r2
                b1 = JSON.stringify(deps.indexFilesData.value)
                assert.notEqual(b1, b0)
            } else {
                backend.index = { stats: { modified: 2 }, tree: tree() }
                r2Gate.release()        // B1 → 200 (V1)
                await r2
                b1 = JSON.stringify(deps.indexFilesData.value)
                backend.index = { stats: { modified: 1, untracked: 1 }, tree: tree() }
                r1Gate.release()        // B0 → 304 against V0
                await r1
                assert.equal(JSON.stringify(deps.indexFilesData.value), b0)
                backend.index = { stats: { modified: 2 }, tree: tree() }
            }
            // One more request with the current validator (V1), answered 304.
            await kind.run(panel)
            const [, init] = backend.indexRequests.at(-1)
            assert.ok(init?.headers?.['If-None-Match'], order)
            assert.equal(JSON.stringify(deps.indexFilesData.value), b1, order)
        }
    })

    test(`${kind.name}: a 200 without ETag drops the validator; the next request is unconditional`, async () => {
        const { panel, backend, deps } = makePanel()
        await kind.run(panel)
        backend.etags = false
        await kind.run(panel)
        assert.ok(backend.indexRequests[1][1])           // sent with V0
        assert.equal(backend.indexRequests[2], undefined)
        await kind.run(panel)
        assert.equal(backend.indexRequests[2][1], undefined)
        assert.equal(names(deps.indexFilesData.value), `${FILE},${UNTRACKED}`)
    })

    test(`${kind.name}: an error or a network failure drops the validator`, async () => {
        for (const failure of ['error', 'network']) {
            const { panel, backend } = makePanel()
            await kind.run(panel)
            if (failure === 'error') {
                backend.indexPlan = [{ fail: true }]
                assert.equal(await kind.run(panel), false)
            } else {
                backend.indexResponse = () => { throw new Error('network') }
                await assert.rejects(kind.run(panel))
                backend.indexResponse = null
            }
            await kind.run(panel)
            assert.equal(backend.indexRequests[2][1], undefined, failure)
        }
    })
}

test('pane 304: the diff decision equals the one of an identical 200', async () => {
    const { panel, backend } = makePanel()
    await poll(panel)
    await poll(panel)  // 304, fast path: the token is restored, no diff fetch
    assert.equal(backend.indexRequests[1][1].headers['If-None-Match'].startsWith('W/'), true)
    assert.equal(backend.diffRequests.length, 1)
    assert.equal(panel.state().lastDiffTokens.tokens[FILE], 'T1')
    // A file without a token: the diff is fetched on every refresh, 304 or not.
    const fresh = makePanel()
    fresh.backend.tokens = {}
    await poll(fresh.panel)
    await poll(fresh.panel)
    await poll(fresh.panel)
    assert.equal(fresh.backend.indexRequests[2][1].headers['If-None-Match'].startsWith('W/'), true)
    assert.equal(fresh.backend.diffRequests.length, 3)
})

test('pane 304 through step 3 also restores the tokens', async () => {
    const { panel, backend, deps } = makePanel()
    await poll(panel)
    deps.indexFilesData.value = null
    await poll(panel)
    assert.equal(backend.parses, 1)
    assert.equal(panel.state().lastDiffTokens.tokens[FILE], 'T1')
    assert.equal(backend.diffRequests.length, 1)
})

test('clean tree: a validated null body is recorded, and the 304 takes the fast path', async () => {
    const { panel, backend, deps } = makePanel()
    backend.index = null
    deps.indexFilesData.value = { stats: {}, tree: tree() }
    assert.equal(await PANE.run(panel), true)
    assert.equal(deps.indexFilesData.value, null)
    const applied = panel.state().gitValidators.paneIndex.applied
    assert.notEqual(applied, null)
    assert.equal(applied.state.indexFilesData, null)
    assert.equal(await PANE.run(panel), false)
    assert.equal(backend.parses, 0)
    assert.equal(deps.indexFilesData.value, null)
})

test('root guard: a 304 for the previous root has no effect', async () => {
    for (const kind of [PANE, LABEL]) {
        const { panel, backend, deps, gitDir } = makePanel()
        await kind.run(panel)
        const data = deps.indexFilesData.value
        const g = gate()
        backend.indexPlan = [g]
        const inFlight = kind.run(panel)
        await settle()
        gitDir.value = '/other'  // the root changes while the request is in flight
        g.release()
        assert.equal(await inFlight, false)
        assert.equal(deps.indexFilesData.value, data)
        assert.equal(panel.state().lastDiffTokens, null, kind.name)
        assert.equal(backend.parses, 0)
    }
})

test('root guard: a guarded 200 leaves no applied; back on that root a 304 applies the body', async () => {
    for (const kind of [PANE, LABEL]) {
        const { panel, backend, deps, gitDir } = makePanel()
        const g = gate()
        backend.indexPlan = [g]
        const inFlight = kind.run(panel)
        await settle()
        gitDir.value = '/other'
        g.release()
        assert.equal(await inFlight, false)
        assert.equal(deps.indexFilesData.value, null)
        const validator = panel.state().gitValidators[kind === PANE ? 'paneIndex' : 'labelIndex']
        assert.equal(validator.applied, null)
        gitDir.value = ''  // back on the first root
        assert.equal(await kind.run(panel), true)
        assert.equal(backend.parses, 1)
        assert.equal(names(deps.indexFilesData.value), `${FILE},${UNTRACKED}`)
        if (kind === PANE) assert.equal(panel.state().lastDiffTokens.tokens[FILE], 'T1')
    }
})

// ── git-log ─────────────────────────────────────────────────────────────────

test('git-log 304, fast path: entries, branches and the index keep their identity', async () => {
    const { panel, backend, deps } = makePanel()
    await panel.refreshGitLog({ silent: false })
    assert.equal(backend.logRequests[0][1], undefined)
    const before = [deps.entries.value, deps.branches.value, deps.indexFilesData.value]
    assert.equal(deps.entries.value[0].hash, 'h1')
    await panel.refreshGitLog({ silent: false })
    assert.ok(backend.logRequests[1][1].headers['If-None-Match'].startsWith('W/"g1-'))
    assert.equal(backend.logRequests[1][1].cache, 'no-store')
    assert.equal(deps.entries.value, before[0])
    assert.equal(deps.branches.value, before[1])
    assert.equal(deps.indexFilesData.value, before[2])
    assert.equal(backend.parses, 0)
    assert.equal(deps.refreshing.value, false)
    assert.equal(panel.state().gitLogInFlight, false)
})

test('git-log 304 after another writer changed the state applies the validated body', async () => {
    // Each writer changes one value of the git-log state only.
    for (const writer of ['entries', 'index', 'branch', 'branches', 'headCommitHash', 'hasMore']) {
        const { panel, backend, deps } = makePanel()
        await panel.refreshGitLog({ silent: true })
        if (writer === 'entries') deps.entries.value = []
        if (writer === 'index') deps.indexFilesData.value = null
        if (writer === 'branch') deps.currentBranch.value = ''
        if (writer === 'branches') deps.branches.value = []
        if (writer === 'headCommitHash') deps.headCommitHash.value = ''
        if (writer === 'hasMore') deps.hasMore.value = true
        await panel.refreshGitLog({ silent: true })
        assert.equal(backend.parses, 1, writer)
        assert.equal(deps.entries.value.map(entry => entry.hash).join(','), 'h1')
        assert.equal(names(deps.indexFilesData.value), `${FILE},${UNTRACKED}`)
        assert.equal(deps.currentBranch.value, 'main')
        assert.equal(deps.branches.value.join(','), 'main', writer)
        assert.equal(deps.headCommitHash.value, 'h1', writer)
        assert.equal(deps.hasMore.value, false, writer)
        // Recorded again: the next 304 takes the fast path.
        await panel.refreshGitLog({ silent: true })
        assert.equal(backend.parses, 1, writer)
    }
})

test('git-log: a body change gives a 200 that replaces the validator', async () => {
    const { panel, backend, deps } = makePanel()
    await panel.refreshGitLog({ silent: true })
    const v0 = panel.state().gitValidators.gitLog
    backend.log = { ...backend.log, entries: [{ hash: 'h2', message: 'two' }, ...backend.log.entries], head_commit_hash: 'h2' }
    await panel.refreshGitLog({ silent: true })
    assert.notEqual(panel.state().gitValidators.gitLog, v0)
    assert.equal(deps.entries.value.map(entry => entry.hash).join(','), 'h2,h1')
    assert.equal(deps.headCommitHash.value, 'h2')
})

test('git-log: an error drops the validator and resets the flags', async () => {
    const { panel, backend, deps } = makePanel()
    await panel.refreshGitLog({ silent: true })
    backend.logPlan = [{ fail: true }]
    await panel.refreshGitLog({ silent: false })
    assert.equal(panel.state().gitValidators.gitLog, null)
    assert.equal(deps.refreshing.value, false)
    assert.equal(panel.state().gitLogInFlight, false)
    await panel.refreshGitLog({ silent: true })
    assert.equal(backend.logRequests[2][1], undefined)
})

// ── In-place delete guard ───────────────────────────────────────────────────

/** Splice the untracked file out of the shown tree, in place, as FileTreePanel's onDeleted does. */
function spliceUntracked(deps) {
    const children = deps.indexFilesData.value.tree.children
    children.splice(children.findIndex(child => child.name === UNTRACKED), 1)
}

const KINDS = [
    PANE,
    LABEL,
    { name: 'git-log', run: panel => panel.refreshGitLog({ silent: true }) },
]

for (const kind of KINDS) {
    test(`${kind.name}: after an in-place delete, a 304 shows the recreated file again`, async () => {
        const { panel, backend, deps } = makePanel()
        await kind.run(panel)
        spliceUntracked(deps)
        panel.handleTreeDeletedInPlace()
        assert.equal(panel.state().inPlaceEpoch, 1)
        // The file is recreated: the body is byte-identical, the server answers 304.
        await kind.run(panel)
        assert.equal(backend.parses, 1)
        assert.equal(names(deps.indexFilesData.value), `${FILE},${UNTRACKED}`)
    })
}

test('pane: a delete while a request holds a detached validator (tokens-only 200 in between)', async () => {
    const { panel, backend, deps } = makePanel()
    await PANE.run(panel)  // V0
    const r1Gate = gate()
    backend.indexPlan = [r1Gate]
    const r1 = PANE.run(panel)  // R1 leaves with V0
    await settle()
    backend.tokens = { [FILE]: 'T2' }
    await PANE.run(panel)       // R2 leaves with V0, gets a tokens-only 200 (V1): the state keeps its identity
    assert.equal(backend.parses, 0)
    spliceUntracked(deps)
    panel.handleTreeDeletedInPlace()
    backend.tokens = { [FILE]: 'T1' }  // the body is V0's again
    r1Gate.release()                   // R1 → 304 against V0
    await r1
    assert.ok(backend.indexRequests[1][1].headers['If-None-Match'])
    assert.equal(backend.parses, 1)
    assert.equal(names(deps.indexFilesData.value), `${FILE},${UNTRACKED}`)
})

test('label: a delete while a request holds a dropped validator (error in between)', async () => {
    const { panel, backend, deps } = makePanel()
    await LABEL.run(panel)  // V0
    const r1Gate = gate()
    backend.indexPlan = [r1Gate, { fail: true }]
    const r1 = LABEL.run(panel)  // R1 leaves with V0
    await settle()
    await LABEL.run(panel)       // R2 leaves with V0, gets an error: V0 dropped
    assert.equal(panel.state().gitValidators.labelIndex, null)
    spliceUntracked(deps)
    panel.handleTreeDeletedInPlace()
    r1Gate.release()             // R1 → 304 against V0
    await r1
    assert.equal(backend.parses, 1)
    assert.equal(names(deps.indexFilesData.value), `${FILE},${UNTRACKED}`)
})

test('the template wires FileTreePanel\'s deleted event to the epoch handler', () => {
    assert.match(SOURCE, /@deleted="handleTreeDeletedInPlace"/)
})

test('each GitPanel instance holds its own validators', () => {
    assert.match(SOURCE, /\nconst gitValidators = createGitValidators\(\)\n/)
    assert.match(SOURCE, /\nlet inPlaceEpoch = 0\n/)
})

test('FileTreePanel emits deleted after an in-place splice, in git mode only', () => {
    const source = readFileSync(new URL('../components/files/FileTreePanel.vue', import.meta.url), 'utf8')
    const start = source.indexOf('function onDeleted(')
    const onDeletedSource = source.slice(start, source.indexOf('\n}', start) + 2)
    for (const [mode, found, expected] of [
        ['git', true, 'splice,deleted:/repo/x'],
        ['files', true, 'splice'],
        ['git', false, 'refresh'],
    ]) {
        const log = []
        const parent = { children: { splice: () => log.push('splice') } }
        const deps = {
            props: { mode },
            selectedAbsPath: { value: null },
            selectedFile: { value: null },
            findNodeInTree: () => (found ? { parent, index: 0 } : null),
            emit: (name, payload) => log.push(payload ? `${name}:${payload.path}` : name),
        }
        const onDeleted = new Function(...Object.keys(deps), `${onDeletedSource}\nreturn onDeleted`)(...Object.values(deps))
        onDeleted({ path: '/repo/x' })
        assert.equal(log.join(','), expected, `${mode} ${found}`)
    }
})
