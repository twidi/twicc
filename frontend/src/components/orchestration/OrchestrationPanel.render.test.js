import test from 'node:test'
import assert from 'node:assert/strict'
import * as Vue from 'vue'
import { compileComponent, makeRenderer, flush, row, descendants, deferred, virtualScroller } from '../../../tests/helpers/scrollerComponentHarness.js'
import * as view from '../../utils/orchestrationView.js'
import * as links from '../../utils/agentLinkIndex.js'
import * as metrics from '../../utils/agentTreeMetrics.js'
import * as dates from '../../utils/date.js'
import * as background from '../../utils/backgroundWork.js'
import * as labels from '../../utils/agentLabel.js'
import * as keys from './orchestrationKeys.js'
import * as visibility from './useVisibleComputed.js'
import * as rows from '../../utils/orchestrationRows.js'

const START = '2026-10-07T10:00:00Z'
const END = '2026-10-07T10:01:00Z'
const NOW = Date.parse('2026-10-07T10:02:00Z')
const Cost = compileComponent(new URL('../ui/CostDisplay.vue', import.meta.url))
const Bar = compileComponent(new URL('./OrchestrationTimeBar.vue', import.meta.url))
const AnnotationLevel = compileComponent(new URL('./AnnotationTreeLevel.vue', import.meta.url))
const Annotations = compileComponent(new URL('./OrchestrationAnnotations.vue', import.meta.url), {
    '@vueuse/core': { useResizeObserver: () => {} }, './AnnotationTreeLevel.vue': AnnotationLevel,
    '../../directives/vPopoverFocusFix': { vPopoverFocusFix: {} }, '../../utils/orchestrationView': view,
})
const Guides = compileComponent(new URL('./OrchestrationRowGuides.vue', import.meta.url), { '../../utils/orchestrationRows.js': rows })
const inert = { render: () => null }
// The fake renderer has no CSS transitions (no classList, no computed style): the edge buttons fade with none.
const transition = { props: ['name'], setup: (_, { slots }) => () => slots.default?.() }
const route = { name: 'project', params: { projectId: 'p' }, query: {} }
const helpers = { getEffectiveContextMax: () => 1000, getChoiceLabel: () => '1K', getSummaryParts: () => [] }

