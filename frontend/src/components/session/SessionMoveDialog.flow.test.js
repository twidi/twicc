import test from 'node:test'
import assert from 'node:assert/strict'
import { h, reactive } from 'vue'
import { compileComponent, descendants, flush, makeRenderer } from '../../../tests/helpers/scrollerComponentHarness.js'
import { useSessionMove } from '../../composables/useSessionMove.js'
import * as remoteMessages from '../../i18n/remoteMessages.js'
import * as uiMessages from '../../i18n/uiMessages.js'
import * as options from '../project/sessionMoveOptions.js'

const row = { id: 'saved', type: 'session', project_id: 'main', title: 'Saved conversation', provider: 'codex' }
const projects = {
    main: { id: 'main', name: 'Repository', directory: '/fixture/repository', trust: true },
    branch: { id: 'branch', name: 'Branch', directory: '/fixture/worktree', worktree_of: 'main', trust: false },
}

async function mount(t, { autoSubmit = true, targetIds = ['branch'], hostIds = [], heldSends = [] } = {}) {
    const sent = [], successes = []
    const sourceRow = reactive({ ...row })
    const providers = reactive({ codex: true })
    const localProjects = reactive({ ...projects })
    const store = { projects: localProjects, getProject: id => localProjects[id], getSession: () => sourceRow,
        isProviderAvailable: provider => providers[provider],
        getProjectDisplayName: id => projects[id].name, getFailedSend: () => ({ text: 'Keep my message' }) }
    const records = new Map()
    const move = useSessionMove({
        send: frame => { sent.push(frame); return true },
        storage: { setItem: (key, value) => records.set(key, value), getItem: key => records.get(key) },
        onHeld() {}, onSuccess: (...args) => successes.push(args),
    })
    // The browser fixture renders the native project picker. This host exposes its Vue event to Node.
    const picker = {
        props: ['moveOptions'], emits: ['select-project', 'create-project', 'create-worktree'],
        render() {
            return h('picker', { options: this.moveOptions,
                onChange: id => this.$emit('select-project', id),
                onCreateProject: () => this.$emit('create-project'),
                queuedCreate: this.$.vnode.props['onCreate-project'] ?? this.$.vnode.props.onCreateProject,
                onCreateWorktree: project => this.$emit('create-worktree', project),
            }, this.$slots.trigger?.())
        },
    }
    const children = []
    function child(type, event) {
        return {
            props: ['showIntroHelp', 'moveSessionId', 'canUseDiskWorktree'],
            emits: [event, 'hide', 'after-hide'],
            methods: {
                open(project) {
                    children.push({
                        type, project, props: this.$props,
                        save: id => this.$emit(event, { id }),
                        hide: () => this.$emit('hide'),
                        afterHide: () => this.$emit('after-hide'),
                        sender: this.$.vnode.props[event === 'saved' ? 'onSaved' : 'onResolved'],
                    })
                },
                close() { this.$emit('hide'); this.$emit('after-hide') },
            },
            render: () => null,
        }
    }
    const dialog = compileComponent(new URL('./SessionMoveDialog.vue', import.meta.url), {
        '../../stores/data': { useDataStore: () => store },
        '../../composables/usePickerScope': { usePickerScope: () => ({}) },
        '../../i18n/remoteMessages.js': remoteMessages, '../../i18n/uiMessages.js': uiMessages,
        '../../utils/sessionTitle': { getSessionDisplayName: session => session.title },
        '../project/ProjectBadge.vue': { props: ['projectId'], render() { return h('badge', this.projectId) } },
        '../../utils/sessionMoveEligibility.js': await import('../../utils/sessionMoveEligibility.js'),
        '../project/NewSessionProjectPicker.vue': picker,
        '../project/ProjectEditDialog.vue': child('project', 'saved'),
        '../project/WorktreeDialog.vue': child('worktree', 'resolved'),
        '../project/ProjectTrustFields.vue': { render: () => null },
        vue: { ...await import('vue'), Teleport: 'teleport-body' },
        '../project/sessionMoveOptions.js': options,
        './SessionMoveCopySection.vue': {
            props: ['move', 'destination'],
            render() { return h('copy-section', { destinationId: this.destination?.id }) },
        },
    })
    move.open(row)
    const { renderer, root } = makeRenderer(140, el => {
        el.focus = () => {}
        el.setAttribute = (key, value) => { el.props[key] = value }
    })
    const app = renderer.createApp(dialog, { move })
    app.mount(root)
    t.after(() => app.unmount())
    const find = (type, where = () => true) => descendants(root, el => el.type === type && where(el))[0]
    const submit = () => find('wa-button', el => el.props.type === 'submit')
    async function reply(request, fields) {
        move.receiveMoveResult({ type: 'session_move_result', session_id: row.id, request_id: request.request_id, ...fields })
        await flush()
    }
    const targets = { phase: 'targets', source_id: 'main', provider: 'codex', target_ids: targetIds, worktree_parent_ids: hostIds, held_sends: heldSends }
    await reply(sent.at(-1), targets)
    const fixture = { find, submit, sent, reply, targets, successes, children, move, sourceRow, providers, localProjects }
    if (!autoSubmit) return fixture
    assert.equal(move.state.destination, '')
    assert.equal(submit().props.disabled, true)
    find('picker').props.onChange('branch')
    assert.equal(sent.at(-1).destination_id, 'branch')
    await reply(sent.at(-1), { phase: 'preview', provider: 'codex', preview_id: 'preview', destination_id: 'branch',
        source_id: 'main', source_trust: { state: true }, destination_trust: { state: false },
        inherited_trust: { state: null }, trusted: false, propagation: false, allows_edit: true, busy: true })
    assert.equal(find('code').text, projects.branch.directory)
    assert.equal(submit().text, 'Move after this turn')
    assert.equal(submit().props.disabled, false)
    const form = find('form')
    assert.equal(submit().props.form, form.props.id)
    form.props.onSubmit({ preventDefault() {} })
    const operation = sent.at(-1)
    assert.equal(operation.type, 'session_move_start')
    assert.equal(operation.after_turn, true)
    assert.equal(operation.edit, undefined)
    return { ...fixture, operation }
}

