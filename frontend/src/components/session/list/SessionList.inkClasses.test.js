// SessionList's gliding ink classes, mounted (the list harness of SessionList.rowStability.test.js):
// - `glide-ink--selected-active`: a mounted row registered through registerSelectedActiveRow (the
//   function the real SessionListItem calls, hasStateClasses.test.js) while it is open and selected;
// - `glide-ink--arriving`: a rendered row carries `list-arriving` (the cascade's row class).
import test from 'node:test'
import assert from 'node:assert/strict'
import * as Vue from 'vue'
import { compileComponent, makeRenderer, virtualScroller, row, flush } from '../../../../tests/helpers/scrollerComponentHarness.js'
import { buildSidebarState, tick, FIXTURE_IDS, createFixtureStores } from '../../../../tests/helpers/sidebarFixture.js'
import { ALL_PROJECTS_ID } from '../../../constants.js'
import * as sidebarSessions from '../../../utils/sidebarSessions.js'
import * as sessionLists from '../../../utils/sessionLists.js'
import * as retain from '../../../utils/retain.js'
import * as projectScopes from '../../../utils/projectScopes.js'
import * as workspaceIds from '../../../utils/workspaceIds.js'
import * as sessionTree from '../../../utils/sessionTree.js'
import { sidebarDropEligibility } from '../../../utils/sidebarPlacement.js'
import { localUiMessage } from '../../../i18n/uiMessages.js'
import * as unreadMemos from '../../../utils/unreadMemos.js'
import * as treeRootWindows from '../../../utils/treeRootWindows.js'
import { isSessionUnread } from '../../../utils/sessions.js'
import * as textFilter from '../../../utils/textFilter.js'
import * as sessionTitle from '../../../utils/sessionTitle.js'
import * as scrollerLoadWindow from '../../../utils/scrollerLoadWindow.js'
import { registerSelectedActiveRow } from '../../../utils/sidebarSelectedActiveRows.js'
import { descendants } from '../../../../tests/helpers/scrollerComponentHarness.js'

const ID = FIXTURE_IDS
const ROW_PROPS = ['session', 'active', 'highlighted', 'compactView', 'showProviderIcon', 'showProjectName',
    'scopeProjectIds', 'filterProjectId', 'treeRow', 'canDetachFromTree']

/** A fixture with pagination cutoffs (`hasMoreSessions: true` on every cursor). */
const fixture = () => buildSidebarState({ roots: 60, cutoffRoots: 40 })

/** Project ids of a fixture scope (the visible members of `w` and their worktrees, or a project and its worktrees). */
function scopeProjectSet(state, projectId) {
    if (projectId === 'ws:w') return new Set(['p0', 'p1'])
    return new Set([projectId, ...Object.values(state.projects).filter(p => p.worktree_of === projectId).map(p => p.id)])
}

/** The root records outside the scope `projectId`. */
function outOfScopeRoots(state, projectId) {
    const inScope = scopeProjectSet(state, projectId)
    return Object.values(state.sessions).filter(s => !s.parent_session_id && !inScope.has(s.project_id))
}

/** Replace `field` of the raw record by a counting accessor. */
function countReads(record, field) {
    const raw = Vue.toRaw(record)
    let value = raw[field]
    const counter = { reads: 0 }
    Object.defineProperty(raw, field, {
        configurable: true, enumerable: true,
        get() { counter.reads++; return value },
        set(next) { value = next },
    })
    return counter
}

const total = (counters) => counters.reduce((sum, counter) => sum + counter.reads, 0)

// The animation-frame stubs of a test: the originals are saved at its first
// mount and restored after its last unmount, so the globals end exactly as they
// started even with several mounts per test (`t.after` runs its hooks in FIFO order).
const ANIMATION_FRAME_GLOBALS = ['requestAnimationFrame', 'cancelAnimationFrame']
const animationFrameStubs = new WeakMap()
const animationFrameSnapshot = () => ANIMATION_FRAME_GLOBALS.map(name => [name in globalThis, globalThis[name]])
const INITIAL_ANIMATION_FRAMES = animationFrameSnapshot()

