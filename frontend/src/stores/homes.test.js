import test from 'node:test'
import assert from 'node:assert/strict'
import { createPinia, setActivePinia } from 'pinia'
import { i18n } from '../i18n/index.js'
import { homesTransport, setKnownBookmarkIdsProvider, useHomesStore } from './homes.js'
import { MAX_MODULES_PER_HOME } from '../homes/homeConfig.js'
import { ARTIFACTS_BOARD_HOME_ID, COMPLETE_HOME_ID, DEFAULT_HOME_ID } from '../homes/officialHomes.js'

function setup(context) {
    setActivePinia(createPinia())
    i18n.global.locale.value = 'en'
    const sent = []
    const original = homesTransport.send
    homesTransport.send = async (config) => { sent.push(JSON.parse(JSON.stringify(config))) }
    context.after(() => {
        homesTransport.send = original
        setKnownBookmarkIdsProvider(() => null)
    })
    return { store: useHomesStore(), sent }
}

/** The bookmark list is loaded, with these ids. */
function known(ids) {
    setKnownBookmarkIdsProvider(() => new Set(ids.map(String)))
}

/** The bookmark list is not loaded yet (or failed to load). */
function unknown() {
    setKnownBookmarkIdsProvider(() => null)
}

test('without configuration the classic home is shown and is the default', (context) => {
    const { store } = setup(context)
    assert.equal(store.defaultHomeId, DEFAULT_HOME_ID)
    assert.equal(store.currentHome.id, DEFAULT_HOME_ID)
    assert.equal(store.currentHome.official, true)
    assert.equal(store.currentHome.name, i18n.global.t('home.official.classic'))
})

test('copying an official home creates an editable custom home next to it', (context) => {
    const { store, sent } = setup(context)
    const name = store.proposedCopyName('classic')
    assert.equal(name, i18n.global.t('home.manage.copyName', { name: i18n.global.t('home.official.classic') }))
    const id = store.copyHome('classic', name)
    assert.ok(id.startsWith('custom-'))
    const copy = store.getHome(id)
    assert.equal(copy.official, false)
    assert.deepEqual(copy.modules, store.getHome('classic').modules)
    assert.notEqual(copy.modules, store.getHome('classic').modules)
    // The copy keeps the columns and the column limit of its source.
    assert.ok(copy.modules.every((module) => module.column))
    assert.equal(copy.maxColumns, store.getHome('classic').maxColumns)
    const ids = store.allHomes.map((home) => home.id)
    assert.equal(ids.indexOf(id), ids.indexOf('classic') + 1)
    assert.equal(sent.length, 1)
    assert.equal(sent[0].homes[0].id, id)
})

test('the column limit of a custom home can be changed, within 1 to 6', (context) => {
    const { store, sent } = setup(context)
    const id = store.createHome('Mine')
    assert.equal(store.getHome(id).maxColumns, 6)
    store.setHomeMaxColumns(id, 2)
    assert.equal(store.getHome(id).maxColumns, 2)
    store.setHomeMaxColumns(id, 0)
    store.setHomeMaxColumns(id, 7)
    store.setHomeMaxColumns(id, '3')
    assert.equal(store.getHome(id).maxColumns, 2)
    assert.equal(sent.length, 2)
    store.setHomeMaxColumns('classic', 1)
    assert.equal(store.getHome('classic').maxColumns, 3)
})

test('official homes cannot be changed', (context) => {
    const { store, sent } = setup(context)
    store.renameHome('classic', 'Other')
    store.arrangeModules('classic', [])
    store.deleteHome('classic')
    store.addModule('classic', 'timeline')
    store.setHomeMaxColumns('classic', 2)
    assert.equal(sent.length, 0)
    assert.equal(store.getHome('classic').name, i18n.global.t('home.official.classic'))
})

