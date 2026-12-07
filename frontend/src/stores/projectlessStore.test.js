import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { createPinia, defineStore } from 'pinia'
import { computed, nextTick, reactive } from 'vue'
import { PROJECTLESS_PROJECT_ID } from '../constants.js'
import { isProjectlessProjectId, isProjectlessSession } from '../utils/projectless.js'
import { resolveProjectTrust } from '../utils/trust.js'
import { createProjectLists } from '../utils/projectLists.js'

// Execute the production getters and actions with Pinia, in the style of
// projectDisplayName.test.js. The full store requires the browser.
const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')

/** One `name: …,` / `name(…) { … },` member of the store, by bracket balance. */
function member(name) {
    const start = source.search(new RegExp(`\\n        ${name}[:(]`))
    assert.ok(start >= 0, `missing store member ${name}`)
    let depth = 0
    for (let i = start + 1; i < source.length; i++) {
        const char = source[i]
        if (char === '(' || char === '{' || char === '[') depth++
        else if (char === ')' || char === '}' || char === ']') depth--
        else if (char === ',' && depth === 0) return source.slice(start + 1, i + 1)
    }
    throw new Error(`unterminated store member ${name}`)
}

const settings = reactive({ isProjectlessTrustByDefault: false })
const scope = {
    PROJECTLESS_PROJECT_ID,
    isProjectlessProjectId,
    isProjectlessSession,
    resolveProjectTrust,
    useSettingsStore: () => settings,
}
const names = (list) => list.map(member).join('\n')
const getters = runInNewContext(`({ ${names(['getProject', 'projectlessProject', 'isSessionTargetProject', 'isSessionUntrusted', 'untrustedProjectIds'])} })`, scope)
const actions = runInNewContext(`({ ${names(['setProjectlessRoot', 'setProjectlessTrustedFolders', 'updateProjectlessFolder', 'setDraftProjectlessFolder'])} })`, scope)

const savedDrafts = []
const useStore = defineStore('projectless-store-test', {
    state: () => ({ projects: {}, sessions: {}, projectless: { root: null, trustedFolders: new Set() } }),
    getters,
    // Stub of the IndexedDB writer that `setDraftProjectlessFolder` calls.
    actions: { ...actions, _saveDraftToIndexedDB(id) { savedDrafts.push(id) } },
})

const ROOT = '/data/projectless'
const FOLDER = `${ROOT}/ab12cd`

function makeStore() {
    const store = useStore(createPinia())
    store.projects = {
        [PROJECTLESS_PROJECT_ID]: { id: PROJECTLESS_PROJECT_ID, directory: null, trust: null, projectless: true, projectless_root: false },
        '-trusted': { id: '-trusted', directory: '/w/trusted', trust: true, trust_propagation: false },
        '-untrusted': { id: '-untrusted', directory: '/w/untrusted', trust: false, trust_propagation: false },
        '-unknown': { id: '-unknown', directory: '/w/unknown', trust: null },
        '-root': { id: '-root', directory: ROOT, trust: null, projectless_root: true },
        '-archived': { id: '-archived', directory: '/w/archived', trust: true, archived: true },
    }
    store.setProjectlessRoot(ROOT)
    store.setProjectlessTrustedFolders([FOLDER])
    settings.isProjectlessTrustByDefault = false
    return store
}

test('the root is stored', () => {
    const store = makeStore()
    assert.equal(store.projectless.root, ROOT)
    assert.equal(store.projectlessProject.id, PROJECTLESS_PROJECT_ID)
})

test('a projectless session follows the decision of its folder', () => {
    const store = makeStore()
    assert.equal(store.isSessionUntrusted({ project_id: PROJECTLESS_PROJECT_ID, projectless_folder: FOLDER }), false)
    assert.equal(store.isSessionUntrusted({ project_id: PROJECTLESS_PROJECT_ID, projectless_folder: `${ROOT}/zz99yy` }), true)
    // The global setting never overrides an existing folder decision.
    settings.isProjectlessTrustByDefault = true
    assert.equal(store.isSessionUntrusted({ project_id: PROJECTLESS_PROJECT_ID, projectless_folder: `${ROOT}/zz99yy` }), true)
})

