import assert from 'node:assert/strict'
import test from 'node:test'
import { effectScope, nextTick, reactive, ref, shallowRef, toRaw, watch } from 'vue'
import { useAssistantTextFollow } from './useAssistantTextFollow.js'
import { SYNTHETIC_ITEM } from '../constants.js'
import { setParsedContent } from '../utils/parsedContent.js'
import { markMessageBlocks, visualTurnIndex } from '../utils/chatBlocks.js'

const user = { lineNum: 1, kind: 'user_message' }
const text = lineNum => ({ lineNum, kind: 'assistant_message' })
const tool = { lineNum: 3, kind: 'tool_use' }

async function flush() {
    await nextTick()
    await nextTick()
    await nextTick()
}

function fixture(t, { ephemeral = ref(false) } = {}) {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const anchor = ref({ seq: 1, rowLineNum: 1, requestId: 'send' })
    const active = ref(true), enabled = ref(true), ready = ref(true), sessionId = ref('s')
    const rows = shallowRef([user]), sourceRows = shallowRef([user])
    t.after(watch(rows, value => {
        const items = toRaw(value)
        visualTurnIndex.set(items, markMessageBlocks(items))
    }, { immediate: true, flush: 'sync' }))
    const state = { scrollTop: 500, clientHeight: 400, scrollHeight: 3000 }
    const activityHeight = ref(0)
    const writes = [], saved = new Map()
    let time = 0, explicit = 0, input = 0
    const scroller = {
        get viewportHeight() { return 400 - activityHeight.value },
        positions: [{ key: 1, top: 500, height: 100 }, { key: 2, top: 700, height: 100 },
            { key: 4, top: 1400, height: 100 }],
        getScrollState: () => state,
        getScrollRevision: () => explicit + input,
        getUserScrollRevision: () => input,
        setScrollTop(top) { state.scrollTop = top; explicit++; writes.push(top) },
        $el: {
            clientTop: 0, getBoundingClientRect: () => ({ top: 40 }),
            querySelector(selector) {
                const key = Number(selector.match(/"(-?\d+)"/)[1])
                const row = scroller.positions.find(pos => pos.key === key)
                if (!row) return null
                const top = 40 + row.top - state.scrollTop
                return {
                    querySelector(selector) {
                        if (selector !== ':scope > .message-timestamp' || !row.timestampHeight) return null
                        return { getBoundingClientRect: () => ({ bottom: top + row.height + row.timestampHeight }) }
                    },
                    querySelectorAll: () => [],
                    getBoundingClientRect: () => ({ top, bottom: top + row.height }),
                }
            },
        },
    }
    const storage = { getItem: key => saved.get(key), setItem: (key, value) => saved.set(key, value), removeItem: key => saved.delete(key) }
    let scope, follow
    function mount() {
        scope = effectScope()
        follow = scope.run(() => useAssistantTextFollow({ anchor, active, enabled, rows, sessionId, sourceRows, ephemeral,
            scrollerRef: shallowRef(scroller), anchorIsReady: () => true, viewReady: () => ready.value,
            getActivityHeight: () => activityHeight.value,
            now: () => time, storage, eventTarget: null }))
    }
    mount()
    t.after(() => scope.stop())
    async function elapse(ms) { time += ms; t.mock.timers.tick(ms); await flush() }
    async function wheel(top, passive = false) {
        const deltaY = top - state.scrollTop
        if (passive) state.scrollTop = top
        input++
        follow.onGesture({ type: 'wheel', deltaY })
        state.scrollTop = top
        follow.onScroll()
        await flush()
    }
    async function grow(key, height) {
        scroller.positions.find(p => p.key === key).height = height
        follow.onLayout()
        await flush()
    }
    async function remount() { scope.stop(); anchor.value = null; mount(); await flush() }
    async function resizeActivity(height) {
        activityHeight.value = height
        state.clientHeight = scroller.viewportHeight
        await flush()
    }
    return { anchor, rows, sourceRows, state, active, enabled, ready, sessionId, writes, scroller, saved,
        grow, elapse, wheel, remount, resizeActivity, get follow() { return follow } }
}

