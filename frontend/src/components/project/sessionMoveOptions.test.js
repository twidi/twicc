import { readFileSync } from 'node:fs'
import assert from 'node:assert/strict'
import test from 'node:test'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import { createAppI18n } from '../../i18n/index.js'
import { computeProjectDisplayName, createProjectNameComparator } from '../../utils/projectActivity.js'
import { splitProjectsByPriority } from '../../utils/projectSort.js'
import { flatProjectGroups } from '../../utils/projectTree.js'
import { worktreeLabel } from '../../utils/worktree.js'
import { moveProjectOptions, resolveMoveTrust } from './sessionMoveOptions.js'

const read = file => readFileSync(new URL(file, import.meta.url), 'utf8')
const project = (id, fields = {}) => ({ id, name: id, directory: `/dev/${id}`, ...fields })
const worktree = (id, parent) => project(id, { worktree_of: parent })
const index = rows => Object.fromEntries(rows.map(row => [row.id, row]))

// Use the production components, replacing only browser-dependent imports.
function component(file, bindings = {}) {
    const { descriptor, errors } = parse(read(file), { filename: file })
    assert.deepEqual(errors, [], file)
    const script = compileScript(descriptor, { id: file })
    const template = compileTemplate({
        source: descriptor.template.content, filename: file, id: file,
        compilerOptions: {
            mode: 'function', isCustomElement: tag => tag.startsWith('wa-'), bindingMetadata: script.bindings,
        },
    })
    assert.deepEqual(template.errors, [], file)
    const imports = { ...Vue, ...bindings }
    const source = script.content.replace(/^import .*$/gm, '').replace('export default', 'return')
    return {
        ...new Function(...Object.keys(imports), source)(...Object.values(imports)),
        render: new Function('Vue', template.code)(Vue),
    }
}

function mount(Component, props) {
    const node = (tag, text = '') => ({
        tag, text, props: {}, children: [], parent: null, listeners: {},
        addEventListener(event, listener) { this.listeners[event] = listener },
    })
    const remove = child => {
        child.parent.children.splice(child.parent.children.indexOf(child), 1)
        child.parent = null
    }
    const renderer = Vue.createRenderer({
        createElement: node,
        createText: text => node('#text', text),
        createComment: () => node('#comment'),
        setText: (el, text) => { el.text = text },
        setElementText: (el, text) => { el.text = text },
        parentNode: el => el.parent,
        nextSibling: el => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
        patchProp: (el, key, old, value) => { el.props[key] = value },
        insert(el, parent, anchor = null) {
            if (el.parent) remove(el)
            parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, el)
            el.parent = parent
        },
        remove,
    })
    const root = node('#root')
    const app = renderer.createApp({ render: () => Vue.h(Component, props()) })
    const i18n = createAppI18n()
    app.use(i18n)
    app.mount(root)
    return { root, t: i18n.global.t, unmount: () => app.unmount() }
}

function rows(node, tag) {
    return [...(node.tag === tag ? [node] : []), ...node.children.flatMap(child => rows(child, tag))]
}

function content(node) {
    return node.text + node.children.map(content).join('')
}

function picker(projectsById, props) {
    const useDataStore = () => ({
        getProjectDisplayName: id => computeProjectDisplayName(projectsById[id]),
        getWorktreesOf: id => Object.values(projectsById).filter(project => project.worktree_of === id),
    })
    const ProjectBadge = { props: ['projectId'], render() { return Vue.h('span', this.projectId) } }
    const ProjectSelectOptions = component('./ProjectSelectOptions.vue', {
        useDataStore, splitProjectsByPriority, flatProjectGroups, useHomeDirectory: () => Vue.ref(null), ProjectBadge,
        WorktreeSelectOptions: component('./WorktreeSelectOptions.vue', { useDataStore, worktreeLabel, ProjectBadge }),
        AggregatedProcessIndicator: { render: () => null }, CodeCommentsIndicator: { render: () => null },
        ProjectMark: { render: () => null }, PROJECTLESS_PROJECT_ID: 'projectless', PROJECTLESS_ICON_SRC: 'test:projectless-icon',
    })
    const ProjectTargetSelect = component('./ProjectTargetSelect.vue', {
        ProjectSelectOptions, useProjectMark: () => ({}), ProjectMark: { render: () => null },
    })
    return mount(ProjectTargetSelect, () => props)
}

