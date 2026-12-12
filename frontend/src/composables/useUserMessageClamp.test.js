import test from 'node:test'
import assert from 'node:assert/strict'
import { ref, shallowRef } from 'vue'
import { SYNTHETIC_ITEM } from '../constants.js'
import { useUserMessageClamp } from './useUserMessageClamp.js'

const userItem = { kind: 'user_message' }

function setup(readingRow, getPlacementViewport = () => null, stage = null) {
    const height = ref(400)
    const writes = []
    let scrollTop = 1040
    let userRevision = 0
    const container = {
        clientTop: 0, clientHeight: 400,
        contains: () => true,
        closest: selector => (selector === '.chat-stage' ? stage : null),
        getBoundingClientRect: () => ({ top: 80 }),
    }
    const scroller = {
        $el: container,
        get observedClientHeight() { return height.value },
        getScrollState: () => ({ scrollTop, scrollHeight: 3000, clientHeight: 400 }),
        getScrollRevision: () => userRevision,
        holdScrollPosition() {},
        setScrollTop(top) { writes.push(top); scrollTop = top },
    }
    const clamp = useUserMessageClamp({
        scrollerRef: shallowRef(scroller), sendAnchor: { getPlacementViewport, releasePlacement() {}, writeKeepingApplied: write => write() },
        onItemResized() {}, readingRow,
    })
    const payload = {
        bubble: {
            closest: () => null,
            getBoundingClientRect: () => ({ bottom: 80 + (clamp.isExpanded(7) ? 1600 : 1200) - scrollTop }),
        },
        body: { getBoundingClientRect: () => ({ top: 1080 - scrollTop }) },
        getRetainedRange: () => ({ end: 175, lineTop: 150 }),
    }
    return {
        clamp, height, payload, writes,
        move: top => { scrollTop = top; userRevision++ },
    }
}

test('the viewport budget applies to all user history, and follows list resizes', () => {
    const { clamp, height } = setup()
    assert.equal(clamp.budgetFor({ ...userItem, lineNum: 7 }), 200)
    assert.equal(clamp.budgetFor({ ...userItem, lineNum: 100 }), 200)
    assert.equal(clamp.budgetFor({ kind: 'assistant_message' }), null)
    assert.equal(clamp.budgetFor({ ...userItem, syntheticKind: SYNTHETIC_ITEM.FAILED_USER_MESSAGE.kind }), null)
    height.value = 240
    assert.equal(clamp.budgetFor(userItem), 120)
    height.value = 0
    assert.equal(clamp.budgetFor(userItem), 120)
})

test('a keyboard resize keeps text at the reading offset in a collapsed message', () => {
    const readingRow = ref({ key: 7, clientHeight: 400 })
    const { clamp, height } = setup(readingRow)
    height.value = 100
    assert.equal(clamp.budgetFor({ ...userItem, lineNum: 7 }), 200)
    assert.equal(clamp.budgetFor({ ...userItem, lineNum: 8 }), 50)
    readingRow.value = null
    assert.equal(clamp.budgetFor({ ...userItem, lineNum: 7 }), 50)
})

test('without a send anchor, the activity dock does not change the budget', () => {
    const stage = { clientHeight: 446 }
    const { clamp, height } = setup(undefined, () => null, stage)
    assert.equal(clamp.budgetFor(userItem), 223)
    height.value = 446 // The dock disappears.
    assert.equal(clamp.budgetFor(userItem), 223)
    height.value = 400 // The dock comes back.
    assert.equal(clamp.budgetFor(userItem), 223)
    stage.clientHeight = 300 // The keyboard opens.
    height.value = 254
    assert.equal(clamp.budgetFor(userItem), 150)
})

test('activity disappearing cannot reveal extra lines above the first streamed text', () => {
    const placement = ref({ height: 400 })
    const { clamp, height } = setup(undefined, () => placement.value)
    assert.equal(clamp.budgetFor(userItem), 200)
    height.value = 480
    assert.equal(clamp.budgetFor(userItem), 200)
    placement.value = { height: 720 } // The keyboard closes.
    height.value = 720
    assert.equal(clamp.budgetFor(userItem), 360)
})

test('expansion is local to the row and follows an optimistic replacement', async () => {
    const { clamp, payload, writes } = setup()
    await clamp.toggle(7, payload)
    assert.equal(clamp.isExpanded(7), true)
    assert.equal(clamp.isExpanded(8), false)
    assert.deepEqual(writes, [])
    clamp.follow(7, 17)
    assert.equal(clamp.isExpanded(7), false)
    assert.equal(clamp.isExpanded(17), true)
    clamp.expandForSearch(8)
    assert.equal(clamp.isExpanded(8), true)
    clamp.follow(17, null)
    assert.equal(clamp.isExpanded(17), false)
})

test('closing from the removed passage falls back to the last retained line', async () => {
    const { clamp, payload, move, writes } = setup()
    await clamp.toggle(7, payload)
    move(1300)
    await clamp.toggle(7, payload)
    assert.deepEqual(writes, [1150])
    assert.equal(clamp.isExpanded(7), false)
})

test('a gesture during the toggle owns the scroll position', async () => {
    const { clamp, payload, move, writes } = setup()
    const pending = clamp.toggle(7, payload)
    move(1100)
    await pending
    assert.equal(clamp.isExpanded(7), true)
    assert.deepEqual(writes, [])
})