test('activity growth reveals only the overflow; shrinking and removal keep the position', async t => {
    const v = fixture(t)
    v.scroller.positions[1].height = 200
    v.rows.value = [user, text(2)]
    await flush()
    await v.resizeActivity(24)
    await v.resizeActivity(48)
    await v.resizeActivity(24)
    await v.resizeActivity(0)
    assert.deepEqual(v.writes, [524, 548])
    v.rows.value = [user, text(2), tool, text(4)]
    await flush()
    assert.deepEqual(v.writes, [524, 548, 1100])
})

test('a further activity line that would hide the first text line leaves the block still', async t => {
    const v = fixture(t)
    v.scroller.positions[1].height = 340
    v.rows.value = [user, text(2)]
    await v.resizeActivity(24)
    await v.resizeActivity(48)
    await v.resizeActivity(72)
    v.follow.onLayout()
    await flush()
    assert.deepEqual(v.writes, [664, 688])
    // Text growth itself still follows to the first line and stops there.
    await v.grow(2, 400)
    await v.grow(2, 450)
    assert.deepEqual(v.writes, [664, 688, 700])
})

test('a timestamp that fits only after the activity shrinks does not move the block', async t => {
    const v = fixture(t)
    Object.assign(v.scroller.positions[1], { height: 325, timestampHeight: 50 })
    v.rows.value = [user, text(2)]
    await v.resizeActivity(50)
    assert.deepEqual(v.writes, [675])
    await v.resizeActivity(25)
    v.follow.onLayout()
    await flush()
    assert.deepEqual(v.writes, [675])
})

test('activity growth respects manual reading and the history boundary', async t => {
    const v = fixture(t)
    v.rows.value = [user, text(2)]
    await flush()
    await v.wheel(490)
    await v.resizeActivity(150)
    assert.deepEqual(v.writes, [])
    await v.elapse(20_000)
    assert.deepEqual(v.writes, [550])
    await v.wheel(40)
    await v.resizeActivity(180)
    await v.elapse(20_000)
    assert.deepEqual(v.writes, [550])
})

test('follows growing text by the overflow, stops at its start and follows the next block', async t => {
    const v = fixture(t)
    v.rows.value = [user, text(2)]
    await flush()
    assert.deepEqual(v.writes, [])
    await v.grow(2, 220)
    await v.grow(2, 240)
    await v.grow(2, 520)
    await v.grow(2, 620)
    assert.deepEqual(v.writes, [520, 540, 700])
    v.rows.value = [user, text(2), tool]
    await flush()
    assert.equal(v.state.scrollTop, 700)
    v.rows.value = [...v.rows.value, text(4)]
    await flush()
    assert.deepEqual(v.writes, [520, 540, 700, 1100])
})

test('reveals the timestamp that appears when a short stream becomes a confirmed row', async t => {
    const v = fixture(t)
    const live = { ...text(-1000), syntheticKind: SYNTHETIC_ITEM.STREAMING_BLOCK.kind }
    setParsedContent(live, { message: { content: [{ type: 'text', text: 'Short reply' }] } })
    v.scroller.positions.push({ key: live.lineNum, top: 700, height: 190 })
    v.rows.value = [user, live]
    await flush()
    assert.deepEqual(v.writes, [])

    Object.assign(v.scroller.positions[1], { height: 190, timestampHeight: 25 })
    v.follow.onRowsRetired([{ streamingLineNum: live.lineNum, realLineNum: 2 }])
    v.rows.value = [user, text(2)]
    await flush()
    assert.deepEqual(v.writes, [515])
})

test('uses the text alone when including the timestamp would exceed the viewport', async t => {
    const v = fixture(t)
    Object.assign(v.scroller.positions[1], { height: 390, timestampHeight: 25 })
    v.rows.value = [user, text(2)]
    await flush()
    assert.deepEqual(v.writes, [690])
})