test('modules of a custom home can be added, moved, resized and removed', (context) => {
    const { store } = setup(context)
    const id = store.createHome('Mine')
    assert.deepEqual(store.getHome(id).modules, [])
    assert.equal(store.addModule(id, 'projects'), 'projects')
    assert.equal(store.addModule(id, 'timeline'), 'timeline')
    assert.equal(store.addModule(id, 'not-a-module'), null)
    store.arrangeModules(id, [{ key: 'timeline', column: { index: 1, of: 3 } }, { key: 'projects', column: { index: 0, of: 3 } }])
    assert.deepEqual(store.getHome(id).modules.map((module) => [module.key, module.column]), [
        ['timeline', { index: 1, of: 3 }],
        ['projects', { index: 0, of: 3 }],
    ])
    store.setModuleSpan(id, 'timeline', 2)
    assert.equal(store.getHome(id).modules[0].span, 2)
    store.setModuleHeight(id, 'timeline', 'large')
    assert.equal(store.getHome(id).modules[0].height, 'large')
    store.setModuleHeight(id, 'timeline', 'normal')
    assert.equal('height' in store.getHome(id).modules[0], false)
    store.removeModule(id, 'timeline')
    assert.deepEqual(store.getHome(id).modules.map((module) => module.key), ['projects'])
})

test('a move skips the modules of unknown types, which keep their index', (context) => {
    const { store } = setup(context)
    store.applyConfig({ homes: [{ id: 'custom-x', name: 'X', modules: [
        { key: 'a', type: 'projects' },
        { key: 'future', type: 'future-module' },
        { key: 'b', type: 'timeline' },
        { key: 'c', type: 'workspaces' },
    ] }] })
    // Shown modules: a, b, c. Move "a" to the last shown index.
    const column = { index: 0, of: 2 }
    store.arrangeModules('custom-x', ['b', 'c', 'a'].map((key) => ({ key, column })))
    assert.deepEqual(store.getHome('custom-x').modules.map((module) => module.key), ['b', 'future', 'c', 'a'])
    // An arrangement that does not list the shown modules exactly is ignored.
    store.arrangeModules('custom-x', [{ key: 'a', column }])
    assert.deepEqual(store.getHome('custom-x').modules.map((module) => module.key), ['b', 'future', 'c', 'a'])
})

test('the first change to a home placed automatically keeps the columns shown', (context) => {
    const { store } = setup(context)
    store.applyConfig({ homes: [{ id: 'custom-x', name: 'X', modules: [
        { key: 'a', type: 'projects' },
        { key: 'b', type: 'timeline', column: { index: 2, of: 3 } },
        { key: 'c', type: 'workspaces' },
    ] }] })
    const shown = { a: { index: 0, of: 3 }, b: { index: 1, of: 3 }, c: { index: 1, of: 3 } }
    store.setModuleSpan('custom-x', 'a', 2, shown)
    // Placed modules keep their own column; the others take the one shown.
    assert.deepEqual(store.getHome('custom-x').modules.map((module) => [module.key, module.span, module.column]), [
        ['a', 2, { index: 0, of: 3 }],
        ['b', 1, { index: 2, of: 3 }],
        ['c', 1, { index: 1, of: 3 }],
    ])
    store.removeModule('custom-x', 'c', shown)
    assert.equal(store.addModule('custom-x', 'statistics', { column: { index: 2, of: 3 } }), 'statistics')
    assert.deepEqual(store.getHome('custom-x').modules.map((module) => [module.key, module.column]), [
        ['a', { index: 0, of: 3 }],
        ['b', { index: 2, of: 3 }],
        ['statistics', { index: 2, of: 3 }],
    ])
})