function fixture(t, { agents = false, active = true, both = false, agentCount = 0 } = {}) {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW })
    const local = Vue.reactive(links.agentLinkState())
    const state = Vue.reactive({ sessions: { root: { provider: 'claude', created_at: START, last_new_content_at: END } }, processStates: {} })
    let treeReads = 0, sessionReads = 0, geometryReads = 0, panelUpdates = 0
    const store = {
        getSession: id => { sessionReads++; return state.sessions[id] }, getSessionProvider: () => 'claude',
        getProcessState: id => state.processStates[id], getEffectiveContextMax: () => 1000,
        getAgentLinkInfo: id => local.agentLinkIndex[id],
        hasSubagents: () => links.hasTreeAgents(local, 'root'), getAgentTree: (root, previous) => { treeReads++; return links.buildAgentTree(local, root, previous) },
        getOrchestrationActivity: () => null, areSubagentsLoaded: () => true,
        fetchSubagentsState: async () => {},
    }
    if (agents) {
        for (const [id, owner] of [['live', 'root'], ['branch', 'root'], ['finished', 'branch']]) {
            links.setAgentLink(local, owner, `spawn-${id}`, { agentId: id, rootSessionId: 'root',
                startedAt: START, stoppedAt: END, metrics: { selfCost: 1, totalCost: 1, userMessageCount: 2 }, displayName: id })
        }
        state.processStates.live = { state: 'assistant_turn', synthetic: true }
        // Extra stopped subagents under the root, listed after the three above (later start).
        for (let i = 0; i < agentCount; i++) {
            links.setAgentLink(local, 'root', `spawn-extra-${i}`, { agentId: `extra-${i}`, rootSessionId: 'root',
                startedAt: END, stoppedAt: END, metrics: { selfCost: 1, totalCost: 1 }, displayName: `extra-${i}` })
        }
    }
    const node = id => ({ id, session: { project_id: 'p', provider: 'claude', title: id, created_at: START,
        last_new_content_at: END, total_cost: 1, user_message_count: 2 }, process: { state: id === 'live' ? 'assistant_turn' : 'dead' }, subtree_total_cost: 1 })
    let payload = { nodes: ['root', 'live', 'branch', 'finished'].map(node),
        tree: { id: 'root', children: [{ id: 'live', children: [] }, { id: 'branch', children: [{ id: 'finished', children: [] }] }] } }
    let reads = 0
    t.mock.method(globalThis, 'fetch', async () => { reads++; return { ok: true, json: async () => structuredClone(payload) } })
    const settings = Vue.reactive({ areCostsShown: true })
    const frames = new Map()
    let frameId = 0
    const oldRequest = globalThis.requestAnimationFrame, oldCancel = globalThis.cancelAnimationFrame
    globalThis.requestAnimationFrame = callback => { frames.set(++frameId, callback); return frameId }
    globalThis.cancelAnimationFrame = id => frames.delete(id)
    // Restored after the unmount (below): the panel cancels its pending frames when it unmounts.
    const restoreFrames = () => { globalThis.requestAnimationFrame = oldRequest; globalThis.cancelAnimationFrame = oldCancel }
    const Switch = compileComponent(new URL('../ui/SegmentedControl.vue', import.meta.url), {
        '../../composables/useGlideInk': { useGlideInk: () => {} },
    })
    const common = {
        'vue-router': { useRoute: () => route }, '../../stores/settings': { useSettingsStore: () => settings },
        '../ui/CostDisplay.vue': Cost, '../ui/AppTooltip.vue': inert, './OrchestrationTimeBar.vue': Bar,
        '../../providers': { getProviderHelpers: () => helpers, getProviderStore: () => ({}) },
        '../../utils/date': dates, '../../utils/sessionRoute': { sessionRouteLocation: session => ({ name: 'project', params: { sessionId: session.id } }) },
        '../../utils/orchestrationView': { ...view, computeTreeGeometry: (...args) => { geometryReads++; return view.computeTreeGeometry(...args) } }, './orchestrationKeys.js': keys, './useVisibleComputed.js': visibility,
    }
    const SessionNode = compileComponent(new URL('./OrchestrationNode.vue', import.meta.url), {
        ...common, '../message/AgentSettingsSummaryView.vue': inert, '../project/ProjectBadge.vue': inert,
        './OrchestrationAnnotations.vue': Annotations, '../../utils/backgroundWork': background,
        './OrchestrationRowGuides.vue': Guides,
    })
    const AgentNode = compileComponent(new URL('./AgentTreeNode.vue', import.meta.url), {
        ...common, '../../stores/data': { useDataStore: () => store }, '../ui/ProviderIcon.vue': inert,
        '../../utils/agentLabel': labels, '../../utils/agentTreeMetrics': metrics,
        './OrchestrationRowGuides.vue': Guides,
    })
    // The real scroller, with each instance's props and attrs recorded (``scrollerProps``), and the edge
    // navigation calls the panel makes on it (``edgeCalls``: { view, method, args }).
    const scrollers = [], edgeCalls = []
    const Scroller = virtualScroller()
    const setupScroller = Scroller.setup
    Scroller.setup = (scrollerProps, context) => {
        const entry = { props: scrollerProps, attrs: context.attrs, api: null }
        scrollers.push(entry)
        const record = (api, method) => (...args) => { edgeCalls.push({ view: context.attrs['data-view'], method, args }); return api[method](...args) }
        return setupScroller(scrollerProps, { ...context,
            expose(api) {
                entry.api = api
                context.expose({ ...api, ...Object.fromEntries(['scrollToEdge', 'scrollToTop', 'scrollToBottom'].map(m => [m, record(api, m)])) })
            },
        })
    }
    const Summary = compileComponent(new URL('./OrchestrationSummary.vue', import.meta.url), common)
    const Header = compileComponent(new URL('./OrchestrationHeader.vue', import.meta.url), {
        './OrchestrationSummary.vue': Summary, './OrchestrationTabActivity.vue': inert, '../ui/SegmentedControl.vue': Switch,
    })
    // Every mounted header (``headersOutsideLists``).
    const headers = new Set()
    let headerMounts = 0
    const setupHeader = Header.setup
    Header.setup = (headerProps, context) => {
        const instance = Vue.getCurrentInstance()
        Vue.onMounted(() => { headers.add(instance); headerMounts++ })
        Vue.onUnmounted(() => headers.delete(instance))
        return setupHeader(headerProps, context)
    }
    const List = compileComponent(new URL('./OrchestrationList.vue', import.meta.url), {
        '../virtual-scroller/VirtualScroller.vue': Scroller, './OrchestrationHeader.vue': Header, '../ui/AppTooltip.vue': inert,
        './useVisibleComputed.js': visibility, vue: { ...Vue, Transition: transition },
    })
    // The panel's width observer: ``resize(width)`` calls it as the browser would.
    const resizeCallbacks = []
    const Panel = compileComponent(new URL('./OrchestrationPanel.vue', import.meta.url), {
        ...common, '@vueuse/core': { useResizeObserver: (target, callback) => { resizeCallbacks.push(callback) } },
        '../../stores/data': { useDataStore: () => store }, './OrchestrationNode.vue': SessionNode,
        './AgentTreeNode.vue': AgentNode, './OrchestrationHeader.vue': Header, './OrchestrationList.vue': List,
        '../../utils/agentTreeMetrics': metrics, '../../utils/orchestrationRows.js': rows,
    })
    const decorate = element => {
        element.style = {}; element.offsetTop = 0; element.clientWidth = 400
        element.scrollTo = ({ top }) => { element.scrollTop = top }
        element.querySelectorAll = selector => descendants(element, n =>
            String(n.props.class ?? '').split(' ').includes(selector.slice(1).split(':')[0])
            && (!selector.includes(':not') || !String(n.props.class).includes('is-hidden')))
        element.querySelector = selector => element.querySelectorAll(selector)[0] ?? null
    }
    const { renderer, root } = makeRenderer(140, decorate)
    const instances = new Map(), updates = new Map()
    const props = Vue.reactive({ sessionId: 'root', projectId: 'p', hasSpawnTree: both || !agents, active })
    const app = renderer.createApp({ render: () => Vue.h(Panel, props) })
    app.component('RouterLink', row)
    app.component('OrchestrationNode', SessionNode)
    app.component('AgentTreeNode', AgentNode)
    app.component('AnnotationTreeLevel', AnnotationLevel)
    app.mixin({
        mounted() { if (this.$props.node) instances.set(this.$props.node.id, this) },
        beforeUpdate() { if (this.$.type === Panel) panelUpdates++; if (this.$props.node) { const id = this.$props.node.id; updates.set(id, (updates.get(id) ?? 0) + 1) } },
    })
    app.mount(root)
    let disposed = false
    const unmount = () => { if (!disposed) { app.unmount(); disposed = true } }
    t.after(() => { unmount(); restoreFrames() })
    return { state, local, root, props, store, settings, updates, instances, unmount, edgeCalls, get reads() { return reads },
        get treeReads() { return treeReads }, get sessionReads() { return sessionReads },
        get geometryReads() { return geometryReads }, get panelUpdates() { return panelUpdates },
        get headerMounts() { return headerMounts },
        // Lets the browser paint: runs the two animation frames a deferred activation or mount waits for.
        async paint() {
            await flush()
            for (let i = 0; i < 2; i++) {
                const callbacks = [...frames.values()]; frames.clear()
                for (const callback of callbacks) callback(Date.now())
                await flush()
            }
        },
        async switchView(value) {
            const group = descendants(root, n => n.type === 'wa-radio-group')[0]
            group.value = value; group.props.onChange({ target: group, currentTarget: group })
            await this.paint()
        },
        change(id, fields) { Object.assign(payload.nodes.find(n => n.id === id).session, fields) },
        process(id, value) { payload.nodes.find(n => n.id === id).process = value },
        remove(id) { payload.nodes = payload.nodes.filter(n => n.id !== id); payload.tree.children = payload.tree.children.filter(n => n.id !== id) },
        async refresh() { descendants(root, n => n.type === 'wa-button' && n.props.title === 'Refresh')[0].props.onClick(); await flush() },
        // The "Show inactive" switch, as the user flips it.
        setShowInactive(value) { descendants(root, n => n.type === 'wa-switch')[0].props.onChange({ target: { checked: value } }) },
        // Clicks an edge button ('Scroll to bottom' | 'Scroll to top'); only the shown view renders them.
        clickEdge(label) { descendants(root, n => n.type === 'wa-button' && n.props['aria-label'] === label)[0].props.onClick() },
        // The props the panel gives to a view's scroller ('sessions' | 'agents').
        scrollerProps(name) { return scrollers.find(s => s.attrs['data-view'] === name)?.props },
        // The API a view's scroller exposes.
        scrollerApi(name) { return scrollers.find(s => s.attrs['data-view'] === name)?.api },
        // The edge button with this label ('Scroll to bottom' | 'Scroll to top'), with the view of its list.
        edgeButtons(label) {
            return descendants(root, n => n.type === 'wa-button' && n.props['aria-label'] === label).map(button => {
                let list = button
                while (list && !list.props?.['data-view']) list = list.parent
                return { button, view: list?.props['data-view'] }
            })
        },
        // The rows a view's scroller lists.
        listItems(name) { return this.scrollerProps(name).items },
        // The panel's width changes to ``width`` px.
        resize(width) { for (const callback of resizeCallbacks) callback([{ contentRect: { width } }]) },
        // The mounted headers that are not a row of a list (not inside a scroller).
        headersOutsideLists() {
            const inScroller = element => !!element && (String(element.props?.class ?? '').split(' ').includes('virtual-scroller') || inScroller(element.parent))
            return [...headers].filter(header => !inScroller(header.subTree.el))
        },
        // One subagent card mounted alone, with the fixture's store and a context whose view is ``active`` or not.
        mountAgentCard(id, { active: cardActive = true } = {}) {
            const tree = links.buildAgentTree(local, 'root')
            const cardRow = rows.buildTreeRows(tree, { isCollapsed: () => false }).find(r => r.id === id)
            const card = makeRenderer(140, decorate)
            const cardApp = card.renderer.createApp({
                setup() {
                    Vue.provide(keys.AGENT_TREE_CONTEXT, { active: Vue.ref(cardActive), timeline: Vue.ref({ geometry: {} }), now: Vue.ref(Date.now()) })
                    return () => Vue.h(AgentNode, { node: cardRow.node, row: cardRow, sessionId: 'root', projectId: 'p' })
                },
            })
            cardApp.component('RouterLink', row)
            cardApp.mount(card.root)
            t.after(() => cardApp.unmount())
            return { root: card.root, get text() { return text(card.root) } }
        },
        text(id) { return text(instances.get(id).$el.children[0]) },
        bar(id) { return descendants(instances.get(id).$el.children[0], n => String(n.props.class).includes('otime-fill'))[0]?.props.style },
        toggle(id) { descendants(instances.get(id).$el.children[0], n => n.type === 'button' && n.props.class === 'ocard-toggle')[0].props.onClick() },
    }
}
function text(node) { return [node.text, ...node.children.map(text)].join(' ') }

