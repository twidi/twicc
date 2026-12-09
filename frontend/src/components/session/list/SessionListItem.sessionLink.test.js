import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { parse, compileScript } from '@vue/compiler-sfc'
import { createPinia, setActivePinia } from 'pinia'
import { useSessionSelectionStore } from '../../../stores/sessionSelection.js'
import * as placementUtils from '../../../utils/sidebarPlacement.js'
import { lockScroll } from '../../../utils/scrollLock.js'

// Same vm harness as SessionListItem.touch.test.js, with a real EventTarget as
// `window` so the row's pointer listeners can be driven.
const source = readFileSync(new URL('./SessionListItem.vue', import.meta.url), 'utf8')
const { descriptor } = parse(source, { filename: 'SessionListItem.vue' })
const compiled = compileScript(descriptor, { id: 'session-link-test' }).content
    .replace(/import[\s\S]*?from ['"][^'"]+['"]\s*;?/g, '')
    .replace('export default', 'const component =')

// Several fixtures can share one test: mock the timers once per test context.
const mockedTimers = new WeakSet()

function fixture(t, { target = 'open', props: extraProps = {} } = {}) {
    if (!mockedTimers.has(t)) {
        t.mock.timers.enable({ apis: ['setTimeout'] })
        mockedTimers.add(t)
    }
    setActivePinia(createPinia())
    const store = useSessionSelectionStore()
    const win = new EventTarget()
    const drags = []
    const events = []
    const dragState = { overSidebarSessionId: null }
    const targetRef = { value: target }
    const props = { session: { id: 'first', project_id: 'p', title: 'First' }, selectionEnabled: true, linkSource: true, ...extraProps }
    const context = {
        useI18n: () => ({}),
        computed: getter => ({ get value() { return getter() } }),
        watch() {}, inject: () => null, onBeforeUnmount() {},
        ref: value => ({ value }),
        useRoute: () => ({ params: { sessionId: target }, query: {} }),
        useRouter: () => ({ resolve: () => ({ href: '/session' }) }),
        useDataStore: () => ({}), useSettingsStore: () => ({}), useCodeCommentsStore: () => ({}),
        useSessionSelectionStore: () => store,
        useDragHover: () => ({ cancel() {} }),
        useSessionLinkTarget: () => ({ targetSessionId: targetRef }),
        sessionLinkDrag: dragState,
        lockScroll,
        isSidebarGroupingSession: placementUtils.isSidebarGroupingSession,
        isSessionLinkDragActive: () => false,
        startSessionLinkDrag: (session, pointer) => {
            drags.push({ session, pointer })
            return () => {}
        },
        buildSessionLinkMarkdown: session => `[${session.title}](/project/${session.project_id}/session/${session.id})`,
        getSessionDisplayName: session => session.title || session.id,
        window: win,
        setTimeout, clearTimeout,
    }
    for (const match of source.matchAll(/import ([\s\S]*?) from ['"][^'"]+['"]/g)) {
        for (const name of match[1].replace(/[{}]/g, '').split(',').map(value => value.trim()).filter(Boolean)) {
            if (!(name in context)) context[name] = () => {}
        }
    }
    const component = runInNewContext(`${compiled}; component`, context)
    const row = component.setup(props, { expose() {}, emit: (...args) => events.push(args) })
    return { row, store, win, drags, events, targetRef, props, dragState }
}

const touch = (x = 20, y = 20) => ({
    touches: [{ clientX: x, clientY: y, identifier: 11 }], preventDefault() {},
})
const pointer = (type, x, y, pointerType = 'touch') => Object.assign(new Event(type),
    { pointerId: 1, pointerType, clientX: x, clientY: y, button: 0 })

function longPress(f) {
    f.row.handleTouchStart(touch())
    f.mock.timers.tick(500)
}

test('a long press with an open chat arms the drag instead of entering multi-select', t => {
    const f = fixture(t); f.mock = t.mock
    longPress(f)
    assert.equal(f.row.linkArmed.value, true)
    assert.equal(f.store.active, false)
    f.row.handleTouchEnd(touch())
    assert.equal(f.store.active, true, 'a release without move enters multi-select')
    assert.deepEqual([...f.store.selectedIds], ['first'])
    assert.equal(f.row.linkArmed.value, false)
    assert.equal(f.drags.length, 0)
})