function projectRows(root) {
    return rows(root, 'wa-option').filter(row => row.props.value)
}

function selectableIds(root) {
    return projectRows(root).filter(row => !row.props.disabled).map(row => row.props.value)
}

test('eligible hosts join selectable and grouping parents with their own permissions', () => {
    const projects = index([
        project('source'), project('destination'), project('missing-parent', { directory: null, stale: true }),
        worktree('sibling', 'missing-parent'), project('archived', { archived: true }),
    ])
    const options = moveProjectOptions(projects, ['destination', 'sibling'], undefined,
        ['source', 'missing-parent', 'archived', 'sibling', 'unknown'])
    assert.deepEqual(options.projects.map(row => row.id), ['source', 'destination', 'missing-parent'])
    assert.deepEqual(options.disabledProjectIds, new Set(['source', 'missing-parent']))
    assert.deepEqual(options.worktreeParentIds, new Set(['source']))
    assert.deepEqual(options.onlyWorktreeIds, new Set(['sibling']))
})

test('a current worktree can move to its eligible parent or a sibling', () => {
    const projects = index([project('parent'), worktree('current', 'parent'), worktree('sibling', 'parent')])
    const options = moveProjectOptions(projects, ['parent', 'sibling'], undefined, ['parent'])
    assert.deepEqual(options.projects, [projects.parent])
    assert.deepEqual(options.disabledProjectIds, new Set())
    assert.deepEqual(options.worktreeParentIds, new Set(['parent']))
    assert.deepEqual(options.onlyWorktreeIds, new Set(['sibling']))
})

test('source repository lists two worktrees but cannot be selected', context => {
    const projects = index([
        project('source'), worktree('one', 'source'), worktree('two', 'source'), worktree('excluded', 'source'),
        project('z-other'), project('a-other'), project('empty'), worktree('unavailable', 'empty'),
    ])
    const options = moveProjectOptions(projects, ['z-other', 'two', 'one', 'a-other'], createProjectNameComparator())
    assert.deepEqual(options.projects.map(row => row.id), ['a-other', 'source', 'z-other'])
    assert.deepEqual(options.disabledProjectIds, new Set(['source']))
    assert.deepEqual(options.onlyWorktreeIds, new Set(['two', 'one']))
    const view = picker(projects, options)
    context.after(view.unmount)
    const source = projectRows(view.root).find(row => row.props.value === 'source')
    assert.equal(source.props.disabled, true)
    assert.equal(source.props.label, 'source')
    assert.equal(content(source), 'source')
    assert.deepEqual(selectableIds(view.root), ['a-other', 'one', 'two', 'z-other'])
    const header = rows(view.root, 'wa-option').find(row => row.props.class === 'worktrees-header-option')
    assert.equal(content(header).trim(), view.t('project.worktrees.count', { count: 2 }))
})

