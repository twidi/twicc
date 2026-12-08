import test from 'node:test'
import { createAppI18n } from '../i18n/index.js'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRenderer, ref, reactive, computed, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { createStatisticsRefresh, refreshStatisticsHome } from './statisticsRefresh.js'
import { isDocumentVisible, setDocumentVisibleForTests } from '../utils/statisticsReaders.js'

const tick = () => new Promise(resolve => setImmediate(resolve))

test('real home actions coalesce requests and publish the trailing response', async () => {
    const source = readFileSync(new URL('../stores/data.js', import.meta.url), 'utf8')
    const start = source.indexOf('        loadHomeData() {')
    const end = source.indexOf('        /**', source.indexOf('        async _fetchHomeData()', start))
    const gates = []
    const apiFetch = url => {
        assert.equal(url, '/api/home/')
        return new Promise(resolve => gates.push(resolve))
    }
    const actions = new Function('refreshStatisticsHome', 'apiFetch', `return {${source.slice(start, end)}}`)(
        refreshStatisticsHome, apiFetch)
    const store = { ...actions, projects: {}, weeklyActivity: {}, localState: { projectsList: {} } }
    const done = store.loadHomeData()
    store.loadHomeData()
    await tick()
    assert.equal(gates.length, 1)
    store.loadHomeData()
    gates.shift()({ ok: true, json: async () => ({ projects: [{ id: 'p', total_cost: 1 }] }) })
    await tick()
    assert.equal(gates.length, 1)
    gates.shift()({ ok: true, json: async () => ({ projects: [{ id: 'p', total_cost: 7,
        weekly_activity: [{ cost: 7 }] }], global_weekly_activity: [{ cost: 7 }] }) })
    await done
    assert.equal(store.projects.p.total_cost, 7)
    assert.deepEqual(store.weeklyActivity.p, [{ cost: 7 }])
    assert.deepEqual(store.weeklyActivity._global, [{ cost: 7 }])
})

