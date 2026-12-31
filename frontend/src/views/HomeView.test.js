import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed, nextTick, reactive, ref } from 'vue'
import { parse, compileScript, compileTemplate, compileStyle } from '@vue/compiler-sfc'
import { cleanMaxColumns, MAX_MODULES_PER_HOME, WIDGET_MODULE_TYPE, widgetIdentity } from '../homes/homeConfig.js'
import { MAX_COLUMNS } from '../homes/masonry.js'
import { useHomeWidgetPage } from '../composables/useHomeWidgetPage.js'

const source = readFileSync(new URL('./HomeView.vue', import.meta.url), 'utf8')
const { descriptor } = parse(source, { filename: 'HomeView.vue' })
const script = compileScript(descriptor, { id: 'data-v-home' })
const elements = node => node.children?.filter(child => child.type === 1) ?? []
const attrs = node => Object.fromEntries(node.props.map(prop => prop.type === 6
    ? [prop.name, prop.value?.content ?? ''] : [prop.rawName, prop.exp?.content ?? '']))
const [root] = elements(descriptor.template.ast)
const rail = elements(root).find(node => node.tag === 'SidebarRail')

// Compile the actual setup. Replace browser/store dependencies at their boundaries.
function setup(storeState = {}, homesState = {}, memory = {}) {
    const routes = []
    const events = []
    const shownHomes = []
    const watchers = []
    // Reactive, like the Pinia store: the view's computeds follow a change made by a test.
    const homes = reactive({
        currentHome: { id: 'classic', official: true, maxColumns: 3, modules: [] },
        configReceived: true,
        calls: [],
        showHome(id) { this.calls.push(['showHome', id]) },
        addModule(...args) { this.calls.push(['addModule', ...args]) },
        arrangeModules(...args) { this.calls.push(['arrangeModules', ...args]) },
        removeModule(...args) { this.calls.push(['removeModule', ...args]) },
        setModuleSpan(...args) { this.calls.push(['setModuleSpan', ...args]) },
        addWidgetModule(...args) { this.calls.push(['addWidgetModule', ...args]); return 'widget-2' },
        ...homesState,
    })
    const framePool = { mounted: [], bumps: 0, setHostMounted(value) { this.mounted.push(value) }, bumpGeometry() { this.bumps++ } }
    const widgetRequests = []
    const newSessions = []
    let paletteOpens = 0
    const hooks = { mounted: [], unmounted: [] }
    const weeklyReaders = { registered: 0, unregistered: 0 }
    const bindings = Object.fromEntries(Object.keys(script.bindings).map(name => [name, {}]))
    Object.assign(bindings, {
        computed, ref, nextTick, useId: () => 'v-1',
        watch(source, callback, options) {
            const read = () => (Array.isArray(source) ? source.map(get => get()) : source())
            watchers.push(() => callback(read()))
            if (options?.immediate) callback(read())
        },
        setShownHome: id => shownHomes.push(id),
        lastSessionsLocation: ref(memory.sessions ?? null),
        lastArtifactsLocation: ref(memory.artifacts ?? null),
        shallowRef: ref, provide() {}, HOME_COMPOSER_DROP_TARGET: Symbol('drop'),
        useComposerDrop: () => ({ dragOverType: ref(null), onDragEnter() {}, onDragLeave() {}, onDragOver() {}, onDrop() {} }),
        useI18n: () => ({ t: key => key }),
        useHomesStore: () => homes,
        getHomeModuleType: type => (['projects', 'timeline', 'widget'].includes(type) ? { type } : null),
        HOME_MODULE_TYPES: [{ type: 'projects' }, { type: 'timeline' }, { type: 'statistics' }, { type: 'widget', multiple: true }],
        cleanMaxColumns, MAX_COLUMNS, MAX_MODULES_PER_HOME, WIDGET_MODULE_TYPE, widgetIdentity,
        useFramePoolStore: () => framePool,
        useArtifactWidgetsStore: () => ({ request(...args) { widgetRequests.push(args); return Promise.resolve() } }),
        provideWidgetPromptQueue: () => ({ current: ref(null), register() {} }),
        useHomeWidgetPage,
        HOME_FRAME_CLIP: Symbol('clip'),
        onMounted: fn => hooks.mounted.push(fn),
        onUnmounted: fn => hooks.unmounted.push(fn), onBeforeUnmount: fn => hooks.unmounted.push(fn),
        provideHomeCardCascade() {}, useStartupPolling() {}, useResizeObserver() {},
        useNewSessionCreation: () => projectId => newSessions.push(projectId),
        useRouter: () => ({ push: route => routes.push(JSON.parse(JSON.stringify(route))) }),
        useDataStore: () => ({ getProjects: [], weeklyActivity: {}, artifactBookmarks: {},
            registerWeeklyReader() {
                weeklyReaders.registered++
                return () => { weeklyReaders.unregistered++ }
            },
            ...storeState }),
        useWorkspacesStore: () => ({}),
        usePeersStore: () => ({ inboxCount: 3 }),
        usePeerSystemConfigured: () => ref(true),
        useCommandRegistry: () => ({ openPalette: () => paletteOpens++ }),
        window: { dispatchEvent: event => events.push(event.type), addEventListener() {}, removeEventListener() {} },
        CustomEvent: class { constructor(type) { this.type = type } },
    })
    const executable = script.content.replace(/^import .*$/gm, '').replace('export default', 'const component =')
    const state = runInNewContext(`${executable}; component.setup({}, { expose() {} })`, bindings)
    return { state, routes, events, newSessions, hooks, weeklyReaders, homes, framePool, widgetRequests, shownHomes, watchers, paletteOpens: () => paletteOpens }
}

