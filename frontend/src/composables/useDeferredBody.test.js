// Run with: node --test src/composables/useDeferredBody.test.js (from the frontend dir)
// Deferred overlay bodies: the idle mount queue and the mount rules of useDeferredBody.
import test from 'node:test'
import assert from 'node:assert/strict'
import * as Vue from 'vue'
import { effectScope, h, nextTick, ref } from 'vue'

import {
    FALLBACK_DELAY_MS,
    IDLE_TIMEOUT_MS,
    MIN_IDLE_BUDGET_MS,
    createIdleMountQueue,
    useDeferredBody,
} from './useDeferredBody.js'

// A fake requestIdleCallback: callbacks wait in `calls` until the test runs them.
function makeEnv() {
    const env = { time: 0, calls: [] }
    env.now = () => env.time
    env.requestIdle = (callback, timeout) => { env.calls.push({ callback, timeout }) }
    env.idle = (remaining = 50) => {
        const call = env.calls.shift()
        assert.ok(call, 'an idle callback is scheduled')
        call.callback({ didTimeout: false, timeRemaining: () => remaining })
    }
    env.timeout = () => {
        const call = env.calls.shift()
        assert.ok(call, 'an idle callback is scheduled')
        env.time += call.timeout
        call.callback({ didTimeout: true, timeRemaining: () => 0 })
    }
    return env
}

function setup(isOpen = null) {
    const env = makeEnv()
    const queue = createIdleMountQueue(env)
    const scope = effectScope()
    const result = scope.run(() => useDeferredBody(isOpen, { queue }))
    return { env, queue, scope, ...result }
}

test('the body is not mounted at setup, and mounts at the first idle period', () => {
    const { env, bodyMounted } = setup()
    assert.equal(bodyMounted.value, false)
    assert.equal(env.calls.length, 1)
    assert.equal(env.calls[0].timeout, IDLE_TIMEOUT_MS)
    env.idle()
    assert.equal(bodyMounted.value, true)
    assert.equal(env.calls.length, 0, 'nothing left to schedule')
})

test('an open request before idle mounts the body in the same tick and leaves the queue', () => {
    const isOpen = ref(false)
    const { env, queue, bodyMounted } = setup(isOpen)
    isOpen.value = true
    // No await: the flag is already set when the open state changes.
    assert.equal(bodyMounted.value, true)
    assert.equal(queue.size, 0)
    env.idle()
    assert.equal(bodyMounted.value, true)
})

test('an overlay created open mounts its body at once', () => {
    const { queue, bodyMounted } = setup(() => true)
    assert.equal(bodyMounted.value, true)
    assert.equal(queue.size, 0)
})

test('mountBody() mounts at once (imperative open, access while closed)', () => {
    const { queue, bodyMounted, mountBody } = setup()
    mountBody()
    assert.equal(bodyMounted.value, true)
    assert.equal(queue.size, 0)
    mountBody()
    assert.equal(bodyMounted.value, true)
})

test('the body stays mounted after the overlay closes', () => {
    const isOpen = ref(false)
    const { bodyMounted } = setup(isOpen)
    isOpen.value = true
    isOpen.value = false
    assert.equal(bodyMounted.value, true)
    isOpen.value = true
    isOpen.value = false
    assert.equal(bodyMounted.value, true)
})

test('one idle callback mounts one body only', () => {
    const env = makeEnv()
    const queue = createIdleMountQueue(env)
    const scope = effectScope()
    const bodies = scope.run(() => [0, 1, 2].map(() => useDeferredBody(null, { queue }).bodyMounted))
    assert.equal(env.calls.length, 1, 'one pending callback for the whole queue')
    env.idle()
    assert.deepEqual(bodies.map(b => b.value), [true, false, false])
    env.idle()
    assert.deepEqual(bodies.map(b => b.value), [true, true, false])
    env.idle()
    assert.deepEqual(bodies.map(b => b.value), [true, true, true])
    assert.equal(env.calls.length, 0)
    scope.stop()
})

test('a high-priority body enqueued after normal ones mounts first, FIFO within a priority', () => {
    const env = makeEnv()
    const queue = createIdleMountQueue(env)
    const scope = effectScope()
    const order = []
    const track = (name, priority) => {
        const { bodyMounted } = useDeferredBody(null, { queue, priority })
        Vue.watch(bodyMounted, (value) => { if (value) order.push(name) }, { flush: 'sync' })
    }
    scope.run(() => {
        track('normal-1')
        track('normal-2', 'normal')
        track('high-1', 'high')
        track('high-2', 'high')
    })
    for (let i = 0; i < 4; i++) env.idle()
    assert.deepEqual(order, ['high-1', 'high-2', 'normal-1', 'normal-2'])
    scope.stop()
})

test('an unknown priority is rejected', () => {
    const queue = createIdleMountQueue(makeEnv())
    assert.throws(() => effectScope().run(() => useDeferredBody(null, { queue, priority: 'urgent' })), /Unknown deferred body priority/)
})

