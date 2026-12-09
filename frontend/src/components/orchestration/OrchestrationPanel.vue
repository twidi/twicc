<script setup>
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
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
// row, in its own VirtualScroller: only the rows near the viewport are mounted, whatever the tree size. The content
// around the cards (the loading / empty states, the error banner, the "Spawned by" line, the hidden-session note,
// the empty lines) is made of rows too, so the scroller measures it like the cards. The collapse state of the
// cards lives here (a card unmounts when it scrolls away). Spec: docs/plans/2026-12-09-orchestration-virtual-scroller-design.md.
import { ref, reactive, computed, watch, nextTick, onUnmounted, useId, provide } from 'vue'
import { useRoute } from 'vue-router'
import VirtualScroller from '../virtual-scroller/VirtualScroller.vue'
import OrchestrationNode from './OrchestrationNode.vue'
import AgentTreeNode from './AgentTreeNode.vue'
import OrchestrationSummary from './OrchestrationSummary.vue'
import OrchestrationTabActivity from './OrchestrationTabActivity.vue'
import SegmentedControl from '../ui/SegmentedControl.vue'
import AppTooltip from '../ui/AppTooltip.vue'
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
const VIEW_OPTIONS = computed(() => [
    { value: 'sessions', label: t('common.entities.sessions'), icon: 'diagram-project' },
    { value: 'agents', label: t('session.orchestration.subagents'), icon: 'robot' },
])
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
// the first time it is selected, AFTER the paint: until then its scroller holds a light placeholder row. The
// scroller then stays mounted and is only toggled with ``v-show``: going back is instant, the fresh data patches
// it, and the scroller restores its own position (it saves its anchor when hidden, see useVirtualScroll).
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
const rowKey = item => item.key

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
    return sameRows(previous, rows) ? previous : rows
}, [ROWS.loadingTopology])
const agentListItems = agentComputed((previous) => {
    let rows
    if (!mountedViews.agents || agentsPending.value) rows = [ROWS.loadingSubagents]
    else if (!agentNodes.value.length) rows = [ROWS.noSubagent]
    else rows = agentTreeRows.value.length ? agentTreeRows.value : [ROWS.noRunningSubagent]
    return sameRows(previous, rows) ? previous : rows
}, [ROWS.loadingSubagents])
// The look of a row's wrapper. Vertical spacing lives in the rows (the scroller lays them out from 0): the list's
// padding in the first and last rows, and the gap above every other row. A card owns its gap (treeNode.css),
// except the tree's first card, which follows the rows before it like any other row.
function rowClass(item, index, items) {
    return {
        'orch-row--node': item.type === 'node',
        'orch-row--first': index === 0,
        'orch-row--last': index === items.length - 1,
        'orch-row--spaced': index > 0 && (item.type !== 'node' || item.isFirst),
    }
}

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

// ── Scroll-to-edge buttons ──────────────────────────────────────────────────
// Shown only when the shown view's list actually scrolls. Each view has its own scroller, which keeps its own
// position when hidden and shown again.
const sessionsScrollerRef = ref(null)
const agentsScrollerRef = ref(null)
const scrollBottomButtonId = useId()
const scrollTopButtonId = useId()
const shownScroller = () => (view.value === 'agents' ? agentsScrollerRef.value : sessionsScrollerRef.value)
const hasOverflow = visibleComputed(() => {
    const scroller = shownScroller()
    return !!scroller && scroller.scrollableHeight > scroller.viewportHeight + 1
}, false)

