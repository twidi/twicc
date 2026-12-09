<script setup>
// Orchestration tab content. Two trees, one switch (shown only when both exist):
//
//   - "sessions": the sessions spawned BY this session (the topology re-rooted on it), with a
//     "Spawned by" line linking to the parent's own Orchestration tab;
//   - "agents": the subagents this session launched, at any depth, live off the agent-link cache
//     (refreshed on activation, with no polling or error state). Called "subagent" throughout the UI.
//
// Sessions data: ``GET /api/projects/<pid>/sessions/<sid>/topology/`` returns the WHOLE spawn tree rooted
// at its top-level ancestor; this panel finds the current session's subtree in it (the payload is
// unchanged). While the tab is open the topology is polled every 15s, but only as long as at least one
// node of the payload is live (any process state other than ``dead``); the tab also force-fetches once on
// every (re)activation. Polling is a stop-gap until the tree is pushed over the WebSocket.
//
// Each time bar uses the direct parent's span at activation or refresh. A separate 30s clock
// updates durations only while the panel is visible and a displayed node is working.
//
// Each view renders its tree as a flat list of rows (``buildTreeRows``, utils/orchestrationRows.js), one card per
// row, in its own list (OrchestrationList.vue, a VirtualScroller): only the rows near the viewport are mounted,
// whatever the tree size. The content around the cards (the loading / empty states, the error banner, the
// "Spawned by" line, the hidden-session note, the empty lines) is made of rows too, so the scroller measures it like
// the cards. In a narrow pane the header is a row too, the first of the shown list, so it scrolls away with the
// cards while the list stays the scroll container. The collapse state of the cards lives here (a card unmounts when
// it scrolls away). Spec: docs/plans/2026-12-09-orchestration-virtual-scroller-design.md.
import { ref, reactive, computed, watch, nextTick, onUnmounted, provide } from 'vue'
import { useRoute } from 'vue-router'
import { useResizeObserver } from '@vueuse/core'
import OrchestrationNode from './OrchestrationNode.vue'
import AgentTreeNode from './AgentTreeNode.vue'
import OrchestrationHeader from './OrchestrationHeader.vue'
import OrchestrationList from './OrchestrationList.vue'
import { useDataStore } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { agentToolbarCost } from '../../utils/agentTreeMetrics'
import {
    bucketOfProcessState, computeTimeline, computeTreeGeometry, cumulativeSeconds, countBuckets, findSubtree, flattenTree, isoMs, parentOf, pruneTree,
    reuseUnchangedMap, reuseUnchangedNodes, reuseUnchangedTree,
} from '../../utils/orchestrationView'
import { buildTreeRows } from '../../utils/orchestrationRows.js'
import { sessionRouteLocation } from '../../utils/sessionRoute'
import { SESSION_TREE_CONTEXT, AGENT_TREE_CONTEXT } from './orchestrationKeys.js'
import { useVisibleComputed } from './useVisibleComputed.js'

const store = useDataStore()
const settingsStore = useSettingsStore()
const route = useRoute()
const props = defineProps({
    sessionId: { type: String, required: true },
    projectId: { type: String, required: true },
    // Whether the session belongs to a spawned-session tree (``spawn_root``). The tab can also be here for
    // subagents alone, in which case there is no topology to fetch and the sessions view is not offered.
    hasSpawnTree: { type: Boolean, default: false },
    active: { type: Boolean, default: false },
})

// Resolves once the browser has painted the current state: the first frame runs the render that follows the
// state change, the second runs after that frame has been presented.
let unmounted = false
const pendingFrames = new Set()
const frame = (callback) => {
    const id = requestAnimationFrame((time) => { pendingFrames.delete(id); callback(time) })
    pendingFrames.add(id)
}
const afterPaint = () => new Promise(resolve => frame(() => frame(resolve)))

