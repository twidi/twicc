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
import '@awesome.me/webawesome/dist/components/checkbox/checkbox.js'
import '@awesome.me/webawesome/dist/components/color-picker/color-picker.js'
import '@awesome.me/webawesome/dist/components/divider/divider.js'
import '@awesome.me/webawesome/dist/components/input/input.js'
import '@awesome.me/webawesome/dist/components/popup/popup.js'
import '@awesome.me/webawesome/dist/components/spinner/spinner.js'
import '@awesome.me/webawesome/dist/components/tab/tab.js'
import '@awesome.me/webawesome/dist/components/tab-group/tab-group.js'
import '@awesome.me/webawesome/dist/components/tab-panel/tab-panel.js'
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
    { id: 'main', name: 'Repository', directory: '/fixture/repository', git_root: '/fixture/repository', trust: true },
    { id: 'branch', name: 'Branch', directory: '/fixture/worktree', worktree_of: 'main', trust: false },
    { id: 'other', name: 'Zeta', directory: '/fixture/other', trust: true },
]
const session = { id, project_id: 'main', provider, title: 'Saved conversation', type: 'session', last_line: 1 }
const serverSession = { ...session }
const createdProject = { id: 'created-project', name: 'New destination', directory: '/fixture/new-project', trust: false }
const createdWorktree = { id: 'created-worktree', name: 'New branch', directory: '/fixture/new-worktree', worktree_of: 'main', trust: false }
const adoptedWorktree = { id: 'adopted-worktree', name: 'Disk branch', directory: '/fixture/disk-worktree', worktree_of: 'main', trust: false }
const diskRow = { path: adoptedWorktree.directory, canonical_path: adoptedWorktree.directory,
    branch: 'disk-branch', registration_id: adoptedWorktree.id, destination_id: null, usable: true }
