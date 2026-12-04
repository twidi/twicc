// Mount the production App, sidebar row, socket dispatcher, dialog, IndexedDB and toasts.
// The transport exposes synthetic frames for a browser driver to release individually.
import { createApp, h } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createNotivue } from 'notivue'
import 'notivue/notification.css'
import '@awesome.me/webawesome/dist/styles/webawesome.css'
import '@awesome.me/webawesome/dist/styles/themes/default.css'
import '@awesome.me/webawesome/dist/components/button/button.js'
import '@awesome.me/webawesome/dist/components/callout/callout.js'
import '@awesome.me/webawesome/dist/components/dialog/dialog.js'
import '@awesome.me/webawesome/dist/components/dropdown/dropdown.js'
import '@awesome.me/webawesome/dist/components/dropdown-item/dropdown-item.js'
import '@awesome.me/webawesome/dist/components/option/option.js'
import '@awesome.me/webawesome/dist/components/select/select.js'
import '@awesome.me/webawesome/dist/components/icon/icon.js'
import '@awesome.me/webawesome/dist/components/tooltip/tooltip.js'
import '@awesome.me/webawesome/dist/components/radio/radio.js'
import '@awesome.me/webawesome/dist/components/radio-group/radio-group.js'
import '@awesome.me/webawesome/dist/components/switch/switch.js'
import { i18n } from '../../src/i18n/index.js'
import { getAllInflightSends } from '../../src/utils/inflightStorage.js'
import { vScrollShadow } from '../../src/utils/scrollEdges'
import { useDataStore } from '../../src/stores/data'
import { useSettingsStore } from '../../src/stores/settings'
import { sendWsMessage } from '../../src/composables/useWebSocket'
import SessionListItem from '../../src/components/session/list/SessionListItem.vue'
import App from '../../src/App.vue'

