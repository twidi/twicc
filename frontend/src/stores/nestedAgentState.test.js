import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
    agentLinkState, beginAgentFetch, applyAgentSnapshot, markAgentStopped, markAgentIdle, staleSyntheticAgentIds,
    setAgentLink, clearAgentLinks, handleAgentEvent, runStateFromPayload, interactionFromPayload, setAgentRunState,
    setAgentInteraction, dropRootAgentState, effectiveAgentRun, patchAgentCosts,
} from '../utils/agentLinkIndex.js'
import { getSessionCutoffMs } from '../utils/sessions.js'
import { jsonValuesEqual } from '../utils/jsonValuesEqual.js'
import { mergeSidebarPlacement } from '../utils/sidebarPlacement.js'
import { metricsCosts, recordStatisticsCosts, recordedCostsFor, resetStatisticsCosts, rowCosts } from '../utils/statisticsCosts.js'
import { withAutoDenyDeadlines } from '../utils/autoDeny.js'
import { createVisualItemsViews } from '../utils/visualItemsViews.js'
import {
    applyUnavailableRefusal, captureRefusalTarget, getSessionUnavailableReason, noteUnavailableReasonUpdate,
} from '../utils/sessionAvailability.js'

// The real store actions, sliced from data.js (node cannot import the store:
// extensionless imports). A slice runs from the action name to the next JSDoc.
const source = readFileSync(new URL('./data.js', import.meta.url), 'utf8')
function action(name) {
    const start = source.indexOf(`        ${name}`)
    assert.notEqual(start, -1, `action ${name} not found`)
    const end = source.indexOf('        /**', start)
    return source.slice(start, end)
}
const ACTIONS = [
    'applyAgentRunState(', 'setAgentRunState(', 'setAgentInteraction(', 'async fetchSubagentsState(',
    'setSyntheticProcessState(', 'removeSyntheticProcessState(', '_cleanStaleChildSynthetics(', 'unloadSession(',
    'updateSession(', 'setActiveProcesses(', 'setProcessState(', '_dropProcessState(',
    'async refreshAllLoadedToolStates(', 'markAgentStopped(', 'unloadProject(', 'syncWorkingTools(',
]
// The working line's tools copy (module helper of data.js).
const writeWorkingToolsSource = source.slice(source.indexOf('function writeWorkingTools('), source.indexOf('\n}\n', source.indexOf('function writeWorkingTools(')) + 2)
const PROCESS_STATE = { STARTING: 'starting', ASSISTANT_TURN: 'assistant_turn', USER_TURN: 'user_turn', DEAD: 'dead' }

const T0 = '2026-09-07T01:00:00Z'
const T1 = '2026-09-07T01:01:00Z'
const T2 = '2026-09-07T01:02:00Z'
const T3 = '2026-09-07T01:03:00Z'
const unix = at => Date.parse(at) / 1000
const SUBAGENTS_URL = '/api/projects/p/sessions/root/subagents/'

function deferred() {
    let resolve, reject
    const promise = new Promise((ok, ko) => { resolve = ok; reject = ko })
    return { promise, resolve, reject }
}
const okResponse = agents => ({ ok: true, json: async () => agents })

/**
 * A fake store: the sliced actions bound to a plain ``this``. ``fetches`` is a
 * queue of responses (or functions returning one) served in order to ``apiFetch``.
 */