test('the rendered form keeps the dialog open until the watcher confirms the worktree', async t => {
    const { find, sent, operation, reply, successes } = await mount(t)
    await reply(operation, { phase: 'waiting', queued_count: 1, requires_response: true })
    assert.ok(find('p', el => el.text.includes('Queued messages: 1')))
    assert.ok(find('p', el => el.text.includes('response')))
    for (const phase of ['moving', 'awaiting_observation']) {
        await reply(operation, { phase, destination_id: 'branch' })
        assert.equal(find('wa-dialog').props.open, true)
        assert.deepEqual(successes, [])
    }
    for (let duplicate = 0; duplicate < 2; duplicate++) {
        await reply(operation, { phase: 'succeeded', destination_id: 'branch', settled: true })
    }
    assert.equal(find('wa-dialog').props.open, false)
    assert.deepEqual(successes, [['branch', row.id, null]])
    assert.equal(sent.filter(frame => frame.type === 'session_move_start').length, 1)
})

test('removing the worktree during the wait leaves the form actionable for a retained send', async t => {
    const { find, submit, sent, operation, reply, targets, successes } = await mount(t)
    const held = { origin: 'browser', ticket_id: 'ticket', request_id: 'next' }
    await reply(operation, { phase: 'changed', code: 'invalid_target', destination_id: 'branch',
        ui_message: { key: 'backend.sessionMove.target' }, settled: true, held_sends: [held] })
    await reply(sent.at(-1), { ...targets, target_ids: [], held_sends: [held] })
    assert.equal(find('wa-dialog').props.open, true)
    assert.equal(submit().props.disabled, true)
    assert.ok(find('wa-callout', el => el.props.variant === 'danger'))
    const release = find('wa-button', el => el.text === 'Send from Repository')
    assert.ok(release)
    assert.deepEqual(successes, [])
    release.props.onClick()
    assert.equal(sent.at(-1).type, 'session_move_release_send')
    assert.equal(sent.at(-1).ticket_id, held.ticket_id)
    assert.equal(sent.at(-1).project_id, 'main')
})