test('a session cost update does not render unchanged sibling cards', async t => {
    const f = fixture(t); await f.paint(); f.updates.clear()
    f.change('live', { total_cost: 3 }); await f.refresh()
    assert.ok(f.text('live').includes('3.00'))
    assert.equal(f.updates.get('finished') ?? 0, 0)
    assert.equal(f.updates.get('branch') ?? 0, 0)
})

test('session clock ticks leave fixed stopped cards untouched while working durations advance', async t => {
    const f = fixture(t); await f.paint(); const before = f.text('live'); f.updates.clear()
    t.mock.timers.tick(30_000); await flush()
    assert.notEqual(f.text('live'), before)
    assert.equal(f.updates.get('finished') ?? 0, 0)
})

test('subagent clock ticks leave fixed stopped cards untouched while working durations advance', async t => {
    const f = fixture(t, { agents: true }); await f.paint(); const before = f.text('live'); f.updates.clear()
    t.mock.timers.tick(30_000); await flush()
    assert.notEqual(f.text('live'), before)
    assert.equal(f.updates.get('finished') ?? 0, 0)
})

test('subagent link changes retain other cards and update the changed metrics', async t => {
    const f = fixture(t, { agents: true }); await f.paint(); f.updates.clear()
    links.setAgentLink(f.local, 'root', 'spawn-live', { ...f.local.agentLinkIndex.live, metrics: { selfCost: 4, totalCost: 4, userMessageCount: 2 } })
    await flush()
    assert.ok(f.text('live').includes('4.00'))
    assert.equal(f.updates.get('branch') ?? 0, 0)
    assert.equal(f.updates.get('finished') ?? 0, 0)
})