test('Home always mounts the existing rail in Home mode without a sidebar', () => {
    assert.ok(rail, 'Home rail exists')
    const props = attrs(rail)
    assert.equal(props.mode, 'home')
    assert.equal(props['v-if'], undefined)
    assert.equal(props['v-show'], undefined)
    assert.equal(props[':sidebar-open'], undefined)
    assert.doesNotMatch(source, /isSidebarRailVisibleWhenClosed|home-settings|SettingsPopover|PeerInboxButton/)
    assert.equal(props[':peer-configured'], 'peerSystemConfigured')
    assert.equal(props[':inbox-count'], 'peersStore.inboxCount')
    assert.equal(props['@home'], undefined, 'Home stays on Home')
    assert.equal(props['@toggle-sidebar'], undefined)
})

test('Home rail modes restore the last remembered location of each mode', () => {
    const sessions = { name: 'session', params: { projectId: 'p', sessionId: 's' }, query: {} }
    const artifacts = { name: 'project-artifacts', params: { projectId: 'p', bookmarkId: '5' }, query: {} }
    const { state, routes } = setup({}, {}, { sessions, artifacts })
    const selectMode = state[attrs(rail)['@select-mode']]
    selectMode('sessions')
    selectMode('artifacts')
    assert.deepEqual(routes, [sessions, artifacts])
})

test('Home rail modes fall back to global roots without a remembered location', () => {
    assert.ok(rail)
    const { state, routes } = setup()
    const selectMode = state[attrs(rail)['@select-mode']]
    selectMode('sessions')
    selectMode('artifacts')
    assert.deepEqual(routes, [{ name: 'projects-all' }, { name: 'projects-artifacts' }])
})

test('Home rail opens the command palette and the existing peer inbox event', () => {
    assert.ok(rail)
    const runtime = setup()
    runtime.state[attrs(rail)['@palette']]()
    runtime.state[attrs(rail)['@inbox']]()
    assert.equal(runtime.paletteOpens(), 1)
    assert.deepEqual(runtime.events, ['twicc:open-peer-inbox'])
})