// The bottom: rows not measured yet count at the estimated height, so one scroll to the estimated bottom can stop
// short of the real one once the last rows mount and measure. ``scrollToEdge`` jumps, waits for the heights to
// settle and checks, until the bottom holds. It jumps without animation: the scroller gives no end signal for a
// smooth scroll (a smooth scroll followed by a settle would need a ``scrollend`` listener with user-scroll and
// no-scroll guards). The top sits at 0 whatever the heights: a smooth scroll lands there.
function scrollListTo(toBottom) {
    const scroller = shownScroller()
    if (toBottom) scroller?.scrollToEdge('bottom')
    else scroller?.scrollToTop({ behavior: 'smooth' })
}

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
    <div class="orchestration-panel">
        <div class="orch-frame">
            <div class="orch-header">
                <div class="orch-toolbar">
                    <SegmentedControl
                        v-if="canSwitchView"
                        class="orch-view-switch"
                        :label="$t('session.orchestration.treeLabel')"
                        :model-value="view"
                        :options="VIEW_OPTIONS"
                        @update:model-value="selectedView = $event"
                    >
                        <!-- Only the view NOT shown: the other category, when it is busy. -->
                        <template #option-sessions>
                            <OrchestrationTabActivity v-if="view !== 'sessions'" class="orch-switch-activity" only="sessions" :activity="orchestrationActivity" />
                        </template>
                        <template #option-agents>
                            <OrchestrationTabActivity v-if="view !== 'agents'" class="orch-switch-activity" only="subagents" :activity="orchestrationActivity" />
                        </template>
                    </SegmentedControl>
                    <span v-else class="orch-mode-tag">
                        <wa-icon :name="view === 'agents' ? 'robot' : 'diagram-project'"></wa-icon>
                        {{ view === 'agents' ? $t('session.orchestration.subagents') : $t('common.entities.sessions') }}
                    </span>
                    <wa-switch
                        class="orch-inactive-switch"
                        size="small"
                        :checked="showInactive"
                        @change="showInactive = $event.target.checked"
                    >{{ $t('session.orchestration.showInactive') }}</wa-switch>
                    <wa-button
                        size="small"
                        appearance="plain"
                        :title="$t('session.orchestration.refresh')"
                        :loading="refreshing"
                        :disabled="refreshing"
                        @click="refresh()"
                    >
                        <wa-icon slot="start" name="arrow-rotate-right"></wa-icon>
                        {{ $t('session.orchestration.refresh') }}
                    </wa-button>
                </div>
                <OrchestrationSummary v-if="summary" v-bind="summary" :show-costs="showCosts" />
            </div>

            <!-- Both views stay mounted once shown (v-show), each in its own scroller; a view not listed yet shows a
                 placeholder row. -->
            <div v-show="view === 'agents'" class="orch-view">
                <VirtualScroller
                    ref="agentsScrollerRef"
                    class="orch-list"
                    data-view="agents"
                    :items="agentListItems"
                    :item-key="rowKey"
                    :min-item-height="120"
                    :follow-bottom="false"
                    prevent-auto-scroll-to-bottom
                    keep-anchor-on-items-change
                >
                    <template #before>
                        <!-- Edge-to-edge scroll buttons, only when the list scrolls: "down" floats over the top-right
                             corner of the list and scrolls away with it (no room taken); "up" follows the last row. -->
                        <Transition name="orch-scroll-fade">
                            <wa-button
                                v-if="hasOverflow && view === 'agents'"
                                :id="scrollBottomButtonId"
                                class="orch-scroll-btn orch-scroll-btn--top floating-over-text"
                                size="small"
                                variant="neutral"
                                appearance="filled"
                                :aria-label="$t('session.orchestration.scrollBottom')"
                                @click="scrollListTo(true)"
                            >
                                <wa-icon name="arrow-down"></wa-icon>
                            </wa-button>
                        </Transition>
                        <AppTooltip
                            v-if="hasOverflow && view === 'agents'"
                            :for="scrollBottomButtonId"
                            placement="left"
                        >{{ $t('session.orchestration.scrollBottom') }}</AppTooltip>
                    </template>
                    <template #default="{ item, index }">
                        <div class="orch-row" :class="rowClass(item, index, agentListItems)">
                            <AgentTreeNode
                                v-if="item.type === 'node'"
                                :node="item.node"
                                :row="item"
                                :session-id="sessionId"
                                :project-id="projectId"
                                @toggle="toggleCollapsed('agents', item.id)"
                            />
                        <div
                            v-else-if="item.type === 'state'"
                            class="orch-state"
                            :class="{ 'orch-state-empty': item.state === 'empty' }"
                        >
                            <wa-spinner v-if="item.state === 'loading'"></wa-spinner>
                            <wa-icon v-else :name="item.icon"></wa-icon>
                            <span>{{ $t(item.message) }}</span>
                        </div>
                        <div v-else-if="item.type === 'empty-line'" class="orch-empty-line">
                            <wa-icon :name="item.icon"></wa-icon>
                            {{ $t(item.message) }}
                        </div>
                        </div>
                    </template>
                    <template #after>
                        <Transition name="orch-scroll-fade">
                            <wa-button
                                v-if="hasOverflow && view === 'agents'"
                                :id="scrollTopButtonId"
                                class="orch-scroll-btn orch-scroll-btn--bottom floating-over-text"
                                size="small"
                                variant="neutral"
                                appearance="filled"
                                :aria-label="$t('session.orchestration.scrollTop')"
                                @click="scrollListTo(false)"
                            >
                                <wa-icon name="arrow-up"></wa-icon>
                            </wa-button>
                        </Transition>
                        <AppTooltip
                            v-if="hasOverflow && view === 'agents'"
                            :for="scrollTopButtonId"
                            placement="left"
                        >{{ $t('session.orchestration.scrollTop') }}</AppTooltip>
                    </template>
                </VirtualScroller>
            </div>
            <div v-show="view === 'sessions'" class="orch-view">
                <VirtualScroller
                    ref="sessionsScrollerRef"
                    class="orch-list"
                    data-view="sessions"
                    :items="sessionListItems"
                    :item-key="rowKey"
                    :min-item-height="120"
                    :follow-bottom="false"
                    prevent-auto-scroll-to-bottom
                    keep-anchor-on-items-change
                >
                    <template #before>
                        <!-- Edge-to-edge scroll buttons, only when the list scrolls: "down" floats over the top-right
                             corner of the list and scrolls away with it (no room taken); "up" follows the last row. -->
                        <Transition name="orch-scroll-fade">
                            <wa-button
                                v-if="hasOverflow && view === 'sessions'"
                                :id="scrollBottomButtonId"
                                class="orch-scroll-btn orch-scroll-btn--top floating-over-text"
                                size="small"
                                variant="neutral"
                                appearance="filled"
                                :aria-label="$t('session.orchestration.scrollBottom')"
                                @click="scrollListTo(true)"
                            >
                                <wa-icon name="arrow-down"></wa-icon>
                            </wa-button>
                        </Transition>
                        <AppTooltip
                            v-if="hasOverflow && view === 'sessions'"
                            :for="scrollBottomButtonId"
                            placement="left"
                        >{{ $t('session.orchestration.scrollBottom') }}</AppTooltip>
                    </template>
                    <template #default="{ item, index }">
                        <div class="orch-row" :class="rowClass(item, index, sessionListItems)">
                            <OrchestrationNode
                                v-if="item.type === 'node'"
                                :node="item.node"
                                :row="item"
                                :current-session-id="sessionId"
                                @toggle="toggleCollapsed('sessions', item.id)"
                            />
                        <div
                            v-else-if="item.type === 'state'"
                            class="orch-state"
                            :class="{ 'orch-state-empty': item.state === 'empty' }"
                        >
                            <wa-spinner v-if="item.state === 'loading'"></wa-spinner>
                            <wa-icon v-else :name="item.icon"></wa-icon>
                            <span>{{ $t(item.message) }}</span>
                        </div>
                        <div v-else-if="item.type === 'empty-line'" class="orch-empty-line">
                            <wa-icon :name="item.icon"></wa-icon>
                            {{ $t(item.message) }}
                        </div>
                            <!-- A failed read never replaces a tree already shown: the banner is a row above it. -->
                            <wa-callout v-else-if="item.type === 'error'" variant="danger" size="small">
                                <wa-icon slot="icon" name="triangle-exclamation"></wa-icon>
                                {{ $t(item.message) }}
                            </wa-callout>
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
                        </div>
                    </template>
                    <template #after>
                        <Transition name="orch-scroll-fade">
                            <wa-button
                                v-if="hasOverflow && view === 'sessions'"
                                :id="scrollTopButtonId"
                                class="orch-scroll-btn orch-scroll-btn--bottom floating-over-text"
                                size="small"
                                variant="neutral"
                                appearance="filled"
                                :aria-label="$t('session.orchestration.scrollTop')"
                                @click="scrollListTo(false)"
                            >
                                <wa-icon name="arrow-up"></wa-icon>
                            </wa-button>
                        </Transition>
                        <AppTooltip
                            v-if="hasOverflow && view === 'sessions'"
                            :for="scrollTopButtonId"
                            placement="left"
                        >{{ $t('session.orchestration.scrollTop') }}</AppTooltip>
                    </template>
                </VirtualScroller>
            </div>
        </div>
    </div>