test('a launcher card shows its own cost and its total as the subtree cost, counted once', async t => {
    const f = fixture(t, { agents: true }); await f.paint()
    // Design §5.1 launcher: self 3.37, total 27.25 (its total already holds the child's 23.89).
    links.setAgentLink(f.local, 'root', 'spawn-branch', { ...f.local.agentLinkIndex.branch, metrics: { selfCost: 3.37, totalCost: 27.25 } })
    links.setAgentLink(f.local, 'branch', 'spawn-finished', { ...f.local.agentLinkIndex.finished, metrics: { selfCost: 23.89, totalCost: 23.89 } })
    await flush()
    const card = f.text('branch')
    const own = descendants(f.instances.get('branch').$el.children[0], n => n.props.class === 'orch-cost')[0]
    const sub = descendants(own, n => n.props.class === 'orch-cost-sub')[0]
    assert.ok(text(own).replace(text(sub), '').includes('3.37'))
    assert.ok(text(sub).includes('27.25'))
    assert.ok(!card.includes('51.14'))
    // Toolbar: live (1) + branch subtree (27.25), the nested agent never added on top.
    const summary = text(descendants(f.root, n => n.props.class === 'osum')[0])
    assert.ok(summary.includes('28.25'))
    assert.ok(!summary.includes('52.14'))
})

test('the toolbar total reads the root subagents_cost: an orphan-anchored agent is counted once', async t => {
    const f = fixture(t, { agents: true }); await f.paint()
    // ``orphan`` was launched by ``ghost``, an agent the index does not hold:
    // the tree anchors it on the root, while ``branch`` (its grandparent) total
    // already includes it. The forest sum is 1 + 10 + 4 = 15.
    links.setAgentLink(f.local, 'root', 'spawn-branch', { ...f.local.agentLinkIndex.branch, metrics: { selfCost: 2, totalCost: 10 } })
    links.setAgentLink(f.local, 'ghost', 'spawn-orphan', { agentId: 'orphan', rootSessionId: 'root',
        startedAt: START, stoppedAt: END, metrics: { selfCost: 4, totalCost: 4 }, displayName: 'orphan' })
    await flush()
    assert.ok(f.store.getAgentTree('root').some(n => n.id === 'orphan'), 'the orphan is anchored on the root')
    f.state.sessions.root.subagents_cost = 11
    await flush()
    const summary = text(descendants(f.root, n => n.props.class === 'osum')[0])
    assert.ok(summary.includes('11.00'), summary)
    assert.ok(!summary.includes('15.00'), summary)
    // No root row value: the forest sum stays the fallback.
    f.state.sessions.root.subagents_cost = null
    await flush()
    assert.ok(text(descendants(f.root, n => n.props.class === 'osum')[0]).includes('15.00'))
})

test('stopped session bars adjust at the next topology snapshot', async t => {
    const f = fixture(t); await f.paint(); const before = f.bar('branch')
    t.mock.timers.tick(30_000); await flush()
    assert.notDeepEqual(f.bar('branch'), before)
    assert.equal(f.bar('finished').width, 'max(100%, 10px)')
})

