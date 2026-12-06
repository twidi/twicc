import { createAppI18n } from '../../i18n/index.js'
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed, ref, reactive } from 'vue'
import { parse, compileScript, compileTemplate, compileStyle } from '@vue/compiler-sfc'
import { splitProjectsByPriority } from '../../utils/projectSort.js'
import { buildProjectTree, flattenProjectTree } from '../../utils/projectTree.js'
import { PROJECTLESS_PROJECT_ID } from '../../constants.js'
// projectlessIcon.js resolves a public asset URL through a Vite-only import: inject a stand-in.
const PROJECTLESS_ICON_SRC = 'test:projectless-icon'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const source = read('./NewSessionProjectPicker.vue')
const { descriptor } = parse(source)
const project = (id, fields = {}) => ({ id, name: id, directory: `/dev/${id}`, archived: false, stale: false, ...fields })

function setup({ workspace = null, moveWorkspace = null, moveOptions = null, projects = [], worktrees = [] } = {}) {
    const settings = reactive({ isShowArchivedProjects: false })
    const emitted = []
    const state = runInNewContext(`${descriptor.scriptSetup.content.replace(/^import .*$/gm, '')}; ({
        splitNamedProjects, splitFlatTree, activeWsLabel, pickableWorktreesOf,
        isNewSessionWorktreesExpanded, handleNewSessionSelect, handleProjectResolved,
        openWorktreeDialog, dropdownRef, createProjectDialogRef, worktreeDialogRef,
        menuMounted, mountMenu,
        finishMoveAction, guardPendingMoveClick, focusWorktreeAction, canSelectParent, canCreateWorktree, isMove, sections, activeWorkspace,
        PROJECTLESS_PROJECT_ID, PROJECTLESS_ICON_SRC,
    })`, {
        useI18n: () => createAppI18n().global, computed, ref, onBeforeUnmount: () => {}, splitProjectsByPriority, buildProjectTree, flattenProjectTree,
        PROJECTLESS_PROJECT_ID, PROJECTLESS_ICON_SRC,
        defineOptions: () => {}, defineProps: () => ({ moveWorkspace, moveOptions }), defineEmits: () => (...args) => emitted.push(args),
        useDataStore: () => ({ getListableProjects: projects, getProject: id => worktrees.find(p => p.id === id), getWorktreesOf: id => worktrees.filter(p => !p.worktree_of || p.worktree_of === id),
            isSessionTargetProject: p => !!p && p.projectless_root !== true }),
        useSettingsStore: () => settings,
        // The menu rows render as soon as the picker mounts (the deferred mount is tested in
        // composables/useDeferredBody.test.js).
        useDeferredBody: () => ({ bodyMounted: ref(true), mountBody: () => {} }),
        useRoute: () => ({ query: workspace ? { workspace: workspace.id } : {} }),
        useWorkspacesStore: () => ({ getWorkspaceById: () => workspace, getVisibleProjectIds: id => [workspace, moveWorkspace].find(ws => ws?.id === id)?.visibleIds }),
    })
    return { state, settings, emitted }
}
const ids = projects => Array.from(projects, p => p.id)
const leaves = tree => Array.from(tree).filter(row => !row.isFolder).map(row => row.project.id)

test('project picker preserves workspace priority, named rows, and unnamed hierarchy', () => {
    const workspace = { id: 'ws', name: 'Workspace', projectIds: ['second', 'first', 'tree'], visibleIds: ['first', 'second', 'tree'] }
    const { state } = setup({ workspace, projects: [
        project('first'), project('outside'), project('second'),
        project('tree', { name: null, directory: '/dev/work/tree' }),
        project('other-tree', { name: null, directory: '/dev/other/tree' }),
    ] })
    assert.deepEqual(ids(state.splitNamedProjects.value.prioritized), ['second', 'first'])
    assert.deepEqual(ids(state.splitNamedProjects.value.others), ['outside'])
    assert.deepEqual(leaves(state.splitFlatTree.value.prioritized), ['tree'])
    assert.deepEqual(leaves(state.splitFlatTree.value.others), ['other-tree'])
    assert.equal(state.activeWsLabel.value, 'Workspace projects')
    assert.ok(state.splitFlatTree.value.prioritized.some(row => row.isFolder))
})

