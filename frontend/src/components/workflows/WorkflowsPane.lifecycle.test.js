// The pane's actual <script setup>, compiled and run with its browser and store
// dependencies replaced at their boundaries: a stop or a resume of the owner
// session reads the runs again (the read marks a dead synthetic run interrupted).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { parse, compileScript } from '@vue/compiler-sfc'

import { workflowLifecycleKey, workflowLifecycleMoved } from '../../utils/workflowLifecycle.js'

const source = readFileSync(new URL('./WorkflowsPane.vue', import.meta.url), 'utf8')
const { descriptor } = parse(source, { filename: 'WorkflowsPane.vue' })
const script = compileScript(descriptor, { id: 'data-v-workflows-pane' })

function mount() {
    const store = reactive({ sessions: {
        s1: { id: 's1', last_started_at: '2026-12-02T10:00:00Z', last_stopped_at: null },
        s2: { id: 's2', last_started_at: '2026-12-02T09:00:00Z', last_stopped_at: null },
    } })
    const props = reactive({ sessionId: 's1', projectId: 'p', focusRunId: null, active: true })
    const reads = []
    const timers = new Map()
    let nextTimer = 1
    const hooks = { mounted: [] }
    const bindings = Object.fromEntries(Object.keys(script.bindings).map(name => [name, {}]))
    Object.assign(bindings, {
        ref, computed, watch, workflowLifecycleKey, workflowLifecycleMoved,
        onMounted: fn => hooks.mounted.push(fn), onBeforeUnmount() {},
        useWorkflowRunsStore: () => ({ setRuns() {}, setActive() {}, clear() {} }),
        useDataStore: () => ({ getSession: id => store.sessions[id] }),
        generateTemplates() {}, sha256Hex() {}, extractMeta: () => ({}),
        fetch: async url => { reads.push(url); return { ok: true, json: async () => [] } },
        AbortController: class { abort() {} },
        setTimeout: (fn, ms) => { timers.set(nextTimer, { fn, ms }); return nextTimer++ },
        clearTimeout: id => timers.delete(id),
        window: { addEventListener() {}, removeEventListener() {} },
        console,
    })
    const executable = script.content.replace(/^import .*$/gm, '').replace('export default', 'const component =')
    runInNewContext(`${executable}; component.setup(props, { expose() {}, emit() {} })`, { ...bindings, props })
    return {
        store, props, reads, timers, hooks,
        async settle() { for (let i = 0; i < 5; i++) await nextTick() },
        async fire() {
            const due = [...timers.values()]
            timers.clear()
            assert.deepEqual(due.map(timer => timer.ms), due.length ? [400] : [])
            for (const timer of due) timer.fn()
            for (let i = 0; i < 5; i++) await nextTick()
        },
    }
}

async function mounted() {
    const pane = mount()
    for (const hook of pane.hooks.mounted) hook()
    await pane.settle()
    pane.reads.length = 0
    return pane
}

test('a stop of the owner session reads the runs again after the debounce', async () => {
    const pane = await mounted()
    pane.store.sessions.s1.last_stopped_at = '2026-12-02T10:05:00Z'
    await pane.settle()
    assert.equal(pane.reads.length, 0, 'debounced, not read at once')
    await pane.fire()
    assert.deepEqual(pane.reads, ['/api/projects/p/sessions/s1/workflows/'])
})

test('a resume of the owner session reads the runs again', async () => {
    const pane = await mounted()
    pane.store.sessions.s1.last_started_at = '2026-12-02T10:09:00Z'
    await pane.settle()
    await pane.fire()
    assert.deepEqual(pane.reads, ['/api/projects/p/sessions/s1/workflows/'])
})

test('another session or another field of the owner reads nothing', async () => {
    const pane = await mounted()
    pane.store.sessions.s2.last_stopped_at = '2026-12-02T10:05:00Z'
    pane.store.sessions.s1.title = 'renamed'
    await pane.settle()
    await pane.fire()
    assert.deepEqual(pane.reads, [])
})