test('a projectless session without a folder follows the global setting', () => {
    const store = makeStore()
    const draft = { project_id: PROJECTLESS_PROJECT_ID, draft: true }
    assert.equal(store.isSessionUntrusted(draft), true)
    settings.isProjectlessTrustByDefault = true
    assert.equal(store.isSessionUntrusted(draft), false)
    assert.equal(store.isSessionUntrusted({ ...draft, projectless_folder: null }), false)
})

test('an ordinary session follows its project trust', () => {
    const store = makeStore()
    assert.equal(store.isSessionUntrusted({ project_id: '-trusted' }), false)
    assert.equal(store.isSessionUntrusted({ project_id: '-untrusted' }), true)
    assert.equal(store.isSessionUntrusted({ project_id: '-unknown' }), true)
    // A project absent from the store stays untrusted.
    assert.equal(store.isSessionUntrusted({ project_id: '-absent' }), true)
    // A folder field on an ordinary session is ignored.
    assert.equal(store.isSessionUntrusted({ project_id: '-untrusted', projectless_folder: FOLDER }), true)
})

test('updateProjectlessFolder adds and removes a trusted folder, reactively', async () => {
    const store = makeStore()
    const other = `${ROOT}/zz99yy`
    const session = { project_id: PROJECTLESS_PROJECT_ID, projectless_folder: other }
    const untrusted = computed(() => store.isSessionUntrusted(session))
    assert.equal(untrusted.value, true)
    store.updateProjectlessFolder(other, true)
    await nextTick()
    assert.equal(store.projectless.trustedFolders.has(other), true)
    assert.equal(untrusted.value, false)
    store.updateProjectlessFolder(other, false)
    await nextTick()
    assert.equal(store.projectless.trustedFolders.has(other), false)
    assert.equal(untrusted.value, true)
    // The home read replaces the whole set.
    store.setProjectlessTrustedFolders([other])
    assert.deepEqual([...store.projectless.trustedFolders], [other])
    assert.equal(untrusted.value, false)
})

test('untrustedProjectIds never holds the projectless id', () => {
    const store = makeStore()
    const ids = store.untrustedProjectIds
    assert.equal(ids.has(PROJECTLESS_PROJECT_ID), false)
    assert.equal(ids.has('-untrusted'), true)
    assert.equal(ids.has('-unknown'), true)
    assert.equal(ids.has('-trusted'), false)
})

test('only the root project is not a session target', () => {
    const store = makeStore()
    assert.equal(store.isSessionTargetProject(store.projects['-root']), false)
    assert.equal(store.isSessionTargetProject(store.projects['-archived']), true)
    assert.equal(store.isSessionTargetProject(store.projects['-trusted']), true)
    assert.equal(store.isSessionTargetProject(undefined), false)
})

test('listable projects exclude the projectless project and keep the root project', () => {
    const store = makeStore()
    const lists = createProjectLists(() => store.projects, () => (a, b) => (a.id < b.id ? -1 : 1))
    const listable = lists.listable().map(project => project.id)
    assert.equal(listable.includes(PROJECTLESS_PROJECT_ID), false)
    assert.equal(listable.includes('-root'), true)
    assert.equal(lists.all().some(project => project.id === PROJECTLESS_PROJECT_ID), true)
})

test('setDraftProjectlessFolder sets the folder of a projectless draft only', () => {
    const store = makeStore()
    store.sessions = {
        draft: { id: 'draft', project_id: PROJECTLESS_PROJECT_ID, draft: true },
        sent: { id: 'sent', project_id: PROJECTLESS_PROJECT_ID },
        other: { id: 'other', project_id: '-trusted', draft: true },
    }
    store.setDraftProjectlessFolder('draft', FOLDER)
    store.setDraftProjectlessFolder('sent', FOLDER)
    store.setDraftProjectlessFolder('other', FOLDER)
    store.setDraftProjectlessFolder('missing', FOLDER)
    assert.equal(store.sessions.draft.projectless_folder, FOLDER)
    assert.equal(store.sessions.sent.projectless_folder, undefined)
    assert.equal(store.sessions.other.projectless_folder, undefined)
    assert.equal(store.isSessionUntrusted(store.sessions.draft), false)
})