const params = new URLSearchParams(location.search)
const provider = params.get('provider') === 'claude_code' ? 'claude_code' : 'codex'
const process = params.get('state') || 'busy'
const id = 'move-fixture-session'
const rows = [
    { id: 'main', name: 'Repository', directory: '/fixture/repository', trust: true },
    { id: 'branch', name: 'Branch', directory: '/fixture/worktree', worktree_of: 'main', trust: false },
    { id: 'other', name: 'Zeta', directory: '/fixture/other', trust: true },
]
const session = { id, project_id: 'main', provider, title: 'Saved conversation', type: 'session', last_line: 1 }
const serverSession = { ...session }
const scenario = {
    source: 'main', targets: ['branch', 'other'], held: [], busy: process === 'busy',
    destinationTrust: false, sends: [], checkStates: {}, offline: false,
}
const outbound = []
const reads = []
let socket
class FixtureSocket {
    static OPEN = 1
    constructor(url) {
        if (new URL(url, location.href).pathname !== '/ws/') throw Error('Fixture accepts only the application socket')
        this.readyState = 0
        socket = this
        setTimeout(() => this.open(), 0)
    }
    open() {
        if (scenario.offline || this.readyState !== 0) return
        this.readyState = 1
        this.onopen?.(new Event('open'))
    }
    send(text) {
        const frame = JSON.parse(text)
        outbound.push(frame)
        queueMicrotask(() => {
            if (this.readyState !== 1) return
            const result = fields => this.receive({ type: 'session_move_result', session_id: id, request_id: frame.request_id, ...fields })
            if (frame.type === 'ping') this.receive({ type: 'pong' })
            if (frame.type === 'resume_browser_sends' && !params.has('holdResume')) {
                this.receive({ type: 'browser_sends_resumed', sends: scenario.sends })
            }
            if (frame.type === 'session_move_check_send') {
                result({ phase: 'send_status', send_state: scenario.checkStates[frame.send_id] || 'untracked' })
            }
            if (frame.type === 'session_move_targets') {
                result({ phase: 'targets', source_id: scenario.source, provider, target_ids: scenario.targets, held_sends: scenario.held })
            }
            if (frame.type === 'session_move_preview') {
                const trusted = frame.destination_id === 'other' || scenario.destinationTrust
                result({ phase: 'preview', provider, preview_id: frame.request_id, destination_id: frame.destination_id,
                    source_id: scenario.source, source_trust: { state: true }, destination_trust: { state: trusted },
                    inherited_trust: { state: null }, trusted, propagation: false, allows_edit: !trusted, busy: scenario.busy })
            }
        })
    }
    receive(frame) {
        if (this.readyState !== 1) throw Error('Fixture socket is disconnected')
        this.onmessage(new MessageEvent('message', { data: JSON.stringify(frame) }))
    }
    close() {
        this.readyState = 3
        this.onclose?.(new CloseEvent('close', { code: 1000 }))
    }
}
window.WebSocket = FixtureSocket
window.fetch = async (input, options = {}) => {
    const path = new URL(input.url ?? input, location.href).pathname
    const method = options.method ?? input.method ?? 'GET'
    reads.push([method, path])
    if (method === 'GET') {
        if (path === '/api/home/') return Response.json({ projects: rows })
        if (path.endsWith('/items/') || path.endsWith('/items/metadata/')) return Response.json([])
        if (path === '/api/projects/') return Response.json(rows)
        if (path === '/api/uploads/') return Response.json([])
        if (path.endsWith('/async-questions/')) return Response.json({ version: 1, revision: 0, widget_enabled: true, batches: [], resolutions: {} })
        if (path === '/api/sessions/' || path === '/api/projects/main/sessions/' || path === '/api/projects/branch/sessions/') return Response.json({ sessions: [serverSession], has_more: false })
        if (path === '/api/sessions/' + id + '/') return Response.json(serverSession)
        if (path === '/api/artifact-bookmarks/') return Response.json({ bookmarks: [] })
    }
    return new Response(null, { status: 404 })
}
const pinia = createPinia()
const store = useDataStore(pinia)
const settings = useSettingsStore(pinia)
settings._disabledProvidersPresent = true
settings.disabledProviders = []
settings.telemetryNoticeSeen = true
store.applyProviderStates({ claude_code: 'running', codex: 'running' })
store.sessions[id] = { ...session }
if (process !== 'stopped') {
    store.processStates[id] = { state: process === 'busy' ? 'assistant_turn' : 'user_turn', tools: [], pending_requests: [] }
}
store.localState.awaitingSendResume = true
await store.hydrateInflightSends()
const router = createRouter({ history: createMemoryHistory(), routes: [
    { name: 'session', path: '/project/:projectId/session/:sessionId', component: {
        render: () => h(SessionListItem, { session: store.sessions[id], active: true }),
    } },
] })
await router.push({ name: 'session', params: { projectId: 'main', sessionId: id } })
const app = createApp(App)
app.use(pinia).use(router).use(i18n).use(createNotivue({ teleportTo: '#twicc-toasts', notifications: { success: { duration: 5000 } } }))
app.directive('scroll-shadow', vScrollShadow)
app.mount('#app')

// Drive only the server side and the sender's documented bookkeeping boundary.
// Menu selection, form submission, status recovery and release still go through App.vue.
window.moveFixture = {
    id, outbound, reads, store, serverSession, router, scenario,
    receive: frame => socket.receive(frame),
    reply(request, fields) {
        socket.receive({ type: 'session_move_result', session_id: id, request_id: request.request_id, ...fields })
    },
    disconnect() {
        scenario.offline = true
        socket.close()
    },
    reconnect() {
        scenario.offline = false
        socket.open()
    },
    records: getAllInflightSends,
    sendInput(requestId, attachmentId) {
        const text = 'identical'
        const attachments = [{ bucket: 'staged', id: attachmentId, name: 'note.txt', size: 4, mimeType: 'text/plain', kind: 'document' }]
        store.registerOutgoingSend(id, 'main', requestId, { text, attachments })
        sendWsMessage({ type: 'send_message', request_id: requestId, session_id: id, project_id: 'main', text,
            attachments: attachments.map(({ bucket, id }) => ({ bucket, id })) })
    },
}

