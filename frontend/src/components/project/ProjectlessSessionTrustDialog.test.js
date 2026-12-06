// ProjectlessSessionTrustDialog shows the trust decision of a projectless
// session. The component script runs in an injected scope (style of
// projectSelectOptionsProjectless.test.js) with a fake `apiFetch`, `open()` reads
// the decision, then the template renders to a string (SSR, `renderToString`).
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

// The French tests render in French; production loads catalogs on demand.
await loadLocaleMessages('fr')

const source = readFileSync(new URL('./ProjectlessSessionTrustDialog.vue', import.meta.url), 'utf8')
const { descriptor } = parse(source)
const compiled = compileTemplate({
    source: descriptor.template.content, filename: 'ProjectlessSessionTrustDialog.vue', id: 'projectless-session-trust',
    compilerOptions: { mode: 'function', isCustomElement: tag => tag.startsWith('wa-') },
})
assert.equal(compiled.errors.length, 0)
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
    const html = await renderToString(app.use(i18n))
    return { html, requests }
}

// The backend still sends the internal folder fields: the dialog must not show them.
const decision = (fields = {}) => ({ path: '/data/projectless/abc123', trusted: false, session_count: 3, ...fields })

test('open reads the trust decision of the session', async () => {
    const { requests } = await openAndRender({ body: decision() })
    assert.equal(requests.length, 1)
    assert.equal(requests[0], '/api/projectless/folder-trust/?session_id=session-1')
})

test('one switch, labeled and described with the shared trust texts, reflects the decision', async () => {
    const i18n = createAppI18n('en')
    const label = i18n.global.t('session.projectless.trustSwitch')
    const description = i18n.global.t('session.projectless.trustDescription')
    assert.equal(label, 'Trust this session')
    assert.equal(description, 'When you trust a session, Claude Code and Codex load the configuration found in its files (settings, hooks, MCP servers…) and every permission mode is allowed. If not, this configuration is ignored and the modes without guardrails are blocked.')
    assert.equal(createAppI18n('fr').global.t('session.projectless.trustSwitch'), 'Faire confiance à cette session')

    const trusted = (await openAndRender({ body: decision({ trusted: true }) })).html
    assert.equal(trusted.match(/<wa-switch/g)?.length, 1)
    assert.match(trusted, /<wa-switch[^>]*\schecked[\s>=]/)
    assert.ok(trusted.includes(`hint="${escaped(description)}"`))
    assert.ok(trusted.includes(`>${escaped(label)}</wa-switch>`))

    const untrusted = (await openAndRender({ body: decision({ trusted: false }) })).html
    assert.doesNotMatch(untrusted, /<wa-switch[^>]*\schecked[\s>=]/)
})

test('the dialog shows no path, no session count and no radio choice', async () => {
    const { html } = await openAndRender({ body: decision() })
    assert.ok(!html.includes('abc123'))
    assert.ok(!html.includes('/data/projectless'))
    assert.doesNotMatch(html, /<wa-radio/)
    assert.doesNotMatch(html, /\b3 sessions?\b/)
    assert.doesNotMatch(html.toLowerCase(), /folder/)
})

test('the title and the menu entry use the session wording, in English and French', () => {
    const en = createAppI18n('en').global
    assert.equal(en.t('session.projectless.trustTitle'), 'Session trust')
    assert.equal(en.t('session.projectless.trust'), 'Trust…')
    const fr = createAppI18n('fr').global
    assert.equal(fr.t('session.projectless.trustTitle'), 'Confiance de la session')
    assert.equal(fr.t('session.projectless.trust'), 'Confiance…')
    assert.ok(source.includes(':label="$t(\'session.projectless.trustTitle\')"'))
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
    assert.doesNotMatch(html, /<wa-switch/)
})

test('the load and save fallback messages name the session trust', () => {
    const i18n = createAppI18n('en')
    assert.equal(i18n.global.t('session.projectless.trustLoadFailed'), 'Failed to load the session trust.')
    assert.equal(i18n.global.t('session.projectless.trustSaveFailed'), 'Failed to save the session trust.')
})