test('Home compiles and reserves space for its fixed viewport rail', () => {
    assert.deepEqual(compileTemplate({ source: descriptor.template.content, filename: 'HomeView.vue',
        id: 'data-v-home', compilerOptions: { bindingMetadata: script.bindings } }).errors, [])
    for (const style of descriptor.styles) {
        assert.deepEqual(compileStyle({ source: style.content, filename: 'HomeView.vue',
            id: 'data-v-home', scoped: style.scoped }).errors, [])
    }
    assert.equal(attrs(root).class, 'home-page')
    const css = descriptor.styles.map(style => style.content).join('\n')
    assert.match(css, /\.home-page\s*\{[^}]*padding-inline-start:\s*var\(--rail-width\)/)
    assert.match(css, /\.home-rail\s*\{[^}]*position:\s*fixed;[^}]*inset-block:\s*0;[^}]*inset-inline-start:\s*0;[^}]*height:\s*100dvh;/)
    assert.match(css, /\.home-view\s*\{[^}]*max-width:\s*min\(\s*1800px,[^;]*var\(--home-max-columns, 6\) \* 36rem[^;]*;[^}]*margin:\s*0 auto;/)
})

test('Home rail passes the selected project to the shared New session handler', () => {
    const { state, newSessions } = setup()
    assert.equal(attrs(rail)['@new-session'], 'handleNewSession')
    state[attrs(rail)['@new-session']]('chosen-project')
    assert.deepEqual(newSessions, ['chosen-project'])
})

test('Home shows the loading state until the first fetch ends, unless projects are already shown', () => {
    const isLoading = storeState => setup(storeState).state.isLoading.value
    assert.equal(isLoading({ projectsLoaded: false }), true, 'nothing loaded yet')
    assert.equal(isLoading({ projectsLoaded: true }), false, 'first fetch ended')
    assert.equal(isLoading({ projectsLoaded: false, getProjects: [{ id: 'p' }] }), false, 'projects already shown')
    assert.equal(isLoading({ projectsLoaded: true, isProjectsListLoading: true }), true, 'store flag raised')
})

test('Home registers one weekly reader on mount and unregisters it on unmount', () => {
    const { hooks, weeklyReaders } = setup()
    assert.deepEqual(weeklyReaders, { registered: 0, unregistered: 0 }, 'nothing registers during setup')
    for (const fn of hooks.mounted) fn()
    assert.deepEqual(weeklyReaders, { registered: 1, unregistered: 0 })
    for (const fn of hooks.unmounted) fn()
    assert.deepEqual(weeklyReaders, { registered: 1, unregistered: 1 })
})

test('Home shows the modules of the current home whose type is known', () => {
    const modules = [
        { key: 'p', type: 'projects', span: 'full' },
        { key: 'f', type: 'future-module', span: 1 },
        { key: 't', type: 'timeline', span: 1 },
        { key: 'widget-1', type: 'widget', span: 1, widget: { bookmarkId: 7, path: 'twicc_widget.html' } },
        { key: 'widget-2', type: 'widget', span: 1, widget: { bookmarkId: 9, path: 'twicc_widget.html' } },
    ]
    const { state } = setup({ artifactBookmarks: { 7: { id: 7 } } }, { currentHome: { id: 'custom-a', official: false, maxColumns: 6, modules } })
    // The widget of bookmark 9, absent from the data store, is not shown.
    assert.deepEqual(state.shownModules.value.map(module => module.key), ['p', 't', 'widget-1'])
    assert.equal(state.maxColumns.value, 6)
    assert.deepEqual(state.addableModuleTypes.value.map(entry => entry.type), ['statistics', 'widget'])
})

