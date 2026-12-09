import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import { buildSessionTree, treeParentId } from '../../../utils/sessionTree.js'
import * as placementUtils from '../../../utils/sidebarPlacement.js'
import { localUiError, localUiMessage } from '../../../i18n/uiMessages.js'
import { remoteUiError } from '../../../i18n/remoteMessages.js'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
const sfc = read('./SessionList.vue')
const dataStore = read('../../../stores/data.js')

test('declares the showAsTree prop and passes the active flag to the blocks helper', () => {
    assert.match(sfc, /showAsTree:\s*\{\s*type: Boolean,\s*default: false\s*\}/)
    assert.match(sfc, /showAsTree: props.showAsTree,/)
    assert.ok(sfc.includes('const treeActive = computed(() => props.showAsTree && !props.searchQuery.trim())'))
})

test('imports the tree building blocks', () => {
    assert.match(sfc, /import \{[^}]*buildSessionTree[^}]*\} from '..\/..\/..\/utils\/sessionTree\.js'/)
    assert.match(sfc, /import \{[^}]*flattenTree[^}]*\} from '..\/..\/..\/utils\/sessionTree\.js'/)
    assert.ok(sfc.includes('useSessionTreeExpansionStore'))
    assert.ok(sfc.includes('useSessionTreeAncestors(natural, treeActive)'))
})

test('binds the tree row to the list item and handles its toggle', () => {
    assert.ok(sfc.includes(':tree-row='))
    assert.ok(sfc.includes('@toggle-tree='))
    assert.ok(sfc.includes('expansion.toggle(session.id)'))
})

test('the switcher publish offers every tree node, collapsed or not', () => {
    assert.ok(sfc.includes('flattenTree(tree.value, () => true)'))
    assert.ok(sfc.includes('const switcherIds = computed('))
})

test('reconcile runs on the tree alone, with no data gate and no seed', () => {
    assert.ok(sfc.includes('expansion.reconcile(t)'))
    assert.ok(!sfc.includes('seedTriggerIds'))
    assert.ok(!sfc.includes('settled'))
    assert.ok(!sfc.includes('activeProcessesReceived'))
})

