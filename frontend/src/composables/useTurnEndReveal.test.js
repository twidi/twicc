import assert from 'node:assert/strict'
import test from 'node:test'
import { effectScope, nextTick, ref, shallowRef } from 'vue'
import { TURN_END_READING_DELAY_MS, useTurnEndReveal } from './useTurnEndReveal.js'
import { TIMELINE_CHANGED_EVENT } from '../utils/timeline/liveEvents.js'

const user = { lineNum: 1, kind: 'user_message', content: '{"uuid":"user"}' }
const finalText = { lineNum: 3, kind: 'assistant_message', content: '{"uuid":"answer"}' }
const ending = {
    id: 2, kind: 'turn.ended', session_id: 's', occurred_at: '2026-12-04T15:00:00Z',
    data: { message_refs: [
        { kind: 'claude_uuid', native_id: 'user' },
        { kind: 'claude_uuid', native_id: 'answer' },
    ] },
}

async function flush() {
    await nextTick()
    await nextTick()
    await nextTick()
}

function setup(t, initialRows = [user, { lineNum: 2, kind: 'tool_use' }, finalText]) {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const anchor = ref({ seq: 1, rowLineNum: user.lineNum })
    const active = ref(true)
    const rows = shallowRef(initialRows)
    const scope = effectScope()
    t.after(() => scope.stop())
    let time = 0
    let events = []
    let userRevision = 0
    const eventTarget = new EventTarget()
    const state = { scrollTop: 500, clientHeight: 400, scrollHeight: 1600 }
    const jumps = []
    const writes = []
    const scroller = {
        $el: { querySelector: () => null },
        positions: [{ key: 1, top: 500 }, { key: 3, top: 1300 }],
        getScrollState: () => state,
        getScrollRevision: () => userRevision,
        getUserScrollRevision: () => userRevision,
        async scrollToKey(key, { align, isCurrent }) {
            assert.equal(align, 'start')
            assert.equal(isCurrent(), true)
            jumps.push(key)
            return true
        },
        setScrollTop(top) { writes.push(top) },
    }
    const controller = scope.run(() => useTurnEndReveal({
        anchor, sessionId: ref('s'), active, rows, scrollerRef: shallowRef(scroller),
        anchorIsReady: () => true, fetchEndings: async () => events, eventTarget, now: () => time,
    }))
    async function elapse(ms) {
        time += ms
        t.mock.timers.tick(ms)
        await flush()
    }
    async function updateTimeline(next) {
        events = next
        eventTarget.dispatchEvent(new CustomEvent(TIMELINE_CHANGED_EVENT, { detail: { latestId: 2 } }))
        await flush()
    }
    async function wheel(top, { passive = false } = {}) {
        const deltaY = top - state.scrollTop
        if (passive) state.scrollTop = top
        userRevision++
        controller.onGesture({ type: 'wheel', deltaY })
        state.scrollTop = top
        controller.onScroll()
        await flush()
    }
    return { anchor, active, rows, state, scroller, controller, elapse, updateTimeline, wheel, jumps, writes }
}

test('reveals only the matching logical ending and waits for the transcript row', async t => {
    const view = setup(t, [user])
    await view.updateTimeline([{ ...ending, session_id: 'other' }])
    assert.deepEqual(view.jumps, [])
    await view.updateTimeline([ending])
    assert.deepEqual(view.jumps, [])
    view.rows.value = [user, finalText]
    await flush()
    assert.deepEqual(view.jumps, [3])
    assert.deepEqual(view.writes, [1200], 'clamp to the actual bottom')
})

test('waits 30 seconds from the latest manual scroll in either direction', async t => {
    const view = setup(t)
    await view.wheel(650)
    await view.updateTimeline([ending])
    await view.elapse(20_000)
    await view.wheel(430)
    await view.elapse(TURN_END_READING_DELAY_MS - 1)
    assert.deepEqual(view.jumps, [])
    await view.elapse(1)
    assert.deepEqual(view.jumps, [3])
})

test('a gesture without viewport movement does not start the delay', async t => {
    const view = setup(t)
    view.controller.onGesture({ type: 'wheel', deltaY: 100 })
    await view.updateTimeline([ending])
    assert.deepEqual(view.jumps, [3])
})

test('a passive wheel counts when the browser moves before delivering the gesture', async t => {
    const view = setup(t)
    await view.wheel(650, { passive: true })
    await view.updateTimeline([ending])
    assert.deepEqual(view.jumps, [])
    await view.elapse(TURN_END_READING_DELAY_MS)
    assert.deepEqual(view.jumps, [3])
})

test('cancels the turn as soon as the sent message moves below the viewport', async t => {
    const view = setup(t)
    await view.wheel(99)
    await view.wheel(430)
    await view.updateTimeline([ending])
    await view.elapse(TURN_END_READING_DELAY_MS)
    assert.deepEqual(view.jumps, [])
})

test('leaves the view in place after the reader reaches the final text', async t => {
    const view = setup(t)
    await view.updateTimeline([{
        ...ending, data: { message_refs: ending.data.message_refs.slice(1) },
    }])
    await view.wheel(1020)
    await view.updateTimeline([ending])
    await view.elapse(TURN_END_READING_DELAY_MS)
    assert.deepEqual(view.jumps, [])
})

test('still reveals a final block that moves below the viewport while the layout settles', async t => {
    const view = setup(t)
    view.scroller.positions[1].top = 880
    await view.updateTimeline([ending])
    assert.deepEqual(view.jumps, [])
    await view.elapse(50)

    view.scroller.positions[1].top = 1300
    view.controller.onLayout()
    await flush()
    assert.deepEqual(view.jumps, [3])
})

test('a later layout change does not reveal a final block that was already visible', async t => {
    const view = setup(t)
    view.scroller.positions[1].top = 880
    await view.updateTimeline([ending])
    await view.elapse(250)

    view.scroller.positions[1].top = 1300
    view.controller.onLayout()
    await flush()
    assert.deepEqual(view.jumps, [])
})

test('hiding the chat cancels a delayed reveal even if the chat reopens', async t => {
    const view = setup(t)
    await view.wheel(650)
    await view.updateTimeline([ending])
    view.active.value = false
    await flush()
    view.active.value = true
    await flush()
    await view.elapse(TURN_END_READING_DELAY_MS)
    assert.deepEqual(view.jumps, [])
})

test('the first settle cannot write after a new send replaces the anchor', async t => {
    const view = setup(t)
    let settle
    let isCurrent
    view.scroller.scrollToKey = (_key, options) => {
        isCurrent = options.isCurrent
        return new Promise(resolve => { settle = resolve })
    }
    await view.updateTimeline([ending])
    assert.equal(isCurrent(), true)
    view.anchor.value = { seq: 2, rowLineNum: -100 }
    assert.equal(isCurrent(), false)
    settle(true)
    await flush()
    assert.deepEqual(view.writes, [])
})