function stubAnimationFrames(t) {
    const stub = animationFrameStubs.get(t)
    if (stub) {
        stub.mounts += 1
        return
    }
    animationFrameStubs.set(t, { mounts: 1, saved: animationFrameSnapshot() })
    globalThis.requestAnimationFrame = () => 0
    globalThis.cancelAnimationFrame = () => {}
}

function releaseAnimationFrames(t) {
    const stub = animationFrameStubs.get(t)
    stub.mounts -= 1
    if (stub.mounts > 0) return
    animationFrameStubs.delete(t)
    for (const [index, name] of ANIMATION_FRAME_GLOBALS.entries()) {
        const [present, value] = stub.saved[index]
        if (present) globalThis[name] = value
        else delete globalThis[name]
    }
}

/**
 * Mount SessionList on `state` in the scope `projectId`. `showAsTree` turns the tree mode on;
 * `sessionTreeModule` replaces the tree helpers (a counting wrapper).
 */
function mountList(t, state, projectId, { showAsTree = false, sessionTreeModule = sessionTree, flags, arriving } = {}) {
    const { data, workspaces } = createFixtureStores(state)
    // The data facade plus the list's own store needs. A load never settles: these tests do not paginate.
    const store = Object.defineProperties({
        hasMoreSessions: id => state.localState.projects[id]?.hasMoreSessions ?? true,
        areSessionsLoading: id => state.localState.projects[id]?.sessionsLoading ?? false,
        loadSessions: () => new Promise(() => {}),
        setDisplayedSessionIds() {},
        $onAction() {},
    }, Object.getOwnPropertyDescriptors(data))

    const renders = new Map()
    const rowProps = []
    const mounted = new Map() // session id -> mounted row instances
    const SessionListItem = {
        props: ROW_PROPS,
        emits: ['toggle-tree', 'select', 'drop-data', 'selection-click'],
        setup(props) {
            rowProps.push(props)
            // The real row's registration, with the test's "selected" flags.
            registerSelectedActiveRow(() => flags.has(props.session.id) && props.active)
            const id = props.session.id
            mounted.set(id, (mounted.get(id) ?? 0) + 1)
            Vue.onUnmounted(() => { mounted.set(id, mounted.get(id) - 1); if (!mounted.get(id)) mounted.delete(id) })
            return () => {
                renders.set(props.session.id, (renders.get(props.session.id) ?? 0) + 1)
                return Vue.h('div', props.session.title)
            }
        },
    }

    stubAnimationFrames(t)
    // Opening a session scrolls to its row, which reads the list's top padding.
    const hadComputedStyle = 'getComputedStyle' in globalThis, savedComputedStyle = globalThis.getComputedStyle
    globalThis.getComputedStyle = () => ({ paddingTop: '0px' })
    t.after(() => { if (hadComputedStyle) globalThis.getComputedStyle = savedComputedStyle; else delete globalThis.getComputedStyle })

    const noMotion = { itemClass: () => (arriving.value ? 'list-arriving' : null), itemStyle() {}, noteLive() {}, dropLive() {}, holdTarget() {}, isArriving: () => arriving.value }
    const component = compileComponent(new URL('./SessionList.vue', import.meta.url), {
        'vue-router': { useRoute: () => ({ query: {} }) },
        '../../../stores/data': { useDataStore: () => store, ALL_PROJECTS_ID },
        '../../../stores/workspaces': { useWorkspacesStore: () => workspaces },
        '../../../stores/settings': { useSettingsStore: () => ({ isProjectlessInAllProjects: true }) },
        '../../../stores/sessionSelection': { useSessionSelectionStore: () => ({ active: false }) },
        '../../../stores/sessionTreeExpansion': { useSessionTreeExpansionStore: () => ({ isExpanded: () => true, reconcile() {}, toggle() {}, reveal: () => [] }) },
        '../../../utils/workspaceIds': workspaceIds,
        '../../../utils/sidebarSessions': sidebarSessions,
        '../../../utils/sessionTree.js': sessionTreeModule,
        '../../../utils/unreadMemos.js': unreadMemos,
        '../../../utils/treeRootWindows.js': treeRootWindows,
        '../../../utils/sessionLists.js': sessionLists,
        '../../../utils/retain.js': retain,
        '../../../utils/projectScopes.js': projectScopes,
        '../../../utils/textFilter': textFilter,
        '../../../utils/datePresets': { dateBucketSeparator: () => ({ key: 'old', entry: { label: 'Older' } }) },
        '../../../composables/useSessionTreeAncestors': { useSessionTreeAncestors() {} },
        '../../../composables/useListCascade': { useListCascade: () => noMotion },
        '../../../composables/useListExit': { useListExit: ({ items }) => ({ displayItems: items, exitClass() {}, exitStyle() {} }) },
        '../../../composables/useGlideInk': { useGlideInk() {} },
        '../../../composables/useSidebarScrollbar': { useSidebarScrollbar() {} },
        '../../../utils/sidebarPlacement.js': { sidebarDropEligibility },
        '../../../composables/useToast': { toast: { success() {}, error() {} } },
        '../../../i18n/uiMessages.js': { localUiMessage },
        '../../../utils/sidebarRows': { activeRowBase() {}, entranceOffset() {}, revealBands() {}, revealMargins: () => ({ marginTop: 0, marginBottom: 0 }) },
        '../../../utils/scrollerLoadWindow.js': scrollerLoadWindow,
        '../../../utils/sessionTitle': sessionTitle,
        '../../virtual-scroller/VirtualScroller.vue': virtualScroller(),
        './SessionListItem.vue': SessionListItem,
        '../../sidebar/SidebarListSeparator.vue': row,
    })

    const { renderer, root } = makeRenderer(3000) // tall: plain p0 rows render too
    const props = Vue.reactive({ projectId, sessionId: null, showArchivedProjects: false, showActiveAcrossFilters: true, showAsTree })
    const app = renderer.createApp({ setup: () => () => Vue.h(component, props) })
    app.mount(root)
    t.after(() => {
        app.unmount()
        releaseAnimationFrames(t)
    })
    return {
        data, renders, rowProps, props, root, mounted,
        renderCount: () => [...renders.values()].reduce((sum, count) => sum + count, 0),
        resetRenders: () => renders.clear(),
    }
}