test('confirmation includes the bottom padding even when the stream keeps the same height', async t => {
    const v = fixture(t)
    const live = { ...text(-1000), syntheticKind: SYNTHETIC_ITEM.STREAMING_BLOCK.kind }
    setParsedContent(live, { message: { content: [{ type: 'text', text: 'Reply' }] } })
    v.scroller.positions = [v.scroller.positions[0], { key: live.lineNum, top: 700, height: 220 }]
    v.scroller.totalHeight = v.scroller.scrollableHeight = 920
    v.state.scrollHeight = 961
    v.rows.value = [user, live]
    await flush()
    assert.deepEqual(v.writes, [520])

    v.follow.onRowsRetired([{ streamingLineNum: live.lineNum, realLineNum: 2 }])
    v.scroller.positions[1].key = 2
    v.rows.value = [user, text(2)]
    await flush()
    assert.deepEqual(v.writes, [520, 561])
})

test('a confirmed reply stays in place when the activity below it disappears at the end of the chat', async t => {
    const v = fixture(t)
    v.scroller.positions.pop()
    Object.assign(v.scroller.positions[1], { height: 190, timestampHeight: 25 })
    v.scroller.totalHeight = v.scroller.scrollableHeight = 915
    v.state.scrollHeight = 956
    await v.resizeActivity(32)
    v.rows.value = [user, text(2)]
    await flush()
    // Both text and timestamp fit here while the activity is visible. This
    // is also the real scroll limit once the scrollport regains those 32px.
    assert.deepEqual(v.writes, [556])
    await v.resizeActivity(0)
    v.follow.onLayout()
    await flush()
    assert.deepEqual(v.writes, [556])
    assert.equal(v.state.scrollTop + v.state.clientHeight, v.state.scrollHeight)
})

test('bottom padding cannot displace the first line or consume the send anchor tail', async t => {
    const v = fixture(t)
    v.scroller.positions.pop()
    Object.assign(v.scroller.positions[1], { height: 350, timestampHeight: 25 })
    v.scroller.totalHeight = v.scroller.scrollableHeight = 1075
    v.state.scrollHeight = 1116
    v.rows.value = [user, text(2)]
    await flush()
    assert.deepEqual(v.writes, [675])

    v.scroller.positions[1].height = 200
    v.scroller.totalHeight = 925
    v.scroller.scrollableHeight = 1050
    v.state.scrollHeight = 1091
    v.follow.onLayout()
    await flush()
    assert.deepEqual(v.writes, [675])
})

test('manual scrolling postpones the latest block for 20 seconds after the last movement', async t => {
    const v = fixture(t)
    await v.wheel(650, true)
    v.rows.value = [user, text(2)]
    await v.grow(2, 370)
    await v.elapse(15_000)
    await v.wheel(610)
    v.rows.value = [user, text(2), tool, text(4)]
    await v.elapse(19_999)
    assert.deepEqual(v.writes, [])
    await v.elapse(1)
    assert.deepEqual(v.writes, [1100])
    // Programmatic scrolling does not restart the delay.
    v.follow.onScroll()
    await v.grow(4, 125)
    assert.deepEqual(v.writes, [1100, 1125])
})

test('a gesture without movement never postpones text', async t => {
    const v = fixture(t)
    v.follow.onGesture({ type: 'wheel', deltaY: 3 })
    v.rows.value = [user, tool, text(4)]
    await flush()
    assert.deepEqual(v.writes, [1100])
})

test('protects older history until the reader returns to the current send', async t => {
    const v = fixture(t)
    await v.wheel(90)
    v.rows.value = [user, tool, text(4)]
    await v.elapse(25_000)
    assert.deepEqual(v.writes, [])
    await v.wheel(630)
    await v.elapse(20_000)
    assert.deepEqual(v.writes, [1100])
})

test('a manual scroll alone never replays text that was already shown', async t => {
    const v = fixture(t)
    v.rows.value = [user, tool, text(4)]
    await flush()
    await v.wheel(600)
    await v.elapse(22_000)
    assert.deepEqual(v.writes, [1100])
})

test('switching chats catches up only the returning chat and preserves the reading delay', async t => {
    const v = fixture(t)
    await v.wheel(650)
    v.active.value = false
    await flush()
    v.rows.value = [user, tool, text(4)]
    await v.elapse(12_000)
    v.active.value = true
    await v.elapse(7999)
    assert.deepEqual(v.writes, [])
    await v.elapse(1)
    assert.deepEqual(v.writes, [1100])
})