function makeStore({ fetches = [], overrides = {} } = {}) {
    const urls = []
    const apiFetch = async url => {
        urls.push(url)
        const next = fetches.shift()
        if (next === undefined) throw new Error(`unexpected fetch ${url}`)
        return typeof next === 'function' ? next() : next
    }
    const deps = {
        cacheAgentRunState: setAgentRunState, cacheAgentInteraction: setAgentInteraction, cacheAgentStop: markAgentStopped,
        runStateFromPayload, interactionFromPayload, effectiveAgentRun, dropRootAgentState, beginAgentFetch,
        applyAgentSnapshot, staleSyntheticAgentIds, markAgentIdle, getSessionCutoffMs, jsonValuesEqual, apiFetch, PROCESS_STATE,
        isLaunchedEphemeral: () => false, destroyAllBuffers: () => {}, backgroundWorkStatusKey: () => null,
        sweepPendingRequestDrafts: async () => {}, liveDraftKey: (a, b) => `${a}:${b}`, getToolHelpers: () => null,
        withAutoDenyDeadlines, clearBlockInactivityTimer() {}, destroySessionBuffers() {}, debugAppendSafeSessions: new Set(),
        visualItemsViews: createVisualItemsViews({ document: null }), getSessionUnavailableReason,
        applyUnavailableRefusal, captureRefusalTarget, noteUnavailableReasonUpdate, recordedCostsFor, rowCosts, mergeSidebarPlacement,
        metricsCosts, patchAgentCosts, midTurnOrphanTimers: new Map(),
        writeWorkingTools: new Function('isLaunchedEphemeral', 'jsonValuesEqual', `${writeWorkingToolsSource}; return writeWorkingTools`)(() => false, jsonValuesEqual),
        ...overrides,
    }
    const methods = new Function(...Object.keys(deps), `return { ${ACTIONS.map(action).join('')} }`)(...Object.values(deps))
    const store = Object.assign(methods, {
        urls,
        connectionEpoch: 0,
        localState: {
            ...agentLinkState(),
            agentFetchStarts: {},
            sessions: { root: { itemsFetched: true } },
            sessionExpandedGroups: {}, sessionDebugOverride: {}, sessionInternalExpandedGroups: {}, sessionVisualItems: {},
            visualItemCache: {}, workingToolVisibility: {}, workingTools: {}, optimisticMessages: {}, midTurnMessages: {}, workflowLinks: {}, toolStates: {}, liveItems: {}, openDetails: {},
            streamingBlocks: {},
        },
        sessions: { root: { id: 'root', project_id: 'p', provider: 'claude_code', last_started_at: T0, last_stopped_at: null } },
        processStates: { root: { state: PROCESS_STATE.ASSISTANT_TURN, started_at: unix(T0) } },
        sessionItems: {},
        $patch(patch) {
            if (typeof patch === 'function') { patch(this); return }
            for (const [id, session] of Object.entries(patch.sessions || {})) this.sessions[id] = { ...this.sessions[id], ...session }
        },
        getSessionProvider(id) { return this.sessions[id]?.provider ?? null },
        clearAgentLinks(sessionId) { clearAgentLinks(this.localState, sessionId) },
        setAgentLink(owner, tool, agentId, isBackground, toolUseLineNum, slug, stoppedAt, startedAt, agentStoppedAt, rootSessionId) {
            return setAgentLink(this.localState, owner, tool, { agentId, isBackground, toolUseLineNum, slug, stoppedAt, startedAt, agentStoppedAt, rootSessionId })
        },
        getAgentLink(owner, tool) { return this.localState.agentLinks[owner]?.[tool] },
        recomputeVisualItems() {},
        _dropOrphanedStreamingBlocks() {},
        _scheduleMidTurnOrphanCheck() {},
        _hydrateSessionLayoutFromPersisted() {},
        tryFinalizePendingBinding() {},
        _tryLinkPeerDelivery() {},
        refreshSessionToolStates: async () => {},
        _noteSessionEntered() {},
        readStaleSubagentRowsOfRoot() {},
    })
    return store
}
const runMsg = (agent, { running = true, runStartedAt = T1, runs = [], root = 'root' } = {}) => ({
    type: 'agent_run_state', project_id: 'p', root_session_id: root, agent_session_id: agent,
    running, run_started_at: runStartedAt, run_background: true, runs,
})
const interactionMsg = (agent, tool, { owner = 'root', root = 'root' } = {}) => ({
    type: 'agent_interaction', project_id: 'p', root_session_id: root, owner_session_id: owner, agent_session_id: agent,
    tool_use_id: tool, tool_use_line_num: 90, kind: 'send_message', opens_run: true, started_at: T2,
})
const snapshotEntry = (agent, { owner = 'root', running = true, runStartedAt = T1, interactions = [] } = {}) => ({
    agent_id: agent, owner_session_id: owner, tool_use_id: `spawn-${agent}`, tool_use_line_num: 10, started_at: T1,
    is_background: true, running, run_started_at: runStartedAt, run_background: true,
    runs: [{ owner_session_id: owner, tool_use_id: `spawn-${agent}`, started_at: runStartedAt, open: running, closed_at: null }],
    stopped_at: null, interactions,
})
const synthetic = (store, id) => !!store.processStates[id]?.synthetic

