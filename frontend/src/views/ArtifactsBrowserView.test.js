import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed, reactive, ref, watch } from 'vue'
import { parse, compileScript } from '@vue/compiler-sfc'

const source = readFileSync(new URL('./ArtifactsBrowserView.vue', import.meta.url), 'utf8')
const { descriptor } = parse(source, { filename: 'ArtifactsBrowserView.vue' })
const script = compileScript(descriptor, { id: 'data-v-abv' })
const elements = node => node.children?.filter(child => child.type === 1) ?? []
const [root] = elements(descriptor.template.ast)

// Compile the actual setup. Replace the router, the stores and the composables at their boundaries.
function setup(initialProps) {
    const hooks = { activated: [], deactivated: [] }
    const bindings = Object.fromEntries(Object.keys(script.bindings).map(name => [name, {}]))
    Object.assign(bindings, {
        computed, ref, watch,
        onActivated: fn => hooks.activated.push(fn),
        onDeactivated: fn => hooks.deactivated.push(fn),
        useRoute: () => ({ name: 'project-artifacts', params: {}, query: {} }),
        useRouter: () => ({ push() {} }),
        useDataStore: () => ({ artifactBookmarks: {} }),
        useSettingsStore: () => ({ getUsableShareBaseUrl: null }),
        useSharesStore: () => ({}),
        useNetworkDenials: () => ({ pendingCount: ref(0) }),
        useScrollMemory: () => ({ invalidate() {} }),
    })
    const executable = script.content.replace(/^import .*$/gm, '').replace('export default', 'const component =')
    const props = reactive({ bookmarkId: null, effectiveProjectId: 'proj', activeWorkspaceId: null, visible: false, ...initialProps })
    const state = runInNewContext(`${executable}; component.setup(props, { expose() {} })`, { ...bindings, props })
    return { state, props, hooks }
}

test('the widget board is mounted only while no bookmark is open and the view is shown', () => {
    const board = elements(root).find(node => node.tag === 'ArtifactWidgetBoard')
    assert.ok(board, 'the board replaces the "select an artifact" placeholder')
    const condition = board.props.find(prop => prop.name === 'if')
    assert.equal(condition?.exp?.content, 'bookmarkId == null && boardActive')
})

test('the board follows the Artifacts mode and the KeepAlive activation', () => {
    const { state, props, hooks } = setup({ visible: true })
    assert.equal(state.boardActive.value, true)
    props.visible = false
    assert.equal(state.boardActive.value, false, 'another mode hides the view')
    props.visible = true
    for (const fn of hooks.deactivated) fn()
    assert.equal(state.boardActive.value, false, 'another project deactivates the view')
    for (const fn of hooks.activated) fn()
    assert.equal(state.boardActive.value, true)
})