// ``panelActive`` drives every presentation read, the trees and the timers. It follows ``active`` with a lag
// on the way in only: rendering or re-patching a long tree (100+ subagents, 250 sessions) is synchronous, so
// done in the task of the tab click it would keep the browser from painting the newly selected tab until
// every card is up to date. The tab paints first (with the previous tree, or the placeholder the first
// time), then the panel activates. Deactivation is immediate: hidden work stops at once.
const panelActive = ref(false)
let activationToken = 0
watch(() => props.active, async (active) => {
    const token = ++activationToken
    if (!active) {
        panelActive.value = false
        return
    }
    await nextTick()
    await afterPaint()
    if (unmounted || token !== activationToken || !props.active) return
    panelActive.value = true
}, { immediate: true })
const visibleComputed = useVisibleComputed(panelActive)
// Honour the global "Show costs" toggle, like the rest of the app.
const showCosts = visibleComputed(() => settingsStore.areCostsShown, false)

// ── The two views ───────────────────────────────────────────────────────────
const hasAgents = visibleComputed(() => store.hasSubagents(props.sessionId), false)
// The tab label's indicators, repeated on the view switch's inactive segment.
const orchestrationActivity = visibleComputed(() => store.getOrchestrationActivity(props.sessionId), null)
const canSwitchView = visibleComputed(() => props.hasSpawnTree && hasAgents.value, false)
// User choice, only honoured when both views exist; otherwise the available one wins.
const selectedView = ref('sessions')
const view = visibleComputed(() => {
    if (canSwitchView.value) return selectedView.value
    return props.hasSpawnTree ? 'sessions' : 'agents'
}, props.hasSpawnTree ? 'sessions' : 'agents')
// "Show inactive" switch (local, checked on every opening). Unchecked: only the live sessions / running
// subagents remain, plus their ancestors. Counts, costs and bars keep covering the whole tree.
const showInactive = ref(true)
const sessionsActive = computed(() => panelActive.value && view.value === 'sessions')
const agentsActive = computed(() => panelActive.value && view.value === 'agents')
const sessionComputed = useVisibleComputed(sessionsActive)
const agentComputed = useVisibleComputed(agentsActive)
const agentTree = agentComputed(previous => store.getAgentTree(props.sessionId, previous), [])

// ── Lazy mounting, kept alive ───────────────────────────────────────────────
// Rendering the cards of a view is synchronous: done in the task of the click, it would keep the browser from
// painting the switch's new selection until they are rendered. So a view's cards are listed (``mountedViews``)
// the first time it is selected, AFTER the paint: until then its scroller holds a light placeholder row (and, in a
// narrow pane, the header stays above it, so the switch the user just clicked never disappears). The scroller then
// stays mounted and is only toggled with ``v-show``: going back is instant, the fresh data patches it, and the
// scroller restores its own position (it saves its anchor when hidden, see useVirtualScroll).
// The view shown when the panel opens is listed at once: ``panelActive`` itself waits for the tab's paint.
const mountedViews = reactive({ sessions: false, agents: false })
let mountToken = 0
watch([panelActive, view], async ([active, shown], previous) => {
    const token = ++mountToken
    if (!active || mountedViews[shown]) return
    // Opening the panel needs no switch animation before mounting.
    if (!previous?.[0] || !canSwitchView.value) {
        mountedViews[shown] = true
        return
    }
    await nextTick()
    await afterPaint()
    if (unmounted || !panelActive.value || token !== mountToken || view.value !== shown) return
    mountedViews[shown] = true
}, { immediate: true })

// ── Narrow pane ─────────────────────────────────────────────────────────────
// At or below this width (the pane's, set by the dock layout, not the viewport's), the header is the first row of the
// shown list instead of sitting above it, so a short pane keeps room for the cards. treeNode.css uses the same
// breakpoint (``@container orch``) for the cards.
// The observer records the measured width at once; the layout reads it frozen with the panel, like the rest of the
// presentation state. The header above the lists and the lists' header rows then always agree, also when the pane
// crossed the breakpoint while the tab was hidden (the observer reports it before the deferred activation). The
// first report lands before the first paint, while no view is listed yet: before a view is listed, both layouts
// render the same tree (the header above the placeholder), so starting wide costs no extra mount.
const NARROW_MAX_WIDTH = 480
const panelEl = ref(null)
const measuredNarrow = ref(false)
useResizeObserver(panelEl, (entries) => {
    const width = entries[0]?.contentRect.width ?? 0
    // A hidden tab measures 0: the layout it had stays.
    if (width > 0) measuredNarrow.value = width <= NARROW_MAX_WIDTH
})
const narrow = visibleComputed(() => measuredNarrow.value, false)