test('a short idle period mounts nothing; the timeout still mounts one body', () => {
    const env = makeEnv()
    const queue = createIdleMountQueue(env)
    const scope = effectScope()
    const bodies = scope.run(() => [0, 1].map(() => useDeferredBody(null, { queue }).bodyMounted))
    env.time = 500
    env.idle(MIN_IDLE_BUDGET_MS - 1)
    assert.deepEqual(bodies.map(b => b.value), [false, false])
    // Rescheduled with what is left of the head's 2 s wait, not a fresh 2 s.
    assert.equal(env.calls.length, 1)
    assert.equal(env.calls[0].timeout, IDLE_TIMEOUT_MS - 500)
    env.timeout()
    assert.deepEqual(bodies.map(b => b.value), [true, false])
    // The next head waits its own full period: the mounts are spread, never a burst.
    assert.equal(env.calls[0].timeout, IDLE_TIMEOUT_MS)
    env.timeout()
    assert.deepEqual(bodies.map(b => b.value), [true, true])
    scope.stop()
})

test('a disposed owner leaves the queue and never mounts', () => {
    const env = makeEnv()
    const queue = createIdleMountQueue(env)
    const first = effectScope()
    const second = effectScope()
    const a = first.run(() => useDeferredBody(null, { queue }).bodyMounted)
    const b = second.run(() => useDeferredBody(null, { queue }).bodyMounted)
    first.stop()
    assert.equal(queue.size, 1)
    env.idle()
    assert.equal(a.value, false)
    assert.equal(b.value, true)
    second.stop()
})

test('without requestIdleCallback, a timer mounts one body per tick', async (t) => {
    const saved = globalThis.requestIdleCallback
    delete globalThis.requestIdleCallback
    t.mock.timers.enable({ apis: ['setTimeout'] })
    t.after(() => { if (saved) globalThis.requestIdleCallback = saved })
    const queue = createIdleMountQueue()
    const scope = effectScope()
    const bodies = scope.run(() => [0, 1].map(() => useDeferredBody(null, { queue }).bodyMounted))
    t.mock.timers.tick(FALLBACK_DELAY_MS - 1)
    assert.deepEqual(bodies.map(b => b.value), [false, false])
    t.mock.timers.tick(1)
    assert.deepEqual(bodies.map(b => b.value), [true, false])
    t.mock.timers.tick(FALLBACK_DELAY_MS)
    assert.deepEqual(bodies.map(b => b.value), [true, true])
    scope.stop()
})

// ─── Rendered: the body exists when the host's `open` binding is patched ────────────────

function renderFixture(t) {
    const env = makeEnv()
    const queue = createIdleMountQueue(env)
    const log = []
    const element = type => ({ type, props: {}, children: [], parent: null })
    const renderer = Vue.createRenderer({
        createElement: element,
        createText: text => ({ type: '#text', text, children: [] }),
        createComment: text => ({ type: '#comment', text, children: [] }),
        setText: (node, text) => { node.text = text },
        setElementText: (node, text) => { node.text = text },
        patchProp: (node, key, old, value) => {
            node.props[key] = value
            if (key === 'open') log.push(`open=${value} body=${node.children.filter(c => c.type === 'input').length}`)
        },
        insert(node, parent, anchor) {
            node.parent = parent
            const index = anchor ? parent.children.indexOf(anchor) : -1
            if (index < 0) parent.children.push(node); else parent.children.splice(index, 0, node)
        },
        remove(node) { node.parent?.children.splice(node.parent.children.indexOf(node), 1); node.parent = null },
        parentNode: node => node.parent,
        nextSibling: node => node.parent?.children[node.parent.children.indexOf(node) + 1] ?? null,
    })
    const open = ref(false)
    let renders = 0
    const Overlay = {
        setup() {
            const { bodyMounted } = useDeferredBody(open, { queue })
            return () => {
                renders++
                return h('wa-dialog', { open: open.value }, bodyMounted.value ? [h('input')] : [])
            }
        },
    }
    const root = element('root')
    const app = renderer.createApp(Overlay)
    app.mount(root)
    t.after(() => app.unmount())
    const host = root.children[0]
    return { env, log, open, host, renders: () => renders }
}

test('opening before idle renders the body in the same patch as the open binding', async (t) => {
    const f = renderFixture(t)
    assert.equal(f.host.children.length, 0, 'closed and not idle yet: no body')
    const before = f.renders()
    f.open.value = true
    await nextTick()
    assert.equal(f.renders() - before, 1, 'one render: no empty intermediate frame')
    assert.equal(f.log.at(-1), 'open=true body=1', 'the body is in the host when open is set')
})

test('an idle-mounted body is rendered while closed, and is kept on close', async (t) => {
    const f = renderFixture(t)
    f.env.idle()
    await nextTick()
    assert.equal(f.host.children.length, 1)
    assert.equal(f.host.props.open, false)
    f.open.value = true
    await nextTick()
    f.open.value = false
    await nextTick()
    assert.equal(f.host.children.length, 1)
})