const scenario = {
    source: 'main', targets: ['branch', 'other'], held: [], busy: process === 'busy',
    destinationTrust: false, worktreeParents: ['main'], diskRows: [], holdTargets: false,
    deferredTargets: [], holdProject: false, deferredProjects: [], projectError: false, sends: [], checkStates: {}, offline: false,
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
                const targets = { phase: 'targets', source_id: scenario.source, provider,
                    target_ids: [...scenario.targets], worktree_parent_ids: scenario.worktreeParents, held_sends: scenario.held }
                if (scenario.holdTargets) scenario.deferredTargets.push(overrides => result({ ...targets, ...overrides }))
                else result(targets)
            }
            if (frame.type === 'session_move_preview') {
                const trusted = scenario.destinationTrust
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
    const url = new URL(input.url ?? input, location.href)
    const path = url.pathname
    const method = options.method ?? input.method ?? 'GET'
    reads.push([method, path, url.search, options.body ? JSON.parse(options.body) : null])
    if (method === 'POST' && path === '/api/projects/') {
        if (scenario.projectError) return Response.json({ code: 'fixture_error', error: 'Fixture creation failed' }, { status: 409 })
        if (scenario.holdProject) await new Promise(resolve => scenario.deferredProjects.push(resolve))
        return Response.json(createdProject)
    }
    if (method === 'POST' && path === '/api/projects/main/worktrees/') return Response.json(createdWorktree)
    if (method === 'POST' && path === '/api/projects/main/worktrees/adopt/') return Response.json(adoptedWorktree)
    if (method === 'GET') {
        if (path === '/api/home/') return Response.json({ projects: rows })
        if (path.endsWith('/items/') || path.endsWith('/items/metadata/')) return Response.json([])
        if (path === '/api/projects/') return Response.json(rows)
        if (path === '/api/projects/main/branches/') return Response.json({ branches: [] })
        if (path === '/api/projects/main/worktrees/') return Response.json({ worktrees: scenario.diskRows })
        if (path === '/api/home-directory/') return Response.json({ path: '/fixture' })
        if (path === '/api/directory-tree/') return Response.json({ path: '/fixture', children: [] })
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
const dialog = () => document.querySelector('.move-dialog')
const picker = () => dialog()?.querySelector('.move-destination-picker')
const trigger = () => dialog()?.querySelector('.move-destination-trigger')
const submitFor = root => [...root.querySelectorAll('wa-button')].find(button => button.type === 'submit')
const submit = () => dialog() && submitFor(dialog())
const toastText = () => document.querySelector('#twicc-toasts').textContent
const menuItem = value => [...picker().querySelectorAll('wa-dropdown-item')].find(item => item.value === value)
const projectDialog = () => document.querySelector('.project-edit-dialog[open]')
const worktreeDialog = () => document.querySelector('.worktree-dialog[open]')
const starts = () => outbound.filter(frame => frame.type === 'session_move_start')
const previewed = projectId => outbound.some(frame => frame.type === 'session_move_preview' && frame.destination_id === projectId)
const requests = (method, path) => reads.filter(([requestMethod, requestPath]) => requestMethod === method && requestPath === path)
const expect = (condition, message) => { if (!condition) throw Error(message) }
const delayFocus = () => new Promise(resolve => setTimeout(resolve, 50))

async function openMove() {
    document.querySelector('.session-menu-trigger').click()
    await until(() => document.querySelector('wa-dropdown.session-menu')?.open, 'the sidebar menu')
    const items = [...document.querySelectorAll('.session-menu wa-dropdown-item')]
    expect(items.at(-2)?.value === 'edit-project' && items.at(-1)?.value === 'move-session', 'Missing move menu entry')
    items.at(-1).click()
    await until(() => trigger() && document.activeElement === trigger() && submit(), 'destination focus and submit')
    expect(trigger().textContent.includes('Choose a destination') && submit().disabled, 'The destination must start empty')
}
async function openPicker() {
    trigger().click()
    await until(() => picker().open && menuItem('__new_project__'), 'the destination menu')
}
async function openProject() {
    await openPicker()
    menuItem('__new_project__').click()
    return until(() => {
        const child = projectDialog()
        return document.activeElement === child?.querySelector('.directory-input') && child
    }, 'the focused project directory input')
}
function enter(input, value) {
    input.value = value
    input.dispatchEvent(new Event('input', { bubbles: true, composed: true }))
}
function childSubmit(child) {
    const button = submitFor(child)
    expect(child.querySelector('form').id === button.getAttribute('form'), 'The child submit must target its own form')
    button.click()
}
async function waitForDestination(project) {
    await until(() => !submit().disabled && dialog().querySelector('code')?.textContent === project.directory, 'preview for ' + project.id)
    expect(trigger().textContent.includes(project.name), 'The destination badge must show ' + project.id)
    expect(previewed(project.id), 'Missing exact preview ID for ' + project.id)
    expect(starts().length === 0, 'Child success must wait for an explicit move confirmation')
}
async function chooseBranch() {
    await openPicker()
    menuItem('worktrees-toggle:main').click()
    await until(() => menuItem('branch'), 'the expanded worktree')
    menuItem('branch').click()
    await waitForDestination(rows[1])
}
function setTrust(choice) {
    const field = dialog().querySelector('.trust-select')
    expect(field, 'Missing the trust draft controls')
    field.value = choice
    field.dispatchEvent(new Event('change', { bubbles: true, composed: true }))
}

async function focusMenuItem(value) {
    const rowCount = picker().querySelectorAll('wa-dropdown-item').length
    for (let index = 0; index < rowCount && document.activeElement !== menuItem(value); index++) {
        const previous = document.activeElement
        press('ArrowDown')
        await until(() => document.activeElement !== previous, 'next destination row')
    }
    expect(document.activeElement === menuItem(value), 'Keyboard did not reach ' + value)
}

window.moveFixture.setupBusyMove = openMove
window.moveFixture.verifyBusyMove = async function ({ native = false } = {}) {
    if (!native) {
        await openMove()
        await openPicker()
        await until(() => document.activeElement?.tagName === 'WA-DROPDOWN-ITEM', 'open destination options')
        await focusMenuItem('worktrees-toggle:main')
        press('Enter')
        await until(() => menuItem('branch'), 'the expanded worktree')
        await focusMenuItem('branch')
        press('Enter')
    }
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

window.moveFixture.verifyCreateProject = async function () {
    scenario.targets = []
    scenario.worktreeParents = []
    await openMove()
    const child = await openProject()
    enter(child.querySelector('.directory-input'), createdProject.directory)
    scenario.targets = [createdProject.id]
    childSubmit(child)
    await waitForDestination(createdProject)
    dialog().querySelector('wa-button[slot=footer]').click()
    await until(() => !dialog().open, 'move dismissal')
    expect(store.getProject(createdProject.id)?.directory === createdProject.directory, 'New project is missing from the store')
    expect(store.getSession(id).project_id === 'main' && router.currentRoute.value.params.projectId === 'main',
        'Cancel must preserve the route and source session')
    return 'Created a project from an empty destination list'
}

window.moveFixture.setupWorktreeAction = async function () {
    scenario.targets = []
    await openMove()
    await openPicker()
    const action = menuItem('main').querySelector('.worktree-button-trigger')
    expect(action?.getBoundingClientRect().width, 'Missing the source-only host action')
    return 'Tap .move-destination-picker .worktree-button-trigger'
}

window.moveFixture.verifyCreateWorktree = async function () {
    const child = await until(worktreeDialog, 'worktree child opened by touch')
    const branch = child.querySelector('wa-tab-panel[name=new] wa-input')
    await until(() => document.activeElement === branch, 'branch input focus')
    enter(branch, 'new-branch')
    enter(child.querySelector('.directory-input'), createdWorktree.directory)
    scenario.targets = [createdWorktree.id]
    childSubmit(child)
    await waitForDestination(createdWorktree)
    const posts = requests('POST', '/api/projects/main/worktrees/')
    expect(posts.length === 1 && posts[0][3].move_session_id === id, 'Expected one move-scoped worktree POST')
    submit().click()
    const latest = await until(() => starts()[0], 'explicit move start')
    const preview = outbound.find(frame => frame.request_id === latest.preview_id)
    expect(starts().length === 1 && preview.destination_id === createdWorktree.id, 'Move start must use the created worktree preview')
    return 'Created a worktree from a source-only host'
}

window.moveFixture.verifyAdoptWorktree = async function () {
    scenario.diskRows = [diskRow]
    await this.setupWorktreeAction()
    menuItem('main').querySelector('.worktree-button-trigger').click()
    const child = await until(worktreeDialog, 'worktree child')
    child.querySelector('wa-tab[panel=existing]').click()
    const select = await until(() => child.querySelector('.fs-trigger'), 'disk worktree chooser')
    select.click()
    const row = await until(() => [...child.querySelectorAll('wa-dropdown-item')].find(item => item.value === diskRow.path),
        'unknown disk worktree option')
    row.click()
    const choose = await until(() => {
        const button = child.querySelector('[slot=footer] wa-button[variant=brand]')
        return child.querySelector('.worktree-path-hint')?.textContent === diskRow.path &&
            button && !button.disabled && button
    }, 'the enabled Use this worktree button')
    scenario.holdTargets = true
    choose.click()
    const first = await until(() => scenario.deferredTargets.shift(), 'deferred adoption validation')
    expect(submit().disabled && starts().length === 0, 'Move confirmation must wait for validation')
    first({ target_ids: [] })
    const retry = await until(() => [...dialog().querySelectorAll('wa-button[slot=footer]')].find(button => button.textContent.trim() === 'Retry'),
        'created destination retry')
    scenario.targets = [adoptedWorktree.id]
    scenario.holdTargets = false
    retry.click()
    await waitForDestination(adoptedWorktree)
    const posts = requests('POST', '/api/projects/main/worktrees/adopt/')
    expect(posts.length === 1 && posts[0][3].move_session_id === id, 'Validation retry must not repeat adoption')
    const readsForDisk = requests('GET', '/api/projects/main/worktrees/')
    expect(readsForDisk.some(([, , query]) => new URLSearchParams(query).get('move_session_id') === id),
        'The worktree list must request the move-specific rows')
    return 'Adopted a disk worktree and retried destination validation'
}

window.moveFixture.setupChildFocus = async function () {
    await openMove()
    await chooseBranch()
    setTrust('trusted')
    await openPicker()
    menuItem('main').focus()
    await until(() => document.activeElement === menuItem('main'), 'keyboard focus on the host row')
    return 'Press Right Arrow, then Enter'
}
window.moveFixture.childFocusError = async function () {
    const child = await until(worktreeDialog, 'worktree child opened by keyboard')
    const branch = child.querySelector('wa-tab-panel[name=new] wa-input')
    await until(() => document.activeElement === branch, 'branch input focus')
    enter(branch, 'retained-branch')
    enter(child.querySelector('.directory-input'), 'relative-path')
    childSubmit(child)
    await until(() => child.querySelector('.error-callout'), 'the inline worktree error')
    expect(branch.value === 'retained-branch' && document.activeElement === branch, 'Child validation must retain input and keyboard focus')
    return 'Press Escape'
}
window.moveFixture.childFocusAfterEscape = async function () {
    await until(() => !worktreeDialog(), 'worktree Escape dismissal')
    await delayFocus()
    expect(document.activeElement === trigger(), 'Deferred focus must return to the destination trigger')
    expect(dialog().querySelector('.trust-select')?.value === 'trusted', 'Escape must preserve the trust draft')
    return 'Press Enter'
}
window.moveFixture.childFocusLateSuccess = async function () {
    await until(() => picker().open, 'destination menu reopened by keyboard')
    menuItem('__new_project__').click()
    const child = await until(() => {
        const current = projectDialog()
        return document.activeElement === current?.querySelector('.directory-input') && current
    }, 'project directory input focus')
    scenario.projectError = true
    enter(child.querySelector('.directory-input'), createdProject.directory)
    childSubmit(child)
    await until(() => child.querySelector('wa-callout[variant=danger]'), 'project creation error')
    expect(child.querySelector('.directory-input').value === createdProject.directory, 'Failed creation must retain the directory')
    scenario.projectError = false
    scenario.holdProject = true
    childSubmit(child)
    await until(() => scenario.deferredProjects.length, 'deferred project creation')
    return 'Press Escape'
}
window.moveFixture.verifyChildFocus = async function () {
    await until(() => !projectDialog(), 'project Escape dismissal')
    await delayFocus()
    expect(document.activeElement === trigger(), 'Project Escape must return focus to the trigger')
    await openPicker()
    menuItem('other').click()
    await waitForDestination(rows[2])
    const trust = dialog().querySelector('.trust-select')
    trust.focus()
    const release = scenario.deferredProjects.shift()
    expect(release, 'Expected a retired project creation response')
    release()
    await until(() => store.getProject(createdProject.id), 'the late project store update')
    await delayFocus()
    expect(document.activeElement === trust, 'Retired child success must preserve the newer focus')
    expect(!previewed(createdProject.id) && trigger().textContent.includes(rows[2].name), 'Retired child success must preserve the newer choice')
    return 'Verified native Escape, keyboard return focus, inline errors, and a late creation response'
}

window.moveFixture.verifySupersededChoice = async function () {
    await openMove()
    const child = await openProject()
    enter(child.querySelector('.directory-input'), createdProject.directory)
    scenario.holdTargets = true
    childSubmit(child)
    const release = await until(() => scenario.deferredTargets.shift(), 'delayed validation for created project A')
    await until(() => !trigger().disabled, 'another destination while A validates')
    await openPicker()
    menuItem('other').click()
    await waitForDestination(rows[2])
    setTrust('trusted')
    const trust = dialog().querySelector('.trust-select')
    trust.focus()
    release({ target_ids: [createdProject.id, 'other'] })
    await delayFocus()
    expect(trigger().textContent.includes(rows[2].name) && trust.value === 'trusted' && document.activeElement === trust,
        'A stale validation reply must preserve B, its trust draft and its focus')
    expect(!previewed(createdProject.id) && !starts().length, 'A stale reply must not preview or start a move')
    return 'A delayed creation result preserved the newer destination and trust draft'
}