const loading = ref(false)
const error = ref(null)
const topology = ref(null)
// Live durations share a clock. Bar scales sample time only on activation or refresh.
const now = ref(Date.now())
const sessionsSnapshotNow = ref(now.value)
const agentsSnapshotNow = ref(now.value)

const AUTO_REFRESH_INTERVAL = 15000
const NOW_INTERVAL = 30000
let autoTimer = null
let nowTimer = null
// In-flight request controller, so a newer load can abort a still-pending one and always win.
let inFlightController = null

// ── Sessions view: the topology re-rooted on the current session ────────────
// Stable across reloads: an unchanged map keeps its identity, so the cards bound to it are not re-patched.
const nodesById = sessionComputed((previous) => {
    const map = {}
    for (const node of topology.value?.nodes ?? []) map[node.id] = node
    return reuseUnchangedMap(previous, map)
}, {})
// ``null`` when the current session is not in the payload (a corrupt spawn edge): "No orchestration data."
const subtree = sessionComputed(() => {
    const tree = topology.value?.tree
    return tree && nodesById.value[props.sessionId] ? findSubtree(tree, props.sessionId) : null
}, null)
// The tree the cards render: the current session is always kept, as the root.
const shownSubtree = sessionComputed(() => {
    if (!subtree.value || showInactive.value) return subtree.value
    return pruneTree(subtree.value, n => n.id === props.sessionId || stateBucketOf(n.id) !== 'stopped')
        ?? { ...subtree.value, children: [] }
}, null)
const currentNode = sessionComputed(() => nodesById.value[props.sessionId] ?? null, null)
const sessionNodes = sessionComputed(() => (subtree.value ? flattenTree(subtree.value) : []), [])
const stateBucketOf = (id) => bucketOfProcessState(nodesById.value[id]?.process?.state ?? 'dead')
// Tiles count the DESCENDANTS (the current session is the first card, not a spawned session).
const sessionCounts = sessionComputed(() => countBuckets(sessionNodes.value.slice(1).map(n => stateBucketOf(n.id))))
// Cost of the current session and everything below it (equals the root card's Σ).
const sessionsCost = sessionComputed(() => currentNode.value?.subtree_total_cost ?? null)

// "Spawned by": the direct parent only. A hidden parent cannot be opened (plain text + crossed-out eye).
const parentNode = sessionComputed(() => parentOf(nodesById.value, props.sessionId))
const parentTitle = sessionComputed(() => {
    const t = parentNode.value?.session?.title
    return (t && t.trim()) ? t : (parentNode.value?.id ?? '').slice(0, 8)
})
const parentHidden = sessionComputed(() => parentNode.value?.session?.hidden === true)
const parentRoute = sessionComputed(() => (parentNode.value && !parentHidden.value
    ? sessionRouteLocation(
        { id: parentNode.value.id, project_id: parentNode.value.session.project_id },
        route,
        { tab: 'orchestration' },
    )
    : null))
// The note explains the crossed-out eye: shown iff a hidden session is displayed (parent or any card).
const showHiddenNote = sessionComputed(() => parentHidden.value
    || sessionNodes.value.some(n => nodesById.value[n.id]?.session?.hidden === true))

// ── Agents view ─────────────────────────────────────────────────────────────
const shownAgentTree = agentComputed(() => {
    if (showInactive.value) return agentTree.value
    return agentTree.value.map(node => pruneTree(node, n => agentIsRunning(n.id))).filter(Boolean)
}, [])
const agentNodes = agentComputed(() => agentTree.value.flatMap(flattenTree), [])
const agentIsRunning = (id) => !!store.getProcessState(id)
const agentCounts = agentComputed(() => countBuckets(agentNodes.value.map(n => (agentIsRunning(n.id) ? 'working' : 'stopped'))))
// The root row's subagents cost (each agent once, an orphan-anchored one included), else the forest sum.
const agentTotalCost = agentComputed(() => agentToolbarCost(store, props.sessionId, agentTree.value))
// Nothing to show yet: the ``/subagents/`` snapshot never landed and no agent is cached. Once it has, an empty
// list means "No subagent.".
const agentsPending = agentComputed(() => !agentNodes.value.length && !store.areSubagentsLoaded(props.sessionId))