test('the initial load, the startup polling and the retry still call loadHomeData directly', () => {
    const app = readFileSync(new URL('../App.vue', import.meta.url), 'utf8')
    assert.match(app, /dataStore\.loadHomeData\(\)/, 'initial load')
    for (const view of ['HomeView.vue', 'ProjectView.vue']) {
        const file = readFileSync(new URL(`../views/${view}`, import.meta.url), 'utf8')
        assert.ok(file.includes('useStartupPolling(() => store.loadHomeData())'), `${view} startup polling`)
    }
    const home = readFileSync(new URL('../views/HomeView.vue', import.meta.url), 'utf8')
    assert.match(home, /async function handleRetry\(\) \{\s*await store\.loadHomeData\(\)/, 'retry')
    const store = readFileSync(new URL('../stores/data.js', import.meta.url), 'utf8')
    assert.match(store, /        loadHomeData\(\) \{\s*return refreshStatisticsHome\(this\)/, 'the coalescer holds')
})

// The real `ContributionGraphs` script, run with injected names. `defineProps`
// returns a reactive object (the `active` watch must fire) built from the
// declared defaults and the given overrides.
function mountGraph({ window = new EventTarget(), gated = false, ...overrides } = {}) {
    const file = readFileSync(new URL('../components/activity/ContributionGraphs.vue', import.meta.url), 'utf8')
    const script = file.split('<script setup>')[1].split('</script>')[0].replace(/^import .*$/gm, '')
    const calls = []
    const gates = []
    const apiFetch = url => {
        calls.push(url)
        return gated ? new Promise(resolve => gates.push(resolve)) : Promise.resolve({ ok: false })
    }
    let polling = null
    let props = null
    const defineProps = options => {
        props = reactive({
            projectId: overrides.projectId ?? 'p',
            projectIds: 'projectIds' in overrides ? overrides.projectIds : options.projectIds.default,
            active: 'active' in overrides ? overrides.active : options.active.default,
        })
        return props
    }
    const names = ['ref', 'computed', 'watch', 'onMounted', 'onUnmounted', 'createStatisticsRefresh',
        'apiFetch', 'ALL_PROJECTS_ID', 'useSettingsStore', 'useStartupPolling', 'getProviderOptions', 'defineProps',
        'window', 'useI18n', 'isDocumentVisible', 'holdHomeModuleUntil']
    const setup = new Function(...names, `${script}\nreturn {dailyActivity, activityTotals}`)
    let exposed
    const renderer = createRenderer({
        createComment: () => ({}), insert() {}, remove() {}, parentNode() {}, nextSibling() {},
    })
    const app = renderer.createApp({ setup() {
        exposed = setup(ref, computed, watch, onMounted, onUnmounted, createStatisticsRefresh, apiFetch,
            '_all', () => ({ areCostsShown: true }), callback => { polling = callback }, () => [], defineProps,
            window, () => createAppI18n().global, isDocumentVisible, () => {})
        return () => null
    } })
    app.mount({})
    return { app, window, calls, gates, props, exposed: () => exposed, poll: () => polling() }
}

const settle = async () => { await nextTick(); await tick(); await tick() }
const activity = projectIds => new CustomEvent('twicc:activity-updated', { detail: { projectIds } })

test('mounted real graph script refreshes on activity events and removes its listeners on unmount', async () => {
    const graph = mountGraph({ active: true, gated: true })
    await settle()
    assert.deepEqual(graph.calls, ['/api/projects/p/daily-activity/'])
    graph.window.dispatchEvent(activity(['p']))
    graph.window.dispatchEvent(activity(['p']))
    graph.gates.shift()({ ok: true, json: async () => ({ daily_activity: [{ cost: 1 }] }) })
    await tick()
    assert.equal(graph.gates.length, 1)
    graph.gates.shift()({ ok: true, json: async () => ({ daily_activity: [{ cost: 7 }], totals: { cost: 7 } }) })
    await tick()
    assert.deepEqual(graph.exposed().dailyActivity.value, [{ cost: 7 }])
    assert.equal(graph.calls.length, 2)
    graph.app.unmount()
    graph.window.dispatchEvent(activity(['p']))
    graph.window.dispatchEvent(new CustomEvent('twicc:statistics-stale'))
    await settle()
    assert.equal(graph.gates.length, 0)
    assert.equal(graph.calls.length, 2)
})

test('the active prop defaults to true: a graph mounted without it reads at once', async () => {
    const graph = mountGraph()
    await settle()
    assert.equal(graph.props.active, true)
    assert.equal(graph.calls.length, 1)
    graph.app.unmount()
})

test('a graph mounted hidden reads nothing; signals mark it stale; the activation reads once', async () => {
    const graph = mountGraph({ active: false })
    await settle()
    assert.equal(graph.calls.length, 0, 'mounted hidden')
    graph.window.dispatchEvent(activity(['p']))
    graph.window.dispatchEvent(activity(['p']))
    await settle()
    assert.equal(graph.calls.length, 0, 'signals while hidden')
    graph.props.active = true
    await settle()
    assert.equal(graph.calls.length, 1, 'one read on activation')
    graph.props.active = false
    await settle()
    graph.props.active = true
    await settle()
    assert.equal(graph.calls.length, 1, 'the flag cleared: no second read')
    graph.app.unmount()
})

test('a hidden document holds the reads of an active graph until it becomes visible', async t => {
    t.after(() => setDocumentVisibleForTests(null))
    setDocumentVisibleForTests(false)
    const graph = mountGraph({ active: true })
    await settle()
    graph.window.dispatchEvent(activity(['p']))
    await settle()
    assert.equal(graph.calls.length, 0)
    setDocumentVisibleForTests(true)
    await settle()
    assert.equal(graph.calls.length, 1)
    graph.app.unmount()
})

test('the startup polling and a projectIds change while hidden mark the graph stale', async () => {
    const polled = mountGraph({ active: true })
    await settle()
    assert.equal(polled.calls.length, 1)
    polled.poll()
    await settle()
    assert.equal(polled.calls.length, 2, 'the polling reads while displayed')
    polled.props.active = false
    await settle()
    polled.poll()
    await settle()
    assert.equal(polled.calls.length, 2, 'the polling while hidden reads nothing')
    polled.props.active = true
    await settle()
    assert.equal(polled.calls.length, 3, 'the activation reads once')
    polled.app.unmount()

    const workspace = mountGraph({ projectId: 'ws:w', projectIds: ['a'], active: true })
    await settle()
    assert.equal(workspace.calls.length, 1)
    workspace.props.active = false
    await settle()
    workspace.props.projectIds = ['a', 'b']
    await settle()
    assert.equal(workspace.calls.length, 1, 'a membership change while hidden reads nothing')
    workspace.props.active = true
    await settle()
    assert.deepEqual(workspace.calls.slice(1), ['/api/daily-activity/?project_ids=a,b'])
    workspace.app.unmount()
})

test('a project or workspace graph ignores a signal for none of its projects', async () => {
    const project = mountGraph({ active: true })
    await settle()
    project.window.dispatchEvent(activity(['q']))
    await settle()
    assert.equal(project.calls.length, 1, 'an unlisted project is ignored')
    project.props.active = false
    await settle()
    project.window.dispatchEvent(activity(['q']))
    project.props.active = true
    await settle()
    assert.equal(project.calls.length, 1, 'an ignored signal does not mark the graph stale')
    project.app.unmount()

    const workspace = mountGraph({ projectId: 'ws:w', projectIds: ['a', 'b'], active: true })
    await settle()
    workspace.window.dispatchEvent(activity(['c']))
    await settle()
    assert.equal(workspace.calls.length, 1)
    workspace.window.dispatchEvent(activity(['c', 'b']))
    await settle()
    assert.equal(workspace.calls.length, 2, 'a shared project concerns the workspace graph')
    workspace.app.unmount()

    const empty = mountGraph({ projectId: 'ws:e', projectIds: [], active: true })
    await settle()
    assert.equal(empty.calls.length, 1, 'the first mount reads')
    empty.window.dispatchEvent(activity(['a']))
    empty.window.dispatchEvent(activity([]))
    await settle()
    assert.equal(empty.calls.length, 1, 'a workspace graph with no project ignores every signal')
    empty.app.unmount()
})

test('the global graph ignores a signal with no project; a signal without detail is concerned', async () => {
    const global = mountGraph({ projectId: '_all', active: true })
    await settle()
    assert.deepEqual(global.calls, ['/api/daily-activity/'])
    global.window.dispatchEvent(activity([]))
    await settle()
    assert.equal(global.calls.length, 1, 'no project: no daily key')
    global.window.dispatchEvent(activity(['x']))
    await settle()
    assert.equal(global.calls.length, 2, 'any project concerns the global graph')
    global.window.dispatchEvent(new Event('twicc:activity-updated'))
    await settle()
    assert.equal(global.calls.length, 3, 'no detail: reads as before')
    global.app.unmount()
})

test('a signal without project ids (older backend) concerns every graph', async () => {
    for (const overrides of [{ projectId: '_all' }, { projectId: 'p' }, { projectId: 'ws:w', projectIds: ['a'] },
        { projectId: 'ws:e', projectIds: [] }]) {
        const graph = mountGraph({ ...overrides, active: true })
        await settle()
        assert.equal(graph.calls.length, 1, `${overrides.projectId}: the first mount reads`)
        graph.window.dispatchEvent(activity(null))
        await settle()
        assert.equal(graph.calls.length, 2, `${overrides.projectId}: null project ids`)
        graph.window.dispatchEvent(new CustomEvent('twicc:activity-updated', { detail: {} }))
        await settle()
        assert.equal(graph.calls.length, 3, `${overrides.projectId}: absent project ids`)
        graph.app.unmount()
    }
})

test('twicc:statistics-stale reads at once when displayed, on activation when hidden', async () => {
    const graph = mountGraph({ active: true })
    await settle()
    graph.window.dispatchEvent(new CustomEvent('twicc:statistics-stale'))
    await settle()
    assert.equal(graph.calls.length, 2)
    graph.props.active = false
    await settle()
    graph.window.dispatchEvent(new CustomEvent('twicc:statistics-stale'))
    await settle()
    assert.equal(graph.calls.length, 2)
    graph.props.active = true
    await settle()
    assert.equal(graph.calls.length, 3)
    graph.app.unmount()
})

test('two graphs on one signal: only the displayed one reads', async () => {
    const window = new EventTarget()
    const shown = mountGraph({ window, active: true })
    const hidden = mountGraph({ window, active: false })
    await settle()
    window.dispatchEvent(activity(['p']))
    await settle()
    assert.equal(shown.calls.length, 2)
    assert.equal(hidden.calls.length, 0)
    shown.app.unmount()
    hidden.app.unmount()
})

test('ProjectDetailPanel passes the Stats display state to ContributionGraphs', () => {
    const panel = readFileSync(new URL('../components/project/ProjectDetailPanel.vue', import.meta.url), 'utf8')
    assert.match(panel, /<ContributionGraphs\s[^>]*:active="isActive && visible && activeTab === 'stats'"/)
})