test('applyAgentRunState: running / not running / run before the cutoff; started_at is the newest run', () => {
    const store = makeStore()
    store.setAgentRunState(runMsg('child', { runStartedAt: T2, runs: [
        { owner_session_id: 'root', tool_use_id: 'spawn-child', started_at: T1, open: false, closed_at: T1 },
        { owner_session_id: 'root', tool_use_id: 'send', started_at: T2, open: true, closed_at: null },
    ] }))
    assert.equal(store.processStates.child.state, 'assistant_turn')
    assert.equal(store.processStates.child.started_at, unix(T2))
    assert.equal(store.processStates.child.project_id, 'p')
    assert.equal(store.processStates.child.provider, 'claude_code')
    store.setAgentRunState(runMsg('child', { running: false }))
    assert.equal(store.processStates.child, undefined)
    store.sessions.root.last_started_at = T2
    store.setAgentRunState(runMsg('child', { runStartedAt: T1 }))
    assert.equal(store.processStates.child, undefined)
})
test('an agent_run_state message re-creates the synthetic state after a stop', () => {
    const store = makeStore()
    store.setAgentRunState(runMsg('child'))
    assert.ok(synthetic(store, 'child'))
    store.markAgentStopped('child', T2, 'root')
    assert.ok(synthetic(store, 'child'))
    assert.equal(store.localState.agentStops.child.stoppedAt, T2)
    store.setAgentRunState(runMsg('child', { running: false }))
    assert.equal(store.processStates.child, undefined)
    store.setAgentRunState(runMsg('child', { runStartedAt: T3 }))
    assert.ok(synthetic(store, 'child'))
    assert.equal(store.processStates.child.started_at, unix(T3))
})
test('A session whose history is unavailable reads no subagents snapshot, and its answer is known', async () => {
    const store = makeStore({ fetches: [] })
    store.sessions.root.unavailable_reason = 'any_reason'
    await store.fetchSubagentsState('p', 'root')
    assert.deepEqual(store.urls, [])
    assert.equal(store.localState.agentLoaded.root, true)
})
test('Reconnect: run states require a live root before and after the subagents snapshot', async () => {
    const store = makeStore({ fetches: [okResponse([snapshotEntry('child'), snapshotEntry('real')])] })
    store.setAgentRunState(runMsg('live'))
    store.setActiveProcesses([])
    assert.equal(store.processStates.live, undefined)
    await store.fetchSubagentsState('p', 'root')
    assert.equal(store.processStates.child, undefined)
    store.setActiveProcesses([
        { session_id: 'root', project_id: 'p', state: 'user_turn' },
        { session_id: 'real', project_id: 'p', state: 'user_turn' },
    ])
    assert.ok(synthetic(store, 'child'))
    assert.equal(store.processStates.live, undefined)
    assert.equal(store.processStates.real.state, 'user_turn')
    assert.equal(store.processStates.real.synthetic, undefined)
    store.setActiveProcesses([])
    assert.equal(store.processStates.child, undefined)
    assert.equal(store.processStates.real, undefined)
})
test('Crash then page load: an open run snapshot cannot create active subagents without a root process', async () => {
    const store = makeStore({ fetches: [okResponse([snapshotEntry('child'), snapshotEntry('nested', { owner: 'child' })])] })
    store.setActiveProcesses([])
    await store.fetchSubagentsState('p', 'root')
    assert.equal(store.localState.agentRunStates.child.running, true)
    assert.deepEqual(store.processStates, {})
    // A delayed live message cannot revive either agent.
    store.setAgentRunState(runMsg('child', { runStartedAt: T3 }))
    store.setAgentRunState(runMsg('nested', { runStartedAt: T3 }))
    assert.deepEqual(store.processStates, {})
})
test('Root process transitions apply stored runs and clear every nested agent on death', () => {
    const store = makeStore()
    delete store.processStates.root
    store.setAgentRunState(runMsg('child'))
    store.setAgentRunState(runMsg('nested'))
    assert.deepEqual(store.processStates, {})
    for (const state of ['starting', 'assistant_turn', 'user_turn']) {
        store.setProcessState('root', 'p', state)
        assert.ok(synthetic(store, 'child'), state)
        assert.ok(synthetic(store, 'nested'), state)
    }
    store.setProcessState('root', 'p', 'dead')
    assert.deepEqual(store.processStates, {})
    // The missing transcript end stays stored but cannot show an active agent.
    assert.equal(store.localState.agentRunStates.child.running, true)
})
test('A synthetic or dead root cannot authorize another synthetic process', () => {
    for (const rootProcess of [{ state: 'assistant_turn', synthetic: true }, { state: 'dead' }]) {
        const store = makeStore()
        store.processStates.root = rootProcess
        store.setAgentRunState(runMsg('child'))
        assert.equal(store.processStates.child, undefined)
    }
})
test('Store rules: a root restart removes the robot of a run started before the cutoff and keeps a later one', () => {
    const store = makeStore()
    store.setAgentRunState(runMsg('old', { runStartedAt: T1 }))
    store.setAgentRunState(runMsg('new', { runStartedAt: T3 }))
    store.updateSession({ ...store.sessions.root, last_started_at: T2 })
    assert.equal(store.processStates.old, undefined)
    assert.ok(synthetic(store, 'new'))
})
test('Store rules: a snapshot that no longer lists an agent removes its synthetic state', async () => {
    const store = makeStore({ fetches: [okResponse([snapshotEntry('child')]), okResponse([])] })
    await store.fetchSubagentsState('p', 'root')
    assert.ok(synthetic(store, 'child'))
    await store.fetchSubagentsState('p', 'root')
    assert.equal(store.localState.agentRunStates.child, undefined)
    assert.equal(store.processStates.child, undefined)
})
test('Root cutoff change: applyAgentRunState runs after the $patch (a run between the old and new cutoff loses its robot)', () => {
    const store = makeStore()
    store.setAgentRunState(runMsg('between', { runStartedAt: T1 }))
    assert.ok(synthetic(store, 'between'))
    store.updateSession({ ...store.sessions.root, last_started_at: T2 })
    assert.equal(store.processStates.between, undefined)
    assert.equal(store.sessions.root.last_started_at, T2)
})
test('Root cutoff change re-applies entries: a run state stored under the old cutoff gets its robot back when the cutoff drops', () => {
    const store = makeStore()
    store.sessions.root.last_started_at = T2
    store.setAgentRunState(runMsg('child', { runStartedAt: T1 }))
    assert.equal(store.processStates.child, undefined)
    store.updateSession({ ...store.sessions.root, last_started_at: null })
    assert.ok(synthetic(store, 'child'))
})

