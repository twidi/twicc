import test from 'node:test'
import assert from 'node:assert/strict'
import { h, reactive, ref } from 'vue'
import { compileComponent, makeRenderer, descendants, deferred, flush, row } from '../../../tests/helpers/scrollerComponentHarness.js'

function fixture(t, move = true, conflict = false, pendingPost = null) {
    const rows = ['eligible', 'source', 'archived', 'excluded', 'unusable', 'unregistered'].map(id => ({
        path: '/' + id, canonical_path: '/' + id, registration_id: id, ordinary_registration_id: id + '-ordinary',
        project_id: id === 'unregistered' ? null : id, destination_id: id === 'unregistered' ? null : id,
        archived: id === 'archived', usable: id !== 'unusable',
    }))
    const projects = reactive(Object.fromEntries(rows.filter(r => r.project_id).map(r =>
        [r.project_id, { id: r.project_id, directory: r.path, archived: r.archived }])))
    const calls = [], resolved = [], help = []
    const revoked = ref(false)
    const Dialog = compileComponent(new URL('./WorktreeDialog.vue', import.meta.url), {
        '../../stores/data': { useDataStore: () => ({ projects, getProject: id => projects[id], getSession: () => ({ project_id: 'source' }),
            addProject: p => { projects[p.id] = p } }) },
        '../../stores/help': { useHelpStore: () => ({ maybeAutoShow: topic => help.push(topic) }) },
        '../../stores/settings': { useSettingsStore: () => ({}) },
        '../../utils/autoFocusInput': { autoFocusInput: () => false },
        '../../utils/worktreePath': { expandWorktreeTemplate: () => '' },
        '../../utils/api': { apiFetch: async (url, opts) => {
            calls.push([url, opts && JSON.parse(opts.body)])
            if (pendingPost && opts) return pendingPost.promise
            if (conflict && opts) {
                return { ok: false, status: 409, json: async () => ({ error: 'Worktree conflict' }) }
            }
            return { ok: true, json: async () => opts ? { id: 'unregistered', directory: '/unregistered' } : { worktrees: rows } }
        } },
        '../../i18n/remoteMessages.js': { remoteUiMessage: data => data.error },
        '../../i18n/uiMessages.js': { localUiMessage: key => key, resolveUiMessage: m => m },
        '../files/DirectoryPickerPopup.vue': row, './ProjectBadge.vue': row, '../ui/TabBar.vue': row,
        '../ui/FilterableSelect.vue': { render() { return h('select', this.$attrs) } },
    })
    const view = makeRenderer(100, el => { el.setAttribute = (key, value) => { el.props[key] = value } })
    const instance = ref()
    const app = view.renderer.createApp({ render: () => h(Dialog, { ref: instance,
        moveSessionId: move ? 'saved' : null,
        canUseDiskWorktree: wt => !wt.destination_id || (!revoked.value && ['eligible', 'unregistered'].includes(wt.destination_id)),
        onResolved: p => resolved.push(p),
    }) })
    app.mount(view.root)
    t.after(() => app.unmount())
    instance.value.open({ id: 'host' })
    const find = pred => descendants(view.root, pred)
    const tab = find(el => el.props?.onWaTabShow)[0]
    const showTab = name => tab.props.onWaTabShow({ detail: { name } })
    showTab('existing')
    const select = () => find(el => el.type === 'select')[0]
    const button = () => find(el => el.type === 'wa-button').at(-1)
    const dialog = find(el => el.type === 'wa-dialog')[0]
    const hide = () => {
        dialog.open = false
        dialog.props.onWaHide({ target: dialog, currentTarget: dialog })
    }
    const reopen = () => instance.value.open({ id: 'host' })
    return { select, button, calls, resolved, help, projects, revoked, find, showTab, dialog, hide, reopen }
}

test('move shows only available disk destinations and adopts a new selection', async t => {
    const f = fixture(t)
    await flush()
    assert.deepEqual(f.help, [])
    assert.deepEqual(f.select().props.options.map(o => o.value), ['/eligible', '/unregistered'])
    assert.ok(f.calls.some(([url]) => url.endsWith('?move_session_id=saved')))
    f.select().props['onUpdate:modelValue']('/unregistered')
    await flush()
    assert.equal(f.button().props.disabled, false)
    await f.button().props.onClick()
    assert.deepEqual(f.calls.filter(([,body]) => body).map(([,body]) => body), [{ path: '/unregistered', move_session_id: 'saved' }])
    assert.equal(f.resolved[0].id, 'unregistered')
})

test('move rechecks targets and late registrations before activation', async t => {
    const f = fixture(t)
    await flush()
    f.select().props['onUpdate:modelValue']('/eligible')
    f.revoked.value = true
    await f.button().props.onClick()
    f.select().props['onUpdate:modelValue']('/unregistered')
    f.projects.unregistered = { id: 'unregistered', directory: '/unregistered', archived: true }
    await f.button().props.onClick()
    await flush()
    assert.equal(f.select(), undefined)
    assert.equal(f.button().props.disabled, true)
    assert.ok(f.find(el => el.props?.class === 'existing-empty').length)
    assert.equal(f.calls.filter(([,body]) => body).length, 0)
    assert.equal(f.resolved.length, 0)
})

