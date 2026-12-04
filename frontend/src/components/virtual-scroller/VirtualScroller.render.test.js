import test from 'node:test'
import assert from 'node:assert/strict'
import { h, reactive, ref, onUpdated } from 'vue'
import { virtualScroller, makeRenderer, flush, descendants } from '../../../tests/helpers/scrollerComponentHarness.js'

async function fixture(t, { memo = true, props = {} } = {}) {
    const { renderer, root } = makeRenderer()
    const items = ref([reactive({ id: 1, text: 'one' }), reactive({ id: 2, text: 'two' })])
    const label = ref('initial'), indexLabels = ref(false), animation = reactive({}), updates = []
    const wrapper = { props: ['itemKey'], setup(props, { slots }) {
        onUpdated(() => updates.push(props.itemKey))
        return () => h('div', { 'data-key': props.itemKey }, slots.default?.())
    } }
    const component = virtualScroller({ './VirtualScrollerItem.vue': wrapper })
    const app = renderer.createApp({ setup: () => () => h(component, {
        items: items.value, itemKey: row => row.id,
        ...(memo ? { itemMemo: () => [label.value, indexLabels.value] } : {}),
        itemClass: row => animation[row.id] ? 'entering' : '',
        itemStyle: row => animation[row.id] ? { opacity: 0.5 } : null,
        itemMinHeight: row => animation[row.id] ? 80 : null,
        ...props,
    }, { default: ({ item, index }) => h('span', `${label.value}:${item.text}${indexLabels.value ? `:${index}` : ''}`) }) })
    app.mount(root); t.after(() => app.unmount()); await flush(); updates.length = 0
    return { root, items, label, indexLabels, animation, updates, text: () => descendants(root, n => n.type === 'span').map(n => n.text) }
}

test('replacing one row does not update unchanged wrappers', async t => {
    const f = await fixture(t)
    f.items.value = [f.items.value[0], reactive({ id: 2, text: 'changed' })]
    await flush()
    assert.deepEqual(f.updates, [2])
    assert.deepEqual(f.text(), ['initial:one', 'initial:changed'])
})

test('same-object streaming content still updates its wrapper', async t => {
    const f = await fixture(t)
    f.items.value[1].text = 'streamed'
    await flush()
    assert.deepEqual(f.updates, [2])
    assert.deepEqual(f.text(), ['initial:one', 'initial:streamed'])
})

test('index changes and declared slot dependencies update rows', async t => {
    const f = await fixture(t)
    f.indexLabels.value = true
    await flush()
    f.items.value.reverse()
    await flush()
    assert.deepEqual(f.text(), ['initial:two:0', 'initial:one:1'])
    f.label.value = 'changed'
    await flush()
    assert.deepEqual(f.text(), ['changed:two:0', 'changed:one:1'])
})

test('animation and height changes update only the affected wrapper', async t => {
    const f = await fixture(t)
    f.animation[2] = true
    await flush()
    assert.deepEqual(f.updates, [2])
})

test('callers without memo dependencies retain normal slot updates', async t => {
    const f = await fixture(t, { memo: false })
    f.label.value = 'changed'
    await flush()
    assert.deepEqual(f.text(), ['changed:one', 'changed:two'])
})

test('the tail element sits between the after-spacer and the sentinel with the given height', async t => {
    const f = await fixture(t, { props: { tailHeight: 120 } })
    const [container] = descendants(f.root, n => typeof n.props.class === 'string' && n.props.class.split(' ').includes('virtual-scroller'))
    const classes = container.children.map(n => n.props.class).filter(Boolean)
    const after = classes.findIndex(c => c.includes('virtual-scroller-spacer-after'))
    assert.equal(classes[after + 1], 'virtual-scroller-tail')
    assert.equal(classes[after + 2], 'virtual-scroller-anchor')
    const tail = container.children.find(n => n.props.class === 'virtual-scroller-tail')
    assert.equal(tail.props['aria-hidden'], 'true')
    assert.equal(tail.props.style.height, '120px')
})

test('a tail Ref updates the tail element without re-rendering the scroller', async t => {
    const tailHeight = ref(40)
    let classCalls = 0
    const f = await fixture(t, { props: { tailHeight, itemClass: () => { classCalls++; return '' } } })
    const container = f.root.children[0]
    const tail = () => container.children.find(n => n.props.class === 'virtual-scroller-tail')
    assert.equal(tail().props.style.height, '40px')
    classCalls = 0
    tailHeight.value = 260
    await flush()
    assert.equal(tail().props.style.height, '260px')
    assert.equal(classCalls, 0, 'the scroller render (itemClass per row) did not run')
    assert.deepEqual(f.updates, [], 'no row wrapper updated')
})

test('the anchored tail sizes itself against the current viewport before JS measures it', async t => {
    // The old viewport fits the rows below the anchor. Its measured tail is still
    // zero when the keyboard closes and the browser recalculates the scroll limit.
    const tailContentBelow = ref(175)
    const f = await fixture(t, { props: { tailHeight: 0, tailContentBelow } })
    const [tail] = descendants(f.root, n => n.props.class === 'virtual-scroller-tail')
    assert.equal(tail.props.style.height, 'max(0px, calc(100% + var(--scroller-block-padding, 0px) - 175px))')
    tailContentBelow.value = null
    await flush()
    assert.equal(tail.props.style.height, '0px')
})