test('an evicted chat catches up after default placement below a long block', async t => {
    const v = fixture(t)
    v.active.value = false
    await flush()
    await v.remount()
    v.state.scrollTop = 2600
    v.scroller.positions[2].height = 1600
    v.rows.value = [user, tool, text(4)]
    v.active.value = true
    await flush()
    assert.deepEqual(v.writes, [1400])
})

test('restores a manual history position on remount before deciding what to show', async t => {
    const v = fixture(t)
    v.scroller.positions.unshift({ key: 0, top: 0, height: 500 })
    v.scroller.getScrollAnchor = () => ({ key: 0, index: 0, offset: 75 })
    v.scroller.scrollToKey = async (_key, { isCurrent }) => isCurrent()
    v.scroller.scrollToAnchor = ({ offset }) => { v.state.scrollTop = offset }
    await v.wheel(75)
    v.ready.value = false
    await v.remount()
    v.state.scrollTop = 2400
    v.rows.value = [user, text(4)]
    await v.elapse(25_000)
    v.ready.value = true
    await flush()
    assert.equal(v.state.scrollTop, 75)
    assert.deepEqual(v.writes, [])
})

test('a newer user message or disabling the experiment cancels pending work', async t => {
    const v = fixture(t)
    await v.wheel(630)
    const otherTool = { kind: 'content_items', get content() { assert.fail('inspected a different turn') } }
    v.rows.value = [user, tool, text(4), { ...user, lineNum: 5 }, otherTool, text(7)]
    await v.elapse(20_000)
    assert.deepEqual(v.writes, [])
    assert.equal(v.saved.size, 0)
    v.anchor.value = { seq: 2, rowLineNum: 1, requestId: 'new-send' }
    v.rows.value = [user]
    await flush()
    v.enabled.value = false
    v.rows.value = [user, text(4)]
    await flush()
    assert.deepEqual(v.writes, [])
    assert.equal(v.saved.size, 0)
})

test('the follow skips rows before the final tool boundary', async t => {
    const v = fixture(t)
    let reads = 0
    const earlier = {
        get kind() { reads++; return 'content_items' },
        get content() { assert.fail('classified a row from an earlier text block') },
    }
    v.rows.value = [user, text(2), earlier, tool, text(4)]
    reads = 0 // The store has published the rows.
    await flush()
    assert.deepEqual(v.writes, [1100])
    assert.equal(reads, 0)
})

test('draft promotion and background confirmation preserve the send across eviction', async t => {
    const v = fixture(t)
    v.anchor.value = { seq: 2, rowLineNum: -100, requestId: 'pending' }
    v.rows.value = []
    v.active.value = false
    await flush()
    v.sessionId.value = 'promoted'
    v.sourceRows.value = [{ kind: 'user_message', line_num: 1 }]
    v.anchor.value.rowLineNum = 1
    await flush()
    await v.remount()
    v.rows.value = [user, text(4)]
    v.active.value = true
    await flush()
    assert.deepEqual(v.writes, [1100])
})

test('virtual row compensation cannot leave the new line below the viewport', async t => {
    const v = fixture(t)
    v.rows.value = [user, tool, text(4)]
    await flush()
    assert.equal(v.state.scrollTop, 1100)
    v.state.scrollTop -= 32
    v.follow.onScroll()
    await flush()
    assert.equal(v.state.scrollTop, 1100)
})

test('retiring a pinned stream preserves the cap and lets the next stream reuse its key', async t => {
    const v = fixture(t)
    function live(id) {
        const row = { ...text(-1000), syntheticKind: SYNTHETIC_ITEM.STREAMING_BLOCK.kind, publicationIdentity: { messageId: id } }
        setParsedContent(row, { message: { content: [{ type: 'text', text: id }] } })
        return row
    }
    const position = { key: -1000, top: 700, height: 900 }
    v.scroller.positions.push(position)
    v.rows.value = [user, live('one')]
    await flush()
    assert.equal(v.state.scrollTop, 700)
    v.follow.onRowsRetired([{ streamingLineNum: -1000, realLineNum: 2 }])
    v.scroller.positions[1].height = 900
    v.rows.value = [user, text(2)]
    await flush()
    await v.wheel(630)
    await v.elapse(20_000)
    assert.equal(v.state.scrollTop, 630)
    position.top = 1650
    position.height = 100
    v.rows.value = [user, text(2), tool, live('two')]
    await flush()
    assert.equal(v.state.scrollTop, 1350)
})

