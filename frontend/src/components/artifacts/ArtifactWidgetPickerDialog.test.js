// Run with: node --test src/components/artifacts/ArtifactWidgetPickerDialog.test.js (from the frontend dir)
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed, ref } from 'vue'
import { parse, compileScript } from '@vue/compiler-sfc'

const source = readFileSync(new URL('./ArtifactWidgetPickerDialog.vue', import.meta.url), 'utf8')
const { descriptor } = parse(source, { filename: 'ArtifactWidgetPickerDialog.vue' })
const script = compileScript(descriptor, { id: 'data-v-picker' })

// Compile the actual setup; the store and the helpers are stubbed at their boundaries.
function setup() {
    const emitted = []
    const bindings = Object.fromEntries(Object.keys(script.bindings).map(name => [name, {}]))
    Object.assign(bindings, {
        ref, computed, onBeforeUnmount() {},
        useArtifactWidgetsStore: () => ({ byBookmark: {}, request: () => new Promise(() => {}) }),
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