test('the default home is always visible, and deleting it falls back to the built-in default', (context) => {
    const { store } = setup(context)
    const id = store.createHome('Mine')
    store.setHomeHidden(id, true)
    assert.equal(store.getHome(id).hidden, true)
    store.setDefaultHome(id)
    assert.equal(store.defaultHomeId, id)
    assert.equal(store.getHome(id).hidden, false)
    store.setHomeHidden(id, true)
    assert.equal(store.getHome(id).hidden, false, 'the default home cannot be hidden')
    store.showHome(id)
    store.deleteHome(id)
    assert.equal(store.getHome(id), null)
    assert.equal(store.defaultHomeId, DEFAULT_HOME_ID)
    assert.equal(store.currentHome.id, DEFAULT_HOME_ID)
})

test('a hidden home is not offered and not shown', (context) => {
    const { store } = setup(context)
    store.showHome(COMPLETE_HOME_ID)
    assert.equal(store.currentHome.id, COMPLETE_HOME_ID)
    store.setHomeHidden(COMPLETE_HOME_ID, true)
    assert.ok(!store.switcherHomes.some((home) => home.id === COMPLETE_HOME_ID))
    assert.equal(store.currentHome.id, DEFAULT_HOME_ID)
})

test('homes can be reordered', (context) => {
    const { store } = setup(context)
    const before = store.allHomes.map((home) => home.id)
    store.moveHome(0, before.length - 1)
    assert.deepEqual(store.allHomes.map((home) => home.id), [...before.slice(1), before[0]])
})

test('a remote configuration replaces the local one', (context) => {
    const { store, sent } = setup(context)
    assert.equal(store.configReceived, false, 'the cached configuration is not the backend one')
    store.applyConfig({ homes: [{ id: 'custom-r', name: 'Remote' }], defaultHomeId: 'custom-r' })
    assert.equal(store.configReceived, true)
    assert.equal(store.defaultHomeId, 'custom-r')
    assert.equal(store.currentHome.name, 'Remote')
    assert.equal(sent.length, 0, 'applying a remote configuration sends nothing back')
})

test('the first widget creates the board in the same single write; the board is never listed', (context) => {
    const { store, sent } = setup(context)
    known([5])
    assert.equal(store.board, null)
    const key = store.addWidgetModule(ARTIFACTS_BOARD_HOME_ID, { bookmarkId: 5, path: 'twicc_widget.html' })
    assert.ok(key)
    assert.equal(sent.length, 1)
    const stored = sent[0].homes.find((home) => home.id === ARTIFACTS_BOARD_HOME_ID)
    assert.deepEqual(stored.modules.map((module) => module.key), [key])
    assert.equal(stored.name, 'Artifacts')
    assert.equal(store.board.modules.length, 1)
    assert.equal(store.allHomes.some((home) => home.id === ARTIFACTS_BOARD_HOME_ID), false)
})

test('a refused first widget writes nothing and creates no board', (context) => {
    const { store, sent } = setup(context)
    known([5])
    assert.equal(store.addWidgetModule(ARTIFACTS_BOARD_HOME_ID, { bookmarkId: 6, path: 'twicc_widget.html' }), null)
    assert.equal(store.addWidgetModule(ARTIFACTS_BOARD_HOME_ID, { bookmarkId: 5, path: 'other.html' }), null)
    assert.equal(sent.length, 0)
    assert.equal(store.board, null)
})

test('a widget is added once per home with its declared size', (context) => {
    const { store } = setup(context)
    known([5])
    const id = ARTIFACTS_BOARD_HOME_ID
    const key = store.addWidgetModule(id, { bookmarkId: 5, path: 'twicc_widget.html' }, { span: 2, height: 'small' })
    assert.ok(key)
    assert.equal(store.addWidgetModule(id, { bookmarkId: 5, path: 'twicc_widget.html' }), null)
    assert.deepEqual(store.board.modules.map(({ type, span, height }) => ({ type, span, height })),
        [{ type: 'widget', span: 2, height: 'small' }])
})