test('a move in any direction after the long press drags the session link', t => {
    for (const [x, y] of [[40, 20], [32, 34], [20, 45]]) {
        const f = fixture(t); f.mock = t.mock
        longPress(f)
        f.row.handleTouchMove(touch(26, 25))
        assert.equal(f.drags.length, 0, 'within 9 px it stays armed')
        f.row.handleTouchMove(touch(x, y))
        assert.equal(f.drags.length, 1)
        assert.deepEqual({ ...f.drags[0].session }, { id: 'first', projectId: 'p', title: 'First', markdown: '[First](/project/p/session/first)' })
        assert.equal(f.drags[0].pointer.pointerType, 'touch')
        assert.equal(f.drags[0].pointer.touchId, 11)
        f.row.handleTouchEnd(touch(x, y))
        assert.equal(f.store.active, false, 'the drag never enters multi-select')
    }
})

test('a scroll before the long press completes neither arms nor selects', t => {
    const f = fixture(t); f.mock = t.mock
    f.row.handleTouchStart(touch())
    f.row.handleTouchMove(touch(20, 40))
    t.mock.timers.tick(500)
    assert.equal(f.row.linkArmed.value, false)
    f.row.handleTouchEnd(touch(20, 40))
    assert.equal(f.store.active, false)
    assert.equal(f.drags.length, 0)
})

test('a second finger disarms the drag', t => {
    const f = fixture(t); f.mock = t.mock
    longPress(f)
    f.row.handleTouchMove({ touches: [{ clientX: 40, clientY: 20 }, { clientX: 90, clientY: 90 }], preventDefault() {} })
    assert.equal(f.row.linkArmed.value, false)
    assert.equal(f.drags.length, 0)
})

test('without an open chat, or for the open session itself, the long press selects as before', t => {
    for (const target of [null, 'first']) {
        const f = fixture(t, { target }); f.mock = t.mock
        longPress(f)
        assert.equal(f.row.linkArmed.value, false)
        assert.equal(f.store.active, true)
    }
})

test('a mouse drag starts after 5 px, only when a chat can receive the link', t => {
    const f = fixture(t)
    f.row.handlePointerDown(pointer('pointerdown', 10, 10, 'mouse'))
    f.win.dispatchEvent(pointer('pointermove', 13, 10, 'mouse'))
    assert.equal(f.drags.length, 0)
    f.win.dispatchEvent(pointer('pointermove', 15, 10, 'mouse'))
    assert.equal(f.drags.length, 1)
    assert.equal(f.drags[0].pointer.pointerType, 'mouse')
    const none = fixture(t, { target: null })
    none.row.handlePointerDown(pointer('pointerdown', 10, 10, 'mouse'))
    none.win.dispatchEvent(pointer('pointermove', 30, 10, 'mouse'))
    assert.equal(none.drags.length, 0)
})

test('a regular cross-filter row starts a grouping drag with no open chat', t => {
    const sidebarDrop = { root: {} }
    const f = fixture(t, { target: null, props: { sidebarDrop, treeRow: null, scopeProjectIds: ['another-project'] } })
    f.row.handlePointerDown(pointer('pointerdown', 10, 10, 'mouse'))
    f.win.dispatchEvent(pointer('pointermove', 10, 30, 'mouse'))
    assert.equal(f.drags.length, 1)
    assert.equal(f.drags[0].pointer.sidebarDrop, sidebarDrop)
    assert.equal(f.row.sidebarDropId.value, 'first')
    assert.equal(f.store.active, false)
    assert.deepEqual(f.events, [])
})

test('chat-only rows still drag with no grouping adapter', t => {
    const f = fixture(t, { props: { sidebarDrop: null } })
    f.row.handlePointerDown(pointer('pointerdown', 10, 10, 'mouse'))
    f.win.dispatchEvent(pointer('pointermove', 30, 10, 'mouse'))
    assert.equal(f.drags.length, 1)
    assert.equal(f.drags[0].pointer.sidebarDrop, null)
    assert.equal(f.row.sidebarDropId.value, null)
})

