import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { parse, compileScript } from '@vue/compiler-sfc'
import { cleanMaxColumns, MAX_MODULES_PER_HOME, widgetIdentity } from '../../homes/homeConfig.js'
import { ARTIFACTS_BOARD_HOME_ID } from '../../homes/officialHomes.js'
import { boardBookmarkIds, isShownBoardModule } from '../../homes/widgetBoard.js'
import { useHomeWidgetPage } from '../../composables/useHomeWidgetPage.js'

const source = readFileSync(new URL('./ArtifactWidgetBoard.vue', import.meta.url), 'utf8')
const { descriptor } = parse(source, { filename: 'ArtifactWidgetBoard.vue' })
const script = compileScript(descriptor, { id: 'data-v-board' })

const widget = (key, bookmarkId, path = 'twicc_widget.html') => ({ key, type: 'widget', span: 1, widget: { bookmarkId, path } })
const plain = value => JSON.parse(JSON.stringify(value))

// Compile the actual setup, with the real Vue reactivity. Replace the stores and the
// sidebar filter at their boundaries: `inScope(bookmark)` plays the scope rules.
function setup({ bookmarks = {}, modules = null, showAll = false, inScope = () => true, loaded = true } = {}) {
    const data = reactive({ artifactBookmarks: bookmarks, artifactBookmarksLoaded: loaded, getMainRepoProjectId: id => `main:${id}` })
    const settings = reactive({ isShowAllArtifacts: showAll })
    const calls = []
    const homes = reactive({
        board: modules ? { id: ARTIFACTS_BOARD_HOME_ID, maxColumns: 4, modules } : null,
        addWidgetModule(...args) { calls.push(['addWidgetModule', ...args]); return 'widget-9' },
        arrangeModules(...args) { calls.push(['arrangeModules', ...args]) },
        setHomeMaxColumns(...args) { calls.push(['setHomeMaxColumns', ...args]) },
    })
    const framePool = { hostCalls: 0, bumps: 0, setHostMounted() { this.hostCalls++ }, bumpGeometry() { this.bumps++ } }
    const widgetRequests = []
    const listCalls = []
    const provided = new Map()
    const HOME_FRAME_CLIP = Symbol('clip')
    const bindings = Object.fromEntries(Object.keys(script.bindings).map(name => [name, {}]))
    Object.assign(bindings, {
        computed, ref, watch, useId: () => 'v-1',
        provide: (key, value) => provided.set(key, value),
        useDataStore: () => data,
        useWorkspacesStore: () => ({ name: 'workspaces' }),
        useSettingsStore: () => settings,
        useHomesStore: () => homes,
        useFramePoolStore: () => framePool,
        useArtifactWidgetsStore: () => ({ request(...args) { widgetRequests.push(args); return Promise.reject(new Error('offline')) } }),
        provideWidgetPromptQueue: () => ({ current: ref(null), register() {} }),
        useScopedArtifactBookmarks: getInputs => computed(() => {
            const args = getInputs()
            listCalls.push(args)
            return Object.values(args.dataStore.artifactBookmarks).filter(inScope)
        }),
        cleanMaxColumns, MAX_MODULES_PER_HOME, widgetIdentity, ARTIFACTS_BOARD_HOME_ID, HOME_FRAME_CLIP,
        boardBookmarkIds, isShownBoardModule, useHomeWidgetPage,
    })
    const executable = script.content.replace(/^import .*$/gm, '').replace('export default', 'const component =')
    const props = reactive({ effectiveProjectId: 'proj', activeWorkspaceId: 'ws' })
    const state = runInNewContext(`${executable}; component.setup(props, { expose() {} })`, { ...bindings, props })
    return { state, data, settings, homes, calls, framePool, widgetRequests, listCalls, provided, HOME_FRAME_CLIP }
}