// ── Rows: what each view's scroller lists ───────────────────────────────────
// Collapsed node ids, one set per view. Every node starts expanded; a node keeps its state while it is pruned
// ("Show inactive"), hidden under a collapsed ancestor or scrolled away (its card unmounts), for as long as the
// panel is mounted.
const collapsed = { sessions: reactive(new Set()), agents: reactive(new Set()) }
function toggleCollapsed(name, id) {
    const set = collapsed[name]
    if (set.has(id)) set.delete(id)
    else set.add(id)
}
// The content around the cards, as constant rows (frozen: their identity never changes, so the scroller never
// re-patches them for nothing). Each kind has its own key, so a measured height never stands for another kind.
const stateRow = (key, state, icon, message) => Object.freeze({ key, type: 'state', state, icon, message })
const emptyLineRow = (key, icon, message) => Object.freeze({ key, type: 'empty-line', icon, message })
const ROWS = Object.freeze({
    header: Object.freeze({ key: 'header', type: 'header' }),
    loadingTopology: stateRow('state:loading-topology', 'loading', null, 'session.orchestration.loadingTopology'),
    noData: stateRow('state:no-data', 'empty', 'sitemap', 'session.orchestration.noData'),
    loadingSubagents: stateRow('state:loading-subagents', 'loading', null, 'session.orchestration.loadingSubagents'),
    noSubagent: stateRow('state:no-subagent', 'empty', 'robot', 'session.orchestration.noSubagent'),
    parent: Object.freeze({ key: 'parent', type: 'parent' }),
    note: Object.freeze({ key: 'note', type: 'note' }),
    noSpawnedSessions: emptyLineRow('empty-line:no-spawned', 'diagram-project', 'session.orchestration.noSpawnedSessions'),
    noLiveSessions: emptyLineRow('empty-line:no-live', 'diagram-project', 'session.orchestration.noLiveSessions'),
    noRunningSubagent: emptyLineRow('empty-line:no-running', 'robot', 'session.orchestration.noRunningSubagent'),
})
// The error banner's row, one per message (``error`` holds an i18n key).
const errorRows = new Map()
function errorRow(message) {
    if (!errorRows.has(message)) errorRows.set(message, Object.freeze({ key: 'error', type: 'error', message }))
    return errorRows.get(message)
}
// The previous array when every row is the same object at the same place: the scroller then has nothing to do.
const sameRows = (previous, rows) => !!previous && previous.length === rows.length && rows.every((row, i) => row === previous[i])
// In a narrow pane, a listed view starts with the header row (a view not listed yet has the header above it).
const withHeader = (name, rows) => (narrow.value && mountedViews[name] ? [ROWS.header, ...rows] : rows)

// The cards' rows, only once the view is listed. Unchanged rows keep their objects (``previous``).
const sessionTreeRows = sessionComputed(previous => (mountedViews.sessions && shownSubtree.value
    ? buildTreeRows([shownSubtree.value], { isCollapsed: id => collapsed.sessions.has(id), previous })
    : []), [])
const agentTreeRows = agentComputed(previous => (mountedViews.agents
    ? buildTreeRows(shownAgentTree.value, { isCollapsed: id => collapsed.agents.has(id), previous })
    : []), [])