test('archived visibility applies to projects and worktrees while stale entries remain excluded', () => {
    const { state, settings } = setup({ projects: [project('live'), project('archived', { archived: true }), project('stale', { stale: true })],
        worktrees: [project('worktree'), project('archived-wt', { archived: true }), project('stale-wt', { stale: true })] })
    assert.deepEqual(ids(state.splitNamedProjects.value.others), ['live'])
    assert.deepEqual(ids(state.pickableWorktreesOf('live')), ['worktree'])
    settings.isShowArchivedProjects = true
    assert.deepEqual(ids(state.splitNamedProjects.value.others), ['live', 'archived'])
    assert.deepEqual(ids(state.pickableWorktreesOf('live')), ['worktree', 'archived-wt'])
})

test('without a workspace the picker preserves source ordering and hierarchy', () => {
    const { state } = setup({ projects: [project('second'), project('first'), project('unnamed', { name: null, directory: '/dev/parent/unnamed' })] })
    assert.deepEqual(ids(state.splitNamedProjects.value.prioritized), [])
    assert.deepEqual(ids(state.splitNamedProjects.value.others), ['second', 'first'])
    assert.deepEqual(leaves(state.splitFlatTree.value.others), ['unnamed'])
    assert.equal(state.activeWsLabel.value, null)
})

test('worktree expansion prevents closing and emits no creation; selection emits its own project', () => {
    const { state, emitted } = setup()
    let prevented = 0
    const toggle = { detail: { item: { value: 'worktrees-toggle:parent' } }, preventDefault: () => prevented++ }
    state.handleNewSessionSelect(toggle)
    assert.equal(state.isNewSessionWorktreesExpanded('parent'), true)
    state.handleNewSessionSelect(toggle)
    assert.equal(state.isNewSessionWorktreesExpanded('parent'), false)
    assert.equal(prevented, 2)
    assert.deepEqual(emitted, [])
    state.handleNewSessionSelect({ detail: { item: { value: 'worktree' } } })
    assert.deepEqual(emitted, [['select-project', 'worktree']])
})

test('New project and new worktree resolution feed the same selection flow', () => {
    const { state, emitted } = setup()
    let opened = 0
    state.createProjectDialogRef.value = { open: () => opened++ }
    state.handleNewSessionSelect({ detail: { item: { value: '__new_project__' } } })
    assert.equal(opened, 1)
    assert.deepEqual(emitted, [])
    state.dropdownRef.value = { open: true }
    const parent = project('parent')
    state.worktreeDialogRef.value = { open: p => { assert.equal(p, parent); assert.equal(state.dropdownRef.value.open, false) } }
    state.openWorktreeDialog(parent)
    state.handleProjectResolved(project('created-project'))
    state.handleProjectResolved(project('created-worktree'))
    assert.deepEqual(emitted, [['select-project', 'created-project'], ['select-project', 'created-worktree']])
})

test('move picker uses the caller workspace and retains rows omitted by the directory tree', () => {
    const source = project('source', { name: null, directory: '/dev/shared' })
    const destination = project('destination', { name: null, directory: '/dev/shared' })
    const missingParent = project('missing-parent', { name: null, directory: null, stale: true })
    const sibling = project('sibling', { worktree_of: missingParent.id })
    const { state } = setup({
        workspace: { id: 'route', name: 'Route', projectIds: ['excluded'], visibleIds: ['excluded'] },
        moveWorkspace: { id: 'caller', name: 'Caller', projectIds: ['source', 'destination'], visibleIds: ['source', 'destination'] },
        projects: [project('excluded')],
        worktrees: [sibling, project('current', { worktree_of: missingParent.id })],
        moveOptions: {
            projects: [source, destination, missingParent],
            disabledProjectIds: new Set(['source', 'missing-parent']),
            worktreeParentIds: new Set(['source']),
            onlyWorktreeIds: new Set(['sibling']),
        },
    })
    assert.deepEqual(ids(state.splitNamedProjects.value.prioritized), ['source'])
    assert.deepEqual(leaves(state.splitFlatTree.value.prioritized), ['destination'])
    assert.deepEqual(ids(state.splitNamedProjects.value.others), ['missing-parent'])
    assert.equal(state.activeWsLabel.value, 'Caller projects')
    assert.deepEqual(ids(state.pickableWorktreesOf('missing-parent')), ['sibling'])
})