for (const [label, failure] of [
    ['HTTP error', () => ({ ok: false, json: async () => [] })],
    ['network error', () => { throw new Error('offline') }],
]) {
    test(`Root first load with a failed snapshot (${label}): the stored run states of that root are applied`, async () => {
        const store = makeStore({ fetches: [failure] })
        const originalError = console.error
        console.error = () => {}
        try {
            store.localState.sessions.root.itemsFetched = false
            store.setAgentRunState(runMsg('child'))
            assert.equal(store.processStates.child, undefined)
            store.localState.sessions.root.itemsFetched = true
            await store.fetchSubagentsState('p', 'root')
        } finally {
            console.error = originalError
        }
        assert.ok(synthetic(store, 'child'))
        assert.equal(store.localState.agentLoaded.root, true)
        assert.deepEqual(store.urls, [SUBAGENTS_URL])
    })
}
test('Post-snapshot apply of every entry: kept live entry gets its robot, a deleted entry loses its own', async () => {
    const response = deferred()
    const store = makeStore({ fetches: [okResponse([snapshotEntry('gone')]), () => response.promise] })
    // ``gone`` was stored by an earlier snapshot and still shows a leftover robot.
    await store.fetchSubagentsState('p', 'root')
    assert.ok(synthetic(store, 'gone'))
    store.localState.sessions.root.itemsFetched = false
    const work = store.fetchSubagentsState('p', 'root')
    store.setAgentRunState(runMsg('late'))
    assert.ok(store.localState.agentRunRevisions.late > 0)
    assert.equal(store.processStates.late, undefined)
    store.localState.sessions.root.itemsFetched = true
    response.resolve(okResponse([]))
    await work
    assert.ok(synthetic(store, 'late'))
    assert.equal(store.localState.agentRunStates.gone, undefined)
    assert.equal(store.processStates.gone, undefined)
})
test('Reconnect: a snapshot discarded by a generation bump is re-issued once and applies', async () => {
    const first = deferred()
    const store = makeStore({ fetches: [() => first.promise, okResponse([snapshotEntry('child')])] })
    const work = store.fetchSubagentsState('p', 'root')
    clearAgentLinks(store.localState, 'unrelated')
    first.resolve(okResponse([]))
    await work
    assert.deepEqual(store.urls, [SUBAGENTS_URL, SUBAGENTS_URL])
    assert.ok(store.localState.agentRunStates.child)
    assert.ok(synthetic(store, 'child'))
})
test('Overlapping fetches of one root: the older is discarded, not re-issued; the newer applies (2 requests)', async () => {
    const older = deferred(), newer = deferred()
    const store = makeStore({ fetches: [() => older.promise, () => newer.promise] })
    const first = store.fetchSubagentsState('p', 'root')
    const second = store.fetchSubagentsState('p', 'root')
    older.resolve(okResponse([snapshotEntry('old')]))
    await new Promise(done => setTimeout(done, 0))
    newer.resolve(okResponse([snapshotEntry('new')]))
    await Promise.all([first, second])
    assert.deepEqual(store.urls, [SUBAGENTS_URL, SUBAGENTS_URL])
    assert.ok(store.localState.agentRunStates.new)
    assert.equal(store.localState.agentRunStates.old, undefined)
    assert.ok(synthetic(store, 'new'))
})
test('Reconnect: a second discard applies the root stored run states', async () => {
    const first = deferred(), second = deferred()
    const store = makeStore({ fetches: [() => first.promise, () => second.promise] })
    store.localState.sessions.root.itemsFetched = false
    store.setAgentRunState(runMsg('child'))
    store.localState.sessions.root.itemsFetched = true
    const work = store.fetchSubagentsState('p', 'root')
    clearAgentLinks(store.localState, 'unrelated')
    first.resolve(okResponse([]))
    await new Promise(done => setTimeout(done, 0))
    clearAgentLinks(store.localState, 'unrelated')
    second.resolve(okResponse([]))
    await work
    assert.equal(store.urls.length, 2)
    assert.ok(store.localState.agentRunStates.child)
    assert.ok(synthetic(store, 'child'))
})
test('Reconnect: a snapshot in flight when unloadSession(root) runs is not re-issued and refills nothing', async () => {
    const response = deferred()
    const store = makeStore({ fetches: [() => response.promise] })
    store.setAgentRunState(runMsg('child'))
    const work = store.fetchSubagentsState('p', 'root')
    store.unloadSession('root')
    response.resolve(okResponse([snapshotEntry('child'), snapshotEntry('other')]))
    await work
    assert.deepEqual(store.urls, [SUBAGENTS_URL])
    assert.deepEqual(store.localState.agentRunStates, {})
    assert.deepEqual(store.localState.agentLinkIndex, {})
    assert.deepEqual(Object.keys(store.processStates), ['root'])
})

test('Store lifetime: unloadSession(root) drops the root run states and interactions', () => {
    const store = makeStore()
    store.setAgentRunState(runMsg('child'))
    store.setAgentRunState(runMsg('foreign', { root: 'root2' }))
    store.setAgentInteraction(interactionMsg('child', 'send-1'))
    store.setAgentInteraction(interactionMsg('foreign', 'send-2', { owner: 'root2', root: 'root2' }))
    assert.equal(store.localState.agentInteractions.root['send-1'].agentId, 'child')
    assert.ok(store.localState.agentInteractionRevisions['root:send-1'] > 0)
    store.unloadSession('root')
    assert.deepEqual(Object.keys(store.localState.agentRunStates), ['foreign'])
    assert.deepEqual(Object.keys(store.localState.agentInteractions), ['root2'])
})
test('Store lifetime: applyAgentRunState for a root whose items are not loaded removes any synthetic state and sets none', () => {
    const store = makeStore()
    store.setAgentRunState(runMsg('child'))
    assert.ok(synthetic(store, 'child'))
    store.localState.sessions.root.itemsFetched = false
    store.applyAgentRunState('child')
    assert.equal(store.processStates.child, undefined)
    store.setAgentRunState(runMsg('child', { runStartedAt: T3 }))
    assert.equal(store.processStates.child, undefined)
    assert.equal(store.localState.agentRunStates.child.runStartedAt, T3)
})
test('unloadSession of a root removes the synthetic states of all its run-state entries, even with no session row', () => {
    const store = makeStore()
    store.setAgentRunState(runMsg('child'))
    store.setAgentRunState(runMsg('nested'))
    assert.equal(store.sessions.child, undefined)
    store.unloadSession('root')
    assert.equal(store.processStates.child, undefined)
    assert.equal(store.processStates.nested, undefined)
})
test('unloadSession of an agent with a running entry keeps its robot and its interactions', async () => {
    const owned = { owner_session_id: 'child', tool_use_id: 'send-1', tool_use_line_num: 90, kind: 'send_message', opens_run: true, started_at: T2 }
    const store = makeStore({ fetches: [okResponse([snapshotEntry('child'), snapshotEntry('nested', { owner: 'child', interactions: [owned] })])] })
    store.sessions.child = { id: 'child', project_id: 'p', parent_session_id: 'root', provider: 'claude_code' }
    store.localState.sessions.child = { itemsFetched: true }
    store.setAgentRunState(runMsg('child'))
    store.setAgentInteraction(interactionMsg('nested', 'send-1', { owner: 'child' }))
    store.unloadSession('child')
    assert.ok(synthetic(store, 'child'))
    assert.equal(store.localState.agentInteractions.child['send-1'].agentId, 'nested')
    assert.equal(store.localState.sessions.child.itemsFetched, false)
    // The root snapshot re-fetch (root items loaded) lists the owned call again.
    await new Promise(done => setTimeout(done, 0))
    assert.ok(synthetic(store, 'child'))
    assert.equal(store.localState.agentInteractions.child['send-1'].agentId, 'nested')
})
test('unloadSession of an agent whose root stays loaded re-fetches the root snapshot and restores its owned links', async () => {
    const response = deferred()
    const nested = snapshotEntry('nested', { owner: 'child' })
    const store = makeStore({ fetches: [okResponse([snapshotEntry('child'), nested]), () => response.promise] })
    store.sessions.child = { id: 'child', project_id: 'p', parent_session_id: 'root', provider: 'claude_code' }
    await store.fetchSubagentsState('p', 'root')
    assert.equal(store.localState.agentLinks.child['spawn-nested'].agentId, 'nested')
    store.unloadSession('child')
    assert.equal(store.localState.agentLinks.child, undefined)
    assert.deepEqual(store.urls, [SUBAGENTS_URL, SUBAGENTS_URL])
    response.resolve(okResponse([snapshotEntry('child'), nested]))
    await new Promise(done => setTimeout(done, 0))
    assert.equal(store.localState.agentLinks.child['spawn-nested'].agentId, 'nested')
    assert.ok(synthetic(store, 'nested'))
})
test('unloadProject unloads the root first: its agents issue no /subagents/ request', () => {
    const store = makeStore()
    // Agents listed before their root, so insertion order alone would unload them first.
    for (const id of ['a1', 'a2', 'a3']) {
        store.sessions[id] = { id, project_id: 'p', parent_session_id: 'root', provider: 'claude_code' }
        store.localState.sessions[id] = { itemsFetched: true }
        store.setAgentRunState(runMsg(id))
    }
    const root = store.sessions.root
    delete store.sessions.root
    store.sessions.root = root
    store.localState.projects = { p: { sessionsFetched: true } }
    store.unloadProject('p')
    assert.deepEqual(store.urls, [])
    assert.deepEqual(store.sessions, {})
    assert.deepEqual(store.localState.agentRunStates, {})
    assert.deepEqual(Object.keys(store.processStates), ['root'])
    assert.equal(store.localState.projects.p.sessionsFetched, false)
})
test('unloadSession of an agent whose root items are not loaded fetches nothing', () => {
    const store = makeStore()
    store.setAgentRunState(runMsg('child'))
    store.localState.sessions.root.itemsFetched = false
    store.unloadSession('child')
    assert.deepEqual(store.urls, [])
})