</template>

<style scoped>
/* The status icon on the view switch's inactive segment sits 2px lower, on both segments. */
.orch-switch-activity {
    transform: translateY(2px);
}

/* The pane is a size container: narrow layouts follow ITS width (set by the dock layout), not the viewport. */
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

.orch-frame {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    overflow: hidden;
}

.orch-header {
    flex-shrink: 0;
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
    padding: var(--wa-space-s) var(--wa-space-m) var(--wa-space-m);
    border-bottom: var(--divider-size, 1px) solid var(--wa-color-surface-border);
}

.orch-toolbar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--wa-space-s);
    /* The switch and Refresh sit on the right. The view switch (or the mode tag) takes the free space of its
       own line, and every other line packs to the right, so each of them wraps alone and stays on the right. */
    justify-content: flex-end;
}

.orch-view-switch,
.orch-mode-tag {
    margin-inline-end: auto;
}

.orch-inactive-switch {
    white-space: nowrap;
}

.orch-view-switch {
    flex-shrink: 0;
}

.orch-mode-tag {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-xs);
    font-weight: 600;
}

.orch-mode-tag wa-icon {
    color: var(--wa-color-brand-60);
}

.orch-view {
    /* Bounds its scroller (``height: 100%``): without a bounded height, the scroller would grow to its content and
       mount every row. v-show only toggles its display. */
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
}

