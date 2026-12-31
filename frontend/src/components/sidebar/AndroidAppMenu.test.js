import { test } from 'node:test'
import { localUiError, localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { parse, compileScript, compileTemplate } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createAppI18n } from '../../i18n/index.js'

const state = { version: '0.4.0', engine: 'GeckoView 159', activeInstanceId: 'a', instances: [
    { id: 'a', name: 'Phone', address: 'https://phone.example' },
    { id: 'b', name: 'Computer', address: 'https://computer.example' },
] }
async function load(nativeState = state, forceFixed = false, backendVersion = '1.96.2', expectedVersion = state.version) {
    const source = readFileSync(new URL('./AndroidAppMenu.vue', import.meta.url), 'utf8')
    const { descriptor } = parse(source)
    const hooks = {}, calls = [], emitted = []
    // Like the native bridge, a visibility reply carries the pending share id only.
    const native = { state: nativeState, visibility: nativeState?.share ? { share: { id: nativeState.share.id } } : null }
    const document = { visibilityState: 'visible', addEventListener() {}, removeEventListener() {} }
    const client = { onStateChanged(fn) { hooks.stateChanged = fn; return () => { hooks.stateChanged = null } }, async request(command, args) {
        calls.push([command, args])
        if (command === 'getState') {
            if (!native.state) throw new Error('Unavailable')
            return native.state
        }
        if (command === 'menuVisibility') return native.visibility
        if (command === 'closeApp' && native.closeError) throw native.closeError
    } }
    const script = compileScript(descriptor, { id: 'menu' }).content
        .replace(/^import .*$/gm, '').replace('export default', 'const component =')
    const component = runInNewContext(`${script}; component`, {
        useI18n: () => createAppI18n().global, ...Vue, localUiError, localUiMessage, resolveUiMessage, markAndroidApp() {}, observeAndroidPush() {}, disposeAndroidPush() {}, BrandLogo: {}, getAndroidAppClient: () => client,
        watchAndroidMenuPlacement: (_, onTarget) => {
            hooks.target = onTarget
            onTarget('#rail-anchor')
            return { refresh() {}, stop() {} }
        },
        onMounted: fn => { hooks.mount = fn }, onBeforeUnmount: fn => { hooks.unmount = fn },
        __TWICC_ANDROID_VERSION__: expectedVersion,
        window: { addEventListener() {}, removeEventListener() {}, getComputedStyle: button => ({ visibility: button.visibility }) },
        document,
        setInterval: fn => { hooks.heartbeat = fn; return 1 }, clearInterval() {}, IntersectionObserver: undefined,
    })
    const props = Vue.reactive({ forceFixed, backendVersion, sessionId: null, sessionReady: false })
    const ctx = component.setup(props, { expose() {}, emit: (event, value) => { emitted.push([event, value]) } })
    await hooks.mount()
    const compiled = compileTemplate({ source: descriptor.template.content, filename: 'AndroidAppMenu.vue', id: 'menu',
        compilerOptions: { mode: 'function', isCustomElement: tag => tag.startsWith('wa-') } })
    assert.deepEqual(compiled.errors, [])
    const render = runInNewContext(`(function() { ${compiled.code} })()`, { Vue })
    async function html() {
        const app = Vue.createSSRApp({ render, data: () => ({ ...ctx, ...props }) })
        app.use(createAppI18n())
        app.component('BrandLogo', { render: () => Vue.h('svg', { 'data-logo': 'twicc' }) })
        app.config.warnHandler = () => {}
        const context = {}
        const output = await renderToString(app, context)
        return output + Object.values(context.teleports ?? {}).join('')
    }
    return { ctx, calls, hooks, html, document, props, native, emitted }
}
const settle = () => new Promise(resolve => setImmediate(resolve))
test('ordinary browser renders no Android control and starts no heartbeat', async () => {
    const { html, calls, hooks } = await load(null)
    assert.doesNotMatch(await html(), /Android app menu|wa-dropdown|wa-dialog/)
    assert.deepEqual(calls.map(([command]) => command), ['getState'])
    assert.equal(hooks.stateChanged, undefined)
    hooks.unmount()
})
test('the exact Android version needs no compatibility warning', async () => {
    const { ctx, html, hooks } = await load(state)
    assert.equal(ctx.compatibilityOpen.value, false)
    assert.doesNotMatch(await html(), /Rebuild the Android app/)
    hooks.unmount()
})
test('an older APK shows the rebuild instructions and explains how to close manually', async () => {
    const { ctx, html, hooks } = await load(state, false, '1.96.2', '0.5.50')
    assert.equal(ctx.compatibilityOpen.value, true)
    const output = await html()
    assert.match(output, /Installed version: 0\.4\.0\. Expected version: 0\.5\.50\./)
    assert.match(output, /blob\/v1\.99\.2\/android\/README\.md#build-and-install/)
    assert.match(output, /recent apps screen/)
    assert.match(output, /Stay in the app/)
    assert.doesNotMatch(output, /Close the app/)
    let prevented = false
    ctx.preventCompatibilityDismissal({ preventDefault() { prevented = true } })
    assert.equal(prevented, true)
    ctx.compatibilityAccepted.value = true
    await ctx.refreshState()
    assert.equal(ctx.compatibilityOpen.value, false)
    hooks.unmount()
})
test('a newer APK also warns and can close through the native bridge', async () => {
    const { ctx, calls, html, hooks, native } = await load({ ...state, version: '0.5.51', capabilities: { closeApp: 1 } }, false, '1.96.2', '0.5.50')
    assert.equal(ctx.compatibilityOpen.value, true)
    assert.match(await html(), /Close the app/)
    assert.doesNotMatch(await html(), /recent apps screen/)
    native.closeError = new Error('Unavailable')
    await ctx.closeAndroidApp()
    assert.match(await html(), /recent apps screen/)
    assert.equal(ctx.compatibilityOpen.value, true)
    native.closeError = null
    await ctx.closeAndroidApp()
    assert.equal(calls.at(-1)[0], 'closeApp')
    hooks.unmount()
})
test('clipboard diagnostics are available only on a supporting Android app', async () => {
    const oldApp = await load()
    assert.doesNotMatch(await oldApp.html(), /Get terminal clipboard diagnostics/)
    oldApp.hooks.unmount()
    const supported = await load({ ...state, capabilities: { terminalClipboardDiagnostics: 1 } })
    assert.match(await supported.html(), /Get terminal clipboard diagnostics/)
    await supported.ctx.selectAction({ detail: { item: { value: 'copyTerminalClipboardDiagnostics' } } })
    assert.equal(supported.calls.at(-1)[0], 'copyTerminalClipboardDiagnostics')
    supported.hooks.unmount()
})
test('a native state change reads the pending notification immediately without waiting for the heartbeat', async () => {
    const { calls, hooks } = await load()
    calls.length = 0
    assert.equal(typeof hooks.stateChanged, 'function')
    hooks.stateChanged()
    assert.equal(calls[0][0], 'menuVisibility')
    hooks.unmount()
    assert.equal(hooks.stateChanged, null)
})
test('session reports wait for loaded content and clear immediately on navigation or a loading error', async () => {
    const { props, calls, hooks } = await load()
    props.sessionId = 'a'
    await Vue.nextTick()
    hooks.heartbeat()
    assert.equal(calls.at(-1)[1].sessionId, null)
    props.sessionReady = true
    await Vue.nextTick()
    assert.equal(calls.at(-1)[1].sessionId, 'a')
    props.sessionId = 'b'; props.sessionReady = false
    await Vue.nextTick()
    assert.equal(calls.at(-1)[1].sessionId, null)
    props.sessionReady = true
    await Vue.nextTick()
    assert.equal(calls.at(-1)[1].sessionId, 'b')
    props.sessionReady = false
    await Vue.nextTick()
    assert.equal(calls.at(-1)[1].sessionId, null)
    hooks.unmount()
})
test('native menu renders saved instances, active marker, app details, and actions', async () => {
    const { html, hooks } = await load()
    const output = await html()
    for (const text of ['Android app menu', 'TwiCC 1.96.2', 'Android 0.4.0', 'Phone', 'Computer',
        'https://computer.example', 'Active', 'Manage instances', 'Reload page', 'Force refresh', 'Open in browser']) {
        assert.ok(output.includes(text), text)
    }
    assert.match(output, /value="instance:a"[^>]*checked[^>]*disabled/)
    assert.match(output, /value="instance:b"/)
    assert.match(output, /data-logo="twicc"/)
    assert.doesNotMatch(output, /GeckoView 159/)
    hooks.unmount()
})

test('Copy current URL needs the copyUrl capability and sends its command', async () => {
    const old = await load()
    assert.doesNotMatch(await old.html(), /Copy current URL/)
    old.hooks.unmount()
    const { ctx, calls, html, hooks } = await load({ ...state, capabilities: { copyUrl: 1 } })
    assert.match(await html(), /Copy current URL/)
    await ctx.selectAction({ detail: { item: { value: 'copyUrl' } } })
    assert.ok(calls.some(([command]) => command === 'copyUrl'))
    hooks.unmount()
})

test('the menu has no manual push setup action', async () => {
    const supported = await load()
    assert.doesNotMatch(await supported.html(), /Set up push test|pushProbe/)
    supported.hooks.unmount()
})

test('Server home follows the menu placement while both versions stay visible', async () => {
    const { hooks, html, props } = await load()
    let output = await html()
    assert.match(output, /TwiCC 1\.96\.2/)
    assert.match(output, /Android 0\.4\.0/)
    assert.doesNotMatch(output, /Server home/)
    props.forceFixed = true
    output = await html()
    assert.match(output, /TwiCC 1\.96\.2/)
    assert.match(output, /Android 0\.4\.0/)
    assert.match(output, /Server home/)
    hooks.target(null)
    assert.match(await html(), /Server home/)
    props.backendVersion = '1.97.0'
    assert.match(await html(), /TwiCC 1\.97\.0/)
    hooks.unmount()
})
test('menu dispatches a saved UUID and confirms force refresh before sending the command', async () => {
    const { ctx, calls, hooks } = await load()
    ctx.confirmDialog.value = { open: false }
    await ctx.selectAction({ detail: { item: { value: 'instance:b' } } })
    assert.ok(calls.some(([command, args]) => command === 'switchInstance' && args.instanceId === 'b'))
    await ctx.selectAction({ detail: { item: { value: 'forceRefresh' } } })
    assert.equal(ctx.confirmDialog.value.open, true)
    assert.ok(!calls.some(([command]) => command === 'forceRefresh'))
    await ctx.confirmForceRefresh()
    assert.ok(calls.some(([command]) => command === 'forceRefresh'))
    hooks.unmount()
})

test('lease reports only a visible trigger and releases its owner on unmount', async () => {
    const { ctx, calls, hooks, document } = await load(state, true)
    ctx.trigger.value = { isConnected: true, visibility: 'visible', getBoundingClientRect: () => ({ width: 36, height: 36 }) }
    hooks.heartbeat()
    assert.equal(calls.at(-1)[1].visible, true)
    const owner = calls.at(-1)[1].owner
    ctx.trigger.value.visibility = 'hidden'
    hooks.heartbeat()
    assert.equal(calls.at(-1)[1].visible, false)
    ctx.trigger.value.visibility = 'visible'
    document.visibilityState = 'hidden'
    hooks.heartbeat()
    assert.equal(calls.at(-1)[1].visible, false)
    document.visibilityState = 'visible'
    hooks.heartbeat()
    assert.equal(calls.at(-1)[1].visible, true)
    hooks.unmount()
    assert.equal(calls.at(-1)[1].visible, false)
    assert.equal(calls.at(-1)[1].owner, owner)
})

test('hiding the rail removes the web trigger and keeps the native fallback hidden', async () => {
    const { calls, hooks, html, props } = await load()
    assert.match(await html(), /aria-label="Android app menu"/)
    assert.doesNotMatch(await html(), /android-app-menu-host--fixed/)

    hooks.target(null)
    assert.doesNotMatch(await html(), /aria-label="Android app menu"/)
    hooks.heartbeat()
    assert.equal(calls.at(-1)[1].visible, true)

    hooks.target('#rail-anchor')
    assert.match(await html(), /aria-label="Android app menu"/)

    props.forceFixed = true
    assert.match(await html(), /android-app-menu-host--fixed/)
    hooks.unmount()
})

test('every menu visibility request declares share support', async () => {
    const { calls, hooks } = await load()
    hooks.heartbeat()
    hooks.stateChanged()
    hooks.unmount()
    const requests = calls.filter(([command]) => command === 'menuVisibility')
    assert.ok(requests.length >= 3)
    assert.ok(requests.every(([, args]) => args.share === 1))
    assert.equal(calls.at(-1)[0], 'menuVisibility')
    assert.equal(calls.at(-1)[1].visible, false)
})

test('a new share id from the heartbeat re-reads the state and emits it', async () => {
    const { calls, hooks, native, emitted } = await load()
    await settle()
    assert.deepEqual(emitted, [['share', null]])
    const share = { id: 's1', files: [{ name: 'a.png', size: 3 }], hasText: false }
    native.state = { ...state, share }
    native.visibility = { share: { id: 's1' } }
    calls.length = 0
    hooks.heartbeat()
    await settle()
    assert.deepEqual(calls.map(([command]) => command), ['menuVisibility', 'getState'])
    assert.deepEqual(emitted.at(-1), ['share', share])
    // The same id again needs no new state read.
    calls.length = 0
    hooks.heartbeat()
    await settle()
    assert.deepEqual(calls.map(([command]) => command), ['menuVisibility'])
    assert.equal(emitted.length, 2)
    const next = { id: 's2', files: [], hasText: true }
    native.state = { ...state, share: next }
    native.visibility = { share: { id: 's2' } }
    hooks.heartbeat()
    await settle()
    assert.deepEqual(emitted.at(-1), ['share', next])
    hooks.unmount()
})

test('a heartbeat without share emits null', async () => {
    const share = { id: 's1', files: [], hasText: true }
    const { hooks, native, emitted } = await load({ ...state, share })
    await settle()
    assert.deepEqual(emitted, [['share', share]])
    hooks.heartbeat()
    await settle()
    assert.equal(emitted.length, 1)
    native.state = state
    native.visibility = {}
    hooks.heartbeat()
    await settle()
    assert.deepEqual(emitted.at(-1), ['share', null])
    hooks.heartbeat()
    await settle()
    native.visibility = null
    hooks.heartbeat()
    await settle()
    assert.equal(emitted.length, 2)
    hooks.unmount()
})