test('§8.1 reversals: agent_stopped, a child session_updated and agent_link_created leave the synthetic state alone', () => {
    const store = makeStore()
    store.setAgentRunState(runMsg('child'))
    handleAgentEvent(store, { type: 'agent_stopped', agent_session_id: 'child', root_session_id: 'root', stopped_at: T2 })
    assert.ok(synthetic(store, 'child'))
    store.updateSession({ id: 'child', project_id: 'p', parent_session_id: 'root', last_stopped_at: T3 })
    assert.ok(synthetic(store, 'child'))
    assert.equal(store.localState.agentIdle.child.stoppedAt, T3)
    handleAgentEvent(store, { type: 'agent_link_created', agent_session_id: 'fresh', parent_session_id: 'root', root_session_id: 'root',
        tool_use_id: 'spawn-fresh', started_at: T3, project_id: 'p' })
    assert.equal(store.localState.agentLinkIndex.fresh.ownerSessionId, 'root')
    assert.equal(store.processStates.fresh, undefined)
})
test('refreshAllLoadedToolStates bumps connectionEpoch once, after the refreshes settle', async () => {
    const store = makeStore()
    store.sessions.other = { id: 'other', project_id: 'p' }
    store.localState.sessions.other = { itemsFetched: true }
    const pending = { root: deferred(), other: deferred() }
    store.refreshSessionToolStates = (_projectId, sessionId) => pending[sessionId].promise
    const work = store.refreshAllLoadedToolStates()
    pending.root.resolve()
    await new Promise(done => setTimeout(done, 0))
    assert.equal(store.connectionEpoch, 0)
    pending.other.reject(new Error('boom'))
    await work
    assert.equal(store.connectionEpoch, 1)
})

test('a same-state process refresh that changes the working label recomputes the visual rows, a tools change does not', () => {
    const store = makeStore()
    store.localState.sessionVisualItems.root = []
    let recomputes = 0
    // A rebuild with a working row publishes the line's probe.
    store.recomputeVisualItems = () => { recomputes++; store.localState.workingToolVisibility.root = () => true }
    const extra = { started_at: unix(T0), active_tools: [{ id: 't1', name: 'Bash' }], last_started_tool_id: 't1', label: 'Running' }
    store.setProcessState('root', 'p', PROCESS_STATE.ASSISTANT_TURN, extra)
    assert.equal(recomputes, 1)
    store.setProcessState('root', 'p', PROCESS_STATE.ASSISTANT_TURN, extra)
    assert.equal(recomputes, 1, 'an identical refresh does not recompute')
    // The working line reads a copy of the tools (syncWorkingTools), not the row.
    store.setProcessState('root', 'p', PROCESS_STATE.ASSISTANT_TURN, { ...extra, active_tools: [{ id: 't2', name: 'Read' }], last_started_tool_id: 't2' })
    assert.equal(recomputes, 1, 'a tools-only refresh does not recompute')
    assert.deepEqual(store.localState.workingTools.root, { tools: [{ id: 't2', name: 'Read' }], lastStartedToolId: 't2' })
    store.setProcessState('root', 'p', PROCESS_STATE.ASSISTANT_TURN, { ...extra, active_tools: [], last_started_tool_id: null })
    assert.equal(recomputes, 1)
    assert.deepEqual(store.localState.workingTools.root, { tools: [], lastStartedToolId: null })
    store.setProcessState('root', 'p', PROCESS_STATE.ASSISTANT_TURN, { ...extra, active_tools: [], last_started_tool_id: null, label: 'Compacting' })
    assert.equal(recomputes, 2)
})