/* A view's scroller is the scroll container of its list (and the anchor of the floating "scroll to bottom"
   button: the scroller is ``position: relative``). The rows are laid out from 0: the vertical spacing lives in
   the rows (``.orch-row--*``), only the horizontal padding sits here. */
.orch-list {
    flex: 1;
    min-height: 0;
    padding-inline: var(--wa-space-m);
}

.orch-row--first {
    padding-top: var(--wa-space-m);
}

.orch-row--last {
    padding-bottom: var(--wa-space-m);
}

/* The gap above a row that is not a card (a card owns its gap, see treeNode.css) or that is the tree's first card. */
.orch-row--spaced {
    padding-top: var(--wa-space-s);
}

.orch-row--node {
    line-height: 1.5;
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

.orch-empty-line {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--wa-space-xs);
    padding: var(--wa-space-m);
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}

.orch-state {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--wa-space-s);
    height: 200px;
    color: var(--wa-color-text-quiet);
}

.orch-state-empty {
    flex-direction: column;
    font-size: var(--wa-font-size-l);
}

/* Scroll-to-edge buttons: same look as the Plan tab's "scroll to top" (FilePane.vue
   .preview-action-btn / .preview-scroll-top-btn, scoped there, hence repeated here): a small round
   button, subtle at rest and solid on hover, on the translucent .floating-over-text surface
   (styles/transcript-tokens.css). Unlike it, they sit in the list's scroller, right-aligned. */
.orch-scroll-btn {
    align-self: flex-end;
    flex: none;
    opacity: 0.6;
    transition: opacity 0.15s ease;
}
/* The top button ("scroll to bottom") takes no line of its own: it floats over the top-right corner of the
   list, in the first row's padding band, and scrolls away with the list. */
.orch-scroll-btn--top {
    position: absolute;
    top: var(--wa-space-2xs);
    right: var(--wa-space-2xs);
    z-index: 2;
}
/* The bottom button ("scroll to top") follows the last row: the same gap above it as between rows (the last row
   ends with the list's bottom padding), and the list's bottom padding below it. */
.orch-scroll-btn--bottom {
    margin-top: calc(var(--wa-space-s) - var(--wa-space-m));
    margin-bottom: var(--wa-space-m);
}
.orch-scroll-btn:hover {
    opacity: 1;
}
.orch-scroll-btn::part(base) {
    border-radius: 50%;
    aspect-ratio: 1;
    padding: 0;
}
.orch-scroll-fade-enter-active,
.orch-scroll-fade-leave-active {
    transition: opacity 0.2s ease;
}
.orch-scroll-fade-enter-from,
.orch-scroll-fade-leave-to {
    opacity: 0 !important;
}

/* Narrow pane: the header is no longer fixed — it scrolls away with the body, so a short pane keeps room for
   the cards. The frame scrolls, so the list grows to its content (the parent selector outweighs the scroller's
   own ``height`` and ``overflow-y``). */
@container orch (max-width: 480px) {
    .orch-frame {
        display: block;
        overflow: auto;
    }

    .orch-view > .orch-list {
        height: auto;
        overflow: visible;
    }
}
</style>
