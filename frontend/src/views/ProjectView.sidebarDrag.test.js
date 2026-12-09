import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { createPinia, setActivePinia } from 'pinia'
import { ref, watch } from 'vue'
import {
    cancelSessionLinkDrag, registerSessionLinkComposer, sessionLinkDrag,
    startSessionLinkDrag, useSessionLinkTarget,
} from '../composables/useSessionLinkDrag.js'

const source = readFileSync(new URL('./ProjectView.vue', import.meta.url), 'utf8')
const sidebarScript = source.slice(source.indexOf('function syncSidebarState()'), source.indexOf('async function handleRailToggle()'))
// A browser window: the drag schedules its auto-scroll on animation frames.
const win = Object.assign(new EventTarget(), { requestAnimationFrame: () => 1, cancelAnimationFrame() {} })
// The spring-loaded hover ring (utils/dragHoverIndicator.js) animates on global frames.
globalThis.requestAnimationFrame = () => 1
globalThis.cancelAnimationFrame = () => {}
const flush = () => new Promise(resolve => setImmediate(resolve))

function fixture(t, { composerId = 'chat', insert = async () => true, narrow = true, chatHit = true } = {}) {
    setActivePinia(createPinia())
    let open = narrow
    let closes = 0
    const checkbox = {
        get checked() { return open },
        set checked(value) { if (!value) closes++; open = value },
    }
    const checked = ref(open)
    let renderedOpen = open
    const stopRender = watch(checked, value => { renderedOpen = value }, { flush: 'post' })
    const rowsGrouped = []
    const linksInserted = []
    const bounds = { left: 48, right: 300, top: 0, bottom: 750 }
    const root = new EventTarget()
    const row = { getAttribute: () => 'destination' }
    root.contains = element => element === row
    const rowHit = { closest: selector => selector === '[data-sidebar-session-drop]' ? row : null }
    const composerHit = { closest: selector => selector === '[data-session-link-drop]'
        ? { getAttribute: () => composerId } : null }
    // The floating reopen button, left of the closed drawer's place.
    const reopenHit = { closest: selector => selector === '[data-session-drag-reopen]' ? {} : null }
    const unregister = composerId && registerSessionLinkComposer(composerId, {
        async insert(...args) { linksInserted.push(args); return insert() },
    })
    const doc = {
        getElementById: id => id === 'sidebar-toggle-state' ? checkbox : null,
        elementFromPoint: (x, y) => {
            if (renderedOpen) return x <= bounds.right && y >= 70 && y <= 110 ? rowHit : null
            if (x < bounds.left) return reopenHit
            return chatHit ? composerHit : null
        },
        body: { style: {}, classList: { add() {}, remove() {} }, appendChild() {} },
        createElement: () => ({ style: { setProperty() {} }, remove() {} }),
    }
    globalThis.window = win
    globalThis.document = doc
    const cleanup = []
    const { exitToChat, reopen, syncSidebarState } = runInNewContext(`${sidebarScript};
        if (typeof sidebarDrawerRef !== 'undefined') sidebarDrawerRef.value = drawer;
        ({ exitToChat: typeof exitSidebarDragToChat === 'function' ? exitSidebarDragToChat : undefined,
            reopen: typeof reopenSidebarDrag === 'function' ? reopenSidebarDrag : undefined, syncSidebarState })`, {
        ref, watch, useSessionLinkTarget, sessionLinkDrag,
        route: { params: { sessionId: composerId } },
        drawer: { getBoundingClientRect: () => bounds },
        document: doc, window: win, isMobile: () => narrow,
        isNarrowViewport: ref(narrow), sidebarOpen: ref(narrow), checked,
        onMounted: callback => callback(), onBeforeUnmount: callback => cleanup.push(callback),
    })
    t.after(() => {
        cancelSessionLinkDrag()
        unregister?.()
        stopRender()
        cleanup.forEach(callback => callback())
    })
    return {
        start({ grouping = true, x = 70, y = 50 } = {}) {
            startSessionLinkDrag({ id: 'source', markdown: '[source](/session/source)' }, {
                pointerId: 7, pointerType: 'mouse', x, y,
                sidebarDrop: grouping ? {
                    root, exitToChat, reopen, eligibility: () => 'eligible',
                    async move(...args) { rowsGrouped.push(args); return true },
                } : null,
            })
        },
        pointer(type, clientX, clientY) {
            win.dispatchEvent(Object.assign(new Event(type), { pointerId: 7, clientX, clientY }))
        },
        setDrawerState(value) { checkbox.checked = value; syncSidebarState() },
        isOpen: () => checked.value, isRenderedOpen: () => renderedOpen, closes: () => closes,
        rowsGrouped, linksInserted,
    }
}

test('a grouping drag keeps the narrow drawer open for a sidebar drop', async t => {
    const f = fixture(t)
    f.start()
    assert.equal(f.isOpen(), true)
    f.pointer('pointermove', 80, 90)
    assert.equal(sessionLinkDrag.overSidebarSessionId, 'destination')
    f.pointer('pointerup', 80, 90)
    await flush()
    assert.deepEqual(f.rowsGrouped, [['source', 'destination']])
    assert.equal(f.isOpen(), true)
})