test('a tools-only refresh of a deferred session leaves the line frozen and marks the session stale', () => {
    const views = createVisualItemsViews({ document: null }), view = {}
    const store = makeStore({ overrides: { visualItemsViews: views } })
    store.localState.sessionVisualItems.root = []
    let recomputes = 0
    store.recomputeVisualItems = () => { recomputes++ }
    // The list has its working row (probe published), so only the stale state asks for a rebuild.
    store.localState.workingToolVisibility.root = () => true
    store.localState.workingTools.root = { tools: [], lastStartedToolId: null }
    const frozen = store.localState.workingTools.root
    views.register('root', view, () => {}); views.unregister('root', view)
    store.setProcessState('root', 'p', PROCESS_STATE.ASSISTANT_TURN, { started_at: unix(T0), active_tools: [{ id: 't1', name: 'Bash' }], last_started_tool_id: 't1' })
    assert.equal(recomputes, 0)
    assert.strictEqual(store.localState.workingTools.root, frozen)
    assert.equal(views.isStale('root'), true, 'the catch-up rebuild brings the copy')
    // Shown again but still stale: the rebuild it owes runs now.
    views.register('root', view, () => {})
    store.setProcessState('root', 'p', PROCESS_STATE.ASSISTANT_TURN, { started_at: unix(T0), active_tools: [{ id: 't2', name: 'Bash' }], last_started_tool_id: 't2' })
    assert.equal(recomputes, 1)
})

test('the process ending releases the line probe and its tools copy, even while deferred', () => {
    const views = createVisualItemsViews({ document: null }), view = {}
    const store = makeStore({ overrides: { visualItemsViews: views } })
    store.localState.sessionVisualItems.root = []
    store.recomputeVisualItems = () => {}
    views.register('root', view, () => {}); views.unregister('root', view)
    store.localState.workingToolVisibility.root = () => true
    store.localState.workingTools.root = { tools: [{ id: 't1' }], lastStartedToolId: 't1' }
    store.setProcessState('root', 'p', PROCESS_STATE.DEAD)
    assert.equal(store.localState.workingToolVisibility.root, undefined)
    assert.equal(store.localState.workingTools.root, undefined)
})

test('reconnect: a session idle before gets its working row at the next process_tools message, as before', () => {
    const store = makeStore()
    store.processStates.root = { state: PROCESS_STATE.USER_TURN, started_at: unix(T0) }
    store.localState.sessionVisualItems.root = []
    store.getSession = id => store.sessions[id]
    const recomputed = []
    // A rebuild in assistant turn has the working row: it publishes the line's probe.
    store.recomputeVisualItems = id => {
        recomputed.push(id)
        if (store.processStates[id]?.state === PROCESS_STATE.ASSISTANT_TURN) store.localState.workingToolVisibility[id] = () => true
    }
    store.setActiveProcesses([{ session_id: 'root', project_id: 'p', state: PROCESS_STATE.ASSISTANT_TURN, started_at: unix(T0) }])
    assert.deepEqual(recomputed, [], 'no rebuild at the reconnect: no working row yet')
    const wsSource = readFileSync(new URL('../composables/useWebSocket.js', import.meta.url), 'utf8')
    const start = wsSource.indexOf("case 'process_tools':")
    const dispatch = new Function('store', 'isLaunchedEphemeral', 'msg',
        `switch (msg.type) { ${wsSource.slice(start, wsSource.indexOf("            case '", start + 1))} }`)
    const tools = (list, last) => dispatch(store, () => false, { type: 'process_tools', session_id: 'root', tools: list, last_started_id: last })
    tools([{ id: 't1', name: 'Bash' }], 't1')
    assert.deepEqual(recomputed, ['root'], 'the next process_tools message rebuilds: the row appears')
    tools([{ id: 't2', name: 'Bash' }], 't2')
    assert.deepEqual(recomputed, ['root'], 'the row exists: the copy alone follows')
    assert.deepEqual(store.localState.workingTools.root, { tools: [{ id: 't2', name: 'Bash' }], lastStartedToolId: 't2' })
})

// The snapshot follows the statistics-payload rule and feeds the rows
// (design 2026-11-28-statistics-refresh-traffic, §4.4).
const costed = (agent, [self, subagents, total], { turns = 1, context = 10, owner = 'root' } = {}) => ({
    ...snapshotEntry(agent, { owner, running: false }), self_cost: self, subagents_cost: subagents, total_cost: total,
    user_message_count: turns, context_usage: context,
})
const rowOf = (id, self, subagents, total) => ({ id, project_id: 'p', parent_session_id: 'root', self_cost: self, subagents_cost: subagents, total_cost: total })
const rowCostsOf = row => [row.self_cost, row.subagents_cost, row.total_cost]