test('session stop and restart preserve collapsed branches and restart the clock', async t => {
    const f = fixture(t); await f.paint(); f.toggle('branch'); await flush()
    f.process('live', { state: 'dead' }); await f.refresh()
    const stopped = f.text('live'), reads = f.reads; f.updates.clear()
    t.mock.timers.tick(60_000); await flush()
    assert.equal(f.reads, reads)
    assert.equal(f.text('live'), stopped)
    assert.equal(f.updates.get('live') ?? 0, 0)
    f.process('live', { state: 'assistant_turn' }); await f.refresh()
    assert.ok(f.text('live').includes('now'))
    assert.ok(!f.instances.has('finished') || f.instances.get('finished').$.isUnmounted)
    const restarted = f.text('live')
    t.mock.timers.tick(30_000); await flush()
    assert.notEqual(f.text('live'), restarted)
})

test('subagent stop restart and live session metrics remain reactive', async t => {
    const f = fixture(t, { agents: true }); await f.paint()
    delete f.state.processStates.live
    await flush(); const stopped = f.text('live'); f.updates.clear()
    t.mock.timers.tick(60_000); await flush()
    assert.equal(f.text('live'), stopped)
    assert.equal(f.updates.get('live') ?? 0, 0)
    f.state.sessions.live = { self_cost: 7, total_cost: 7, user_message_count: 9, context_usage: 350, model: { family: 'opus', version: '4.7' } }
    await flush()
    assert.ok(f.text('live').includes('7.00'))
    assert.ok(f.text('live').includes('35%'))
    assert.ok(f.text('live').includes('opus 4.7'))
    f.state.processStates.live = { state: 'assistant_turn', synthetic: true }
    await flush(); const restarted = f.text('live')
    t.mock.timers.tick(30_000); await flush()
    assert.notEqual(f.text('live'), restarted)
})

test('session annotations update and topology removal removes the card', async t => {
    const f = fixture(t); await f.paint()
    f.change('branch', { annotations: { team: 'alpha' }, hidden: true }); await f.refresh()
    assert.ok(f.text('branch').includes('alpha'))
    assert.ok(String(f.instances.get('branch').$el.children[0].props.class).includes('is-hidden'))
    f.change('branch', { annotations: { team: 'beta' }, hidden: false }); await f.refresh()
    assert.ok(f.text('branch').includes('beta'))
    assert.ok(!f.text('branch').includes('alpha'))
    f.remove('live'); await f.refresh()
    assert.equal(f.instances.get('live').$.isUnmounted, true)
})

test('inactive orchestration stops polling and updates its snapshot on reactivation', async t => {
    const f = fixture(t); await f.paint(); f.props.active = false; await flush()
    const reads = f.reads
    f.change('live', { title: 'Updated while inactive' })
    t.mock.timers.tick(60_000); await flush()
    assert.equal(f.reads, reads)
    f.props.active = true; await f.paint()
    assert.ok(f.text('live').includes('Updated while inactive'))
    assert.equal(f.reads, reads + 1)
})


test('an initially hidden panel does not build cards or read presentation data', async t => {
    const f = fixture(t, { agents: true, active: false }); await flush()
    assert.equal(f.treeReads, 0)
    assert.equal(f.sessionReads, 0)
    assert.equal(f.instances.size, 0)
    f.props.active = true; await f.paint()
    assert.ok(f.text('live').includes('live'))
})
test('activation waits for the tab paint, and a quick deactivation cancels it', async t => {
    const f = fixture(t, { agents: true, active: false }); await flush()
    f.props.active = true; await flush()
    assert.equal(f.treeReads, 0, 'no tree work in the task of the click')
    assert.equal(f.instances.size, 0)
    assert.ok(text(f.root).includes('Loading subagents'), 'the placeholder paints first')
    f.props.active = false; await f.paint()
    assert.equal(f.treeReads, 0, 'a cancelled activation builds nothing')
    f.props.active = true; await f.paint()
    assert.ok(f.text('live').includes('live'))
    // Reopening: the previous tree paints as is, then updates.
    f.props.active = false; await flush(); f.updates.clear()
    links.setAgentLink(f.local, 'root', 'spawn-live', { ...f.local.agentLinkIndex.live, displayName: 'Renamed' })
    f.props.active = true; await flush()
    assert.equal(f.updates.size, 0)
    assert.ok(!f.text('live').includes('Renamed'))
    await f.paint()
    assert.ok(f.text('live').includes('Renamed'))
})

test('hidden subagent cards suspend store calculations and resume with current data', async t => {
    const f = fixture(t, { agents: true }); await f.paint()
    f.toggle('branch'); await flush()
    f.props.active = false; await flush(); f.updates.clear()
    const before = f.text('live'), treeReads = f.treeReads, sessionReads = f.sessionReads, panelUpdates = f.panelUpdates
    f.state.sessions.live = { self_cost: 8, total_cost: 8, context_usage: 450 }
    links.setAgentLink(f.local, 'root', 'spawn-live', { ...f.local.agentLinkIndex.live, displayName: 'Updated agent', metrics: { selfCost: 6, totalCost: 6 } })
    links.setAgentLink(f.local, 'root', 'spawn-new', { agentId: 'new', rootSessionId: 'root', startedAt: START })
    delete f.state.processStates.live
    await flush(); t.mock.timers.tick(60_000); await flush()
    assert.equal(f.text('live'), before)
    assert.equal(f.updates.size, 0)
    assert.equal(f.treeReads, treeReads)
    assert.equal(f.sessionReads, sessionReads)
    assert.equal(f.panelUpdates, panelUpdates)
    // A second event verifies that hidden computeds drop their previous subscriptions.
    f.state.sessions.live.self_cost = 10
    f.state.sessions.live.total_cost = 10
    await flush()
    assert.equal(f.updates.size, 0)
    assert.equal(f.sessionReads, sessionReads)
    f.state.sessions.live.self_cost = 8
    f.state.sessions.live.total_cost = 8
    f.props.active = true; await f.paint()
    assert.ok(f.text('live').includes('8.00'))
    assert.ok(f.text('live').includes('45%'))
    assert.ok(f.text('live').includes('Updated agent'))
    assert.ok(!f.text('live').includes('now'))
    assert.ok(f.instances.has('new'))
    assert.ok(!f.instances.has('finished') || f.instances.get('finished').$.isUnmounted)
})

