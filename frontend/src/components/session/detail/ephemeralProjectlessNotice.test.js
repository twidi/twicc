// The callout of a running ephemeral projectless entry adds one line: the files of
// its folder are deleted when the run ends, unless another session uses the folder
// (docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.5, scenario 59).
// SessionItemsList.vue is not mountable under node --test: the callout markup is
// compiled with the app's template compiler and rendered to a string.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileTemplate } from '@vue/compiler-sfc'
import * as vue from 'vue'
import { renderToString } from '@vue/server-renderer'
import { isProjectlessSession } from '../../../utils/projectless.js'
import { PROJECTLESS_PROJECT_ID } from '../../../constants.js'
import { createAppI18n, loadLocaleMessages } from '../../../i18n/index.js'

await loadLocaleMessages('fr')

const { descriptor } = parse(readFileSync(new URL('./SessionItemsList.vue', import.meta.url), 'utf8'))
const template = descriptor.template.content
const script = descriptor.scriptSetup.content

/** The `<wa-callout class="ephemeral-notice">` markup of the template. */
function calloutSource() {
    const marker = template.indexOf('class="ephemeral-notice"')
    assert.ok(marker >= 0, 'missing ephemeral callout')
    const start = template.lastIndexOf('<wa-callout', marker)
    const end = template.indexOf('</wa-callout>', marker) + '</wa-callout>'.length
    return template.slice(start, end)
}

/** Compile the callout as the build does (default whitespace: 'condense') into a render function. */
function calloutRender() {
    const { code, errors } = compileTemplate({
        source: calloutSource(), filename: 'callout.vue', id: 'callout',
        compilerOptions: { isCustomElement: tag => tag.startsWith('wa-') },
    })
    assert.deepEqual(errors, [])
    const body = code.replace(/^import \{([^}]*)\} from "vue"$/m, (_, names) => `const {${names.replace(/ as /g, ': ')}} = vue`)
        .replace(/^export function render/m, 'return function render')
    return new Function('vue', body)(vue)
}

async function renderCallout(session, locale = 'en') {
    const i18n = createAppI18n(locale)
    const app = vue.createSSRApp({
        render: calloutRender(),
        setup: () => ({
            session,
            isEphemeral: true,
            ephemeralNotice: { variant: 'brand', text: i18n.global.t('session.ephemeral.running', { provider: 'Codex' }) },
            isProjectlessSession,
            settingsStore: { areCostsShown: false },
            n: String,
        }),
    })
    app.use(i18n)
    const html = await renderToString(app)
    const entities = { '&#39;': "'", '&quot;': '"', '&lt;': '<', '&gt;': '>', '&amp;': '&' }
    return html.replace(/<!--[\s\S]*?-->/g, '').replace(/<[^>]+>/g, '').replace(/&(#39|quot|lt|gt|amp);/g, entity => entities[entity])
}

const running = { id: 's', project_id: PROJECTLESS_PROJECT_ID, ephemeral: true, ephemeralPhase: 'running' }

for (const locale of ['en', 'fr']) {
    test(`${locale}: the running callout of a projectless entry adds the folder sentence after a space`, async () => {
        const t = createAppI18n(locale).global.t
        const text = await renderCallout(running, locale)
        const status = t('session.ephemeral.running', { provider: 'Codex' })
        const notice = t('session.ephemeral.projectlessFolderNotice')
        assert.ok(text.includes(`${status} ${notice}`), text)
    })
}

test('the folder sentence shows only for a running projectless entry', async () => {
    const notice = createAppI18n('en').global.t('session.ephemeral.projectlessFolderNotice')
    assert.ok(!(await renderCallout({ ...running, project_id: '-project' })).includes(notice))
    assert.ok(!(await renderCallout({ ...running, ephemeralPhase: 'done' })).includes(notice))
    assert.match(script, /import \{ isProjectlessSession \} from '\.\.\/\.\.\/\.\.\/utils\/projectless\.js'/)
})