test('the open dialog closes when the server accepts cancellation of a queued move', async t => {
    const { find, operation, reply, sent } = await mount(t)
    await reply(operation, { phase: 'waiting', queued_count: 1, requires_response: false })
    find('wa-button', el => el.text === 'Cancel').props.onClick()
    assert.equal(sent.at(-1).type, 'session_move_cancel')
    assert.equal(sent.at(-1).request_id, operation.request_id)
    await reply(operation, { phase: 'cancelled', destination_id: 'branch', settled: true, held_sends: [] })
    assert.equal(find('wa-dialog').props.open, false)
})

test('an empty discovery can create a project, validate its exact ID, and retry', async t => {
    const { find, submit, sent, reply, targets, children, move, localProjects } =
        await mount(t, { autoSubmit: false, targetIds: [] })
    const picker = find('picker')
    assert.ok(picker.props.options)
    picker.props.onCreateProject()
    await flush()
    const created = children[0]
    assert.equal(created.props.showIntroHelp, false)
    assert.equal(created.props.moveSessionId, row.id)
    localProjects.created = { id: 'created', directory: '/fixture/created' }
    created.save('created')
    created.hide()
    created.afterHide()
    await reply(sent.at(-1), targets)
    const retry = find('wa-button', el => el.text === 'Retry')
    assert.ok(retry)
    retry.props.onClick()
    await reply(sent.at(-1), { ...targets, target_ids: ['created'] })
    assert.equal(move.state.destination, 'created')
    assert.equal(submit().props.disabled, true)
    assert.equal(sent.filter(frame => frame.type === 'session_move_start').length, 0)
})

test('a source-only host can open a worktree child and dismiss it without changing a trust draft', async t => {
    const { find, sent, children, move, reply, targets, sourceRow } =
        await mount(t, { autoSubmit: false, targetIds: [], hostIds: ['main'] })
    find('picker').props.onCreateWorktree(projects.main)
    await flush()
    const first = children[0]
    assert.equal(first.props.moveSessionId, row.id)
    assert.equal(first.props.canUseDiskWorktree({ destination_id: null }), true)
    assert.equal(first.props.canUseDiskWorktree({ destination_id: 'main' }), false)
    assert.equal(first.props.canUseDiskWorktree({ destination_id: 'branch' }), false)
    assert.equal(first.props.canUseDiskWorktree({ destination_id: 'branch' }, 'branch'), true)
    assert.equal(first.props.canUseDiskWorktree({ destination_id: 'missing' }), false)
    // An error leaves the current child and its form in place.
    await flush()
    assert.equal(children.length, 1)
    move.state.choice = 'trusted'
    move.state.propagation = true
    first.hide()
    first.afterHide()
    await flush()
    first.sender({ id: 'branch' })
    assert.equal(move.state.choice, 'trusted')
    assert.equal(move.state.propagation, true)
    assert.equal(move.state.destination, '')
    move.cancel()
    move.open(sourceRow)
    await reply(sent.at(-1), targets)
    find('picker').props.onCreateWorktree(projects.main)
    await flush()
    first.sender({ id: 'branch' })
    assert.equal(move.state.destination, '')
    assert.ok(move.state.creationToken)
})

for (const gate of ['stale', 'hybrid', 'disabled provider', 'changed source', 'release', 'waiting', 'recovery']) {
    test(`creation yields to ${gate}`, async t => {
        const autoSubmit = ['waiting', 'recovery'].includes(gate)
        const { find, sent, children, move, reply, sourceRow, providers, operation } = await mount(t, {
            autoSubmit, heldSends: gate === 'release' ? [{ ticket_id: 'ticket', request_id: 'next' }] : [],
        })
        const create = () => find('picker').props.onCreateProject()
        if (['stale', 'hybrid', 'disabled provider', 'changed source'].includes(gate)) {
            create()
            await flush()
            if (gate === 'disabled provider') providers.codex = false
            else if (gate === 'changed source') {
                sourceRow.project_id = 'branch'
                move.rowChanged('branch')
            }
            else sourceRow[gate] = true
            await flush()
            children[0].sender({ id: 'branch' })
            assert.equal(move.state.creationToken, null)
            assert.equal(move.state.pendingCreatedId, null)
            assert.equal(move.state.destination, '')
            if (gate === 'changed source') {
                await reply(sent.at(-1), { phase: 'targets', source_id: 'branch', provider: 'codex', target_ids: ['main'] })
                assert.equal(move.state.hasTargetDiscovery, true)
            }
            return
        }
        if (gate === 'release') {
            find('wa-button', el => el.text === 'Send from Repository').props.onClick()
            assert.equal(sent.at(-1).type, 'session_move_release_send')
        } else {
            const phase = gate === 'waiting' ? 'waiting' : 'awaiting_observation'
            await reply(operation, { phase, queued_count: 0 })
            assert.equal(move.state.phase, phase)
        }
        await flush()
        find('picker')?.props.onCreateProject()
        assert.equal(children.length, 0)
        assert.equal(move.state.creationToken, null)
        const request = sent.at(-1)
        const count = sent.length
        providers.codex = false
        await flush()
        providers.codex = true
        await flush()
        assert.equal(sent.length, count)
        if (gate === 'release') {
            await reply(request, { phase: 'released', held_sends: [] })
            assert.equal(sent.length, count + 1)
            assert.equal(sent.at(-1).type, 'session_move_targets')
        }
    })
}