test('current worktree leaves its parent and sibling selectable', context => {
    const projects = index([
        project('parent', { name: null }), worktree('current', 'parent'), worktree('sibling', 'parent'),
        project('priority'), worktree('priority-child', 'priority'), worktree('priority-excluded', 'priority'),
        project('tree-group', { name: null }), worktree('tree-child', 'tree-group'),
    ])
    const options = moveProjectOptions(projects, ['parent', 'sibling', 'priority-child', 'tree-child'])
    const view = picker(projects, {
        ...options,
        activeWorkspace: { name: 'Workspace', projectIds: ['priority'] },
    })
    context.after(view.unmount)
    assert.deepEqual(selectableIds(view.root), ['priority-child', 'parent', 'sibling', 'tree-child'])
    assert.deepEqual(projectRows(view.root).filter(row => row.props.disabled).map(row => row.props.value),
        ['priority', 'tree-group'])
    const headers = rows(view.root, 'wa-option').filter(row => row.props.class === 'section-header-option')
    assert.deepEqual(headers.map(row => content(row).trim()), [
        view.t('session.picker.workspaceProjects', { workspace: 'Workspace' }),
        view.t('project.list.otherSection'),
    ])
    assert.ok(rows(view.root, 'wa-option').some(row => row.props.class === 'tree-folder-option'))
})

test('missing parent directory still groups a valid child', context => {
    const projects = index([
        project('missing-repository', { name: null, directory: null, stale: true }),
        worktree('child', 'missing-repository'),
        project('priority'),
    ])
    const options = moveProjectOptions(projects, ['priority', 'child'])
    const view = picker(projects, {
        ...options,
        activeWorkspace: { name: 'Workspace', projectIds: ['priority'] },
    })
    context.after(view.unmount)
    const optionRows = rows(view.root, 'wa-option')
    const otherHeader = optionRows.findIndex(row => content(row) === view.t('project.list.otherSection'))
    assert.ok(otherHeader >= 0)
    const [parent, header, child] = optionRows.slice(otherHeader + 1)
    assert.equal(parent.props.value, 'missing-repository')
    assert.equal(parent.props.label, 'repository')
    assert.equal(parent.props.disabled, true)
    assert.equal(header.props.class, 'worktrees-header-option')
    assert.equal(child.props.label, 'repository / child')
    assert.deepEqual(selectableIds(view.root), ['priority', 'child'])
})

for (const parentIds of [['destination', 'source'], ['source', 'destination']]) {
    test(`move rows retain both project IDs for one path with ${parentIds[0]} first`, context => {
        const projects = index([
            ...parentIds.map(id => project(id, { name: null, directory: '/dev/répertoire' })),
            worktree('child', 'source'),
        ])
        const options = moveProjectOptions(projects, ['destination', 'child'])
        const view = picker(projects, options)
        context.after(view.unmount)

        assert.deepEqual(selectableIds(view.root).sort(), ['child', 'destination'])
        const optionRows = rows(view.root, 'wa-option')
        const source = optionRows.findIndex(row => row.props.value === 'source')
        assert.equal(optionRows[source].props.disabled, true)
        assert.equal(optionRows[source + 1].props.class, 'worktrees-header-option')
        assert.equal(optionRows[source + 2].props.value, 'child')
        assert.equal(optionRows[source + 2].props.label, 'répertoire / child')

        const folder = optionRows.findIndex(row => row.props.class === 'tree-folder-option')
        assert.equal(optionRows[folder + 1].props.value, parentIds[1])
        assert.equal(optionRows.filter(row => row.props.value === parentIds[1]).length, 1)
    })
}

test('ordinary target selector callers keep selectable parents and worktrees', context => {
    const projects = index([
        project('second'), project('first'),
        project('duplicate', { name: null, directory: '/dev/tree' }), project('tree', { name: null }),
        worktree('child', 'tree'), project('old', { worktree_of: 'tree', archived: true }),
    ])
    const view = picker(projects, { projects: [projects.second, projects.first, projects.duplicate, projects.tree] })
    context.after(view.unmount)
    assert.deepEqual(selectableIds(view.root), ['second', 'first', 'tree', 'child'])
    assert.equal(rows(view.root, 'wa-option').some(row => row.props.class === 'section-header-option'), false)
})