test('move picker rejects a host-only row and emits its create action after closing', () => {
    const sourceProject = project('source')
    const { state, emitted } = setup({
        moveOptions: { projects: [sourceProject], disabledProjectIds: new Set(['source']),
            worktreeParentIds: new Set(['source']), onlyWorktreeIds: new Set() },
    })
    const dropdown = { open: true }
    state.dropdownRef.value = dropdown
    state.handleNewSessionSelect({ detail: { item: { value: 'source' } }, preventDefault() {} })
    assert.deepEqual(emitted, [])
    assert.equal(state.dropdownRef.value.open, true)
    state.openWorktreeDialog(sourceProject)
    assert.equal(state.dropdownRef.value.open, false)
    assert.deepEqual(emitted, [])
    state.finishMoveAction({ target: state.dropdownRef.value, currentTarget: state.dropdownRef.value })
    assert.deepEqual(emitted, [['create-worktree', sourceProject]])
})

test('move picker can create a project with an empty list', () => {
    const { state, emitted } = setup({
        moveOptions: { projects: [], disabledProjectIds: new Set(),
            worktreeParentIds: new Set(), onlyWorktreeIds: new Set() },
    })
    state.dropdownRef.value = { open: true }
    state.handleNewSessionSelect({ detail: { item: { value: '__new_project__' } } })
    assert.equal(state.dropdownRef.value.open, false)
    state.finishMoveAction({ target: state.dropdownRef.value, currentTarget: state.dropdownRef.value })
    assert.deepEqual(emitted, [['create-project']])
})

test('a trigger click during the close animation cannot reopen the menu before a move action', async context => {
    const { app, group, state, emitted } = await renderPicker({
        moveOptions: { projects: [], disabledProjectIds: new Set(),
            worktreeParentIds: new Set(), onlyWorktreeIds: new Set() },
    })
    context.after(() => app.unmount())
    const menu = group.querySelector('wa-dropdown')
    menu.open = true
    state.handleNewSessionSelect({ detail: { item: { value: '__new_project__' } } })
    assert.equal(menu.open, false)
    assert.deepEqual(emitted, [])

    // Web Awesome toggles open if the click reaches its trigger slot.
    const click = new Event('click', { bubbles: true, cancelable: true })
    menu.props.onClickCapture?.(click)
    if (!click.cancelBubble) menu.open = !menu.open

    // Web Awesome reports after-hide even if the click has reopened the menu.
    const afterHide = { target: menu, currentTarget: menu }
    state.finishMoveAction(afterHide)
    assert.equal(menu.open, false)
    assert.deepEqual(emitted, [['create-project']])
    state.finishMoveAction(afterHide)
    assert.deepEqual(emitted, [['create-project']])
})

test('a programmatic reopen delays the move action until the second close completes', () => {
    const { state, emitted } = setup({
        moveOptions: { projects: [], disabledProjectIds: new Set(),
            worktreeParentIds: new Set(), onlyWorktreeIds: new Set() },
    })
    state.dropdownRef.value = { open: true }
    const menu = state.dropdownRef.value
    state.handleNewSessionSelect({ detail: { item: { value: '__new_project__' } } })
    menu.open = true

    const afterHide = { target: menu, currentTarget: menu }
    state.finishMoveAction(afterHide)
    assert.equal(menu.open, false)
    assert.deepEqual(emitted, [])
    state.finishMoveAction(afterHide)
    assert.deepEqual(emitted, [['create-project']])
})

test('shared menu preserves the trigger and New session dialog events', () => {
    const content = descriptor.template.content
    assert.equal((content.match(/value="__new_project__"/g) ?? []).length, 1)
    assert.match(content, /<slot name="trigger"/)
    assert.match(content, /<ProjectEditDialog[^>]*@saved="handleProjectResolved"/)
    assert.match(content, /<WorktreeDialog[^>]*@resolved="handleProjectResolved"/)
    const view = read('../../views/ProjectView.vue')
    assert.equal((view.match(/<NewSessionProjectPicker/g) ?? []).length, 2)
    assert.doesNotMatch(view, /<WorktreePickerRows|handleNewSessionSelect/)
    for (const file of ['../../views/ProjectView.vue', '../../views/HomeView.vue']) {
        assert.match(read(file), /@new-session="handleNewSession"/)
        assert.match(read(file), /useNewSessionCreation/)
    }
    const rail = read('../sidebar/SidebarRail.vue')
    assert.match(rail, /<NewSessionProjectPicker placement="right-end" @select-project="emit\('new-session', \$event\)"/)
    assert.match(rail, /<button id="sidebar-rail-new-session" slot="trigger" type="button" class="rail-button"/)
})