test('disconnect keeps the child and defers its exact result until reconnection', async t => {
    const { find, submit, sent, reply, targets, children, move, localProjects } = await mount(t, { autoSubmit: false })
    find('picker').props.onCreateProject()
    await flush()
    const first = children[0]
    const token = move.state.creationToken
    move.disconnect()
    await flush()
    assert.equal(move.state.creationToken, token)
    const requests = sent.length
    localProjects.created = { id: 'created', directory: '/fixture/created' }
    first.save('created')
    first.hide()
    first.afterHide()
    await flush()
    assert.equal(move.state.pendingCreatedId, 'created')
    assert.equal(sent.length, requests)
    assert.equal(submit().props.disabled, true)
    move.reconnect()
    await reply(sent.at(-1), { ...targets, target_ids: ['created'] })
    assert.equal(sent.at(-1).type, 'session_move_preview')
    assert.equal(sent.at(-1).destination_id, 'created')
    assert.equal(move.state.destination, 'created')
    assert.equal(submit().props.disabled, true)
    assert.equal(sent.filter(frame => frame.type === 'session_move_start').length, 0)
})

test('ordinary target selection waits for an immediate confirmation', async t => {
    const { find, submit, sent, reply } = await mount(t, { autoSubmit: false })
    find('picker').props.onChange('branch')
    assert.equal(sent.at(-1).type, 'session_move_preview')
    await reply(sent.at(-1), { phase: 'preview', provider: 'codex', preview_id: 'preview', destination_id: 'branch',
        source_id: 'main', source_trust: { state: true }, destination_trust: { state: false },
        inherited_trust: { state: null }, trusted: false, propagation: false, allows_edit: true, busy: false })
    assert.equal(submit().props.disabled, false)
    assert.equal(sent.filter(frame => frame.type === 'session_move_start').length, 0)
    find('form').props.onSubmit({ preventDefault() {} })
    const starts = sent.filter(frame => frame.type === 'session_move_start')
    assert.equal(starts.length, 1)
    assert.equal(starts[0].after_turn, false)
})

test('regaining live eligibility rechecks targets and previews a retained choice', async t => {
    const { find, submit, sent, reply, targets, move, providers } = await mount(t, { autoSubmit: false })
    const preview = { phase: 'preview', provider: 'codex', preview_id: 'before', destination_id: 'branch',
        source_id: 'main', source_trust: { state: true }, destination_trust: { state: false },
        inherited_trust: { state: null }, trusted: false, propagation: false, allows_edit: true }
    find('picker').props.onChange('branch')
    await reply(sent.at(-1), preview)
    assert.equal(submit().props.disabled, false)

    providers.codex = false
    await flush()
    assert.equal(move.state.hasTargetDiscovery, false)
    assert.equal(submit().props.disabled, true)
    const previous = sent.length

    providers.codex = true
    await flush()
    assert.equal(sent.length, previous + 1)
    assert.equal(sent.at(-1).type, 'session_move_targets')
    assert.equal(submit().props.disabled, true)
    await reply(sent.at(-1), targets)
    assert.equal(sent.at(-1).type, 'session_move_preview')
    assert.equal(sent.at(-1).destination_id, 'branch')
    await reply(sent.at(-1), { ...preview, preview_id: 'after' })
    assert.equal(submit().props.disabled, false)
    assert.equal(move.state.preview.preview_id, 'after')

    providers.codex = false
    await flush()
    move.disconnect()
    providers.codex = true
    const offline = sent.length
    await flush()
    assert.equal(sent.length, offline)
    move.reconnect()
    assert.equal(sent.length, offline + 1)
    await reply(sent.at(-1), { ...targets, target_ids: [] })
    assert.equal(move.state.destination, '')
    assert.equal(move.state.hasTargetDiscovery, true)
    assert.equal(submit().props.disabled, true)
})

