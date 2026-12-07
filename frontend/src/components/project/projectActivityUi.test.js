import { createAppI18n } from '../../i18n/index.js'
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { createPinia, defineStore } from 'pinia'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'
import { parse, compileTemplate } from '@vue/compiler-sfc'
import {
    buildProjectActivityIndex,
    createProjectActivityComparator,
    createProjectListComparator,
} from '../../utils/projectActivity.js'
import { buildProjectTree, flattenProjectTree, flatProjectGroups } from '../../utils/projectTree.js'
import { splitProjectsByPriority } from '../../utils/projectSort.js'
import { isWorkspaceProjectId, extractWorkspaceId } from '../../utils/workspaceIds.js'
import { getArchivedProjectIds, getWorktreeIdsByParent } from '../../utils/projectScopes.js'
import { getProjectLists, paletteProjects } from '../../utils/projectLists.js'
import { isProjectlessProjectId } from '../../utils/projectless.js'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
// Execute production getters with real Pinia reactivity. The full store imports browser dependencies.
const dataSource = read('../../stores/data.js')
const getters = new Function('buildProjectActivityIndex', 'createProjectActivityComparator',
    'createProjectListComparator', 'useSettingsStore', 'getArchivedProjectIds', 'getWorktreeIdsByParent', 'getProjectLists',
    `return { ${dataSource.slice(dataSource.indexOf('        // Data getters'), dataSource.indexOf('        // Session scope of a project:'))} }`,
)(buildProjectActivityIndex, createProjectActivityComparator, createProjectListComparator,
    () => ({ isSortProjectsAlphabetically: false }), getArchivedProjectIds, getWorktreeIdsByParent, getProjectLists)
const useProjects = defineStore('activity-ui-test', { state: () => ({ projects: {}, weeklyActivity: {} }), getters })
// The activity order compares whole minutes: fixtures put distinct activities in distinct minutes.
const MINUTE = 60
const project = (id, fields = {}) => ({ id, name: id, directory: `/dev/${id}`, mtime: 10 * MINUTE, archived: false, stale: false, ...fields })
function fixture() {
    const data = useProjects(createPinia())
    const projects = [project('parent'), project('other', { mtime: 20 * MINUTE }),
        project('child', { mtime: 40 * MINUTE, worktree_of: 'parent', archived: true }),
        project('z-tree', { name: null, mtime: 60 * MINUTE }), project('a-tree', { name: null, mtime: 5 * MINUTE })]
    data.projects = Object.fromEntries(projects.map(p => [p.id, p]))
    data.getProject = id => data.projects[id]
    // Outside the getter slice above: the same rule as the store getter.
    data.isSessionTargetProject = p => !!p && p.projectless_root !== true
    const settings = Vue.reactive({ isShowArchivedProjects: false })
    const workspaces = { getSelectableWorkspaces: [{ id: 'ws-z', name: 'Z' }, { id: 'ws-a', name: 'A' }],
        getVisibleProjectIds: () => ['other', 'parent', 'child'],
        getWorkspaceById: () => ({ id: 'ws-z', name: 'Z', projectIds: ['other', 'parent'] }) }
    return { data, settings, workspaces }
}
function setup(file, fixture, bindings, props = {}, extras = {}) {
    const { descriptor } = parse(read(file))
    return runInNewContext(`${descriptor.scriptSetup.content.replace(/^import .*$/gm, '')}; ({ ${bindings} })`, {
        useI18n: () => createAppI18n().global, ...Vue, buildProjectTree, flattenProjectTree, flatProjectGroups, useHomeDirectory: () => Vue.ref(null), splitProjectsByPriority, isWorkspaceProjectId, extractWorkspaceId,
        ALL_PROJECTS_ID: '__all__', PROJECTLESS_PROJECT_ID: 'projectless', isProjectlessProjectId, defineProps: () => props, defineEmits: () => () => {}, defineOptions: () => {},
        useDataStore: () => fixture.data, useSettingsStore: () => fixture.settings,
        useWorkspacesStore: () => fixture.workspaces, useRoute: () => ({ query: {} }),
        useDeferredBody: () => ({ bodyMounted: Vue.ref(true), mountBody: () => {} }), ...extras,
    })
}
const ids = rows => Array.from(rows, p => p.id)
const treeIds = rows => Array.from(rows).filter(p => !p.isFolder).map(p => p.project.id)