test('editing trust never saves implicitly', async context => {
    const ancestor = project('ancestor', { trust: true, trust_propagation: true })
    const destination = project('destination', { worktree_of: ancestor.id, trust: false, trust_propagation: false })
    const projects = Vue.reactive(index([ancestor, destination]))
    const choice = Vue.ref('untrusted')
    const propagation = Vue.ref(false)
    const calls = []
    const ProjectTrustFields = component('./ProjectTrustFields.vue', {
        useDataStore: () => ({ getProject: id => projects[id] }),
        apiFetch: (...args) => calls.push(args),
    })
    const view = mount(ProjectTrustFields, () => ({
        project: destination, choice: choice.value, propagation: propagation.value,
        resolvedTrust: resolveMoveTrust(projects, destination.id, choice.value, propagation.value),
        'onUpdate:choice': value => { choice.value = value },
        'onUpdate:propagation': value => { propagation.value = value },
    }))
    context.after(view.unmount)

    rows(view.root, 'wa-switch')[0].props.onChange({ target: { checked: true } })
    rows(view.root, 'wa-select')[0].props.onChange({ target: { value: 'inherit' } })
    await Vue.nextTick()
    assert.equal(choice.value, 'inherit')
    assert.equal(propagation.value, true)
    assert.deepEqual(resolveMoveTrust(projects, destination.id, choice.value, propagation.value), {
        state: true, sourceId: ancestor.id, via: 'worktree',
    })
    assert.match(content(view.root), /ancestor/)
    assert.equal(rows(view.root, 'wa-switch').length, 0)
    assert.equal(destination.trust, false)
    assert.equal(destination.trust_propagation, false)
    assert.deepEqual(calls, [])
    projects[ancestor.id].trust_propagation = false
    await Vue.nextTick()
    assert.ok(content(view.root).includes(view.t('project.trust.unresolvedHint')))

    // The existing editor still persists its draft only through the Save path.
    const source = read('./ProjectEditDialog.vue')
    const start = source.indexOf('function trustChoiceFromValue')
    const end = source.indexOf('// Effective trust', start)
    const saveStart = source.indexOf('async function saveTrustIfChanged')
    const saveEnd = source.indexOf('/**', saveStart)
    const save = new Function('props', 'localTrustChoice', 'localTrustPropagation', 'apiFetch', `
        ${source.slice(start, end)}
        ${source.slice(saveStart, saveEnd)}
        return saveTrustIfChanged
    `)({ project: destination }, choice, propagation, (...args) => calls.push(args))
    assert.match(source, /<ProjectTrustFields\b[^>]*v-model:choice="localTrustChoice"[^>]*v-model:propagation="localTrustPropagation"/)
    assert.match(source, /await saveTrustIfChanged\(\)/)
    await save()
    assert.equal(calls.length, 1)
    assert.equal(calls[0][0], '/api/projects/destination/trust/decide/')
    assert.deepEqual(JSON.parse(calls[0][1].body), { trusted: null })
})

test('the project editor includes the move session only on a move create request', async () => {
    const source = read('./ProjectEditDialog.vue')
    const start = source.indexOf('async function submitCreate(')
    const end = source.indexOf('/**', start)
    const requests = []
    const submit = new Function('props', 'apiFetch', `
        let opening = 1
        const localDirectory = { value: '/target🌲' }
        const localName = { value: '' }
        const localColor = { value: '' }
        const isSaving = { value: false }
        const directoryNotFound = { value: false }
        const errorMessage = { value: '' }
        const selectedWorkspaceIds = { value: [] }
        const store = { addProject() {} }
        const emit = () => {}
        const close = () => {}
        ${source.slice(start, end)}
        return submitCreate
    `)
    const apiFetch = async (url, request) => {
        assert.equal(url, '/api/projects/')
        assert.equal(request.method, 'POST')
        requests.push(JSON.parse(request.body))
        return { ok: true, json: async () => ({ id: 'target' }) }
    }
    await submit({}, apiFetch)()
    await submit({ moveSessionId: 'saved' }, apiFetch)()
    const ordinary = { directory: '/target🌲', name: null, color: null }
    assert.deepEqual(requests, [ordinary, { ...ordinary, move_session_id: 'saved' }])
})
