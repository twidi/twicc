import assert from 'node:assert/strict'
import test from 'node:test'
import * as Vue from 'vue'
import { compileComponent, descendants, flush, makeRenderer } from '../../../tests/helpers/scrollerComponentHarness.js'

const ClampText = compileComponent(new URL('./TimelineClampText.vue', import.meta.url), {})
const textOf = node => `${node.type === '#comment' ? '' : node.text ?? ''}${node.children.map(textOf).join('')}`
const byClass = (root, name) => descendants(root, node => String(node.props.class ?? '').split(' ').includes(name))

// The harness has no layout: each node reports the widths of `layout`, and a fake ResizeObserver lets a test resize.
async function mount(t, layout, { block = false, text = 'A very long question that does not fit' } = {}) {
    const observers = []
    const previous = globalThis.ResizeObserver
    globalThis.ResizeObserver = class {
        constructor(callback) { this.callback = callback; observers.push(this) }
        observe(target) { this.target = target }
        disconnect() { this.target = null }
    }
    t.after(() => {
        if (previous === undefined) delete globalThis.ResizeObserver
        else globalThis.ResizeObserver = previous
    })
    const { renderer, root } = makeRenderer(80, node => {
        Object.defineProperties(node, {
            clientWidth: { get: () => layout.width },
            scrollWidth: { get: () => Math.max(layout.width, layout.textWidth) },
        })
    })
    const app = renderer.createApp({ render: () => Vue.h(ClampText, { block }, () => text) })
    app.mount(root)
    t.after(() => app.unmount())
    await flush()
    const resize = async () => {
        for (const observer of observers) if (observer.target) observer.callback([{ target: observer.target }])
        await flush()
    }
    return { root, resize }
}

test('a text that fits is plain text, never a control', async t => {
    const { root } = await mount(t, { width: 300, textWidth: 120 })
    const [clamp] = byClass(root, 'timeline-clamp')
    assert.equal(clamp.type, 'span')
    assert.equal(clamp.props['aria-expanded'], undefined)
    assert.equal(byClass(root, 'timeline-clamp--control').length, 0)
    assert.equal(textOf(clamp), 'A very long question that does not fit')
})

test('a text that does not fit opens and closes on a click, its full text always in the DOM', async t => {
    const { root } = await mount(t, { width: 100, textWidth: 400 }, { block: true })
    const [clamp] = byClass(root, 'timeline-clamp')
    assert.equal(clamp.type, 'button')
    assert.equal(clamp.props.type, 'button')
    assert.equal(clamp.props['aria-expanded'], 'false')
    assert.ok(byClass(root, 'timeline-clamp--block').length === 1)
    assert.equal(byClass(root, 'timeline-clamp--open').length, 0)
    assert.equal(textOf(clamp), 'A very long question that does not fit', 'the ellipsis is CSS only: a copy keeps every word')
    clamp.props.onClick()
    await flush()
    const [open] = byClass(root, 'timeline-clamp')
    assert.equal(open.props['aria-expanded'], 'true')
    assert.equal(byClass(root, 'timeline-clamp--open').length, 1)
    open.props.onClick()
    await flush()
    assert.equal(byClass(root, 'timeline-clamp')[0].props['aria-expanded'], 'false')
    assert.equal(byClass(root, 'timeline-clamp--open').length, 0)
})

test('the control follows the available width', async t => {
    const layout = { width: 300, textWidth: 200 }
    const { root, resize } = await mount(t, layout)
    assert.equal(byClass(root, 'timeline-clamp')[0].type, 'span')
    layout.width = 150
    await resize()
    assert.equal(byClass(root, 'timeline-clamp')[0].type, 'button', 'narrower: the text no longer fits')
    layout.width = 400
    await resize()
    assert.equal(byClass(root, 'timeline-clamp')[0].type, 'span', 'wider again: plain text')
})

test('an open text stays open while its width changes', async t => {
    const layout = { width: 100, textWidth: 400 }
    const { root, resize } = await mount(t, layout)
    byClass(root, 'timeline-clamp')[0].props.onClick()
    await flush()
    layout.width = 500
    await resize()
    const [clamp] = byClass(root, 'timeline-clamp')
    assert.equal(clamp.type, 'button')
    assert.equal(clamp.props['aria-expanded'], 'true')
})