test('Editing an official home asks for a copy; a custom home enters the edit mode', () => {
    const official = setup()
    const copies = []
    official.state.nameDialogRef.value = { openCopy: id => copies.push(id) }
    official.state.startEditing()
    assert.deepEqual(copies, ['classic'])
    assert.equal(official.state.editing.value, false)

    const custom = setup({ artifactBookmarks: { 7: { id: 7 } } }, { currentHome: { id: 'custom-a', official: false, maxColumns: 6, modules: [] } })
    custom.state.startEditing()
    assert.equal(custom.state.editing.value, true)
    const column = { index: 1, of: 3 }
    custom.state.onModuleArrange([{ key: 'p', column }])
    custom.state.onModuleRemove('p', { t: column })
    custom.state.onModuleSpan('t', 2)
    custom.state.moduleGridRef.value = { newModuleColumn: (type) => (type === 'statistics' ? column : null), shownColumns: () => ({ t: column }) }
    custom.state.onAddModule({ detail: { item: { value: 'statistics' } } })
    // The arrange call also passes the page's shown-module predicate.
    const [arrange, ...others] = custom.homes.calls
    assert.deepEqual(JSON.parse(JSON.stringify(arrange.slice(0, 3))), ['arrangeModules', 'custom-a', [{ key: 'p', column }]])
    assert.equal(typeof arrange[3], 'function')
    const widget = bookmarkId => ({ key: `w${bookmarkId}`, type: 'widget', span: 1, widget: { bookmarkId, path: 'twicc_widget.html' } })
    assert.equal(arrange[3](widget(9)), false, 'a widget of a bookmark absent from the store')
    assert.equal(arrange[3](widget(7)), true, 'a widget of a known bookmark')
    assert.equal(arrange[3]({ key: 'p', type: 'projects', span: 1 }), true, 'a module of a known type')
    assert.equal(arrange[3]({ key: 'f', type: 'future-module', span: 1 }), false, 'a module of an unknown type')
    // The harness runs the component in its own context: compare plain copies.
    assert.deepEqual(JSON.parse(JSON.stringify(others)), [
        ['removeModule', 'custom-a', 'p', { t: column }],
        ['setModuleSpan', 'custom-a', 't', 2, null],
        ['addModule', 'custom-a', 'statistics', { column, columns: { t: column } }],
    ])
    custom.state.stopEditing()
    assert.equal(custom.state.editing.value, false)
})

test('Home opens the Home settings section from the home menu', () => {
    const { state, events } = setup()
    state.openHomeSettings()
    assert.deepEqual(events, ['twicc:open-settings-section'])
})

test('Home holds the frame host from its setup to its unmount', () => {
    const { framePool, hooks } = setup()
    assert.deepEqual(framePool.mounted, [true])
    for (const fn of hooks.unmounted) fn()
    assert.deepEqual(framePool.mounted, [true, false])
})

test('Home asks once for a fresh discovery of the widgets it shows', () => {
    const modules = [
        { key: 'widget-1', type: 'widget', span: 1, widget: { bookmarkId: 7, path: 'twicc_widget.html' } },
        { key: 'widget-2', type: 'widget', span: 1, widget: { bookmarkId: 7, path: 'twicc_widgets/b.html' } },
        { key: 'widget-3', type: 'widget', span: 1, widget: { bookmarkId: 8, path: 'twicc_widget.html' } },
        { key: 'widget-4', type: 'widget', span: 1, widget: { bookmarkId: 9, path: 'twicc_widget.html' } },
    ]
    const { widgetRequests } = setup({ artifactBookmarks: { 7: { id: 7 }, 8: { id: 8 } } },
        { currentHome: { id: 'custom-a', official: false, maxColumns: 6, modules } })
    assert.deepEqual(JSON.parse(JSON.stringify(widgetRequests)), [[[7, 8], { force: true }]])
    assert.deepEqual(setup().widgetRequests, [], 'nothing for a home without widgets')
})

