import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { createPinia, defineStore, setActivePinia } from 'pinia'
import * as Vue from 'vue'
import * as constants from '../constants.js'
import * as autoDeny from '../utils/autoDeny.js'

const source = readFileSync(new URL('./settings.js', import.meta.url), 'utf8')

// Run the real store with browser dependencies supplied at the module boundary.
// Node cannot resolve the production module's extensionless browser imports.
// The speech store stub records every value the settings store pushes into it.
function settingsModule(t, saved = {}) {
    let storage = JSON.stringify(saved)
    const sent = []
    const pushed = []
    const speech = { setFullDownload: value => pushed.push(value) }
    const noop = () => {}
    const modules = {
        pinia: { defineStore }, vue: Vue, '../constants': constants,
        '../utils/notificationSounds': { NOTIFICATION_SOUNDS: { NONE: 'none' } },
        './textToSpeech': { useTextToSpeechStore: () => speech },
        '../providers': { getRegisteredProviders: () => [], getProviderHelpers: noop },
        '../utils/theme': { setColorScheme: noop, setSystemSchemeChangeHandler: noop },
        '../utils/colorSchemeTransition': {}, '../utils/worktreePath': {}, '../utils/autoDeny': autoDeny, '../utils/publicOrigin': {},
        '../utils/originSettingsForm': {}, '../utils/compactHeight': { watchCompactHeight: noop },
        '../utils/reducedMotion': { applyReduceEffects: noop },
        '../i18n': { DEFAULT_LOCALE: 'en', isSupportedLocale: value => value === 'en', setLocale: noop },
        '../i18n/androidLocale.js': { interfaceLocaleState: Vue.ref(null) },
        '../composables/useWebSocket': { sendSyncedSettings: (...args) => sent.push(args) },
    }
    const code = source.slice(0, source.indexOf('// Pinia HMR support'))
        .replace(/^import\s+([\s\S]*?)\s+from\s+['"]([^'"]+)['"]/gm,
            (_, names, path) => `const ${names.replace(/\bas\b/g, ':')} = modules[${JSON.stringify(path)}]`)
        .replace(/\bexport /g, '')
        .replace(/import\(['"]([^'"]+)['"]\)/g,
            (_, path) => `Promise.resolve(modules[${JSON.stringify(path)}])`)
    const api = new Function('modules', 'localStorage', 'document', 'window', 'navigator', `${code}; return { useSettingsStore, applyDefaultSettings, initSettings }`)(
        modules, { getItem: () => storage, setItem: (_key, value) => { storage = value } },
        { documentElement: { style: {} } }, { matchMedia: () => ({ matches: false }) }, {},
    )
    const pinia = createPinia()
    setActivePinia(pinia)
    const scope = Vue.effectScope()
    t.after(() => scope.stop())
    return { ...api, sent, pushed, saved: () => JSON.parse(storage), init: () => scope.run(api.initSettings) }
}

test('the full download setting is local, validated, saved and pushed into the speech store', async t => {
    assert.equal(constants.SYNCED_SETTINGS_KEYS.has('speechFullDownload'), false)
    const api = settingsModule(t)
    const store = api.useSettingsStore()
    assert.equal(store.speechFullDownload, false)
    api.init()
    // The watcher is immediate: the speech store gets the value at init.
    assert.deepEqual(api.pushed, [false])

    store.setSpeechFullDownload('yes')
    assert.equal(store.speechFullDownload, false)

    store.setSpeechFullDownload(true)
    await Vue.nextTick()
    assert.deepEqual(api.pushed, [false, true])
    assert.equal(api.saved().speechFullDownload, true)
    // A synced change goes to the server without the local key.
    store.setTimelineSpeechFinalOnly(false)
    await Vue.nextTick()
    assert.equal(api.sent.at(-1)[0].timelineSpeechFinalOnly, false)
    assert.equal(api.sent.some(args => args.some(arg => arg && typeof arg === 'object' && 'speechFullDownload' in arg)), false)
})

test('a saved full download value comes back after a reload', async t => {
    const api = settingsModule(t, { speechFullDownload: true })
    const store = api.useSettingsStore()
    assert.equal(store.speechFullDownload, true)
    api.init()
    assert.deepEqual(api.pushed, [true])
})

test('an invalid saved full download value falls back to off', t => {
    const api = settingsModule(t, { speechFullDownload: 'true' })
    assert.equal(api.useSettingsStore().speechFullDownload, false)
})