test('the board filters with the sidebar inputs, without search text', () => {
    const { state, listCalls, settings, data } = setup({ bookmarks: { 1: { id: 1 } }, showAll: true })
    assert.equal(state.filteredBookmarks.value.length, 1)
    const args = listCalls.at(-1)
    assert.equal(args.effectiveProjectId, 'proj')
    assert.equal(args.activeWorkspaceId, 'ws')
    assert.equal(args.showAll, true)
    assert.equal(args.dataStore, data)
    assert.deepEqual(args.workspacesStore, { name: 'workspaces' })
    assert.equal('searchQuery' in args, false)
    settings.isShowAllArtifacts = false
    assert.equal(state.filteredBookmarks.value.length, 1)
    assert.equal(listCalls.at(-1).showAll, false, 'follows the "Show all" setting')
})

test('the board shows the widgets of the filtered bookmarks; a move keeps the hidden ones', () => {
    const modules = [widget('widget', 1), widget('widget-2', 2), widget('widget-3', 3)]
    const { state, calls } = setup({
        bookmarks: { 1: { id: 1 }, 2: { id: 2 }, 3: { id: 3 } }, modules, inScope: bookmark => bookmark.id !== 2,
    })
    assert.deepEqual(state.shownModules.value.map(module => module.key), ['widget', 'widget-3'])
    state.onModuleArrange([{ key: 'widget-3', column: null }, { key: 'widget', column: null }])
    const [name, homeId, entries, isShown] = calls.at(-1)
    assert.equal(name, 'arrangeModules')
    assert.equal(homeId, ARTIFACTS_BOARD_HOME_ID)
    assert.equal(entries.length, 2)
    assert.deepEqual(modules.map(isShown), [true, false, true], 'the same predicate as the shown list')
})

test('the board asks once for a fresh discovery, when its first widget shows', async () => {
    const modules = [widget('widget', 1), widget('widget-2', 1, 'twicc_widgets/a.html'), widget('widget-3', 2)]
    // Cold load: the bookmark list is not loaded yet.
    const { data, widgetRequests } = setup({ modules })
    assert.deepEqual(widgetRequests, [])
    data.artifactBookmarks = { 1: { id: 1 }, 2: { id: 2 } }
    await nextTick()
    assert.deepEqual(plain(widgetRequests), [[[1, 2], { force: true }]])
    data.artifactBookmarks = { 1: { id: 1 }, 2: { id: 2 }, 3: { id: 3 } }
    await nextTick()
    assert.equal(widgetRequests.length, 1, 'once per board show')

    const loaded = setup({ bookmarks: { 1: { id: 1 } }, modules })
    assert.deepEqual(plain(loaded.widgetRequests), [[[1], { force: true }]], 'at once when already loaded')
    assert.deepEqual(setup({ bookmarks: { 1: { id: 1 } } }).widgetRequests, [], 'nothing without a shown widget')
})

test('the board clips its frames to its scroll container and leaves the frame host to ProjectView', () => {
    const { state, provided, framePool, HOME_FRAME_CLIP } = setup()
    assert.equal(provided.get(HOME_FRAME_CLIP), state.scrollRef)
    assert.equal(framePool.hostCalls, 0)
})

test('Add a widget places the widget on the board (the store creates it); the picker learns the answer at once', () => {
    const { state, homes, calls } = setup({ bookmarks: { 1: { id: 1 }, 2: { id: 2 } }, inScope: bookmark => bookmark.id === 1 })
    const opens = []
    state.widgetPickerRef.value = { open: options => opens.push(options) }
    state.openWidgetPicker()
    assert.deepEqual(plain(opens[0].bookmarks.map(bookmark => bookmark.id)), [1], 'the filtered bookmarks only')
    assert.equal(opens[0].placed.size, 0)

    const answers = []
    state.onWidgetAdd({ bookmarkId: 1, path: 'twicc_widget.html', span: 2, height: 'small', done: accepted => answers.push(accepted) })
    assert.deepEqual(answers, [true])
    assert.deepEqual(plain(calls), [
        ['addWidgetModule', ARTIFACTS_BOARD_HOME_ID, { bookmarkId: 1, path: 'twicc_widget.html' },
            { span: 2, height: 'small', column: null, columns: null }],
    ])
    homes.addWidgetModule = () => null
    state.onWidgetAdd({ bookmarkId: 1, path: 'twicc_widgets/b.html', span: null, height: null, done: accepted => answers.push(accepted) })
    assert.deepEqual(answers, [true, false])

    homes.board = { id: ARTIFACTS_BOARD_HOME_ID, maxColumns: 6, modules: [widget('widget', 1), widget('widget-2', 2)] }
    state.openWidgetPicker()
    assert.deepEqual(plain([...opens[1].placed]), ['1:twicc_widget.html', '2:twicc_widget.html'])
})

