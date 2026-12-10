// Run with: node --test src/components/artifacts/ArtifactWidgetPickerDialog.test.js (from the frontend dir)
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed, nextTick, ref } from 'vue'
import { parse, compileScript } from '@vue/compiler-sfc'

const source = readFileSync(new URL('./ArtifactWidgetPickerDialog.vue', import.meta.url), 'utf8')
const { descriptor } = parse(source, { filename: 'ArtifactWidgetPickerDialog.vue' })
const script = compileScript(descriptor, { id: 'data-v-picker' })

// Compile the actual setup; the store and the helpers are stubbed at their boundaries.
function setup({ request = () => new Promise(() => {}) } = {}) {
    const emitted = []
    const bindings = Object.fromEntries(Object.keys(script.bindings).map(name => [name, {}]))
    Object.assign(bindings, {
        ref, computed, nextTick, onBeforeUnmount() {},
        useArtifactWidgetsStore: () => ({ byBookmark: {}, request }),
        widgetPickerBookmarks: bookmarks => bookmarks,
        widgetPickerGroups: () => [],
    })
    const executable = script.content.replace(/^import .*$/gm, '').replace('export default', 'const component =')
    bindings.__context = { expose() {}, emit: (...args) => emitted.push(args) }
    const state = runInNewContext(`${executable}; component.setup({}, __context)`, bindings)
    return { state, emitted }
}

const group = { bookmarkId: 7 }
const widget = { identity: '7:twicc_widget.html', path: 'twicc_widget.html', span: 2, height: 'small' }

test('a row turns "Added" only when the page accepts the widget', () => {
    const { state, emitted } = setup()
    state.addWidget(group, widget)
    assert.equal(emitted.length, 1)
    const [name, payload] = emitted[0]
    assert.equal(name, 'add')
    assert.deepEqual({ ...payload, done: typeof payload.done },
        { bookmarkId: 7, path: 'twicc_widget.html', span: 2, height: 'small', done: 'function' })
    assert.equal(state.placed.value.has(widget.identity), false, 'not added before the answer')
    payload.done(true)
    assert.equal(state.placed.value.has(widget.identity), true)
    assert.equal(state.addRefused.value, false)
})

test('a refused add leaves the row addable and shows the refusal; the next add clears it', () => {
    const { state, emitted } = setup()
    state.addWidget(group, widget)
    emitted[0][1].done(false)
    assert.equal(state.placed.value.has(widget.identity), false)
    assert.equal(state.addRefused.value, true)
    state.addWidget(group, widget)
    assert.equal(state.addRefused.value, false)
})

test('an answer for an older open is ignored', () => {
    const { state, emitted } = setup()
    state.addWidget(group, widget)
    state.open({ bookmarks: [], placed: new Set() })
    emitted[0][1].done(true)
    emitted[0][1].done(false)
    assert.equal(state.placed.value.has(widget.identity), false)
    assert.equal(state.addRefused.value, false)
})

test('a second add while one is in flight does nothing', () => {
    const { state, emitted } = setup()
    const other = { ...widget, identity: '7:twicc_widgets/b.html', path: 'twicc_widgets/b.html' }
    state.addWidget(group, widget)
    state.addWidget(group, other)
    state.addWidget(group, widget)
    assert.equal(emitted.length, 1)
    emitted[0][1].done(false)
    state.addWidget(group, other)
    assert.equal(emitted.length, 2, 'free again once the page answered, even a refusal')
    emitted[1][1].done(true)
    // A new open frees it too (the answer of the older open never comes back).
    state.addWidget(group, widget)
    assert.equal(emitted.length, 3)
    state.open({ bookmarks: [], placed: new Set() })
    state.addWidget(group, widget)
    assert.equal(emitted.length, 4)
})

test('a refusal scrolls its callout into view', async () => {
    const { state, emitted } = setup()
    const scrolls = []
    state.refusedRef.value = { scrollIntoView: options => scrolls.push(options) }
    state.addWidget(group, widget)
    emitted[0][1].done(false)
    await nextTick()
    assert.equal(scrolls.length, 1)
    assert.equal(scrolls[0].block, 'nearest')
    emitted[0][1].done(true)
    await nextTick()
    assert.equal(scrolls.length, 1, 'only a refusal scrolls')
})

test('the dialog renders the refusal callout with its ref', () => {
    const elements = node => node.children?.filter(child => child.type === 1) ?? []
    const find = (node, test) => test(node) ? node : elements(node).map(child => find(child, test)).find(Boolean)
    const callout = find(descriptor.template.ast, node => node.tag === 'wa-callout'
        && node.props.some(prop => prop.name === 'if' && prop.exp?.content === 'addRefused'))
    assert.equal(callout.props.find(prop => prop.name === 'ref')?.value?.content, 'refusedRef')
})

test('open forces a discovery of the given bookmarks; Retry asks again; an older answer is ignored', async () => {
    const requests = []
    const { state } = setup({ request: (ids, options) => new Promise((resolve, reject) => requests.push({ ids, options, resolve, reject })) })
    const dialog = { open: false }
    state.dialogRef.value = dialog
    state.open({ bookmarks: [{ id: 4 }, { id: 7 }], placed: new Set(['4:twicc_widget.html']) })
    assert.equal(dialog.open, true)
    assert.equal(state.status.value, 'loading')
    assert.deepEqual([...requests[0].ids], [4, 7])
    assert.equal(requests[0].options.force, true)
    assert.equal(state.placed.value.has('4:twicc_widget.html'), true)
    requests[0].reject(new Error('offline'))
    await nextTick()
    assert.equal(state.status.value, 'error')
    state.load()
    assert.equal(state.status.value, 'loading')
    state.open({ bookmarks: [{ id: 4 }], placed: new Set() })
    requests[1].resolve()
    await nextTick()
    assert.equal(state.status.value, 'loading', 'the answer of the previous request is ignored')
    requests[2].resolve()
    await nextTick()
    assert.equal(state.status.value, 'ready')
})

test('only the dialog\'s own hide ends the open', async () => {
    const requests = []
    const { state } = setup({ request: () => new Promise(resolve => requests.push(resolve)) })
    state.open({ bookmarks: [{ id: 4 }] })
    const dialog = {}
    state.handleDialogHide({ target: {}, currentTarget: dialog })
    requests[0]()
    await nextTick()
    assert.equal(state.status.value, 'ready', 'a nested element\'s hide is ignored')
    state.open({ bookmarks: [{ id: 4 }] })
    state.handleDialogHide({ target: dialog, currentTarget: dialog })
    requests[1]()
    await nextTick()
    assert.equal(state.status.value, 'loading')
})