// A local raw-mtime sort in navigation would undo parent promotion and fail this test.
test('global detail navigation inherits parent activity and preserves groups and workspace order', () => {
    const f = fixture()
    const { items } = setup('./ProjectDetailNavList.vue', f, 'items', { projectId: '__all__' })
    assert.deepEqual(ids(items.value.filter(p => p.type === 'workspace')), ['ws-z', 'ws-a'])
    // The projectless entry is explicit and always first.
    assert.deepEqual(ids(items.value.filter(p => p.type === 'project')), ['projectless', 'parent', 'other', 'z-tree', 'a-tree'])
    assert.equal(items.value[0].id, 'projectless')
    assert.deepEqual(Array.from(items.value.slice(0, 5), p => p.type), ['project', 'divider', 'workspace', 'workspace', 'divider'])
    f.data.projects.child.mtime = 15 * MINUTE
    assert.deepEqual(ids(items.value.filter(p => p.type === 'project')), ['projectless', 'other', 'parent', 'z-tree', 'a-tree'])
})

test('workspace detail navigation retains member manual order despite newer parent worktree', () => {
    const { items } = setup('./ProjectDetailNavList.vue', fixture(), 'items', { projectId: 'ws:ws-z' })
    assert.deepEqual(ids(items.value.filter(p => p.type === 'project')), ['other', 'parent'])
})

test('home project list promotes named parent and keeps unnamed directory tree alphabetical', () => {
    const { namedProjects, treeRoots } = setup('./ProjectList.vue', fixture(), 'namedProjects, treeRoots')
    assert.deepEqual(ids(namedProjects.value), ['parent', 'other'])
    assert.deepEqual(treeIds(flattenProjectTree(treeRoots.value)), ['a-tree', 'z-tree'])
})

test('project options retain workspace priority and alphabetical trees over effective activity order', () => {
    const f = fixture()
    const props = Vue.reactive({ projects: f.data.getListableProjects, priorityProjectIds: null })
    const state = setup('./ProjectSelectOptions.vue', f, 'namedProjects, flatTree, prioritySplit', props)
    assert.deepEqual(ids(state.namedProjects.value), ['parent', 'other'])
    assert.deepEqual(treeIds(state.flatTree.value), ['a-tree', 'z-tree'])
    props.priorityProjectIds = ['other', 'parent']
    assert.deepEqual(ids(state.prioritySplit.value.prioritized), ['other', 'parent'])
})

test('new session picker inherits activity while retaining workspace priority and visibility filters', () => {
    const f = fixture()
    f.data.projects.stale = project('stale', { mtime: 100 * MINUTE, stale: true })
    const props = { moveOptions: null, moveWorkspace: null }
    const state = setup('./NewSessionProjectPicker.vue', f, 'splitNamedProjects, splitFlatTree, pickableWorktreesOf', props)
    assert.deepEqual(ids(state.splitNamedProjects.value.others), ['parent', 'other'])
    assert.deepEqual(treeIds(state.splitFlatTree.value.others), ['a-tree', 'z-tree'])
    assert.deepEqual(ids(state.pickableWorktreesOf('parent')), [])
    f.settings.isShowArchivedProjects = true
    assert.deepEqual(ids(state.pickableWorktreesOf('parent')), ['child'])
    const prioritized = setup('./NewSessionProjectPicker.vue', f, 'splitNamedProjects', props,
        { useRoute: () => ({ query: { workspace: 'ws-z' } }) })
    assert.deepEqual(ids(prioritized.splitNamedProjects.value.prioritized), ['other', 'parent'])
})

