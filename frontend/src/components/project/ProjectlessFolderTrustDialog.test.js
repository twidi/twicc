// ProjectlessFolderTrustDialog shows the trust decision of a projectless session
// folder. The component script runs in an injected scope (style of
// projectSelectOptionsProjectless.test.js) with a fake `apiFetch`, `open()` reads
// the folder, then the template renders to a string (SSR, `renderToString`).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'
import { parse, compileTemplate } from '@vue/compiler-sfc'
import { createAppI18n, loadLocaleMessages } from '../../i18n/index.js'
import { localUiMessage } from '../../i18n/uiMessages.js'
import { remoteUiMessage } from '../../i18n/remoteMessages.js'
import { resolveUiMessageWithComposer } from '../../i18n/uiMessageRenderer.js'

// The error test renders in French; production loads catalogs on demand.
await loadLocaleMessages('fr')

const { descriptor } = parse(readFileSync(new URL('./ProjectlessFolderTrustDialog.vue', import.meta.url), 'utf8'))
const compiled = compileTemplate({
    source: descriptor.template.content, filename: 'ProjectlessFolderTrustDialog.vue', id: 'projectless-folder-trust',
    compilerOptions: { mode: 'function', isCustomElement: tag => tag.startsWith('wa-') },
})
assert.deepEqual(compiled.errors, [])
const renderTemplate = new Function('Vue', compiled.code)(Vue)
const bindings = [...descriptor.scriptSetup.content.matchAll(/^(?:const|let|async function|function) (\w+)/gm)].map(match => match[1])

const escaped = text => text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&#39;')
const response = (status, body) => ({ ok: status < 400, status, json: async () => body })

/**
 * Open the dialog on a fake backend answer and render it.
 * @param {object} answer - the GET response (status + body)
 * @returns {Promise<{html: string, requests: string[]}>}
 */
async function openAndRender(answer, locale = 'en') {
    const i18n = createAppI18n(locale)
    const requests = []
    const apiFetch = async (url) => {
        requests.push(url)
        return response(answer.status ?? 200, answer.body)
    }
    const resolveUiMessage = message => resolveUiMessageWithComposer(message, i18n.global)
    let state
    const app = Vue.createSSRApp({
        async setup() {
            // useId() needs a component instance: run the script inside setup.
            state = runInNewContext(`${descriptor.scriptSetup.content.replace(/^import .*$/gm, '')}; ({ ${bindings.join(', ')} })`, {
                ...Vue, apiFetch, localUiMessage, remoteUiMessage, resolveUiMessage, defineExpose: () => {},
            })
            await state.open('session-1')
            // The SFC compiler exposes the script imports to the template: so does this context.
            return () => renderTemplate.call(null, Vue.proxyRefs({ ...state, resolveUiMessage, $t: i18n.global.t }), [])
        },
    })
    app.component('ProjectlessPathText', { props: ['path'], render() { return Vue.h('span', { class: 'path' }, this.path) } })
    const html = await renderToString(app.use(i18n))
    return { html, requests }
}

const folder = (fields = {}) => ({ path: '/data/projectless/abc123', trusted: false, session_count: 1, ...fields })

test('open reads the folder decision of the session', async () => {
    const { requests, html } = await openAndRender({ body: folder() })
    assert.deepEqual(requests, ['/api/projectless/folder-trust/?session_id=session-1'])
    assert.match(html, /<span class="path[^"]*">\/data\/projectless\/abc123<\/span>/)
})

test('the session count sentence is always present', async () => {
    const one = await openAndRender({ body: folder({ session_count: 1 }) })
    assert.match(one.html, /1 session uses this folder\./)
    const three = await openAndRender({ body: folder({ session_count: 3 }) })
    assert.match(three.html, /3 sessions use this folder\./)
})

test('the "applies to all" sentence appears only when several sessions share the folder', async () => {
    const i18n = createAppI18n('en')
    assert.ok(i18n.global.te('session.projectless.folderTrustAppliesToAll', 'en'))
    const sentence = i18n.global.t('session.projectless.folderTrustAppliesToAll')
    assert.ok(!(await openAndRender({ body: folder({ session_count: 1 }) })).html.includes(escaped(sentence)))
    assert.ok((await openAndRender({ body: folder({ session_count: 2 }) })).html.includes(escaped(sentence)))
})

test('the two choices use the existing trust labels, and the current decision is selected', async () => {
    const i18n = createAppI18n('en')
    const trusted = i18n.global.t('project.trust.options.trusted')
    const untrusted = i18n.global.t('project.trust.options.untrusted')
    const { html } = await openAndRender({ body: folder({ trusted: true }) })
    const radios = [...html.matchAll(/<wa-radio value="(\w+)"[^>]*>([^<]*)<\/wa-radio>/g)].map(m => [m[1], m[2].trim()])
    assert.deepEqual(radios, [['trusted', trusted], ['untrusted', untrusted]])
    assert.match(html, /<wa-radio-group[^>]*value="trusted"/)
    const other = await openAndRender({ body: folder({ trusted: false }) })
    assert.match(other.html, /<wa-radio-group[^>]*value="untrusted"/)
})

test('a backend error is shown in a danger callout, in the current language', async () => {
    const body = {
        error: 'This session has no session folder',
        ui_message: { key: 'backend.sessions.no_session_folder', params: {} },
    }
    const { html } = await openAndRender({ status: 404, body }, 'fr')
    const i18n = createAppI18n('fr')
    assert.match(html, /<wa-callout variant="danger"/)
    assert.ok(html.includes(escaped(i18n.global.t('backend.sessions.no_session_folder'))))
    assert.doesNotMatch(html, /<wa-radio-group/)
})