test('picker and both integrated views compile their SFC scripts, templates, and styles', () => {
    for (const file of ['./NewSessionProjectPicker.vue', '../../views/HomeView.vue', '../../views/ProjectView.vue']) {
        const { descriptor, errors } = parse(read(file), { filename: file })
        assert.deepEqual(errors, [], file)
        const id = 'data-v-picker'
        const script = compileScript(descriptor, { id })
        assert.deepEqual(compileTemplate({ source: descriptor.template.content, filename: file, id,
            compilerOptions: { bindingMetadata: script.bindings } }).errors, [], file)
        for (const style of descriptor.styles) {
            assert.deepEqual(compileStyle({ source: style.content, filename: file, id, scoped: style.scoped }).errors, [], file)
        }
    }
})

async function renderPicker(options) {
    const Vue = await import('vue')
    const { state, emitted } = setup(options)
    const body = { children: [] }
    function node(kind, tagName = '') {
        const classes = new Set()
        return {
            kind, tagName: tagName.toUpperCase(), children: [], parent: null, props: {},
            classList: {
                add: value => classes.add(value),
                toggle: (value, enabled) => enabled ? classes.add(value) : classes.delete(value),
                contains: value => classes.has(value),
            },
            closest(selector) {
                const tags = selector.split(',').map(value => value.trim().toUpperCase())
                if (tags.includes(this.tagName)) return this
                return this.parent?.closest?.(selector) ?? null
            },
            querySelector(selector) {
                const tags = selector.split(',').map(value => value.trim().toUpperCase())
                for (const child of this.children) {
                    if (tags.includes(child.tagName)) return child
                    const found = child.querySelector?.(selector)
                    if (found) return found
                }
                return null
            },
        }
    }
    const { createApp } = Vue.createRenderer({
        createElement: tag => node('element', tag),
        createText: text => ({ ...node('text'), text }),
        createComment: text => ({ ...node('comment'), text }),
        setText: (el, text) => { el.text = text },
        setElementText: (el, text) => { el.text = text },
        parentNode: el => el.parent,
        nextSibling: el => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
        querySelector: selector => selector === 'body' ? body : null,
        patchProp: (el, key, previous, value) => { el.props[key] = value },
        insert(el, parent, anchor = null) {
            if (el.parent) el.parent.children.splice(el.parent.children.indexOf(el), 1)
            const index = anchor ? parent.children.indexOf(anchor) : parent.children.length
            parent.children.splice(index, 0, el)
            el.parent = parent
        },
        remove(el) {
            el.parent.children.splice(el.parent.children.indexOf(el), 1)
            el.parent = null
        },
    })
    const compiled = compileTemplate({ source: descriptor.template.content, filename: 'NewSessionProjectPicker.vue',
        id: 'data-v-picker-group', compilerOptions: { mode: 'function', isCustomElement: tag => tag.startsWith('wa-') } })
    assert.deepEqual(compiled.errors, [])
    const render = new Function('Vue', compiled.code)(Vue)
    const picker = { setup: () => state, render }
    const dialog = { render: () => Vue.h('wa-dialog', [Vue.h('wa-button')]) }
    const app = createApp({ render: () => Vue.h('wa-button-group', [
        Vue.h('wa-button', { id: 'main' }),
        Vue.h(picker, {}, { trigger: () => Vue.h('wa-button', { id: 'arrow', slot: 'trigger' }) }),
    ]) })
    for (const name of ['ProjectEditDialog', 'WorktreeDialog']) app.component(name, dialog)
    const badge = { props: ['projectId'], render() { return Vue.h('span', this.projectId) } }
    app.component('ProjectBadge', badge)
    app.component('ProjectMark', { props: ['iconUrl'], render() { return Vue.h('span', { iconUrl: this.iconUrl }) } })
    app.component('WorktreeButton', {
        props: ['projectId', 'moveContext'],
        render() { return Vue.h('wa-button', { slot: 'details', projectId: this.projectId, moveContext: this.moveContext }) },
    })
    const worktreeFile = 'WorktreePickerRows.vue'
    const worktreeDescriptor = parse(read('./' + worktreeFile)).descriptor
    const script = compileScript(worktreeDescriptor, { id: worktreeFile })
    const template = compileTemplate({
        source: worktreeDescriptor.template.content, filename: worktreeFile, id: worktreeFile,
        compilerOptions: { mode: 'function', isCustomElement: tag => tag.startsWith('wa-'), bindingMetadata: script.bindings },
    })
    assert.deepEqual(template.errors, [])
    const worktreeSetup = script.content.replace(/^import .*$/gm, '').replace('export default', 'return')
    app.component('WorktreePickerRows', {
        ...new Function('computed', 'ProjectBadge', worktreeSetup)(Vue.computed, badge),
        render: new Function('Vue', template.code)(Vue),
    })
    const container = { children: [] }
    app.use(createAppI18n())
    app.mount(container)
    const group = container.children.find(el => el.tagName === 'WA-BUTTON-GROUP')
    return { app, body, group, state, emitted }
}

