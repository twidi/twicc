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

function setup(t, initialRows = [user, { lineNum: 2, kind: 'tool_use' }, finalText], sourceRows) {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const anchor = ref({ seq: 1, rowLineNum: user.lineNum })
    const active = ref(true)
    const enabled = ref(true)
    const sessionId = ref('s')
    const rows = shallowRef(initialRows)
    let scope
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
        positions: [{ key: 1, top: 500, height: 200 }, { key: 3, top: 1300, height: 300 }],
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
    const saved = new Map()
    const storage = {
        getItem: key => saved.get(key) ?? null,
        setItem: (key, value) => saved.set(key, value),
        removeItem: key => saved.delete(key),
    }
    const mount = () => {
        scope = effectScope()
        return scope.run(() => useTurnEndReveal({
            anchor, sessionId, active, enabled, rows, sourceRows, scrollerRef: shallowRef(scroller),
            anchorIsReady: () => !!anchor.value, fetchEndings: async () => {
                if (events instanceof Error) throw events
                return events
            },
            eventTarget, now: () => time, storage,
        }))
    }
    let controller = mount()
    async function remount() {
        scope.stop()
        anchor.value = null
        controller = mount()
        await flush()
    }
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
    return { anchor, active, enabled, sessionId, rows, state, scroller, get controller() { return controller },
        remount, elapse, updateTimeline, wheel, jumps, writes, setEvents: next => { events = next } }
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

test('protects history while the sent message stays below the viewport', async t => {
    const view = setup(t)
    await view.wheel(99)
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

test('a session keeps its remaining reading delay when the reader switches chats', async t => {
    const view = setup(t)
    await view.wheel(650)
    await view.updateTimeline([ending])
    view.active.value = false
    await flush()
    await view.elapse(20_000)
    assert.deepEqual(view.jumps, [])
    view.active.value = true
    await flush()
    await view.elapse(9_999)
    assert.deepEqual(view.jumps, [])
    await view.elapse(1)
    assert.deepEqual(view.writes, [1200])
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

test('a reader who returns from history to the tools is eligible again', async t => {
    const view = setup(t)
    await view.wheel(99)
    await view.wheel(700)
    await view.elapse(120_000)
    await view.updateTimeline([ending])
    assert.deepEqual(view.writes, [1200])
})

test('resumes the local turn after the chat remounts while the reader is in the tools', async t => {
    const view = setup(t)
    await view.wheel(680)
    await view.elapse(120_000)
    await view.remount()
    // History can be metadata-only after a reload.
    view.rows.value = [{ lineNum: 1, kind: 'user_message' }, finalText]
    await view.updateTimeline([ending])
    assert.deepEqual(view.writes, [1200])

    await view.remount()
    await view.updateTimeline([ending])
    assert.deepEqual(view.jumps, [3], 'a completed reveal does not run twice')
})

test('a remount preserves the remaining reading delay', async t => {
    const view = setup(t)
    await view.wheel(680)
    await view.elapse(20_000)
    await view.remount()
    await view.updateTimeline([ending])
    await view.elapse(9_999)
    assert.deepEqual(view.jumps, [])
    await view.elapse(1)
    assert.deepEqual(view.writes, [1200])
})

test('a failed final Timeline request retries without another signal', async t => {
    const view = setup(t)
    await view.updateTimeline(new Error('offline'))
    view.setEvents([ending])
    await view.elapse(5000)
    assert.deepEqual(view.writes, [1200])
})

test('turn tracking resumes if the chat is visible again before the ending', async t => {
    const view = setup(t)
    await view.wheel(680)
    view.active.value = false
    await view.elapse(120_000)
    view.active.value = true
    await flush()
    await view.updateTimeline([ending])
    assert.deepEqual(view.writes, [1200])
})

test('promoting a draft preserves the reading delay under its new session ID', async t => {
    const view = setup(t)
    await view.wheel(680)
    view.sessionId.value = 'real'
    await flush()
    await view.updateTimeline([{ ...ending, session_id: 'real' }])
    assert.deepEqual(view.jumps, [])
    await view.elapse(TURN_END_READING_DELAY_MS)
    assert.deepEqual(view.writes, [1200])
})

test('turning the feature off drops the saved turn even while the chat is hidden', async t => {
    const view = setup(t)
    view.active.value = false
    await flush()
    view.enabled.value = false
    view.anchor.value = null
    await flush()
    view.enabled.value = true
    view.active.value = true
    await flush()
    await view.updateTimeline([ending])
    assert.deepEqual(view.jumps, [])
})

test('reopening a chat never jumps back to an old turn after a newer one started', async t => {
    const view = setup(t)
    await view.remount()
    await view.updateTimeline([ending, { id: 4, session_id: 's', kind: 'turn.started' }])
    assert.deepEqual(view.jumps, [])
})

test('source hydration wakes a pending reveal even when the visible rows did not change', async t => {
    const source = ref([user, { lineNum: 2 }, { lineNum: 3 }])
    const view = setup(t, undefined, source)
    await view.updateTimeline([ending])
    assert.deepEqual(view.jumps, [])
    source.value[2] = finalText
    await flush()
    assert.deepEqual(view.writes, [1200])
})

test('a send in B preserves the outstanding turn in A when one view changes sessions', async t => {
    const view = setup(t)
    view.sessionId.value = 'b'
    view.anchor.value = { seq: 2, requestId: 'send-b', rowLineNum: user.lineNum }
    await flush()
    await view.updateTimeline([ending])
    assert.deepEqual(view.writes, [], 'B ignores the ending from A')
    view.sessionId.value = 's'
    view.anchor.value = null
    await flush()
    assert.deepEqual(view.writes, [1200], 'A catches up when it reopens')
})

test('an evicted chat opens at the start of a long final answer after default bottom placement', async t => {
    const view = setup(t)
    view.active.value = false
    await flush()
    await view.remount()
    view.state.scrollHeight = 3400
    view.state.scrollTop = 3000
    await view.updateTimeline([ending])
    assert.deepEqual(view.writes, [])
    view.active.value = true
    await flush()
    assert.deepEqual(view.writes, [1300])
})

test('restores a tool reading position only after the remounted viewport has a height', async t => {
    const view = setup(t)
    const savedAnchor = { key: 1, index: 0, offset: 180 }
    view.scroller.getScrollAnchor = () => savedAnchor
    view.scroller.scrollToAnchor = anchor => {
        assert.deepEqual(anchor, savedAnchor)
        if (view.state.clientHeight) view.state.scrollTop = 500 + anchor.offset
    }
    await view.wheel(680)
    view.state.clientHeight = 0
    view.state.scrollTop = 0
    await view.remount()
    await view.updateTimeline([ending])
    view.state.clientHeight = 400
    await view.elapse(TURN_END_READING_DELAY_MS)
    view.controller.onLayout()
    await flush()
    assert.equal(view.state.scrollTop, 680)
    assert.deepEqual(view.writes, [1200])
})

test('returning to an evicted chat restores older history even after its turn ended', async t => {
    const view = setup(t)
    const history = { key: 'history', index: 0, offset: 75 }
    view.scroller.positions.unshift({ key: history.key, top: 0, height: 100 })
    view.scroller.getScrollAnchor = () => history
    view.scroller.scrollToAnchor = anchor => { view.state.scrollTop = anchor.offset }
    await view.wheel(history.offset)
    view.active.value = false
    await flush()
    await view.remount()
    await view.elapse(120_000)
    await view.updateTimeline([ending])
    // Estimated history rows initially bring the user message inside the viewport.
    // scrollToKey measures them before the controller decides whether to reveal.
    view.scroller.positions[1].top = 450
    const jump = view.scroller.scrollToKey
    view.scroller.scrollToKey = async (key, options) => {
        const reached = await jump(key, options)
        if (key === history.key) view.scroller.positions[1].top = 500
        return reached
    }
    view.state.scrollTop = 1200
    view.active.value = true
    await flush()
    assert.equal(view.state.scrollTop, history.offset)
    assert.deepEqual(view.jumps, [history.key])
})

test('identifies a send confirmed while the inactive chat defers its visual rows', async t => {
    const source = ref([])
    const view = setup(t, [], source)
    view.anchor.value = { seq: 2, requestId: 'sending', rowLineNum: -2000 }
    view.active.value = false
    await flush()
    source.value = [{ ...user, lineNum: undefined, line_num: 1 }, finalText]
    view.anchor.value.rowLineNum = 1
    await flush()
    await view.remount()
    await view.updateTimeline([ending])
    assert.deepEqual(view.jumps, [])
    view.rows.value = [{ lineNum: 1, kind: 'user_message' }, finalText]
    view.active.value = true
    await flush()
    assert.deepEqual(view.writes, [1200])
})