test('subagent duration ticks do not change the snapshot scale of stopped bars', async t => {
    const f = fixture(t, { agents: true }); f.state.processStates.root = { state: 'assistant_turn' }; await f.paint()
    const before = f.bar('branch'), duration = f.text('live'); f.updates.clear()
    t.mock.timers.tick(30_000); await flush()
    assert.deepEqual(f.bar('branch'), before)
    assert.notEqual(f.text('live'), duration)
    assert.equal(f.updates.get('branch') ?? 0, 0)
    await f.refresh()
    assert.notDeepEqual(f.bar('branch'), before)
})

test('switching to sessions suspends the mounted subagent view, each view keeping its own scroller', async t => {
    const f = fixture(t, { agents: true, both: true }); await f.paint(); await f.switchView('agents')
    f.toggle('branch'); await flush()
    // One scroll container per view: the fake renderer never hides an element, so the real hide / restore of
    // the position (the scroller's auto-suspend) is checked by hand; here, a position set on one list must
    // stay on it and leave the other list alone.
    const list = name => descendants(f.root, n => String(n.props.class ?? '').includes('orch-list') && n.props['data-view'] === name)
    assert.equal(list('agents').length, 1)
    assert.equal(list('sessions').length, 1)
    const agentsList = list('agents')[0], sessionsList = list('sessions')[0]
    assert.notEqual(agentsList, sessionsList)
    agentsList.scrollTop = 120
    await f.switchView('sessions'); f.updates.clear()
    assert.equal(sessionsList.scrollTop, 0)
    const agent = f.instances.get('live'), before = f.text('live'), treeReads = f.treeReads
    f.state.sessions.live = { self_cost: 9, total_cost: 9 }
    await flush()
    assert.equal(f.text('live'), before)
    assert.equal(f.updates.size, 0)
    assert.equal(f.treeReads, treeReads)
    await f.switchView('agents')
    assert.equal(f.instances.get('live'), agent)
    assert.ok(f.text('live').includes('9.00'))
    assert.equal(agentsList.scrollTop, 120)
    assert.equal(sessionsList.scrollTop, 0)
    assert.ok(!f.instances.has('finished') || f.instances.get('finished').$.isUnmounted)
})

test('the sessions poll stops while the subagent view is selected', async t => {
    const f = fixture(t, { agents: true, both: true }); await f.paint(); await f.switchView('agents')
    const reads = f.reads
    t.mock.timers.tick(60_000); await flush()
    assert.equal(f.reads, reads)
    await f.switchView('sessions')
    assert.equal(f.reads, reads + 1)
})

test('a topology response arriving after hiding the panel cannot replace its snapshot', async t => {
    const f = fixture(t); await f.paint()
    const pending = deferred()
    t.mock.method(globalThis, 'fetch', () => pending.promise)
    await f.refresh()
    const before = f.text('live')
    f.props.active = false; await flush(); f.updates.clear()
    pending.resolve({ ok: true, json: async () => ({ nodes: [], tree: null }) })
    await flush()
    assert.equal(f.text('live'), before)
    assert.equal(f.instances.get('live').$.isUnmounted, false)
    assert.equal(f.updates.size, 0)
})


test('root streaming does not recompute subagent bar geometry while the root is working', async t => {
    const f = fixture(t, { agents: true }); f.state.processStates.root = { state: 'assistant_turn' }; await f.paint()
    const reads = f.geometryReads, before = f.bar('branch')
    f.state.sessions.root.last_new_content_at = '2026-10-07T10:02:01Z'
    await flush()
    assert.equal(f.geometryReads, reads)
    assert.deepEqual(f.bar('branch'), before)
})

test('a newer topology snapshot wins when an earlier response arrives last', async t => {
    const f = fixture(t); await f.paint()
    const pending = deferred()
    t.mock.method(globalThis, 'fetch', () => pending.promise)
    await f.refresh()
    f.props.active = false; await flush()
    t.mock.method(globalThis, 'fetch', async () => ({ ok: true, json: async () => ({ nodes: [], tree: null }) }))
    f.props.active = true; await f.paint()
    pending.resolve({ ok: true, json: async () => ({ nodes: [{ id: 'stale' }], tree: { id: 'root', children: [] } }) })
    await flush()
    assert.ok(text(f.root).includes('No orchestration data.'))
    assert.equal(f.instances.get('live').$.isUnmounted, true)
})