// Each view's list. Like the rest of the view's data, it stops updating while the view is hidden.
const sessionListItems = sessionComputed((previous) => {
    let rows
    // Spinner until the first snapshot lands (not only while a request is in flight: the first read can start late).
    if (!mountedViews.sessions || (!topology.value && !error.value)) rows = [ROWS.loadingTopology]
    else {
        const before = []
        const after = []
        // A failed read never replaces a tree already shown: the banner sits above it.
        if (error.value) before.push(errorRow(error.value))
        if (subtree.value) {
            if (parentNode.value) before.push(ROWS.parent)
            if (showHiddenNote.value) before.push(ROWS.note)
            if (!subtree.value.children.length) after.push(ROWS.noSpawnedSessions)
            else if (!shownSubtree.value.children.length) after.push(ROWS.noLiveSessions)
        } else if (topology.value) after.push(ROWS.noData)
        rows = before.length || after.length ? before.concat(sessionTreeRows.value, after) : sessionTreeRows.value
    }
    rows = withHeader('sessions', rows)
    return sameRows(previous, rows) ? previous : rows
}, [ROWS.loadingTopology])
const agentListItems = agentComputed((previous) => {
    let rows
    if (!mountedViews.agents || agentsPending.value) rows = [ROWS.loadingSubagents]
    else if (!agentNodes.value.length) rows = [ROWS.noSubagent]
    else rows = agentTreeRows.value.length ? agentTreeRows.value : [ROWS.noRunningSubagent]
    rows = withHeader('agents', rows)
    return sameRows(previous, rows) ? previous : rows
}, [ROWS.loadingSubagents])

// ── Time bars: each node relative to its direct parent ──────────────────────
// The current session's own span anchors the first level in BOTH views: it is the first card of the sessions
// view, and an extra item (no card) of the subagents view. ``null`` while its row is not loaded.
const currentSessionItem = agentComputed(previous => {
    const row = store.getSession(props.sessionId)
    if (!row) return null
    const working = bucketOfProcessState(store.getProcessState(props.sessionId)?.state ?? 'dead') === 'working'
    const item = {
        id: props.sessionId,
        start: isoMs(row.created_at),
        // Streaming changes this timestamp, but a working parent's bar uses snapshot time.
        end: working ? null : isoMs(row.last_new_content_at),
        working,
    }
    return previous && Object.keys(item).every(key => item[key] === previous[key]) ? previous : item
}, null)
// Each view has its OWN items and geometry, independent of the selected view: both trees stay mounted, and a
// switch must not re-patch them with the other view's bars.
const agentItems = agentComputed(() => {
    const items = agentNodes.value.map(n => ({
        id: n.id,
        start: isoMs(n.entry?.startedAt),
        end: isoMs(n.entry?.stoppedAt ?? n.entry?.agentStoppedAt),
        working: agentIsRunning(n.id),
    }))
    return currentSessionItem.value ? [currentSessionItem.value, ...items] : items
})
const sessionItems = sessionComputed(() => sessionNodes.value.map(n => {
    const node = nodesById.value[n.id]
    return {
        id: n.id,
        start: isoMs(node?.session?.created_at),
        end: isoMs(node?.session?.last_new_content_at),
        working: stateBucketOf(n.id) === 'working',
    }
}))
const timelineItems = visibleComputed(() => (view.value === 'agents' ? agentItems.value : sessionItems.value), [])
// The global range only serves the cumulative-time tile (``rangeEnd``); the bars use the per-view geometry below.
const globalTimeline = visibleComputed(() => computeTimeline(timelineItems.value, now.value), { range: null })
// Bar geometry: root = the re-rooted subtree (sessions view) or a virtual node standing for the current
// session (subagents view; with no item while its row is not loaded, the first level then ranges itself).
function geometryOf(calculate, snapshotNow, getRoot, items) {
    return calculate((previous) => {
        const root = getRoot()
        if (!root) return { geometry: {} }
        const itemsById = Object.fromEntries(items.value.map(item => [item.id, item]))
        // Per-node geometry objects (and the whole result) are reused when unchanged, like the nodes.
        const geometry = reuseUnchangedMap(previous?.geometry, computeTreeGeometry(root, itemsById, snapshotNow.value))
        return geometry === previous?.geometry ? previous : { geometry }
    }, { geometry: {} })
}
const agentsTimeline = geometryOf(agentComputed, agentsSnapshotNow, () => ({ id: props.sessionId, children: agentTree.value }), agentItems)
const sessionsTimeline = geometryOf(sessionComputed, sessionsSnapshotNow, () => subtree.value, sessionItems)
provide(SESSION_TREE_CONTEXT, { active: sessionsActive, nodesById, timeline: sessionsTimeline, now })
provide(AGENT_TREE_CONTEXT, { active: agentsActive, timeline: agentsTimeline, now })
const hasWorkingNode = visibleComputed(() => timelineItems.value.some(item => item.working), false)