test('the reveal mark is keyed on the ancestor path', () => {
    assert.ok(sfc.includes('expansion.reveal(t, id, previousPath)'))
    assert.match(sfc, /ancestorPath\(/)
    assert.match(sfc, /flush: 'post'[\s\S]*scrollToSession\(/)
    const postWatchers = sfc.match(/cascade\.holdTarget\(id, scrollToSession\(id\)\)/g) ?? []
    assert.equal(postWatchers.length, 1)
})

test('exits ignore tree nodes and the scope includes the mode', () => {
    assert.ok(sfc.includes('!store.sessions[s.id]?.archived') || sfc.includes('!!store.sessions[s.id]?.archived'))
    assert.ok(sfc.includes('!tree.value.nodes.has(s.id)'))
    assert.ok(sfc.includes('props.showAsTree'))
})

test('the data store no longer carries the processes-received gate flag', () => {
    assert.ok(!dataStore.includes('activeProcessesReceived'))
})

test('the reveal mark resets when the tree is toggled or the scope changes', () => {
    assert.match(sfc, /watch\(\[treeActive, \(\) => props\.projectId\], \(\) => \{ lastRevealed = null \}\)/)
})

test('the parent hint falls back to the shared display name', () => {
    assert.ok(sfc.includes('getSessionDisplayName(node.hintParent)'))
    assert.ok(!sfc.includes('node.hintParent?.title'))
})

test('row metadata carries the guide data and the cumulative activity, compared field by field', () => {
    assert.ok(sfc.includes('treeActivity('))
    assert.ok(sfc.includes('[id, ...node.descendantIds]'))
    assert.match(sfc, /activity: hasChildren && !expanded\s*\? treeActivity\(/)
    assert.ok(sfc.includes('sameThrough(a.through, b.through)'))
    assert.ok(sfc.includes('sameActivity(a.activity, b.activity)'))
    assert.ok(!sfc.includes('sameSummary'))
    assert.ok(!sfc.includes('node.summary'))
})

test('the tree and the row activity read unread state through the data store memo', () => {
    assert.ok(sfc.includes('const isTreeSessionUnread = session => getUnreadMemos(store).unread(session)'))
    assert.equal(sfc.match(/isUnread: isTreeSessionUnread,/g)?.length, 2)
    assert.ok(!sfc.includes('isSessionUnread'))
})

test('row metadata carries sameProjectAsParent from the pure helper and compares it', () => {
    assert.ok(sfc.includes('sameProjectAsParent: sharesProjectWithParent(tree.value, id)'))
    assert.ok(sfc.includes('a.sameProjectAsParent === b.sameProjectAsParent'))
})

test('rows get can-detach-from-tree from the option, not from treeActive', () => {
    // An embedded list (a home module) never detaches: its rows only open their session.
    assert.ok(sfc.includes(':can-detach-from-tree="showAsTree && !embedded"'))
    assert.ok(!sfc.includes(':can-detach-from-tree="treeActive"'))
})

const { descriptor } = parse(sfc)
const compiled = compileScript(descriptor, { id: 'list-sidebar-drop-test' }).content
    .replace(/import[\s\S]*?from ['"][^'"]+['"]\s*;?/g, '')
    .replace('export default', 'const component =')

function sidebarFixture(natural = []) {
    const source = { id: 'source', project_id: 'source-project', tree_placement_revision: 0 }
    const target = { id: 'target', project_id: 'target-project' }
    const sessions = Vue.reactive({ source, target })
    const requests = []
    const updates = row => Object.assign(sessions[row.id], placementUtils.mergeSidebarPlacement(sessions[row.id], row))
    const action = name => {
        const start = dataStore.indexOf(`        ${name}(`)
        assert.notEqual(start, -1)
        return dataStore.slice(start, dataStore.indexOf('        /**', start))
    }
    const actions = new Function('apiFetch', 'localUiError', 'remoteUiError', `return {
        ${['setSessionSidebarParent', 'setSessionTreeDetached', 'async _patchSessionPlacement'].map(action).join('')}
    }`)((url, options) => new Promise(resolve => requests.push({ url, options, resolve })), localUiError, remoteUiError)
    const notifications = []
    const props = Vue.reactive({ projectId: 'filtered-project', showAsTree: true, searchQuery: '' })
    const context = {
        ...Vue,
        watch() {}, provide() {}, onMounted() {}, onActivated() {}, onDeactivated() {}, onBeforeUnmount() {},
        useRoute: () => ({ query: {} }),
        useDataStore: () => ({ sessions, $onAction() {}, updateSessionFromServer: updates, ...actions }),
        useI18n: () => ({}),
        useSidebarSessionBlocks: () => ({
            blocks: Vue.computed(() => ({ natural: natural.map(id => sessions[id]) })),
        }),
        getTreeRootWindows: () => ({}),
        getUnreadMemos: () => ({ unread: () => false }),
        useListExit: () => ({}),
        buildSessionTree, treeParentId,
        sidebarDropEligibility: placementUtils.sidebarDropEligibility,
        localUiMessage,
        toast: {
            success: message => notifications.push(['success', message.key]),
            error: message => notifications.push(['error', message.key]),
        },
    }
    for (const match of sfc.matchAll(/import ([\s\S]*?) from ['"][^'"]+['"]/g)) {
        for (const name of match[1].replace(/[{}]/g, '').split(',').map(value => value.trim()).filter(Boolean)) {
            if (!(name in context)) context[name] = () => {}
        }
    }
    const component = new Function(...Object.keys(context), `${compiled}; return component`)(...Object.values(context))
    const list = component.setup(props, { expose() {}, emit() {} })
    const root = {}
    list.scrollerRef.value = Vue.markRaw({ $el: root })
    return { list, props, root, source, sessions, requests, updates, notifications }
}

test('search keeps the sidebar drag (rows open on hover) but turns grouping off', () => {
    const { props, list, root } = sidebarFixture()
    assert.equal(list.sidebarDrop.value.root, root)
    assert.equal(list.sidebarDrop.value.grouping, true)
    assert.equal(list.sidebarDrop.value.eligibility('source', 'target'), 'eligible')
    props.searchQuery = ' source '
    assert.equal(list.sidebarDrop.value.root, root)
    assert.equal(list.sidebarDrop.value.grouping, false)
    assert.equal(list.sidebarDrop.value.eligibility('source', 'target'), 'invalid')
    // The sidebar's list is a link source with the drop; an embedded list (a home module) has neither.
    assert.match(sfc, /<SessionListItem\s+[^>]*:link-source="!embedded"[^>]*:sidebar-drop="embedded \? null : sidebarDrop"/)
})

test('superseded drop reports no success', async () => {
    const { list, source, sessions, requests, updates, notifications } = sidebarFixture()
    const pending = list.sidebarDrop.value.move('source', 'target')
    assert.equal(requests.length, 1)
    assert.equal(requests[0].url, '/api/projects/source-project/sessions/source/')
    assert.equal(requests[0].options.method, 'PATCH')
    assert.deepEqual(JSON.parse(requests[0].options.body), { sidebar_parent_id: 'target' })
    updates({ id: 'source', sidebar_parent_id: 'other', tree_placement_revision: 2 })
    requests[0].resolve({ ok: true, json: async () => ({ ...source, sidebar_parent_id: 'target', tree_placement_revision: 1 }) })
    assert.equal(await pending, false)
    assert.equal(sessions.source.sidebar_parent_id, 'other')
    assert.deepEqual(notifications, [])
})

test('confirmed drops toast only when the projected direct edge is missing', async () => {
    for (const natural of [[], ['source', 'target']]) {
        const { list, source, requests, notifications } = sidebarFixture(natural)
        const pending = list.sidebarDrop.value.move('source', 'target')
        requests[0].resolve({ ok: true, json: async () => ({ ...source, sidebar_parent_id: 'target', tree_placement_revision: 1 }) })
        assert.equal(await pending, true)
        assert.deepEqual(notifications, natural.length ? [] : [['success', 'session.list.sidebarPlacementSaved']])
    }
})

test('placement refusal reports a semantic error or the grouping fallback', async () => {
    for (const ui_message of [{ key: 'backend.sessions.sidebar_placement_cycle', params: {} }, null]) {
        const { list, requests, notifications } = sidebarFixture()
        const pending = list.sidebarDrop.value.move('source', 'target')
        requests[0].resolve({ ok: false, json: async () => ({ ui_message }) })
        assert.equal(await pending, false)
        assert.deepEqual(notifications, [['error', ui_message?.key ?? 'session.list.sidebarPlacementFailed']])
    }
})

test('the placement menu updates the current source, including explicit detach and reattach', async () => {
    const { list, requests, notifications } = sidebarFixture()
    const actions = [
        ['remove-sidebar-parent', { sidebar_parent_id: null }],
        ['detach-tree', { tree_detached: true }],
        ['attach-tree', { tree_detached: false }],
    ]
    for (const [action, payload] of actions) {
        const pending = list.handleSidebarPlacementAction('source', action)
        const request = requests.at(-1)
        assert.equal(request.url, '/api/projects/source-project/sessions/source/')
        assert.deepEqual(JSON.parse(request.options.body), payload)
        request.resolve({ ok: false, json: async () => ({ ui_message: { key: 'backend.sessions.sidebar_placement_cycle', params: {} } }) })
        await pending
        assert.deepEqual(notifications.pop(), ['error', 'backend.sessions.sidebar_placement_cycle'])
    }
})