test('a live link discovered during the first refresh receives historical metrics', async t => {
    const f = fixture(t, { agents: true, active: false }); await flush()
    links.clearAgentLinks(f.local, 'root'); links.clearAgentLinks(f.local, 'branch')
    const pending = deferred()
    const snapshot = [{ agent_id: 'late', owner_session_id: 'root', tool_use_id: 'spawn-late', started_at: START,
        stopped_at: END, display_name: 'Late agent', self_cost: 12, total_cost: 12, user_message_count: 2, context_usage: 300 }]
    let reads = 0
    f.store.fetchSubagentsState = async () => {
        const token = links.beginAgentFetch(f.local, 'root')
        const payload = ++reads === 1 ? await pending.promise : snapshot
        links.applyAgentSnapshot(f.local, 'root', payload, token)
    }
    f.props.active = true; await f.paint()
    links.setAgentLink(f.local, 'root', 'spawn-late', { agentId: 'late', rootSessionId: 'root', startedAt: START })
    await flush()
    pending.resolve(snapshot); await flush()
    assert.ok(f.text('late').includes('12.00'))
    assert.ok(f.text('late').includes('30%'))
    assert.ok(f.text('late').includes('Late agent'))
})


test('unmount cancels a queued metrics refresh after a late link', async t => {
    const f = fixture(t, { agents: true, active: false }); await flush()
    links.clearAgentLinks(f.local, 'root'); links.clearAgentLinks(f.local, 'branch')
    const pending = deferred()
    let reads = 0
    f.store.fetchSubagentsState = async () => { reads++; await pending.promise }
    f.props.active = true; await f.paint()
    links.setAgentLink(f.local, 'root', 'spawn-late', { agentId: 'late', rootSessionId: 'root', startedAt: START })
    await flush(); f.unmount()
    pending.resolve(); await flush()
    assert.equal(reads, 1)
})


test('only the rows near the viewport mount, whatever the tree size', async t => {
    const f = fixture(t, { agents: true, agentCount: 60 }); await f.paint()
    const mounted = [...f.instances.values()].filter(i => !i.$.isUnmounted).length
    assert.ok(mounted > 0 && mounted < 20, `${mounted} cards mounted`)
})

test('with Show inactive off, a change in a pruned-out session does not render the shown cards', async t => {
    const f = fixture(t); await f.paint()
    f.setShowInactive(false); await flush()
    f.updates.clear()
    f.change('finished', { total_cost: 5 }); await f.refresh()
    assert.ok(!f.instances.get('live').$.isUnmounted)
    assert.equal(f.updates.get('live') ?? 0, 0)
    assert.equal(f.updates.get('root') ?? 0, 0)
})

test('with Show inactive off, a change in a pruned-out subagent does not render the shown cards', async t => {
    const f = fixture(t, { agents: true }); await f.paint()
    f.setShowInactive(false); await flush()
    f.updates.clear()
    links.setAgentLink(f.local, 'branch', 'spawn-finished', { ...f.local.agentLinkIndex.finished, metrics: { selfCost: 4, totalCost: 4, userMessageCount: 2 } })
    await flush()
    assert.ok(!f.instances.get('live').$.isUnmounted)
    assert.equal(f.updates.get('live') ?? 0, 0)
})

test('the collapse state survives the pruning and the unmount of the collapsed card', async t => {
    const f = fixture(t, { agents: true }); await f.paint()
    f.toggle('branch'); await flush()
    f.setShowInactive(false); await flush()
    assert.ok(f.instances.get('branch').$.isUnmounted, 'the pruned card unmounts')
    f.setShowInactive(true); await flush()
    assert.ok(!f.instances.has('finished') || f.instances.get('finished').$.isUnmounted)
    const toggle = descendants(f.instances.get('branch').$el, n => n.props.class === 'ocard-toggle')[0]
    assert.equal(toggle.props['aria-expanded'], false)
})

test('a card mounted while its view is suspended shows current data', async t => {
    const f = fixture(t, { agents: true, active: false }); await flush()
    const card = f.mountAgentCard('live', { active: false })
    assert.ok(card.text.includes('live'))
})

test('the error banner is a row above the tree and the list asks to keep its anchor', async t => {
    const f = fixture(t); await f.paint()
    t.mock.method(globalThis, 'fetch', async () => ({ ok: false, status: 500 }))
    await f.refresh()
    assert.ok(text(f.root).includes('Failed to load the orchestration topology.'))
    assert.ok(!f.instances.get('live').$.isUnmounted, 'the tree stays under the banner')
    const scrollers = descendants(f.root, n => n.props.class?.includes?.('virtual-scroller'))
    assert.ok(scrollers.length >= 1)
    const props = f.scrollerProps('sessions')
    assert.equal(props.keepAnchorOnItemsChange, true)
    assert.equal(props.followBottom, false)
    assert.equal(props.preventAutoScrollToBottom, true)
    const banner = props.items.findIndex(item => item.type === 'error')
    assert.ok(banner >= 0 && banner < props.items.findIndex(item => item.type === 'node'), 'the banner row comes before the cards')
})