for (const change of ['invocation', 'source', 'eligibility']) {
    test(`an after-hide callback from old picker cannot open a child after changing ${change}`, async t => {
        const { find, sent, children, move, targets, sourceRow, providers } = await mount(t, { autoSubmit: false })
        const queuedCreate = find('picker').props.queuedCreate
        let freshTargets = targets
        if (change === 'invocation') {
            move.cancel()
            move.open(sourceRow)
        } else if (change === 'source') {
            sourceRow.project_id = 'branch'
            move.rowChanged('branch')
            freshTargets = { ...targets, source_id: 'branch', target_ids: ['main'] }
        } else {
            providers.codex = false
            await flush()
            providers.codex = true
            await flush()
        }
        // The socket can deliver discovery before Vue removes the old picker.
        move.receiveMoveResult({ ...freshTargets, type: 'session_move_result', session_id: row.id,
            request_id: sent.at(-1).request_id })
        assert.equal(move.canCreateDestination, true)
        queuedCreate()
        await flush()
        assert.equal(children.length, 0)
        assert.equal(move.state.creationToken, null)
        find('picker').props.onCreateProject()
        await flush()
        assert.equal(children.length, 1)
    })
}

test('the copy section follows the preview and a failed move lists what it copied', async t => {
    const { find, submit, sent, reply, move, sourceRow } = await mount(t, { autoSubmit: false })
    sourceRow.projectless_folder = '/data/projectless/abc123'
    find('picker').props.onChange('branch')
    const previewFrame = { phase: 'preview', provider: 'codex', preview_id: 'preview', destination_id: 'branch',
        source_id: 'main', source_trust: { state: true }, destination_trust: { state: true },
        inherited_trust: { state: null }, trusted: true, propagation: false, allows_edit: false, busy: false }
    await reply(sent.at(-1), { ...previewFrame, copy: { available: false } })
    assert.equal(!!find('copy-section'), false)
    move.selectDestination('branch')
    await reply(sent.at(-1), { ...previewFrame, copy: { available: true } })
    const section = find('copy-section')
    // The section shows no source path: the checkbox alone names the copy.
    assert.equal('sourcePath' in section.props, false)
    assert.equal(section.props.destinationId, 'branch')

    move.setCopyEnabled(true)
    await flush()
    assert.equal(sent.at(-1).type, 'session_move_copy_preview')
    assert.equal(submit().props.disabled, true)
    await reply(sent.at(-1), { phase: 'copy_preview', destination_id: 'branch', target: null, entries: [],
        new_count: 0, truncated: false })
    assert.equal(submit().props.disabled, false)
    find('form').props.onSubmit({ preventDefault() {} })
    const start = sent.at(-1)
    assert.deepEqual(start.copy, { target: null, overwrite: [] })
    await flush()
    // Never compare a rendered node: a failure would print the whole tree.
    assert.equal(!!find('copy-section'), false)

    await reply(start, { phase: 'failed', settled: true, destination_id: 'branch', code: 'move_failed',
        ui_message: { key: 'backend.sessionMove.failed' },
        copy_report: { copied: ['a.txt', 'b.txt'], copied_count: 250, overwritten: [], overwritten_count: 0,
            skipped: [], skipped_count: 0, excluded: [], excluded_count: 0 } })
    const report = find('div', el => el.props.class === 'copy-report')
    assert.equal(!!report, true)
    // An element keeps its own text only: gather the text of the whole block.
    const text = descendants(report, () => true).map(el => el.text).join('|')
    assert.equal(text.includes('Copied files (250):'), true)
    assert.equal(text.includes('a.txt\nb.txt'), true)
    assert.equal(text.includes('and 248 more'), true)
    assert.equal(text.includes('Overwritten'), false)
})