test('moving out through the right edge closes the drawer once to expose the chat', async t => {
    const f = fixture(t)
    f.start({ x: 295 })
    f.pointer('pointermove', 301, 50)
    assert.equal(f.isOpen(), true, 'travel under 10 px cannot close the drawer')
    f.pointer('pointermove', 330, -10)
    assert.equal(f.isOpen(), true, 'leaving above the drawer does not request the chat')
    f.pointer('pointermove', 300, 50)
    assert.equal(f.isOpen(), true, 'the pointer must cross the right edge')
    f.pointer('pointermove', 330, 50)
    f.pointer('pointermove', 338, 50)
    assert.equal(f.isOpen(), false)
    assert.equal(f.closes(), 1)
    await flush()
    assert.equal(sessionLinkDrag.overSessionId, 'chat')
    f.pointer('pointerup', 338, 50)
    await flush()
    assert.equal(f.linksInserted.length, 1)
    assert.equal(f.isOpen(), false)
})

test('release can first cross the edge while the old backdrop still intercepts hit tests', async t => {
    const f = fixture(t)
    f.start()
    f.pointer('pointerup', 330, 50)
    assert.equal(f.isOpen(), false)
    assert.equal(f.isRenderedOpen(), true)
    f.pointer('pointerup', 335, 50)
    assert.deepEqual(f.linksInserted, [])
    await flush()
    assert.deepEqual(f.linksInserted, [['[source](/session/source)', { input: 'mouse' }]])
    assert.deepEqual(f.rowsGrouped, [])
    assert.equal(f.isOpen(), false)
})

test('a missing chat drop restores the drawer this gesture closed', async t => {
    const f = fixture(t, { chatHit: false })
    f.start()
    f.pointer('pointermove', 330, 50)
    assert.equal(f.isOpen(), false)
    f.pointer('pointerup', 330, 50)
    await flush()
    assert.equal(f.isOpen(), true)
    assert.deepEqual(f.linksInserted, [])
})

test('cancelling after a chat handoff restores the drawer this gesture closed', async t => {
    const f = fixture(t)
    f.start()
    f.pointer('pointermove', 330, 50)
    assert.equal(f.isOpen(), false)
    cancelSessionLinkDrag()
    await flush()
    assert.equal(f.isOpen(), true)
    assert.deepEqual(f.linksInserted, [])
})

test('an earlier drag result cannot reopen the drawer closed by a newer drag', async t => {
    let settle
    const f = fixture(t, { insert: () => new Promise(resolve => { settle = resolve }) })
    f.start()
    f.pointer('pointerup', 330, 50)
    await flush()
    assert.equal(f.linksInserted.length, 1)
    f.setDrawerState(true)
    f.start()
    f.pointer('pointermove', 330, 50)
    assert.equal(f.isOpen(), false)
    settle(false)
    await flush()
    assert.equal(f.isOpen(), false)
    cancelSessionLinkDrag()
    assert.equal(f.isOpen(), true)
})

test('a later manual drawer close is preserved when a handed-off drag is cancelled', async t => {
    const f = fixture(t)
    f.start()
    f.pointer('pointermove', 330, 50)
    assert.equal(f.isOpen(), false)
    f.setDrawerState(true)
    f.setDrawerState(false)
    cancelSessionLinkDrag()
    await flush()
    assert.equal(f.isOpen(), false)
})

test('a missing composer or the source composer leaves the drawer open beyond its edge', async t => {
    for (const composerId of [null, 'source']) {
        await t.test(String(composerId), async subtest => {
            const f = fixture(subtest, { composerId })
            f.start()
            f.pointer('pointermove', 330, 50)
            assert.equal(f.isOpen(), true)
            f.pointer('pointerup', 330, 50)
            await flush()
            assert.equal(f.isOpen(), true)
            assert.deepEqual(f.linksInserted, [])
        })
    }
})

test('a drag without the sidebar adapter closes the narrow drawer at the start', async t => {
    const f = fixture(t, { chatHit: false })
    f.start({ grouping: false })
    assert.equal(f.isOpen(), false)
    await flush()
    f.pointer('pointerup', 330, 50)
    await flush()
    assert.equal(f.isOpen(), true)
})

test('resting on the reopen button reopens the drawer this drag closed, then the edge closes it again', async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const f = fixture(t)
    f.start()
    f.pointer('pointermove', 330, 50)
    assert.equal(f.isOpen(), false)
    await flush()
    f.pointer('pointermove', 20, 50)
    t.mock.timers.tick(999)
    assert.equal(f.isOpen(), false)
    t.mock.timers.tick(1)
    assert.equal(f.isOpen(), true)
    assert.equal(f.closes(), 1)
    await flush()
    f.pointer('pointermove', 330, 50)
    assert.equal(f.isOpen(), false)
    assert.equal(f.closes(), 2)
    await flush()
    f.pointer('pointerup', 330, 50)
    await flush()
    assert.equal(f.linksInserted.length, 1)
    assert.equal(f.isOpen(), false, 'a link inserted after the second exit keeps the drawer closed')
})

test('the reopen button cannot reopen a drawer this drag did not close', async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const f = fixture(t)
    f.start()
    f.pointer('pointermove', 330, 50)
    await flush()
    f.setDrawerState(true)
    f.setDrawerState(false)
    f.pointer('pointermove', 20, 50)
    t.mock.timers.tick(1000)
    assert.equal(f.isOpen(), false, 'the user closed it by hand since')
})