test('fetchSubagentsState: a payload recorded after the request start replaces the agent costs before applyAgentSnapshot', async () => {
    resetStatisticsCosts()
    const response = deferred()
    const seen = []
    const spy = (state, root, agents, token) => { seen.push(agents.map(agent => ({ ...agent }))); return applyAgentSnapshot(state, root, agents, token) }
    const store = makeStore({ fetches: [() => response.promise], overrides: { applyAgentSnapshot: spy } })
    // ``older`` was recorded long before the request: the response keeps its own costs.
    recordStatisticsCosts([{ id: 'older', self_cost: 8, subagents_cost: 8, total_cost: 16 }], performance.now() - 60_000)
    const work = store.fetchSubagentsState('p', 'root')
    recordStatisticsCosts([{ id: 'child', self_cost: 0, subagents_cost: 5, total_cost: 5 }])
    response.resolve(okResponse([costed('child', [1, 1, 2], { turns: 3, context: 40 }), costed('older', [9, 0, 9], { turns: 2, context: 20 })]))
    await work
    assert.equal(seen.length, 1)
    const [child, older] = seen[0]
    assert.deepEqual([child.self_cost, child.subagents_cost, child.total_cost], [0, 5, 5])
    assert.deepEqual([child.user_message_count, child.context_usage], [3, 40], 'the other keys of the entry are kept')
    assert.deepEqual([older.self_cost, older.subagents_cost, older.total_cost], [9, 0, 9])
    assert.deepEqual(store.localState.agentLinkIndex.child.metrics,
        { selfCost: 0, subagentsCost: 5, totalCost: 5, userMessageCount: 3, contextUsage: 40 })
    assert.deepEqual(store.localState.agentLinkIndex.older.metrics,
        { selfCost: 9, subagentsCost: 0, totalCost: 9, userMessageCount: 2, contextUsage: 20 })
})
test('fetchSubagentsState applied: the existing rows of every agent of the response get their costs (row rule), a live-stamped agent included', async () => {
    resetStatisticsCosts()
    const response = deferred()
    const store = makeStore({ fetches: [() => response.promise] })
    store.sessions.child = rowOf('child', 1, 1, 2)
    store.sessions.live = rowOf('live', 1, 0, 1)
    const childRow = store.sessions.child
    const work = store.fetchSubagentsState('p', 'root')
    // A live link after the request start: the snapshot skips this agent's link.
    store.setAgentLink('root', 'spawn-live', 'live', true, 10, null, null, T1, null, 'root')
    response.resolve(okResponse([costed('child', [0, 3, 3]), costed('live', [4, 0, 4]), costed('norow', [2, 0, 2])]))
    await work
    assert.equal(store.localState.agentLinkIndex.live.metrics, undefined, 'the snapshot skipped the live-stamped link')
    assert.strictEqual(store.sessions.child, childRow, 'patched in place')
    assert.deepEqual(rowCostsOf(store.sessions.child), [null, 3, 3])
    assert.deepEqual(rowCostsOf(store.sessions.live), [4, null, 4])
    assert.equal(store.sessions.norow, undefined, 'no row is created')
    assert.equal(store.sessions.child.id, 'child')
})
test('fetchSubagentsState applied: an entry patches only the cost keys it carries (older backend)', async () => {
    resetStatisticsCosts()
    const store = makeStore({ fetches: [okResponse([
        { ...snapshotEntry('child', { owner: 'root', running: false }), total_cost: 7 },
        { ...snapshotEntry('zero', { owner: 'root', running: false }), subagents_cost: 0 },
        snapshotEntry('bare', { owner: 'root', running: false }),
    ])] })
    store.sessions.child = rowOf('child', 1.5, 2, 3.5)
    store.sessions.zero = rowOf('zero', 1, 2, 3)
    store.sessions.bare = rowOf('bare', 1, 2, 3)
    await store.fetchSubagentsState('p', 'root')
    assert.deepEqual(rowCostsOf(store.sessions.child), [1.5, 2, 7], 'self_cost and subagents_cost are kept')
    assert.deepEqual(rowCostsOf(store.sessions.zero), [1, null, 3], 'a present key keeps the row rule')
    assert.deepEqual(rowCostsOf(store.sessions.bare), [1, 2, 3], 'an entry without cost keys patches nothing')
})
test('fetchSubagentsState applied: a payload newer than the request reaches the rows through the adjusted response', async () => {
    resetStatisticsCosts()
    const response = deferred()
    const store = makeStore({ fetches: [() => response.promise] })
    store.sessions.child = rowOf('child', 1, 1, 2)
    const work = store.fetchSubagentsState('p', 'root')
    recordStatisticsCosts([{ id: 'child', self_cost: 6, subagents_cost: 0, total_cost: 6 }])
    response.resolve(okResponse([costed('child', [1, 1, 2])]))
    await work
    assert.deepEqual(rowCostsOf(store.sessions.child), [6, null, 6])
})
test('fetchSubagentsState discarded: the response patches no row', async () => {
    resetStatisticsCosts()
    const older = deferred(), newer = deferred()
    const store = makeStore({ fetches: [() => older.promise, () => newer.promise] })
    store.sessions.child = rowOf('child', 1, 1, 2)
    const first = store.fetchSubagentsState('p', 'root')
    const second = store.fetchSubagentsState('p', 'root')
    older.resolve(okResponse([costed('child', [7, 0, 7])]))
    await first
    assert.deepEqual(store.urls, [SUBAGENTS_URL, SUBAGENTS_URL], 'the discarded read is not re-issued')
    assert.deepEqual(rowCostsOf(store.sessions.child), [1, 1, 2])
    newer.resolve(okResponse([]))
    await second
    assert.deepEqual(rowCostsOf(store.sessions.child), [1, 1, 2])
})
test('fetchSubagentsState failed (HTTP error, then network error): the response patches no row', async () => {
    resetStatisticsCosts()
    const store = makeStore({ fetches: [
        { ok: false, status: 500, json: async () => [costed('child', [7, 0, 7])] },
        () => { throw new Error('network down') },
    ] })
    store.sessions.child = rowOf('child', 1, 1, 2)
    const error = console.error
    console.error = () => {}
    try {
        await store.fetchSubagentsState('p', 'root')
        assert.deepEqual(rowCostsOf(store.sessions.child), [1, 1, 2])
        await store.fetchSubagentsState('p', 'root')
        assert.deepEqual(rowCostsOf(store.sessions.child), [1, 1, 2])
    } finally {
        console.error = error
    }
    assert.deepEqual(store.urls, [SUBAGENTS_URL, SUBAGENTS_URL])
})
test('fetchSubagentsState failed after the response was read (applyAgentSnapshot throws): no row is patched', async () => {
    resetStatisticsCosts()
    const boom = () => { throw new Error('apply failed') }
    const store = makeStore({ fetches: [okResponse([costed('child', [7, 0, 7])])], overrides: { applyAgentSnapshot: boom } })
    store.sessions.child = rowOf('child', 1, 1, 2)
    const error = console.error
    console.error = () => {}
    try {
        await store.fetchSubagentsState('p', 'root')
    } finally {
        console.error = error
    }
    assert.deepEqual(rowCostsOf(store.sessions.child), [1, 1, 2])
})
test('fetchSubagentsState re-issue takes its own start: an earlier payload keeps the re-issue costs, a later one replaces them', async () => {
    resetStatisticsCosts()
    const first = deferred()
    const store = makeStore({ fetches: [() => first.promise, () => {
        // Recorded while the re-issue is in flight: after its start.
        recordStatisticsCosts([{ id: 'late', self_cost: 0, subagents_cost: 6, total_cost: 6 }])
        return okResponse([costed('between', [9, 0, 9]), costed('late', [1, 1, 2])])
    }] })
    const work = store.fetchSubagentsState('p', 'root')
    // Recorded after the first request start, before the re-issue start.
    recordStatisticsCosts([{ id: 'between', self_cost: 3, subagents_cost: 0, total_cost: 3 }])
    await new Promise(done => setTimeout(done, 2))
    clearAgentLinks(store.localState, 'unrelated')
    first.resolve(okResponse([costed('between', [1, 1, 2])]))
    await work
    assert.deepEqual(store.urls, [SUBAGENTS_URL, SUBAGENTS_URL], 'the discarded read was re-issued')
    const { between, late } = store.localState.agentLinkIndex
    assert.deepEqual([between.metrics.selfCost, between.metrics.subagentsCost, between.metrics.totalCost], [9, 0, 9])
    assert.deepEqual([late.metrics.selfCost, late.metrics.subagentsCost, late.metrics.totalCost], [0, 6, 6])
})
test('fetchSubagentsState: a payload recorded after the first start replaces a response of that first request', async () => {
    resetStatisticsCosts()
    const first = deferred()
    const store = makeStore({ fetches: [() => first.promise] })
    const work = store.fetchSubagentsState('p', 'root')
    recordStatisticsCosts([{ id: 'between', self_cost: 3, subagents_cost: 0, total_cost: 3 }])
    first.resolve(okResponse([costed('between', [1, 1, 2])]))
    await work
    const { between } = store.localState.agentLinkIndex
    assert.deepEqual([between.metrics.selfCost, between.metrics.subagentsCost, between.metrics.totalCost], [3, 0, 3])
})
test('fetchSubagentsState applied: the row patch never calls updateSession', async () => {
    resetStatisticsCosts()
    const store = makeStore({ fetches: [okResponse([costed('child', [0, 3, 3]), costed('other', [4, 0, 4])])] })
    store.sessions.child = rowOf('child', 1, 1, 2)
    store.sessions.other = rowOf('other', 1, 0, 1)
    let updates = 0
    const updateSession = store.updateSession
    store.updateSession = function (...args) { updates++; return updateSession.apply(this, args) }
    await store.fetchSubagentsState('p', 'root')
    assert.deepEqual(rowCostsOf(store.sessions.child), [null, 3, 3])
    assert.deepEqual(rowCostsOf(store.sessions.other), [4, null, 4])
    assert.equal(updates, 0)
})

