import test from 'node:test'
import assert from 'node:assert/strict'
import { h } from 'vue'
import { compileComponent, descendants, flush, makeRenderer } from '../../../tests/helpers/scrollerComponentHarness.js'
import { useSessionMove } from '../../composables/useSessionMove.js'
import * as remoteMessages from '../../i18n/remoteMessages.js'
import * as uiMessages from '../../i18n/uiMessages.js'
import * as options from '../project/sessionMoveOptions.js'

const row = { id: 'saved', project_id: 'main', title: 'Saved conversation', provider: 'codex' }
const projects = {
    main: { id: 'main', name: 'Repository', directory: '/fixture/repository', trust: true },
    branch: { id: 'branch', name: 'Branch', directory: '/fixture/worktree', worktree_of: 'main', trust: false },
}

async function mount(t) {
    const sent = [], successes = []
    const store = { projects, getProject: id => projects[id], getSession: () => row,
        getProjectDisplayName: id => projects[id].name, getFailedSend: () => ({ text: 'Keep my message' }) }
    const records = new Map()
    const move = useSessionMove({
        send: frame => { sent.push(frame); return true },
        storage: { setItem: (key, value) => records.set(key, value), getItem: key => records.get(key) },
        onHeld() {}, onSuccess: (...args) => successes.push(args),
    })
    // The browser fixture renders the native project picker. This host exposes its Vue event to Node.
    const picker = { props: ['modelValue'], emits: ['update:modelValue'], render() {
        return h('picker', { value: this.modelValue, onChange: id => this.$emit('update:modelValue', id) })
    } }
    const dialog = compileComponent(new URL('./SessionMoveDialog.vue', import.meta.url), {
        '../../stores/data': { useDataStore: () => store },
        '../../composables/usePickerScope': { usePickerScope: () => ({}) },
        '../../i18n/remoteMessages.js': remoteMessages, '../../i18n/uiMessages.js': uiMessages,
        '../../utils/sessionTitle': { getSessionDisplayName: session => session.title },
        '../project/ProjectBadge.vue': { props: ['projectId'], render() { return h('badge', this.projectId) } },
        '../project/ProjectTargetSelect.vue': picker, '../project/ProjectTrustFields.vue': { render: () => null },
        '../project/sessionMoveOptions.js': options,
    })
    move.open(row)
    const { renderer, root } = makeRenderer(140, el => {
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
    const targets = { phase: 'targets', source_id: 'main', provider: 'codex', target_ids: ['branch'], held_sends: [] }
    await reply(sent.at(-1), targets)
    assert.equal(find('picker').props.value, '')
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
    return { find, submit, sent, operation, reply, targets, successes }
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
    assert.deepEqual(successes, [['branch', row.id]])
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