test('scroll to bottom settles on the real bottom of the shown list; scroll to top stays smooth', async t => {
    const f = fixture(t, { agents: true, both: true }); await f.paint(); await f.switchView('agents')
    assert.equal(descendants(f.root, n => n.props['aria-label'] === 'Scroll to bottom').length, 1, 'one button, in the shown list')
    f.edgeCalls.length = 0
    // Unmeasured rows count at the estimated height: one smooth scroll to the estimated bottom can stop short of
    // the real one. The edge navigation jumps, waits for the measurements and checks, until the bottom holds.
    f.clickEdge('Scroll to bottom')
    assert.deepEqual(f.edgeCalls.map(c => [c.view, c.method, c.args[0]]), [['agents', 'scrollToEdge', 'bottom']])
    f.edgeCalls.length = 0
    // The top sits at 0 whatever the heights: a smooth scroll lands there.
    f.clickEdge('Scroll to top')
    assert.deepEqual(f.edgeCalls.map(c => [c.view, c.method, c.args]), [['agents', 'scrollToTop', [{ behavior: 'smooth' }]]])
})

test('narrow: the header is the first row of the shown list and not above it', async t => {
    const f = fixture(t, { agents: true, agentCount: 60 }); await f.paint()
    f.resize(400); await flush()
    assert.equal(f.listItems('agents')[0].type, 'header')
    assert.equal(f.headersOutsideLists().length, 0)
    const mounted = [...f.instances.values()].filter(i => !i.$.isUnmounted).length
    assert.ok(mounted < 20)
})

test('narrow: the header stays while the shown view is not mounted yet', async t => {
    const f = fixture(t, { agents: true, both: true }); await f.paint()
    f.resize(400); await flush()
    const group = descendants(f.root, n => n.type === 'wa-radio-group')[0]
    group.value = 'agents'; group.props.onChange({ target: group, currentTarget: group })
    await flush() // before the paint: the agents list is not mounted yet
    // The sessions list keeps its (hidden, v-show) header row; the shown view needs its own header above the placeholder.
    assert.equal(f.headersOutsideLists().length, 1)
})

test('wide: one header above the lists, no header row', async t => {
    const f = fixture(t, { agents: true }); await f.paint()
    f.resize(800); await flush()
    assert.notEqual(f.listItems('agents')[0].type, 'header')
    assert.equal(f.headersOutsideLists().length, 1)
})

test('narrow: the edge buttons show in the shown list, the top one under the header row', async t => {
    const f = fixture(t, { agents: true, agentCount: 60 }); await f.paint()
    f.resize(400); await flush()
    const [top] = f.edgeButtons('Scroll to bottom')
    assert.equal(top.view, 'agents')
    assert.equal(f.edgeButtons('Scroll to top').length, 1)
    // 0 until the header row is measured, then its height.
    assert.equal(top.button.props.style['--orch-header-row-height'], '0px')
    f.scrollerApi('agents').seedItemHeight('header', 90); await flush()
    assert.equal(f.edgeButtons('Scroll to bottom')[0].button.props.style['--orch-header-row-height'], '90px')
    // Wide: no header row, no offset (the measured height stays in the cache).
    f.resize(800); await flush()
    assert.equal(f.edgeButtons('Scroll to bottom')[0].button.props.style['--orch-header-row-height'], '0px')
})

test('each view has its own edge button ids', async t => {
    const f = fixture(t, { agents: true, both: true, agentCount: 10 }); await f.paint()
    const ids = () => ['Scroll to bottom', 'Scroll to top'].map(label => f.edgeButtons(label)[0].button.props.id)
    const sessions = ids()
    await f.switchView('agents')
    const agents = ids()
    assert.equal(new Set([...sessions, ...agents]).size, 4)
})

test('a width change while the tab is hidden applies with the activation, the header in one place', async t => {
    const f = fixture(t, { agents: true }); await f.paint()
    f.props.active = false; await flush()
    f.resize(400); await flush()
    assert.equal(f.headersOutsideLists().length, 1)
    assert.notEqual(f.listItems('agents')[0].type, 'header')
    // Before the deferred activation: the layout the tab had, with its one header.
    f.props.active = true; await flush()
    assert.equal(f.headersOutsideLists().length, 1)
    assert.notEqual(f.listItems('agents')[0].type, 'header')
    await f.paint()
    assert.equal(f.listItems('agents')[0].type, 'header')
    assert.equal(f.headersOutsideLists().length, 0)
})

test('narrow from the first mount: the first width report remounts nothing, the header joins the list once listed', async t => {
    const f = fixture(t, { agents: true }); await flush()
    const outside = f.headersOutsideLists()
    assert.equal(outside.length, 1)
    f.resize(400); await flush()
    assert.equal(f.headersOutsideLists().length, 1)
    assert.equal(f.headersOutsideLists()[0], outside[0], 'the same header instance')
    assert.equal(f.headerMounts, 1)
    await f.paint()
    assert.equal(f.listItems('agents')[0].type, 'header')
    assert.equal(f.headersOutsideLists().length, 0)
    assert.equal(f.headerMounts, 2)
})
