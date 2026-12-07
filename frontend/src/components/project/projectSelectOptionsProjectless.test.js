// ProjectSelectOptions offers the projectless project as its first option only
// when the caller asks for it (`includeProjectless`). The component script runs
// in an injected scope (style of projectActivityUi.test.js), then its template
// renders to a string to read the option order.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'
import { parse, compileTemplate } from '@vue/compiler-sfc'
import { createAppI18n } from '../../i18n/index.js'
import { flatProjectGroups } from '../../utils/projectTree.js'
import { splitProjectsByPriority } from '../../utils/projectSort.js'
import { PROJECTLESS_PROJECT_ID } from '../../constants.js'
// projectlessIcon.js resolves a public asset URL through a Vite-only import: inject a stand-in.
const PROJECTLESS_ICON_SRC = 'test:projectless-icon'

const { descriptor } = parse(readFileSync(new URL('./ProjectSelectOptions.vue', import.meta.url), 'utf8'))
const project = (id, fields = {}) => ({ id, name: id, directory: `/dev/${id}`, archived: false, stale: false, ...fields })
// The option names the group of the projectless sessions: the long name.
const names = { [PROJECTLESS_PROJECT_ID]: 'Projectless' }
const groupNames = { [PROJECTLESS_PROJECT_ID]: 'Projectless sessions' }
const store = { getProjectDisplayName: id => names[id] ?? id, getProjectGroupName: id => groupNames[id] ?? names[id] ?? id }

function setup(props) {
    const bindings = [...descriptor.scriptSetup.content.matchAll(/^(?:const|function) (\w+)/gm)].map(match => match[1])
    return runInNewContext(`${descriptor.scriptSetup.content.replace(/^import .*$/gm, '')}; ({ ${bindings.join(', ')} })`, {
        ...Vue, flatProjectGroups, useHomeDirectory: () => Vue.ref(null), splitProjectsByPriority, PROJECTLESS_PROJECT_ID, PROJECTLESS_ICON_SRC,
        defineProps: () => props, useDataStore: () => store,
    })
}

async function optionValues(props) {
    const state = setup(props)
    const compiled = compileTemplate({ source: descriptor.template.content, filename: 'ProjectSelectOptions.vue', id: 'projectless-options',
        compilerOptions: { mode: 'function', isCustomElement: tag => tag.startsWith('wa-') } })
    assert.deepEqual(compiled.errors, [])
    const render = new Function('Vue', compiled.code)(Vue)
    const i18n = createAppI18n()
    const app = Vue.createSSRApp({ render() {
        // The SFC compiler exposes the script imports to the template: so does this context.
        return render.call(this, Vue.proxyRefs({ ...state, ...props, PROJECTLESS_PROJECT_ID, PROJECTLESS_ICON_SRC, $t: i18n.global.t }), [])
    } })
    for (const name of ['ProjectBadge', 'ProjectMark', 'WorktreeSelectOptions', 'AggregatedProcessIndicator', 'CodeCommentsIndicator']) {
        app.component(name, { render() { return Vue.h('span') } })
    }
    const html = await renderToString(app.use(i18n))
    return { html, values: [...html.matchAll(/<wa-option[^>]*?\bvalue="([^"]*)"/g)].map(match => match[1]) }
}

const baseProps = (fields = {}) => ({
    projects: [project('alpha'), project('beta'), project('tree', { name: null, directory: '/dev/x/tree' })],
    showProcessIndicator: false, priorityProjectIds: null, priorityLabel: null, priorityColor: null,
    includeWorktrees: false, onlyWorktreeIds: null, disabledProjectIds: null, includeProjectless: false,
    ...fields,
})

test('without the prop the options list only the given projects', async () => {
    const { values } = await optionValues(baseProps())
    assert.deepEqual(values, ['alpha', 'beta', 'tree'])
})

test('with the prop the first option is the projectless project, with its group name as label', async () => {
    const { values, html } = await optionValues(baseProps({ includeProjectless: true }))
    assert.deepEqual(values, [PROJECTLESS_PROJECT_ID, 'alpha', 'beta', 'tree'])
    assert.match(html, new RegExp(`<wa-option[^>]*value="${PROJECTLESS_PROJECT_ID}"[^>]*label="Projectless sessions"|<wa-option[^>]*label="Projectless sessions"[^>]*value="${PROJECTLESS_PROJECT_ID}"`))
})

test('the projectless option comes before a workspace priority section', async () => {
    const { values } = await optionValues(baseProps({ includeProjectless: true, priorityProjectIds: ['beta'], priorityLabel: 'WS projects' }))
    assert.equal(values[0], PROJECTLESS_PROJECT_ID)
    assert.deepEqual(values.filter(Boolean).slice(1), ['beta', 'alpha', 'tree'])
})

test('the projectless option stays alone with no project to list', async () => {
    const { values } = await optionValues(baseProps({ includeProjectless: true, projects: [] }))
    assert.deepEqual(values, [PROJECTLESS_PROJECT_ID])
})

test('the prop defaults to false', () => {
    const source = descriptor.scriptSetup.content
    assert.match(source, /includeProjectless:\s*\{\s*type:\s*Boolean,\s*default:\s*false/)
})