// The header's tiles. ``null`` while there is nothing to summarise (loading, error, no data).
const summary = visibleComputed(() => {
    // Every node below the current session: the current session (first card, or the extra item of the
    // subagents view) is never counted.
    const cumulative = cumulativeSeconds(timelineItems.value, globalTimeline.value.range?.end, props.sessionId)
    if (view.value === 'agents') {
        return { kind: 'agents', counts: agentCounts.value, cost: agentTotalCost.value, cumulativeSeconds: cumulative }
    }
    if (!subtree.value) return null
    return { kind: 'sessions', counts: sessionCounts.value, cost: sessionsCost.value, cumulativeSeconds: cumulative }
}, null)

// The header's props and listeners: one header above the lists in a wide pane (or above a view not listed yet), else
// the header row of the shown list. Each list gets them only in a narrow pane, frozen with its view while hidden.
const HEADER_LISTENERS = Object.freeze({
    'onUpdate:view': (value) => { selectedView.value = value },
    'onUpdate:showInactive': (value) => { showInactive.value = value },
    onRefresh: () => refresh(),
})
const headerProps = computed(() => ({
    canSwitchView: canSwitchView.value,
    view: view.value,
    orchestrationActivity: orchestrationActivity.value,
    showInactive: showInactive.value,
    refreshing: refreshing.value,
    summary: summary.value,
    showCosts: showCosts.value,
    ...HEADER_LISTENERS,
}))
const sessionsHeader = sessionComputed(() => (narrow.value ? headerProps.value : null), null)
const agentsHeader = agentComputed(() => (narrow.value ? headerProps.value : null), null)

// Auto-refresh gate: the poll runs while at least one node of the WHOLE payload is not ``dead`` (a live
// ancestor or sibling keeps the parent line and the payload fresh), while the sessions view is visible.
const hasLiveNode = sessionComputed(() =>
    (topology.value?.nodes ?? []).some(n => (n.process?.state ?? 'dead') !== 'dead'),
)

// ``loading`` covers EVERY topology read in flight (user click, activation, silent poll tick): it drives the
// Refresh button's spinner and nothing else, so the tree already rendered stays on screen while it runs.
// ``silent`` ticks (background polls) keep the last good snapshot on failure and raise no error banner.
async function load({ silent = false } = {}) {
    if (!sessionsActive.value || !props.projectId || !props.sessionId) return
    if (!props.hasSpawnTree) return  // no spawned session: nothing to fetch
    if (inFlightController) inFlightController.abort()
    const controller = new AbortController()
    inFlightController = controller
    loading.value = true
    try {
        const url = `/api/projects/${encodeURIComponent(props.projectId)}/sessions/${encodeURIComponent(props.sessionId)}/topology/`
        const response = await fetch(url, { signal: controller.signal })
        if (!response.ok) {
            throw new Error(`Failed to load topology: ${response.status}`)
        }
        const payload = await response.json()
        if (controller.signal.aborted || inFlightController !== controller || !sessionsActive.value) return
        const previous = topology.value
        // Unchanged nodes / subtrees keep their previous objects: Vue then patches only what changed.
        topology.value = previous
            ? { ...payload, nodes: reuseUnchangedNodes(previous.nodes, payload.nodes ?? []), tree: reuseUnchangedTree(previous.tree, payload.tree) }
            : payload
        sessionsSnapshotNow.value = Date.now()
        now.value = sessionsSnapshotNow.value
        error.value = null
    } catch (e) {
        if (controller.signal.aborted || inFlightController !== controller || !sessionsActive.value || e.name === 'AbortError') return // superseded by a newer load
        console.error('Failed to load orchestration topology:', e)
        if (!silent || !topology.value) {
            error.value = 'session.orchestration.loadError'
        }
    } finally {
        // A superseded (aborted) read leaves the flag to the newer one, which owns the controller now.
        if (inFlightController === controller) {
            inFlightController = null
            loading.value = false
        }
    }
}