test('Widget in the add menu opens the picker; its add places the widget', () => {
    const modules = [{ key: 'widget-1', type: 'widget', span: 1, widget: { bookmarkId: 7, path: 'twicc_widget.html' } }]
    const { state, homes } = setup({ artifactBookmarks: { 7: { id: 7, name: 'A' }, 8: { id: 8, name: 'B' } } },
        { currentHome: { id: 'custom-a', official: false, maxColumns: 6, modules } })
    const opens = []
    state.widgetPickerRef.value = { open: options => opens.push(options) }
    const column = { index: 0, of: 2 }
    const spans = []
    state.moduleGridRef.value = {
        newModuleColumn: (type, span) => { spans.push([type, span]); return column },
        shownColumns: () => ({ 'widget-1': column }),
    }
    state.onAddModule({ detail: { item: { value: 'widget' } } })
    assert.equal(opens.length, 1)
    // The harness runs the component in its own context: compare plain copies.
    assert.deepEqual(JSON.parse(JSON.stringify(opens[0].bookmarks.map(bookmark => bookmark.id))), [7, 8])
    assert.deepEqual(JSON.parse(JSON.stringify([...opens[0].placed])), ['7:twicc_widget.html'])
    assert.deepEqual(homes.calls, [], 'never through the generic addModule')

    const answers = []
    const done = accepted => answers.push(accepted)
    state.onWidgetAdd({ bookmarkId: 8, path: 'twicc_widgets/b.html', span: 2, height: 'small', done })
    state.onWidgetAdd({ bookmarkId: 8, path: 'twicc_widget.html', span: null, height: null, done })
    homes.addWidgetModule = (...args) => { homes.calls.push(['refused', ...args]); return null }
    state.onWidgetAdd({ bookmarkId: 8, path: 'twicc_widgets/c.html', span: 1, height: null, done })
    assert.deepEqual(answers, [true, true, false], 'the picker learns whether the home took the widget')
    homes.calls.pop()
    assert.deepEqual(spans, [['widget', 2], ['widget', 1], ['widget', 1]])
    assert.deepEqual(JSON.parse(JSON.stringify(homes.calls)), [
        ['addWidgetModule', 'custom-a', { bookmarkId: 8, path: 'twicc_widgets/b.html' },
            { span: 2, height: 'small', column, columns: { 'widget-1': column } }],
        ['addWidgetModule', 'custom-a', { bookmarkId: 8, path: 'twicc_widget.html' },
            { span: 1, height: null, column, columns: { 'widget-1': column } }],
    ])
})

test('a full home disables Add a module and its tooltip says why', () => {
    const full = Array.from({ length: MAX_MODULES_PER_HOME }, (_, index) => ({ key: `w${index}`, type: 'widget', span: 1 }))
    const home = modules => setup({}, { currentHome: { id: 'custom-a', official: false, maxColumns: 6, modules } }).state
    assert.equal(home(full).homeFull.value, true)
    assert.equal(home(full).addableModuleTypes.value.length, 0)
    assert.equal(home(full.slice(1)).homeFull.value, false)

    const find = (node, test) => test(node) ? node : elements(node).map(child => find(child, test)).find(Boolean)
    const button = find(root, node => node.tag === 'wa-button' && attrs(node).slot === 'trigger')
    const tooltip = find(root, node => node.tag === 'AppTooltip' && attrs(node)[':for'] === 'addModuleButtonId')
    assert.equal(attrs(button)[':id'], 'addModuleButtonId')
    assert.equal(attrs(tooltip)['v-if'], 'homeFull')
    assert.match(tooltip.children.map(child => child.content?.content ?? '').join(''), /home\.edit\.homeFull', \{ count: MAX_MODULES_PER_HOME \}/)
})

test('Home reports its shown home to telemetry only once the backend configuration is known', () => {
    // The cached configuration shows `classic`; the backend one resolves to a custom home.
    const { homes, shownHomes, watchers, hooks } = setup({}, { configReceived: false })
    assert.deepEqual(shownHomes, [null])
    homes.configReceived = true
    homes.currentHome = { id: 'custom-mine', official: false, maxColumns: 3, modules: [] }
    for (const run of watchers) run()
    assert.deepEqual(shownHomes.filter(Boolean), ['custom-mine'], 'the cached home is never reported')
    for (const fn of hooks.unmounted) fn()
    assert.equal(shownHomes.at(-1), null)
})