test('setDraftProjectlessFolder turns ephemeral off when the draft joins a folder', () => {
    const store = makeStore()
    savedDrafts.length = 0
    store.sessions = {
        joins: { id: 'joins', project_id: PROJECTLESS_PROJECT_ID, draft: true, ephemeral: true },
        clears: { id: 'clears', project_id: PROJECTLESS_PROJECT_ID, draft: true, ephemeral: true },
    }
    store.setDraftProjectlessFolder('joins', FOLDER)
    assert.equal(store.sessions.joins.ephemeral, false)
    assert.equal(store.sessions.joins.projectless_folder, FOLDER)
    // The ephemeral flag is persisted with the draft: the change is saved.
    assert.deepEqual(savedDrafts, ['joins'])
    // Clearing the folder (a new folder at the send) leaves the flag as it is.
    store.setDraftProjectlessFolder('clears', null)
    assert.equal(store.sessions.clears.ephemeral, true)
    assert.equal(store.sessions.clears.projectless_folder, null)
    assert.deepEqual(savedDrafts, ['joins'])
})

test('an ephemeral projectless draft follows the global trust setting', () => {
    const store = makeStore()
    // Case A runs in a temporary folder: no folder decision, the global setting decides,
    // so Bypass permissions follows it.
    const draft = { project_id: PROJECTLESS_PROJECT_ID, draft: true, ephemeral: true }
    assert.equal(store.isSessionUntrusted(draft), true)
    settings.isProjectlessTrustByDefault = true
    assert.equal(store.isSessionUntrusted(draft), false)
})

// ─── Trust gate ──────────────────────────────────────────────────────────────

const gateSource = readFileSync(new URL('../composables/useTrustGate.js', import.meta.url), 'utf8')

function makeGate(store) {
    const requests = []
    const ensureProjectTrust = runInNewContext(
        `${gateSource.replace(/^import .*$/gm, '').replace(/^export /gm, '')}; ensureProjectTrust`,
        {
            console,
            JSON,
            isProjectlessProjectId,
            resolveProjectTrust,
            useDataStore: () => store,
            useSettingsStore: () => settings,
            apiFetch: async (url) => { requests.push(url); return { ok: true, json: async () => ({ state: null }) } },
        },
    )
    return { ensureProjectTrust, requests }
}

test('the gate refuses the root project at once, with no request', async () => {
    const store = makeStore()
    // An explicit decision on the root project must not let a session start there.
    store.projects['-root'].trust = true
    const { ensureProjectTrust, requests } = makeGate(store)
    assert.equal(await ensureProjectTrust('-root'), false)
    assert.deepEqual(requests, [])
})

test('the gate answers the projectless project from the global setting, with no request', async () => {
    const store = makeStore()
    const { ensureProjectTrust, requests } = makeGate(store)
    assert.deepEqual({ ...(await ensureProjectTrust(PROJECTLESS_PROJECT_ID)) }, { state: false })
    settings.isProjectlessTrustByDefault = true
    assert.deepEqual({ ...(await ensureProjectTrust(PROJECTLESS_PROJECT_ID)) }, { state: true })
    assert.deepEqual(requests, [])
})

test('the gate still resolves an ordinary project as before', async () => {
    const store = makeStore()
    const { ensureProjectTrust, requests } = makeGate(store)
    assert.deepEqual({ ...(await ensureProjectTrust('-trusted')) }, { state: true })
    assert.deepEqual(requests, [])
    assert.deepEqual({ ...(await ensureProjectTrust('-unknown')) }, { state: null })
    assert.deepEqual(requests, ['/api/projects/-unknown/trust/resolve/'])
})