function stopAuto() {
    if (autoTimer !== null) {
        clearInterval(autoTimer)
        autoTimer = null
    }
}
function syncAuto() {
    const shouldRun = sessionsActive.value && hasLiveNode.value
    if (shouldRun && autoTimer === null) {
        autoTimer = setInterval(() => load({ silent: true }), AUTO_REFRESH_INTERVAL)
    } else if (!shouldRun) {
        stopAuto()
    }
}
watch([sessionsActive, hasLiveNode], syncAuto, { immediate: true })

function stopNow() {
    if (nowTimer !== null) {
        clearInterval(nowTimer)
        nowTimer = null
    }
}
// The ``now`` timer: only while the tab is active and a displayed node is working.
function syncNow() {
    const shouldRun = panelActive.value && hasWorkingNode.value
    if (shouldRun && nowTimer === null) {
        now.value = Date.now()
        nowTimer = setInterval(() => { now.value = Date.now() }, NOW_INTERVAL)
    } else if (!shouldRun) {
        stopNow()
    }
}
watch([panelActive, hasWorkingNode], syncNow, { immediate: true })

// Refreshing the agent view re-reads the ``/subagents/`` snapshot: the tree itself is live over the
// WebSocket, and so are the per-agent costs (``statistics_updated`` patches them), but the other
// per-agent numbers it carries (turns, context, model) only move with a read.
// A counter: the activation read, the "agents appeared" read and a click can overlap.
const agentReads = ref(0)
let agentReadIncludesAgents = false
let pendingAgentRefresh = false
// The Refresh button spins while ANY read is in flight (topology or subagents snapshot), whichever view is shown.
const refreshing = visibleComputed(() => view.value === 'agents' ? agentReads.value > 0 : loading.value, false)
async function refreshAgents() {
    if (unmounted || !agentsActive.value) return
    agentReadIncludesAgents = hasAgents.value
    pendingAgentRefresh = false
    agentReads.value++
    try {
        await store.fetchSubagentsState(props.projectId, props.sessionId)
        if (!unmounted && agentsActive.value) agentsSnapshotNow.value = Date.now()
    } finally {
        agentReads.value--
        // A live link newer than an in-flight snapshot keeps its identity but
        // skips that snapshot's metrics. One newer read fills them afterwards.
        if (!unmounted && agentReads.value === 0 && pendingAgentRefresh && agentsActive.value) refreshAgents()
    }
}
function refresh() {
    return view.value === 'agents' ? refreshAgents() : load()
}

// Fetch only the selected, visible view. An obsolete topology response never
// replaces the snapshot, even if the transport resolves after cancellation.
watch(() => sessionsActive.value && props.hasSpawnTree
    ? `${props.projectId}/${props.sessionId}` : null, key => {
    if (key) {
        sessionsSnapshotNow.value = Date.now()
        load()
    } else if (inFlightController) {
        inFlightController.abort()
        inFlightController = null
        loading.value = false
    }
}, { immediate: true })
watch([agentsActive, () => props.projectId, () => props.sessionId], ([active]) => {
    if (!active) return
    agentsSnapshotNow.value = Date.now()
    refreshAgents()
}, { immediate: true })
// Late-discovered links still need their historical metrics while this view is open.
watch(hasAgents, (has, had) => {
    if (!has || had !== false || !agentsActive.value) return
    if (agentReads.value === 0) refreshAgents()
    else if (!agentReadIncludesAgents) pendingAgentRefresh = true
})

onUnmounted(() => {
    unmounted = true
    pendingAgentRefresh = false
    for (const id of pendingFrames) cancelAnimationFrame(id)
    pendingFrames.clear()
    stopAuto()
    stopNow()
    if (inFlightController) inFlightController.abort()
})
</script>