test('a one-shot chat follows its result after its permanent prompt, including on return', async t => {
    const ephemeral = ref(false)
    const v = fixture(t, { ephemeral })
    const prompt = SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum
    v.anchor.value = { seq: 2, requestId: 'one-shot', rowLineNum: prompt }
    ephemeral.value = true
    v.rows.value = [{ ...user, lineNum: prompt }]
    v.scroller.positions[0].key = prompt
    await flush()
    v.active.value = false
    await flush()
    await v.remount()
    v.rows.value = [...v.rows.value, { ...text(4), syntheticKind: SYNTHETIC_ITEM.EPHEMERAL_RESULT.kind }]
    v.active.value = true
    await flush()
    assert.deepEqual(v.writes, [1100])
})

test('a send in B leaves the pending reading delay in A intact', async t => {
    const v = fixture(t)
    await v.wheel(650)
    v.sessionId.value = 'b'
    v.anchor.value = { seq: 2, requestId: 'send-b', rowLineNum: 5 }
    v.rows.value = [{ ...user, lineNum: 5 }, text(6)]
    v.scroller.positions.push({ key: 5, top: 500, height: 100 }, { key: 6, top: 1200, height: 100 })
    await flush()
    assert.deepEqual(v.writes, [900])
    v.sessionId.value = 's'
    v.anchor.value = null
    v.rows.value = [user, text(4)]
    await flush()
    await v.elapse(19_999)
    assert.deepEqual(v.writes, [900])
    await v.elapse(1)
    assert.deepEqual(v.writes, [900, 1100])
})

test('an offscreen empty stream waits for its first text without needing a row resize', async t => {
    const v = fixture(t)
    v.scroller.$el.querySelector = () => null
    const row = { ...text(-1000), syntheticKind: SYNTHETIC_ITEM.STREAMING_BLOCK.kind, streamBlockType: 'text' }
    v.rows.value = reactive([user, tool, row])
    const publish = text => setParsedContent(v.rows.value.at(-1), { message: { content: [{ type: 'text', text }] } })
    publish('')
    v.scroller.positions.push({ key: -1000, top: 1800, height: 24 })
    await flush()
    assert.deepEqual(v.writes, [])
    publish('Here is the result.')
    await flush()
    assert.deepEqual(v.writes, [1424])
})

test('opening a tool above unchanged text preserves the reading position', async t => {
    const v = fixture(t)
    v.rows.value = [user, tool, text(4)]
    await flush()
    v.scroller.positions[2].top += 300
    v.follow.onLayout()
    await flush()
    assert.deepEqual(v.writes, [1100])
    await v.grow(4, 125)
    assert.deepEqual(v.writes, [1100, 1425])
})

test('a pinned first line keeps its chat inset when the confirmed row settles higher', async t => {
    const v = fixture(t)
    v.scroller.$el.ownerDocument = { defaultView: { getComputedStyle: () => ({ scrollPaddingTop: '8px' }) } }
    v.scroller.positions.push({ key: -1000, top: 700, height: 900 })
    v.scroller.positions[1].top = 676
    v.scroller.positions[1].height = 900
    v.rows.value = [user, text(-1000)]
    await flush()
    assert.equal(v.state.scrollTop, 692)
    v.follow.onRowsRetired([{ streamingLineNum: -1000, realLineNum: 2 }])
    v.rows.value = [user, text(2)]
    await flush()
    assert.equal(v.state.scrollTop, 668)
    await v.wheel(750)
    await v.grow(2, 1050)
    await v.elapse(20_000)
    assert.equal(v.state.scrollTop, 750, 'a reader who moved into the block keeps their position')
})