test('move reuses the exact eligible store row', async t => {
    const f = fixture(t)
    await flush()
    f.select().props['onUpdate:modelValue']('/eligible')
    await f.button().props.onClick()
    assert.equal(f.resolved[0], f.projects.eligible)
    assert.equal(f.calls.filter(([,body]) => body).length, 0)
})

test('new session keeps its help, options and open action', async t => {
    const f = fixture(t, false)
    await flush()
    assert.deepEqual(f.help, ['worktrees'])
    assert.equal(f.select().props.options.length, 6)
    assert.equal(f.button().text.trim(), 'Open session')
})

test('move reuses a newly registered project once it is eligible', async t => {
    const f = fixture(t)
    await flush()
    f.select().props['onUpdate:modelValue']('/unregistered')
    f.projects.unregistered = { id: 'unregistered', directory: '/unregistered' }
    await f.button().props.onClick()
    assert.equal(f.resolved[0], f.projects.unregistered)
    assert.equal(f.calls.filter(([,body]) => body).length, 0)
})

test('an adoption conflict clears the selection and refreshes the list', async t => {
    const f = fixture(t, true, true)
    await flush()
    f.select().props['onUpdate:modelValue']('/unregistered')
    await f.button().props.onClick()
    await flush()
    assert.deepEqual(f.calls.slice(-2), [
        ['/api/projects/host/worktrees/adopt/', { path: '/unregistered', move_session_id: 'saved' }],
        ['/api/projects/host/worktrees/?move_session_id=saved', undefined],
    ])
    assert.equal(f.resolved.length, 0)
    assert.equal(f.select().props['model-value'], '')
    assert.equal(f.button().props.disabled, true)
    assert.equal(f.find(el => el.type === 'wa-callout')[0].text.trim(), 'Worktree conflict')
})

test('a move create conflict stays in the worktree form', async t => {
    const f = fixture(t, true, true)
    f.showTab('new')
    await flush()
    assert.equal(f.button().text.trim(), 'Create destination worktree')
    const [branch, path] = f.find(el => el.type === 'wa-input')
    branch.props.onInput({ target: { value: 'feature/topic' } })
    path.props.onInput({ target: { value: '/new-worktree' } })
    await f.find(el => el.type === 'form')[0].props.onSubmit({ preventDefault() {} })
    await flush()
    assert.deepEqual(f.calls.at(-1), ['/api/projects/host/worktrees/', {
        move_session_id: 'saved', path: '/new-worktree', branch: 'feature/topic', start_from: null,
    }])
    assert.equal(f.resolved.length, 0)
    assert.equal(f.find(el => el.type === 'wa-callout')[0].text.trim(), 'Worktree conflict')
})

test('an ordinary ID collision received after GET blocks adoption', async t => {
    const f = fixture(t)
    await flush()
    f.select().props['onUpdate:modelValue']('/unregistered')
    f.projects['unregistered-ordinary'] = { id: 'unregistered-ordinary', directory: '/elsewhere' }
    await f.button().props.onClick()
    await flush()
    assert.deepEqual(f.select().props.options.map(o => o.value), ['/eligible'])
    assert.equal(f.button().props.disabled, true)
    assert.equal(f.calls.filter(([, body]) => body).length, 0)
})

for (const tab of ['new', 'existing']) {
    for (const storeHasProject of [false, true]) {
        test(`late move ${tab} success ${storeHasProject ? 'preserves the current project' : 'adds a missing project'}`, async t => {
            const pending = deferred()
            const f = fixture(t, true, false, pending)
            f.showTab(tab)
            await flush()
            let submitted
            if (tab === 'existing') {
                f.select().props['onUpdate:modelValue']('/unregistered')
                submitted = f.button().props.onClick()
            } else {
                const [branch, path] = f.find(el => el.type === 'wa-input')
                branch.props.onInput({ target: { value: 'feature/topic' } })
                path.props.onInput({ target: { value: '/new-worktree' } })
                submitted = f.find(el => el.type === 'form')[0].props.onSubmit({ preventDefault() {} })
            }
            assert.equal(f.calls.at(-1)[1].move_session_id, 'saved')
            f.hide()
            f.reopen()
            const project = { id: 'late', directory: '/late' }
            const newerProject = { id: 'late', directory: '/moved', archived: true }
            if (storeHasProject) f.projects.late = newerProject
            pending.resolve({ ok: true, json: async () => project })
            await submitted
            await flush()
            assert.deepEqual(f.projects.late, storeHasProject ? newerProject : project)
            assert.deepEqual(f.resolved, [])
            assert.equal(f.dialog.open, true)
        })
    }
}

test('the worktree dialog hide invalidates a request before any reopen', async t => {
    const pending = deferred()
    const f = fixture(t, true, false, pending)
    await flush()
    f.select().props['onUpdate:modelValue']('/unregistered')
    const submitted = f.button().props.onClick()
    f.hide()
    pending.resolve({ ok: true, json: async () => ({ id: 'late', directory: '/late' }) })
    await submitted
    assert.equal(f.projects.late.id, 'late')
    assert.deepEqual(f.resolved, [])
})