test('never prunes before a successful snapshot, prunes after', (context) => {
    const { store } = setup(context)
    unknown()
    const id = ARTIFACTS_BOARD_HOME_ID
    store.addWidgetModule(id, { bookmarkId: 7, path: 'twicc_widget.html' })
    store.setModuleSpan(id, store.board.modules[0].key, 2)
    assert.equal(store.board.modules.length, 1)
    known([])
    store.setHomeMaxColumns(id, 3)
    assert.equal(store.board.modules.length, 0)
})

test('a move keeps the places of modules the page does not show', (context) => {
    const { store } = setup(context)
    known([1, 2, 3])
    const id = ARTIFACTS_BOARD_HOME_ID
    const a = store.addWidgetModule(id, { bookmarkId: 1, path: 'twicc_widget.html' })
    const hidden = store.addWidgetModule(id, { bookmarkId: 2, path: 'twicc_widget.html' })
    const c = store.addWidgetModule(id, { bookmarkId: 3, path: 'twicc_widget.html' })
    const isShown = (module) => module.key !== hidden
    store.arrangeModules(id, [{ key: c, column: null }, { key: a, column: null }], isShown)
    assert.deepEqual(store.board.modules.map((m) => m.key), [c, hidden, a])
})

test('a widget is not added when it would be dropped at once', (context) => {
    const { store, sent } = setup(context)
    known([1])
    // An existing, empty board (as received from the backend: no write).
    store.applyConfig({ homes: [{ id: ARTIFACTS_BOARD_HOME_ID, name: 'Artifacts', modules: [] }] })
    const id = ARTIFACTS_BOARD_HOME_ID
    const before = sent.length
    // Invalid target, bookmark absent from the loaded list.
    assert.equal(store.addWidgetModule(id, { bookmarkId: 0, path: 'twicc_widget.html' }), null)
    assert.equal(store.addWidgetModule(id, { bookmarkId: 1, path: 'other.html' }), null)
    assert.equal(store.addWidgetModule(id, { bookmarkId: 2, path: 'twicc_widget.html' }), null)
    assert.equal(sent.length, before)
    assert.deepEqual(store.board.modules, [])
    // Before the list is loaded, any valid target is accepted.
    unknown()
    assert.ok(store.addWidgetModule(id, { bookmarkId: 2, path: 'twicc_widget.html' }))
})

test('a widget is stored with a clean span', (context) => {
    const { store } = setup(context)
    known([1])
    const id = ARTIFACTS_BOARD_HOME_ID
    store.addWidgetModule(id, { bookmarkId: 1, path: 'twicc_widget.html' }, { span: 'wide' })
    assert.equal(store.board.modules[0].span, 1)
})

test('a widget is not added to a home that holds the most modules', (context) => {
    const { store, sent } = setup(context)
    const modules = Array.from({ length: MAX_MODULES_PER_HOME }, (_, index) => (
        { key: `w${index}`, type: 'widget', span: 1, widget: { bookmarkId: index + 1, path: 'twicc_widget.html' } }
    ))
    store.applyConfig({ homes: [{ id: 'custom-x', name: 'X', modules }] })
    unknown()
    assert.equal(store.addWidgetModule('custom-x', { bookmarkId: 999, path: 'twicc_widget.html' }), null)
    assert.equal(sent.length, 0)
    assert.equal(store.getHome('custom-x').modules.length, MAX_MODULES_PER_HOME)
})

test('a module is not added to a home that holds the most modules', (context) => {
    const { store, sent } = setup(context)
    const modules = Array.from({ length: MAX_MODULES_PER_HOME }, (_, index) => (
        { key: `w${index}`, type: 'widget', span: 1, widget: { bookmarkId: index + 1, path: 'twicc_widget.html' } }
    ))
    store.applyConfig({ homes: [{ id: 'custom-x', name: 'X', modules }] })
    assert.equal(store.addModule('custom-x', 'timeline'), null)
    assert.equal(sent.length, 0)
    assert.equal(store.getHome('custom-x').modules.length, MAX_MODULES_PER_HOME)
})