test('a reused row shows drop feedback only for the current session ID', t => {
    const f = fixture(t, { props: { sidebarDrop: { root: {} }, treeRow: null } })
    f.dragState.overSidebarSessionId = 'first'
    assert.equal(f.row.sidebarDropId.value, 'first')
    assert.equal(f.row.sidebarDropActive.value, true)
    f.props.session = { ...f.props.session, id: 'next' }
    assert.equal(f.row.sidebarDropId.value, 'next')
    assert.equal(f.row.sidebarDropActive.value, false)
    f.dragState.overSidebarSessionId = 'next'
    assert.equal(f.row.sidebarDropActive.value, true)
    // A row that can never be a parent stays a target: a resting drag opens it.
    // The drag gives it no grouping feedback (its eligibility is `invalid`).
    f.props.session = { ...f.props.session, parent_session_id: 'agent-parent' }
    assert.equal(f.row.sidebarDropId.value, 'next')
})

test('outside the tree, a link-less row cannot drag; a linkable one drags to open rows and reach a chat', t => {
    const sidebarDrop = { root: {}, grouping: false }
    const f = fixture(t, { target: null, props: { sidebarDrop, session: { id: 'draft', project_id: 'p', draft: true } } })
    f.row.handlePointerDown(pointer('pointerdown', 10, 10, 'mouse'))
    f.win.dispatchEvent(pointer('pointermove', 10, 30, 'mouse'))
    assert.equal(f.drags.length, 0)
    assert.equal(f.row.sidebarDropId.value, 'draft', 'a resting drag can still open it')
    f.props.session = { id: 'first', project_id: 'p', title: 'First' }
    f.row.handlePointerDown(pointer('pointerdown', 10, 10, 'mouse'))
    f.win.dispatchEvent(pointer('pointermove', 10, 30, 'mouse'))
    assert.equal(f.drags.length, 1)
    assert.equal(f.drags[0].pointer.sidebarDrop, sidebarDrop)
})

test('placement menu offers manual removal and preserves explicit detach and reattach', t => {
    const f = fixture(t, { props: { canDetachFromTree: true } })
    assert.equal(f.row.showRemoveSidebarParentEntry.value, false)
    assert.equal(f.row.showTreeDetachEntry.value, false)
    f.props.session = { ...f.props.session, sidebar_parent_id: 'manual-parent' }
    assert.equal(f.row.showRemoveSidebarParentEntry.value, true)
    f.props.session = { ...f.props.session, sidebar_parent_id: null, sidebar_tree_root: true, spawned_by: 'spawner' }
    assert.equal(f.row.showRemoveSidebarParentEntry.value, true)
    assert.equal(f.row.showTreeDetachEntry.value, true)
    for (const value of ['remove-sidebar-parent', 'detach-tree', 'attach-tree']) {
        f.row.handleMenuSelect({ detail: { item: { value } } })
    }
    assert.deepEqual(f.events, [
        ['sidebar-placement-action', 'first', 'remove-sidebar-parent'],
        ['sidebar-placement-action', 'first', 'detach-tree'],
        ['sidebar-placement-action', 'first', 'attach-tree'],
    ])
})

test('a regular sidebar row can remove its saved manual parent in flat mode', t => {
    const f = fixture(t, { props: {
        canDetachFromTree: false, session: { id: 'first', sidebar_parent_id: 'manual-parent', spawned_by: 'spawner' },
    } })
    assert.equal(f.row.showRemoveSidebarParentEntry.value, true)
    assert.equal(f.row.showTreeDetachEntry.value, false)
    f.props.linkSource = false
    assert.equal(f.row.showRemoveSidebarParentEntry.value, false)
})

test('no link drag in multi-select mode, for drafts, or outside the main sidebar list', t => {
    for (const setup of [
        f => f.store.enter(),
        { props: { session: { id: 'first', draft: true } } },
        { props: { linkSource: false } },
    ]) {
        const f = fixture(t, typeof setup === 'function' ? {} : setup)
        if (typeof setup === 'function') setup(f)
        f.row.handlePointerDown(pointer('pointerdown', 10, 10, 'mouse'))
        f.win.dispatchEvent(pointer('pointermove', 30, 10, 'mouse'))
        assert.equal(f.drags.length, 0)
        let prevented = false
        f.row.handleDragStart({ preventDefault() { prevented = true } })
        assert.equal(prevented, false, 'the native URL drag stays')
    }
})