const inkClass = (root) => {
    const inks = descendants(root, node => node.type === 'span' && String(node.props.class ?? '').split(' ').includes('glide-ink'))
    assert.equal(inks.length, 1)
    return String(inks[0].props.class)
}

test('the ink is tinted exactly while a mounted row is open and selected', async (t) => {
    const flags = Vue.reactive(new Set())
    const arriving = Vue.ref(false)
    const state = fixture()
    const list = mountList(t, state, 'p0', { flags, arriving })
    await flush()
    // A plain p0 row (the process, unread, pinned and tree sessions also show in other scopes).
    const open = list.rowProps.map(props => props.session.id)
        .find(id => list.mounted.has(id) && !/^(proc|unread|pinned|ephemeral|draft|child|ancestor)/.test(id) && list.rowProps.find(p => p.session.id === id).session.project_id === 'p0')
    assert.ok(open)
    assert.doesNotMatch(inkClass(list.root), /glide-ink--selected-active/)
    flags.add(open); await flush()
    assert.doesNotMatch(inkClass(list.root), /glide-ink--selected-active/, 'selected but not open')
    list.props.sessionId = open; await flush()
    assert.match(inkClass(list.root), /glide-ink--selected-active/, 'open and selected')
    flags.delete(open); await flush()
    assert.doesNotMatch(inkClass(list.root), /glide-ink--selected-active/, 'no longer selected')
    flags.add(open); await flush()
    assert.match(inkClass(list.root), /glide-ink--selected-active/)
    // The row unmounts (its session leaves the list): its registration goes with it.
    delete state.sessions[open]; await flush()
    assert.ok(!list.mounted.has(open), 'the row is unmounted')
    assert.doesNotMatch(inkClass(list.root), /glide-ink--selected-active/, 'row unmounted')
})

test('the ink is marked arriving exactly while the rendered rows carry list-arriving', async (t) => {
    const flags = Vue.reactive(new Set())
    const arriving = Vue.ref(true)
    const list = mountList(t, fixture(), 'p0', { flags, arriving })
    await flush()
    assert.match(inkClass(list.root), /glide-ink--arriving/)
    arriving.value = false; await flush()
    assert.doesNotMatch(inkClass(list.root), /glide-ink--arriving/)
})