test('fetchSubagentsState reads the stale subagent rows of the root once its answer is known, on both paths', async () => {
    for (const unavailable of [true, false]) {
        const store = makeStore({ fetches: unavailable ? [] : [okResponse([])] })
        if (unavailable) store.sessions.root.unavailable_reason = 'any_reason'
        const reads = []
        store.readStaleSubagentRowsOfRoot = rootId => { reads.push([rootId, store.localState.agentLoaded[rootId]]) }
        await store.fetchSubagentsState('p', 'root')
        assert.deepEqual(reads, [['root', true]], unavailable ? 'unavailable root' : 'snapshot read')
    }
})

test('unloadSession cancels the session\'s pending mid-turn orphan check', async () => {
    const timers = new Map()
    const store = makeStore({ overrides: { midTurnOrphanTimers: timers } })
    // The real scheduler, sharing the timers of the sliced unloadSession.
    Object.assign(store, new Function('midTurnOrphanTimers', 'MID_TURN_ORPHAN_GRACE_MS',
        `return { ${action('_scheduleMidTurnOrphanCheck(')} }`)(timers, 0))
    const converted = []
    store._convertMidTurnOrphans = id => converted.push(id)
    store.localState.midTurnMessages = { root: [{ line_num: -2001 }], other: [{ line_num: -2001 }] }
    store._scheduleMidTurnOrphanCheck('root')
    store._scheduleMidTurnOrphanCheck('other')
    store.unloadSession('root')
    assert.equal(timers.has('root'), false)
    await new Promise(resolve => setTimeout(resolve, 0))
    assert.deepEqual(converted, ['other'], 'only the unloaded session loses its check')
})
