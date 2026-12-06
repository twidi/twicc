import test from 'node:test'
import assert from 'node:assert/strict'
import { createPinia, setActivePinia } from 'pinia'
import { i18n } from '../i18n/index.js'
import { homesTransport, useHomesStore } from './homes.js'
import { DEFAULT_HOME_ID } from '../homes/officialHomes.js'

function setup(context) {
    setActivePinia(createPinia())
    i18n.global.locale.value = 'en'
    const sent = []
    const original = homesTransport.send
    homesTransport.send = async (config) => { sent.push(JSON.parse(JSON.stringify(config))) }
    context.after(() => { homesTransport.send = original })
    return { store: useHomesStore(), sent }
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
    const ids = store.allHomes.map((home) => home.id)
    assert.equal(ids.indexOf(id), ids.indexOf('classic') + 1)
    assert.equal(sent.length, 1)
    assert.equal(sent[0].homes[0].id, id)
})

test('official homes cannot be changed', (context) => {
    const { store, sent } = setup(context)
    store.renameHome('classic', 'Other')
    store.moveModule('classic', 0, 1)
    store.deleteHome('classic')
    store.addModule('classic', 'timeline')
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
    store.moveModule(id, 1, 0)
    assert.deepEqual(store.getHome(id).modules.map((module) => module.key), ['timeline', 'projects'])
    store.setModuleSpan(id, 'timeline', 2)
    assert.equal(store.getHome(id).modules[0].span, 2)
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
    store.moveModule('custom-x', 0, 2)
    assert.deepEqual(store.getHome('custom-x').modules.map((module) => module.key), ['b', 'future', 'c', 'a'])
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
    store.showHome('overview')
    assert.equal(store.currentHome.id, 'overview')
    store.setHomeHidden('overview', true)
    assert.ok(!store.switcherHomes.some((home) => home.id === 'overview'))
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
    store.applyConfig({ homes: [{ id: 'custom-r', name: 'Remote' }], defaultHomeId: 'custom-r' })
    assert.equal(store.defaultHomeId, 'custom-r')
    assert.equal(store.currentHome.name, 'Remote')
    assert.equal(sent.length, 0, 'applying a remote configuration sends nothing back')
})