test('the native drag of the row link gives way to the link drag', t => {
    const f = fixture(t)
    let prevented = false
    f.row.handleDragStart({ preventDefault() { prevented = true } })
    assert.equal(prevented, true)
})

test('the menu entry shows for a linkable main-list row when another chat can receive the link', t => {
    assert.equal(fixture(t).row.showInsertLinkEntry.value, true)
    const selecting = fixture(t)
    selecting.store.enter()
    assert.equal(selecting.row.showInsertLinkEntry.value, true, 'multi-select keeps the entry')
    for (const options of [{ target: null }, { target: 'first' }, { props: { linkSource: false } },
        { props: { session: { id: 'first', draft: true } } }]) {
        assert.equal(fixture(t, options).row.showInsertLinkEntry.value, false)
    }
})

test('the menu entry emits once, after the dropdown is hidden', t => {
    const f = fixture(t)
    const dropdown = new EventTarget()
    const child = new EventTarget()
    f.row.handleMenuSelect({ detail: { item: { value: 'insert-link' } }, target: dropdown })
    assert.equal(f.events.length, 0)
    dropdown.dispatchEvent(Object.assign(new Event('wa-after-hide'), {}))
    assert.equal(f.events.length, 1)
    assert.equal(f.events[0][0], 'insert-link')
    assert.equal(f.events[0][1].id, 'first')
    t.mock.timers.tick(600)
    assert.equal(f.events.length, 1, 'the fallback timer does not emit again')
    child.dispatchEvent(new Event('wa-after-hide'))
    const late = fixture(t)
    late.row.handleMenuSelect({ detail: { item: { value: 'insert-link' } }, target: new EventTarget() })
    t.mock.timers.tick(600)
    assert.equal(late.events.length, 1, 'the fallback emits when no wa-after-hide arrives')
    const gone = fixture(t)
    gone.row.handleMenuSelect({ detail: { item: { value: 'insert-link' } }, target: new EventTarget() })
    gone.targetRef.value = null
    t.mock.timers.tick(600)
    assert.equal(gone.events.length, 0, 'no emit when the chat went away meanwhile')
})

test('a vertical grouping drag keeps the rows pinned until the controller releases the pin', t => {
    const f = fixture(t, { props: { sidebarDrop: { root: {} } } })
    const scroller = Object.assign(new EventTarget(), { scrollTop: 120, style: { overflowY: '' } })
    const start = { ...touch(), currentTarget: { closest: () => scroller } }
    f.row.handleTouchStart(start)
    t.mock.timers.tick(500)
    assert.equal(scroller.style.overflowY, 'hidden', 'the list cannot scroll once armed')
    scroller.scrollTop = 160
    f.row.handleTouchMove(touch(20, 60))
    assert.equal(scroller.scrollTop, 120, 'a scroll started anyway is undone on each move')
    assert.equal(f.drags.length, 1)
    scroller.scrollTop = 175
    f.row.handleTouchMove(touch(20, 80))
    assert.equal(scroller.scrollTop, 120)
    assert.equal(scroller.style.overflowY, 'hidden', 'another vertical move does not unpin the list')
    scroller.scrollTop = 180
    scroller.dispatchEvent(new Event('scroll'))
    assert.equal(scroller.scrollTop, 120, 'scroll without a touch move does not change the pinned position')
    f.row.handleTouchEnd(touch(20, 80))
    f.drags[0].pointer.releaseScrollPin()
    assert.equal(scroller.style.overflowY, '')
    assert.equal(scroller.scrollTop, 120, 'the position is restored at the end')

    scroller.scrollTop = 230
    f.row.handleTouchStart(start)
    t.mock.timers.tick(500)
    f.drags[0].pointer.releaseScrollPin()
    assert.equal(scroller.style.overflowY, 'hidden', 'the old callback cannot release the new pin')
    f.row.handleTouchCancel()
    assert.equal(scroller.style.overflowY, '')
    assert.equal(scroller.scrollTop, 230)
})