test('palette project entries promote parents while retaining mixed worktrees and archive visibility', () => {
    const f = fixture()
    const source = read('../../commands/staticCommands.js')
    const start = source.indexOf('    function pickerEntries()')
    const end = source.indexOf('\n    }', start) + 6
    const entries = runInNewContext(`${source.slice(start, end)}; pickerEntries`, { data: f.data, settings: f.settings, paletteProjects })
    assert.deepEqual(ids(entries()), ['z-tree', 'parent', 'other', 'a-tree'])
    f.settings.isShowArchivedProjects = true
    assert.deepEqual(ids(entries()), ['z-tree', 'child', 'parent', 'other', 'a-tree'])
    // The projectless project never rides the palette lists: pickers add an explicit row.
    f.data.projects.projectless = project('projectless', { name: null, directory: null, mtime: 90 * MINUTE })
    assert.equal(ids(f.data.getProjects).includes('projectless'), true)
    assert.deepEqual(ids(entries()), ['z-tree', 'child', 'parent', 'other', 'a-tree'])
})

// Raw project.mtime in any date binding would fail these rendered-card assertions.
test('project card renders effective last activity in absolute date, relative date and tooltip', async () => {
    const f = fixture()
    f.settings.getSessionTimeFormat = 'absolute'
    const props = { project: f.data.projects.parent }
    const { descriptor } = parse(read('./ProjectCard.vue'))
    const bindings = [...descriptor.scriptSetup.content.matchAll(/^(?:const|function) (\w+)/gm)].map(match => match[1]).join(', ')
    const state = setup('./ProjectCard.vue', f, bindings, props, {
        useHomeCardEntrance: () => {}, useProjectMark: () => ({ dotColor: Vue.ref(null) }),
        formatDate: timestamp => `date:${timestamp}`,
        SESSION_TIME_FORMAT: { RELATIVE_SHORT: 'short', RELATIVE_NARROW: 'narrow' },
    })
    const compiled = compileTemplate({ source: descriptor.template.content, filename: 'ProjectCard.vue', id: 'activity-ui',
        compilerOptions: { mode: 'function', isCustomElement: tag => tag.startsWith('wa-') } })
    assert.deepEqual(compiled.errors, [])
    const render = new Function('Vue', compiled.code)(Vue)
    let date
    const visit = node => {
        if (!node || typeof node !== 'object') return
        if (node.type === 'wa-relative-time') date = node.props['.date'] ?? node.props.date
        if (Array.isArray(node.children)) node.children.forEach(visit)
    }
    const renderCard = async () => {
        const app = Vue.createSSRApp({ render() {
            const node = render.call(this, Vue.proxyRefs({ ...state, $t: createAppI18n().global.t, $slots: {}, project: props.project, formatDate: n => `date:${n}` }), [])
            visit(node)
            return node
        } })
        for (const name of ['ProjectBadge', 'ProjectDirectoryPath', 'ProjectMissingDirectoryNote', 'AggregatedProcessIndicator',
            'CodeCommentsIndicator', 'ActivitySparkline', 'CostDisplay', 'AppTooltip']) {
            app.component(name, { render() { return Vue.h('span', this.$slots.default?.()) } })
        }
        return renderToString(app)
    }
    assert.match(await renderCard(), new RegExp(`date:${40 * MINUTE}\\b`))
    f.settings.getSessionTimeFormat = 'short'
    assert.match(await renderCard(), new RegExp(`Last activity: date:${40 * MINUTE}\\b`))
    assert.equal(date.getTime(), 40 * MINUTE * 1000)
    f.data.projects.child.mtime = 50 * MINUTE
    assert.match(await renderCard(), new RegExp(`Last activity: date:${50 * MINUTE}\\b`))
    assert.equal(date.getTime(), 50 * MINUTE * 1000)
    assert.equal(props.project.mtime, 10 * MINUTE)
})