test('compiled picker keeps dialog controls outside the native Web Awesome split-button group', async () => {
    const { app, body, group } = await renderPicker()
    const assignedElements = group.children.filter(el => el.kind === 'element' && !el.props.slot)

    // Execute the installed Web Awesome class algorithm on the rendered host elements.
    const entry = read('../../../node_modules/@awesome.me/webawesome/dist/components/button-group/button-group.js')
    const chunk = entry.match(/from "(\.\.\/\.\.\/chunks\/[^"\n]+)"/)[1]
    const nativeSource = read(`../../../node_modules/@awesome.me/webawesome/dist/components/button-group/${chunk}`)
    const method = nativeSource.slice(nativeSource.indexOf('  updateClassNames() {'), nativeSource.indexOf('  render() {'))
    const findButton = nativeSource.slice(nativeSource.indexOf('function findButton(el) {'), nativeSource.indexOf('\nexport {'))
    const nativeGroup = runInNewContext(`${findButton}; ({ ${method} })`)
    nativeGroup.orientation = 'horizontal'
    nativeGroup.defaultSlot = { assignedElements: () => assignedElements }
    nativeGroup.updateClassNames()

    const arrow = group.querySelector('wa-dropdown').querySelector('wa-button')
    const dialogs = body.children.filter(el => el.tagName === 'WA-DIALOG')
    assert.ok(arrow.classList.contains('wa-button-group__button-last'), 'dropdown arrow retains its outer group corner')
    assert.equal(arrow.classList.contains('wa-button-group__button-inner'), false)
    assert.deepEqual(assignedElements.map(el => el.tagName), ['WA-BUTTON', 'WA-DROPDOWN'])
    assert.equal(dialogs.length, 2, 'both dialogs remain mounted outside the group')
    for (const el of dialogs) {
        assert.equal(el.querySelector('wa-button').classList.contains('wa-button-group__button'), false)
    }
    app.unmount()
})

test('move menu renders the branch-plus in all four sections and counts only eligible children', async context => {
    const projects = [
        project('named-member'), project('tree-member', { name: null }), project('named-other'),
        project('tree-other', { name: null }),
        project('missing-parent', { name: null, directory: null, stale: true }),
    ]
    const { app, body, group, state } = await renderPicker({
        moveWorkspace: { id: 'ws', name: 'Workspace', projectIds: ['named-member', 'tree-member'],
            visibleIds: ['named-member', 'tree-member'] },
        worktrees: [project('eligible', { worktree_of: 'missing-parent' }),
            project('excluded', { worktree_of: 'missing-parent' })],
        moveOptions: {
            projects,
            disabledProjectIds: new Set(['named-member', 'missing-parent']),
            worktreeParentIds: new Set(projects.slice(0, 4).map(p => p.id)),
            onlyWorktreeIds: new Set(['eligible']),
        },
    })
    context.after(() => app.unmount())
    const menu = group.querySelector('wa-dropdown')
    const elements = () => menu.children.filter(element => element.kind === 'element')
    assert.deepEqual(elements().slice(1, 4).map(row => row.tagName), ['WA-DROPDOWN-ITEM', 'WA-DIVIDER', 'WA-DROPDOWN-ITEM'])
    assert.equal(elements().filter(row => row.tagName === 'WA-DIVIDER').length, 3)
    const projectRows = elements().filter(row => projects.some(project => project.id === row.props.value))
    assert.deepEqual(projectRows.map(row => row.props.value), ['named-member', 'tree-member', 'named-other', 'missing-parent', 'tree-other'])
    for (const row of projectRows) {
        const button = row.querySelector('wa-button')
        if (row.props.value === 'missing-parent') {
            assert.equal(button, null)
            assert.equal(row.props.disabled, true)
        } else {
            assert.equal(row.props.disabled, false)
            assert.equal(button.props.moveContext, true)
            assert.equal(button.props.projectId, row.props.value)
            assert.match(row.props['aria-description'], /Right Arrow/)
        }
    }
    const header = elements().find(row => row.props.value === 'worktrees-toggle:missing-parent')
    assert.ok(header.children[0].children.some(child => child.kind === 'text' && child.text.trim() === 'Worktrees (1)'))
    assert.equal(elements().some(row => row.props.value === 'eligible'), false)
    state.handleNewSessionSelect({ detail: { item: header.props }, preventDefault() {} })
    const { nextTick } = await import('vue')
    await nextTick()
    assert.equal(elements().some(row => row.props.value === 'eligible'), true)
    assert.equal(elements().some(row => row.props.value === 'excluded'), false)
    assert.equal(body.children.some(el => el.tagName === 'WA-DIALOG'), false)
})