test('the board leaves the edit mode when it shows no widget anymore', async () => {
    const { state, homes } = setup({ bookmarks: { 1: { id: 1 } }, modules: [widget('widget', 1)] })
    state.editing.value = true
    homes.board = { ...homes.board, modules: [] }
    await nextTick()
    assert.equal(state.editing.value, false)
})

test('the board offers no add when full, nor before the bookmark list is loaded', () => {
    const full = Array.from({ length: MAX_MODULES_PER_HOME }, (_, index) => widget(`w${index}`, index + 1))
    assert.equal(setup({ bookmarks: { 1: { id: 1 } }, modules: full }).state.boardFull.value, true)
    assert.equal(setup({ bookmarks: { 1: { id: 1 } }, modules: full.slice(1) }).state.boardFull.value, false)
    assert.equal(setup().state.boardFull.value, false, 'no board yet')

    const { state, data } = setup({ modules: [widget('widget', 1)], loaded: false })
    assert.equal(state.bookmarksLoaded.value, false)
    data.artifactBookmarksLoaded = true
    assert.equal(state.bookmarksLoaded.value, true)
    // The empty page's add entry points render only once the list is loaded.
    const elements = node => node.children?.filter(child => child.type === 1) ?? []
    const [root] = elements(descriptor.template.ast)
    const empty = elements(root).find(node => node.props.some(prop => prop.name === 'if' && prop.exp?.content === '!hasShownWidgets'))
    const gated = elements(empty).find(node => node.tag === 'template')
    assert.equal(gated.props.find(prop => prop.name === 'if')?.exp?.content, 'bookmarksLoaded')
    assert.ok(elements(gated).some(node => node.tag === 'wa-button'))
    assert.equal(elements(empty).some(node => node.tag === 'wa-button'), false)
})

test('a full board disables every Add a widget button and its tooltip says why', () => {
    const find = (node, test, found = []) => {
        if (test(node)) found.push(node)
        for (const child of node.children ?? []) find(child, test, found)
        return found
    }
    const attr = (node, name) => node.props.find(prop => (prop.rawName ?? prop.name) === name)?.exp?.content
    const buttons = find(descriptor.template.ast, node => node.tag === 'wa-button' && attr(node, ':disabled') === 'boardFull')
    assert.equal(buttons.length, 2)
    for (const button of buttons) {
        assert.equal(attr(button, ':id'), 'addButtonId')
        const [parent] = find(descriptor.template.ast, node => node.children?.includes(button))
        const tooltip = parent.children.find(node => node.tag === 'AppTooltip')
        assert.equal(attr(tooltip, ':for'), 'addButtonId')
        assert.equal(tooltip.props.find(prop => prop.name === 'if')?.exp?.content, 'boardFull')
        assert.match(tooltip.children.map(child => child.content?.content ?? '').join(''), /artifacts\.widgets\.boardFull', \{ count: MAX_MODULES_PER_HOME \}/)
    }
})

test('a failing add answers the picker with a refusal (its guard frees)', (context) => {
    const errors = []
    context.mock.method(console, 'error', (...args) => errors.push(args))
    const { state, homes } = setup({ bookmarks: { 1: { id: 1 } } })
    homes.addWidgetModule = () => { throw new Error('boom') }
    const answers = []
    state.onWidgetAdd({ bookmarkId: 1, path: 'twicc_widget.html', span: null, height: null, done: accepted => answers.push(accepted) })
    assert.deepEqual(answers, [false])
    assert.equal(errors.length, 1)
})