<template>
    <div ref="panelEl" class="orchestration-panel">
        <div class="orch-frame">
            <OrchestrationHeader v-if="!narrow || !mountedViews[view]" v-bind="headerProps" />

            <!-- Both views stay mounted once shown (v-show), each in its own list; a view not listed yet shows a
                 placeholder row. -->
            <div v-show="view === 'agents'" class="orch-view">
                <OrchestrationList name="agents" :items="agentListItems" :shown="view === 'agents'" :active="agentsActive" :header="agentsHeader">
                    <template #row="{ item }">
                        <AgentTreeNode
                            v-if="item.type === 'node'"
                            :node="item.node"
                            :row="item"
                            :session-id="sessionId"
                            :project-id="projectId"
                            @toggle="toggleCollapsed('agents', item.id)"
                        />
                    </template>
                </OrchestrationList>
            </div>
            <div v-show="view === 'sessions'" class="orch-view">
                <OrchestrationList name="sessions" :items="sessionListItems" :shown="view === 'sessions'" :active="sessionsActive" :header="sessionsHeader">
                    <template #row="{ item }">
                        <OrchestrationNode
                            v-if="item.type === 'node'"
                            :node="item.node"
                            :row="item"
                            :current-session-id="sessionId"
                            @toggle="toggleCollapsed('sessions', item.id)"
                        />
                        <div v-else-if="item.type === 'parent'" class="orch-parent">
                            <wa-icon name="arrow-turn-up" class="orch-parent-icon"></wa-icon>
                            <i18n-t scope="global" keypath="session.orchestration.spawnedBy" tag="span" class="orch-parent-label" style="display: contents">
                                <template #parent>
                                    <router-link v-if="parentRoute" :to="parentRoute" class="orch-parent-link" style="color: var(--wa-color-text-normal)">{{ parentTitle }}</router-link>
                                    <template v-else>
                                        <span class="orch-parent-link" style="color: var(--wa-color-text-normal)">{{ parentTitle }}</span>
                                        <wa-icon name="eye-slash" :label="$t('session.orchestration.hiddenSession')" :title="$t('session.orchestration.hiddenSession')"></wa-icon>
                                    </template>
                                </template>
                            </i18n-t>
                        </div>
                        <div v-else-if="item.type === 'note'" class="orch-note">
                            <i18n-t scope="global" keypath="session.orchestration.hiddenNote">
                                <template #icon><wa-icon name="eye-slash" class="orch-note-icon"></wa-icon></template>
                            </i18n-t>
                        </div>
                    </template>
                </OrchestrationList>
            </div>
        </div>
    </div>
</template>

<style scoped>
/* The pane is a size container: narrow layouts follow ITS width (set by the dock layout), not the viewport. The panel
   itself switches its layout in script (``NARROW_MAX_WIDTH``); the cards use the container (treeNode.css). */
.orchestration-panel {
    container: orch / inline-size;
    height: 100%;
    min-height: 0;
    /* One card look for the node cards (.ocard) and the summary tiles (.osum-tile): the block cards of
       styles/surfaces.css (light and dark), shared with the Timeline's session blocks, the bands of session events
       in the chat and the home's cards. */
    --orch-card-bg: var(--block-card-bg);
    --orch-card-border: var(--block-card-border);
    --orch-card-shadow: var(--block-card-shadow);
}

/* Never scrolls: each view's list is its own scroll container, in a wide or a narrow pane. */
.orch-frame {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    overflow: hidden;
}

.orch-view {
    /* Bounds its list (``height: 100%``): without a bounded height, the scroller would grow to its content and
       mount every row. v-show only toggles its display. */
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
}

/* The "Spawned by" line: the parent's title is the only link. */
.orch-parent {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    min-width: 0;
    padding: var(--wa-space-xs) var(--wa-space-s);
    border-radius: var(--wa-border-radius-m);
    border: 1px dashed var(--wa-color-brand-border-quiet);
    background: color-mix(in oklab, var(--wa-color-brand-fill-quiet) 30%, transparent);
    font-size: var(--wa-font-size-s);
}

.orch-parent-icon {
    flex: none;
    color: var(--wa-color-brand-60);
}

.orch-parent-label {
    /* The label never wraps: only the parent's title shrinks (ellipsis). */
    flex: none;
    white-space: nowrap;
    color: var(--wa-color-text-quiet);
}

.orch-parent-link {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-weight: 600;
    color: inherit;
    text-decoration: none;
}

a.orch-parent-link:hover {
    text-decoration: underline;
}

.orch-note {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
    font-style: italic;
}

.orch-note-icon {
    /* Inline reference to the hidden-session marker, in the flow of the text. */
    vertical-align: -0.1em;
    margin-inline: 0.1em;
}
</style>