test('move menu adds one leading divider with only a tree section and none with no projects', async context => {
    for (const projects of [[project('tree', { name: null })], []]) {
        const { app, group } = await renderPicker({
            moveOptions: { projects, disabledProjectIds: new Set(), worktreeParentIds: new Set(), onlyWorktreeIds: new Set() },
        })
        context.after(() => app.unmount())
        const menu = group.querySelector('wa-dropdown')
        const elements = menu.children.filter(element => element.kind === 'element').slice(1)
        assert.equal(elements[0].props.value, '__new_project__')
        assert.equal(elements.filter(row => row.tagName === 'WA-DIVIDER').length, projects.length)
        if (projects.length) assert.equal(elements[1].tagName, 'WA-DIVIDER')
    }
})

test('new-session mode offers a projectless row first, then a divider, then New project', async context => {
    const { app, group } = await renderPicker({ projects: [project('plain')] })
    context.after(() => app.unmount())
    const menu = group.querySelector('wa-dropdown')
    const elements = menu.children.filter(element => element.kind === 'element').slice(1)
    assert.equal(elements[0].props.value, PROJECTLESS_PROJECT_ID)
    assert.equal(elements[1].tagName, 'WA-DIVIDER')
    assert.equal(elements[2].props.value, '__new_project__')
    assert.equal(elements.filter(row => row.props.value === PROJECTLESS_PROJECT_ID).length, 1)
    const label = elements[0].children.find(child => child.kind === 'element')
    const mark = label.children.find(child => child.kind === 'element')
    assert.equal(mark.props.iconUrl, PROJECTLESS_ICON_SRC)
    assert.ok(label.children.some(child => child.kind === 'text' && child.text.trim() === 'Projectless session'))
})

test('move mode never offers the projectless row', async context => {
    const { app, group } = await renderPicker({
        moveOptions: { projects: [project('plain')], disabledProjectIds: new Set(), worktreeParentIds: new Set(), onlyWorktreeIds: new Set() },
    })
    context.after(() => app.unmount())
    const menu = group.querySelector('wa-dropdown')
    const elements = menu.children.filter(element => element.kind === 'element')
    assert.equal(elements.some(row => row.props.value === PROJECTLESS_PROJECT_ID), false)
})

test('selecting the projectless row emits select-project with its id', () => {
    const { state, emitted } = setup({ projects: [project('plain')] })
    state.handleNewSessionSelect({ detail: { item: { value: PROJECTLESS_PROJECT_ID } } })
    assert.deepEqual(emitted, [['select-project', PROJECTLESS_PROJECT_ID]])
})

test('new-session mode never lists the project at the projectless root', () => {
    const { state, settings } = setup({ projects: [project('plain'), project('root', { projectless_root: true }),
        project('archived', { archived: true })] })
    assert.deepEqual(ids(state.splitNamedProjects.value.others), ['plain'])
    settings.isShowArchivedProjects = true
    assert.deepEqual(ids(state.splitNamedProjects.value.others), ['plain', 'archived'])
})