// Open /tests/browser/sessionMoveDialog.html on the worktree Vite server in a fresh Chrome profile.
// Run await moveFixture.verifyBusyMove() in DevTools on a fresh page. The production controls handle
// the keys and form submission. For a manual run, use the row menu and use reply(outbound.at(-1), fields)
// on moveFixture to deliver a private phase. receive(frame) delivers a watcher or sender frame.
// ?provider=claude_code selects Claude. state=idle or state=stopped selects an immediate move.
// holdResume pauses the sender reply across a reload.
// disconnect() holds the transport offline. reconnect() permits the next socket to open.
// Open a second tab of the same fixture to share its isolated IndexedDB. sendInput(id, attachmentId)
// stages one synthetic input. records() reads the persisted snapshots from either tab.
async function until(read, description) {
    const deadline = performance.now() + 5000
    while (performance.now() < deadline) {
        const value = read()
        if (value) return value
        await new Promise(resolve => setTimeout(resolve, 20))
    }
    throw Error('Timed out waiting for ' + description)
}
function press(key) {
    let focused = document.activeElement
    while (focused.shadowRoot?.activeElement) focused = focused.shadowRoot.activeElement
    focused.dispatchEvent(new KeyboardEvent('keydown', { key, code: key, bubbles: true, cancelable: true, composed: true }))
}
window.moveFixture.verifyBusyMove = async function () {
    const dialog = () => document.querySelector('.move-dialog')
    const picker = () => dialog()?.querySelector('wa-select')
    const submit = () => dialog()?.querySelector('wa-button[variant=brand]')
    const toastText = () => document.querySelector('#twicc-toasts').textContent
    const expect = (condition, message) => { if (!condition) throw Error(message) }

    document.querySelector('.session-menu-trigger').click()
    await until(() => document.querySelector('wa-dropdown.session-menu')?.open, 'the sidebar menu')
    const items = [...document.querySelectorAll('.session-menu wa-dropdown-item')]
    expect(items.at(-2)?.value === 'edit-project' && items.at(-1)?.value === 'move-session', 'Missing move menu entry')
    items.at(-1).click()
    await until(() => picker() && document.activeElement === picker(), 'destination focus')
    expect(!picker().value && submit().disabled, 'The destination must start empty')
    const options = [...picker().querySelectorAll('wa-option')]
    expect(options[0].disabled && options[1].label === 'Worktrees (1)' && options[2].label === 'Repository / Branch',
        'The source and its worktree must appear in one group')

    press('ArrowDown')
    await until(() => document.activeElement?.tagName === 'WA-OPTION', 'open destination options')
    for (let index = 0; index < options.length && document.activeElement.value !== 'branch'; index++) {
        const previous = document.activeElement
        press('ArrowDown')
        await until(() => document.activeElement !== previous, 'next destination option')
    }
    expect(document.activeElement.value === 'branch', 'Keyboard did not reach the worktree')
    press('Enter')
    await until(() => !picker().open && !submit().disabled, 'worktree preview')
    expect(dialog().innerText.includes('/fixture/worktree') && dialog().innerText.includes('The current project is trusted.'),
        'Missing path or trust comparison')
    const form = dialog().querySelector('form')
    let submitted = false
    form.addEventListener('submit', event => { submitted = event.submitter.form === form }, { once: true })
    submit().click()
    const op = await until(() => outbound.find(frame => frame.type === 'session_move_start'), 'move start')
    expect(submitted && op.after_turn && !op.edit, 'The busy move must submit the native form')
    const progress = fields => this.reply(op, { destination_id: 'branch', held_sends: [], ...fields })
    progress({ phase: 'waiting', queued_count: 1, requires_response: true })
    await until(() => dialog().innerText.includes('Queued messages: 1'), 'the queued count')
    expect(dialog().innerText.includes('needs a response'), 'Missing response request')
    progress({ phase: 'moving' })
    progress({ phase: 'awaiting_observation' })
    await until(() => dialog().innerText.includes('Waiting for confirmation'), 'the watcher wait')
    expect(!toastText().includes('Session moved'), 'A provider result alone cannot confirm a move')

    this.receive({ type: 'session_rehomed', session_id: id, old_project_id: 'main', new_project_id: 'branch' })
    progress({ phase: 'succeeded', settled: true })
    progress({ phase: 'succeeded', settled: true })
    await until(() => !dialog().open && toastText().includes('Session moved to Branch.'), 'the success toast')
    expect(toastText().split('Session moved to Branch.').length === 2, 'Expected one destination toast')
    expect(store.getSession(id).project_id === 'branch' && router.currentRoute.value.params.sessionId === id,
        'The watcher must update the same open session')
    return 'Passed the saved-session sidebar move through watcher confirmation'
}
