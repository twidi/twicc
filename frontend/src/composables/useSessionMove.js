import { computed, reactive, ref } from 'vue'
import { generateUUID } from '../utils/crypto.js'
import { conflictPaths } from '../utils/copyPreviewTree.js'

const storageKey = 'twicc.sessionMoves'
const maxCreatedTargetsRequests = 16
const recoveryError = { ui_message: { key: 'backend.sessionMove.recovery' } }
const changedError = { ui_message: { key: 'backend.sessionMove.changed' } }
const offlineError = { ui_message: { key: 'session.move.offline' } }
const invalidTargetError = { ui_message: { key: 'backend.sessionMove.target' } }
// `session_hybrid`: legacy of the removed hybrid CLI mode (D1), a former hybrid session cannot move.
const unavailableSessionCodes = new Set([
    'session_not_found', 'session_subagent', 'session_unavailable', 'session_stale',
    'session_hybrid', 'provider_unsupported', 'provider_disabled',
])

function initialState() {
    return {
        session: null, visible: false, phase: '', source: '', destination: '', targets: [],
        preview: null, progress: null, challenge: null, error: null, choice: 'inherit',
        propagation: false, held: [], releasing: '', owner: false, cancelling: false,
        invocationId: null, creationToken: null, pendingCreatedId: null, retryableCreatedId: null,
        hasTargetDiscovery: false, worktreeParentIds: [],
        // File copy of a projectless session. `target` is relative to the destination directory ('' = its root).
        copy: {
            available: false, enabled: false, target: '', entries: [], newCount: 0, truncated: false,
            overwrite: [], loading: false, error: null, report: null,
        },
    }
}

function normalizeCopyTarget(path) {
    return String(path ?? '').trim().replace(/\/+/g, '/').replace(/^\/|\/$/g, '')
}

/** One controller per tab. Lookups are connection-bound. Operation receipts survive a reload. */
export function useSessionMove({ send, storage, onSuccess, onHeld, onSource, onReleased, isEligible = () => true }) {
    const state = reactive(initialState())
    const connected = ref(true)
    let receipts = []
    try {
        const saved = JSON.parse(storage.getItem(storageKey))
        if (Array.isArray(saved)) receipts = saved
    } catch { /* An unavailable store also prevents submission below. */ }
    const owned = new Set()
    const releases = new Map()
    // Superseded creation lookups can still report a move that needs recovery.
    const createdTargetsRequests = new Set()
    let lookup = ''
    // The copy preview has its own lookup. Its frames never change the move phase or error.
    let copyLookup = ''
    // The destination of the copy target: another destination starts again at its root.
    let copyDestination = ''
    const current = (sessionId = state.session?.id) => receipts.findLast(record => record.session_id === sessionId)

    function persist(records) {
        try {
            storage.setItem(storageKey, JSON.stringify(records))
            receipts = records
            return true
        } catch {
            state.error = recoveryError
            return false
        }
    }
    function transmit(action, fields, requestId = generateUUID(), sessionId = state.session.id) {
        const sent = send({ type: 'session_move_' + action, session_id: sessionId, request_id: requestId, ...fields })
        if (!sent && state.visible && state.session.id === sessionId) {
            retireDiscovery()
            state.error = offlineError
        }
        return sent
    }
    function clearCopyLookup() {
        copyLookup = ''
        state.copy.loading = false
    }
    function clearLookup() {
        lookup = ''
        clearCopyLookup()
    }
    function fetchCopyPreview() {
        const copy = state.copy
        if (!copy.enabled || !copy.available || state.phase !== 'ready' || !state.destination) return
        copy.loading = true
        copy.error = null
        const requestId = copyLookup = generateUUID()
        if (!transmit('copy_preview', { destination_id: state.destination, target: copy.target || null }, requestId)) {
            clearCopyLookup()
            copy.error = offlineError
        }
    }
    function setCopyEnabled(enabled) {
        const copy = state.copy
        if (enabled && !copy.available) return
        if (copy.enabled === !!enabled) return
        copy.enabled = !!enabled
        if (copy.enabled) fetchCopyPreview()
        else {
            clearCopyLookup()
            copy.error = null
        }
    }
    function setCopyTarget(path) {
        const target = normalizeCopyTarget(path)
        if (target === state.copy.target) return
        state.copy.target = target
        fetchCopyPreview()
    }
    function toggleOverwrite(path) {
        const copy = state.copy
        if (copy.overwrite.includes(path)) copy.overwrite = copy.overwrite.filter(item => item !== path)
        else if (copy.entries.some(entry => entry.path === path && entry.status === 'conflict')) {
            copy.overwrite = [...copy.overwrite, path]
        }
    }
    function selectAllOverwrite() {
        state.copy.overwrite = conflictPaths(state.copy.entries)
    }
    function clearOverwrite() {
        state.copy.overwrite = []
    }
    function receiveCopyPreview(frame) {
        const copy = state.copy
        clearCopyLookup()
        // Each answer recomputes the conflicts: earlier overwrite choices no longer apply.
        copy.overwrite = []
        if (frame.phase === 'copy_preview') {
            copy.entries = Array.isArray(frame.entries) ? frame.entries : []
            copy.newCount = frame.new_count ?? 0
            copy.truncated = !!frame.truncated
            copy.error = null
        } else {
            copy.entries = []
            copy.newCount = 0
            copy.truncated = false
            copy.error = frame
        }
    }
    function fetchTargets(phase = 'loading') {
        state.phase = phase
        state.preview = null
        state.progress = null
        if (state.pendingCreatedId) state.retryableCreatedId = null
        else state.held = []
        if (state.challenge?.challenge_id) state.challenge = null
        clearCopyLookup()
        const requestId = lookup = generateUUID()
        if (state.pendingCreatedId) {
            createdTargetsRequests.add(requestId)
            if (createdTargetsRequests.size > maxCreatedTargetsRequests) {
                createdTargetsRequests.delete(createdTargetsRequests.values().next().value)
            }
        }
        if (!transmit('targets', {}, requestId)) {
            createdTargetsRequests.delete(requestId)
            if (state.pendingCreatedId) failCreatedDestination(state.error)
            else state.phase = 'unavailable'
        }
    }
    function fetchPreview() {
        state.phase = 'previewing'
        state.preview = null
        clearCopyLookup()
        lookup = generateUUID()
        if (!transmit('preview', { destination_id: state.destination }, lookup)) {
            if (state.pendingCreatedId) failCreatedDestination(state.error)
            else state.phase = 'unavailable'
        }
    }
    function retireDiscovery() {
        state.hasTargetDiscovery = false
        state.worktreeParentIds = []
    }
    function clearCreationIntent() {
        state.creationToken = null
        if (state.pendingCreatedId) {
            clearLookup()
            state.destination = ''
            state.preview = null
            if (['loading', 'previewing'].includes(state.phase)) state.phase = 'choosing'
        }
        state.pendingCreatedId = state.retryableCreatedId = null
    }
    function invalidateCreation() {
        createdTargetsRequests.clear()
        clearCreationIntent()
        retireDiscovery()
        if (state.phase === 'loading') {
            clearLookup()
            state.phase = 'unavailable'
        }
    }
    function handleUnavailableSession(code) {
        if (!unavailableSessionCodes.has(code) && code !== 'source_changed') return false
        invalidateCreation()
        clearLookup()
        state.destination = ''
        state.challenge = state.preview = null
        state.phase = 'unavailable'
        return true
    }
    const canCreateDestination = computed(() => state.visible && connected.value && state.hasTargetDiscovery &&
        !state.releasing && !current() && ['choosing', 'previewing', 'ready', 'loading', 'unavailable'].includes(state.phase))
    const canRetryCreatedDestination = computed(() => state.visible && connected.value && !!state.retryableCreatedId &&
        !state.creationToken && !state.releasing && !current())
    function resumeTargetDiscovery() {
        if (!state.visible || !connected.value || state.hasTargetDiscovery || state.releasing || current() ||
            !['choosing', 'previewing', 'ready', 'unavailable'].includes(state.phase)) return
        state.error = null
        fetchTargets()
    }
    function beginCreation() {
        if (!canCreateDestination.value) return null
        if (state.pendingCreatedId) state.error = null
        clearCreationIntent()
        state.creationToken = generateUUID()
        return state.creationToken
    }
    function cancelCreation(token) {
        if (token && token === state.creationToken) state.creationToken = null
    }
    function failCreatedDestination(error) {
        clearLookup()
        state.destination = ''
        state.preview = null
        state.error = error
        state.retryableCreatedId = state.pendingCreatedId
        state.phase = 'unavailable'
    }
    function validateCreatedDestination() {
        state.destination = ''
        clearLookup()
        state.challenge = state.preview = null
        state.error = connected.value ? null : offlineError
        if (connected.value) fetchTargets()
    }
    function resolveCreation(token, projectId) {
        if (!token || token !== state.creationToken) return
        state.creationToken = null
        if (!projectId) return
        state.pendingCreatedId = projectId
        validateCreatedDestination()
    }
    function retryCreatedDestination() {
        if (canRetryCreatedDestination.value) validateCreatedDestination()
    }
    function chooseAnother() {
        clearCreationIntent()
        state.destination = ''
        state.challenge = state.error = null
        fetchTargets()
    }
    function selectDestination(id) {
        if (current() || state.releasing || ['checking', 'awaiting_observation'].includes(state.phase) ||
            !state.targets.includes(id) || !isEligible(id)) return
        clearCreationIntent()
        state.destination = id
        state.challenge = null
        state.error = null
        fetchPreview()
    }
    function checkStatus(record = current()) {
        if (!record) {
            if (state.visible) fetchTargets()
            return
        }
        if (state.visible && state.session.id === record.session_id) {
            invalidateCreation()
            clearLookup()
            state.phase = 'checking'
            state.preview = state.progress = null
            state.destination = record.destination_id
            state.owner = owned.has(record.request_id)
        }
        transmit('status', { destination_id: record.destination_id, receipt: record.receipt }, record.request_id, record.session_id)
    }
    function open(session) {
        if (state.visible) return
        // A status lookup can restore this socket's native trust challenge.
        // Its fresh preview needs the previous picker options to offer alternatives.
        const targets = state.session?.id === session.id && current(session.id) ? state.targets : []
        Object.assign(state, initialState(), {
            visible: true, invocationId: generateUUID(), session, source: session.project_id, targets,
        })
        clearLookup()
        copyDestination = ''
        if (current()) checkStatus()
        else fetchTargets()
    }
    function disconnect() {
        // A new connection can subscribe to progress, but cannot cancel another connection's wait.
        connected.value = false
        createdTargetsRequests.clear()
        retireDiscovery()
        owned.clear()
        releases.clear()
        state.owner = state.cancelling = false
        state.challenge = state.preview = state.progress = null
        state.releasing = ''
        clearLookup()
        if (state.visible) {
            state.phase = current() ? 'checking' : 'unavailable'
            state.error = offlineError
        }
    }
    function reconnect() {
        disconnect()
        connected.value = true
        for (const id of new Set(receipts.map(record => record.session_id))) {
            if (!state.visible || id !== state.session.id) checkStatus(current(id))
        }
        if (state.visible) {
            state.error = null
            // The socket stores one policy offer. Request the visible session last.
            if (current()) checkStatus()
            else if (state.pendingCreatedId) validateCreatedDestination()
            else fetchTargets()
        }
    }
    function rowChanged(projectId) {
        if (!projectId || !state.visible || projectId === state.source) return
        invalidateCreation()
        if (current()) {
            state.source = projectId
            if (state.phase === 'awaiting_observation' && state.progress?.settled) checkStatus()
            return
        }
        state.source = projectId
        state.destination = ''
        state.challenge = null
        state.error = changedError
        if (connected.value) fetchTargets()
    }
    function destinationChanged() {
        if (!state.visible || !['ready', 'previewing'].includes(state.phase)) return
        state.challenge = null
        state.error = changedError
        fetchTargets()
    }
    function setPreview(preview) {
        if (preview.destination_id !== state.destination) return
        if (preview.source_id !== state.source) {
            rowChanged(preview.source_id)
            return
        }
        if (state.challenge && preview.destination_trust.state !== true) {
            state.challenge = null
            state.error = changedError
        }
        state.phase = 'ready'
        state.preview = preview
        state.choice = preview.trusted == null ? 'inherit' : preview.trusted ? 'trusted' : 'untrusted'
        state.propagation = preview.propagation ?? false
        const copy = state.copy
        // The source can change while the dialog is open. A hidden checkbox never blocks the move.
        copy.available = !!preview.copy?.available
        if (!copy.available) {
            copy.enabled = false
            copy.error = null
            clearCopyLookup()
        }
        if (copyDestination !== preview.destination_id) {
            copyDestination = preview.destination_id
            copy.target = ''
            copy.entries = []
            copy.overwrite = []
            copy.newCount = 0
            copy.truncated = false
            copy.error = null
        }
        // Every way back to `ready` (destination change, `changed`, `needs_trust`,
        // a failed start, a reconnect) recomputes the conflicts.
        fetchCopyPreview()
    }
    const showTrustFields = computed(() => !!state.preview?.allows_edit && !state.challenge?.challenge_id)
    // The destination's trust once the move applies: the trust fields' choice when
    // they show, else its current trust.
    const destinationTrusted = computed(() => {
        const preview = state.preview
        if (!preview) return false
        if (!showTrustFields.value) return preview.destination_trust.state === true
        return state.choice === 'inherit' ? preview.inherited_trust.state === true : state.choice === 'trusted'
    })
    // Follows the trust fields: a notice about an untrusted destination goes away
    // once the choice gives it trust.
    const trustNotice = computed(() => {
        const preview = state.preview
        if (!preview) return null
        if (destinationTrusted.value) return preview.source_trust.state === true ? null : 'enterTrusted'
        if (!showTrustFields.value) return null
        return preview.provider === 'claude_code' ? 'requiresTrust' : 'leaveTrusted'
    })
    const canSubmit = computed(() => {
        if (!state.visible || state.releasing || state.cancelling || state.creationToken) return false
        if (state.phase === 'awaiting_observation') return !!state.progress?.can_reconcile
        const preview = state.preview
        if (state.phase !== 'ready' || !preview || !isEligible(state.destination)) return false
        if (state.copy.enabled && (state.copy.loading || state.copy.error)) return false
        return preview.provider !== 'claude_code' || destinationTrusted.value
    })
    function submit() {
        if (!canSubmit.value) return
        const repair = state.phase === 'awaiting_observation'
        const preview = state.preview
        const fields = repair
            ? { destination_id: state.destination, reconciliation_id: state.progress.reconciliation_id,
                confirm_policy: true, after_turn: state.progress.busy }
            : { preview_id: preview.preview_id, after_turn: preview.busy }
        if (state.challenge?.challenge_id && !repair) fields.challenge_id = state.challenge.challenge_id
        else if (showTrustFields.value && !repair) {
            const trusted = state.choice === 'inherit' ? null : state.choice === 'trusted'
            if (trusted !== preview.trusted || (trusted !== null && state.propagation !== !!preview.propagation)) {
                fields.edit = trusted === null ? { trusted } : { trusted, propagation: state.propagation }
            }
        }
        // A reapply ignores it: the server keeps the report of the move it answers.
        if (state.copy.enabled && !repair) {
            fields.copy = { target: state.copy.target || null, overwrite: [...state.copy.overwrite] }
        }
        const bytes = crypto.getRandomValues(new Uint8Array(32))
        const receipt = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
        const record = { session_id: state.session.id, destination_id: state.destination, request_id: generateUUID(), receipt }
        // Keep the original confirmation proof until a policy-only repair succeeds.
        const previous = receipts
        if (!persist([...receipts, record])) return
        if (!transmit(repair ? 'reconcile' : 'start', { ...fields, receipt }, record.request_id)) {
            persist(previous)
            return
        }
        owned.add(record.request_id)
        invalidateCreation()
        state.owner = true
        state.phase = 'starting'
        state.error = state.challenge = state.progress = null
        state.preview = null
        state.copy.report = null
        clearLookup()
    }
    function dismiss() {
        invalidateCreation()
        state.visible = false
        state.invocationId = null
        state.phase = ''
        state.progress = null
        state.challenge = null
        state.preview = null
        clearLookup()
    }
    function cancel() {
        if (!state.visible || state.cancelling) return
        const record = current()
        if (record && state.owner && ['starting', 'waiting', 'checking'].includes(state.phase)) {
            state.cancelling = transmit('cancel', {}, record.request_id)
            return
        }
        if (!record && lookup && ['ready', 'previewing'].includes(state.phase)) transmit('cancel', {}, lookup)
        dismiss()
    }
    function releaseSend(ticketId, projectId) {
        const ticket = state.held.find(entry => entry.ticket_id === ticketId)
        if (current() || state.releasing || !ticket || projectId !== state.source) return
        const requestId = generateUUID()
        if (transmit('release_send', { ticket_id: ticketId, project_id: projectId }, requestId)) {
            state.releasing = requestId
            releases.set(requestId, { sessionId: state.session.id, ticket })
        }
    }
    function applyHeld(frame) {
        if (!Array.isArray(frame.held_sends)) return
        onHeld(frame.session_id, frame.held_sends, frame.phase)
        if (state.visible && frame.session_id === state.session.id) state.held = frame.held_sends
    }
    function receiveMoveResult(frame) {
        if (frame.type !== 'session_move_result') return
        const active = state.visible && state.session?.id === frame.session_id
        const release = releases.get(frame.request_id)
        if (release && release.sessionId === frame.session_id) {
            releases.delete(frame.request_id)
            // A durable native ticket waits for provider acceptance. A buffered
            // ticket only acquires the lane here and sends its own send_ack later.
            if (frame.phase === 'released' && release.ticket.delivery_state && release.ticket.origin === 'browser') {
                onReleased?.(frame.session_id, release.ticket.request_id)
            }
            if (!active || state.releasing !== frame.request_id) return
            state.releasing = ''
            if (frame.phase === 'released') applyHeld(frame)
            else {
                state.error = frame
                if (!handleUnavailableSession(frame.code)) fetchTargets()
            }
            return
        }
        if (active && copyLookup && frame.request_id === copyLookup) {
            if (['copy_preview', 'failed'].includes(frame.phase)) receiveCopyPreview(frame)
            return
        }
        const createdTargets = active && createdTargetsRequests.delete(frame.request_id)
        if (createdTargets && frame.request_id !== lookup && frame.phase === 'awaiting_observation') {
            invalidateCreation()
            state.destination = ''
            state.error = state.challenge = null
            // A superseding preview can clear the first socket policy offer.
            fetchTargets('checking')
            return
        }
        if (active && frame.request_id === lookup) {
            if (frame.phase === 'targets') {
                clearLookup()
                applyHeld(frame)
                if (state.source !== frame.source_id) {
                    invalidateCreation()
                    state.destination = ''
                    state.error = changedError
                }
                state.source = frame.source_id
                onSource?.(frame.session_id, frame.source_id)
                state.targets = frame.target_ids
                state.worktreeParentIds = frame.worktree_parent_ids ?? []
                state.hasTargetDiscovery = true
                state.phase = 'choosing'
                if (state.pendingCreatedId) {
                    const id = state.pendingCreatedId
                    if (state.targets.includes(id) && isEligible(id)) {
                        state.destination = id
                        fetchPreview()
                    } else failCreatedDestination(invalidTargetError)
                } else if (state.targets.includes(state.destination) && isEligible(state.destination)) fetchPreview()
                else state.destination = ''
            } else if (frame.phase === 'awaiting_observation') {
                invalidateCreation()
                clearLookup()
                applyHeld(frame)
                state.phase = frame.phase
                state.source = state.destination = frame.destination_id
                state.progress = frame
                onSource?.(frame.session_id, frame.destination_id)
            } else if (frame.phase === 'preview' && state.phase === 'previewing') {
                if (state.pendingCreatedId && frame.source_id === state.source &&
                    frame.destination_id === state.pendingCreatedId && !isEligible(frame.destination_id)) {
                    failCreatedDestination(invalidTargetError)
                } else {
                    setPreview(frame)
                    if (state.phase === 'ready') state.pendingCreatedId = state.retryableCreatedId = null
                }
            } else if (frame.phase === 'failed') {
                state.error = frame
                if (handleUnavailableSession(frame.code)) return
                if (state.pendingCreatedId) failCreatedDestination(frame)
                else if (frame.code === 'invalid_target') {
                    state.destination = ''
                    fetchTargets()
                } else state.phase = 'unavailable'
            }
            return
        }
        const record = current(frame.session_id)
        if (!record || frame.request_id !== record.request_id || (frame.destination_id && frame.destination_id !== record.destination_id)) return
        applyHeld(frame)
        if (active) invalidateCreation()
        if (frame.phase === 'succeeded') {
            persist(receipts.filter(item => item.session_id !== frame.session_id))
            owned.delete(record.request_id)
            if (active) dismiss()
            // The dialog can be gone: the caller reads the report from here, never from the state.
            onSuccess(record.destination_id, record.session_id, frame.copy_report ?? null)
            return
        }
        if (['waiting', 'moving', 'awaiting_observation'].includes(frame.phase)) {
            if (frame.phase !== 'waiting') owned.delete(record.request_id)
            if (active) {
                state.phase = frame.phase
                state.progress = frame
                state.copy.report = frame.copy_report ?? null
                state.owner = owned.has(record.request_id)
                if (frame.can_reconcile) {
                    state.source = record.destination_id
                    onSource?.(frame.session_id, record.destination_id)
                }
                if (frame.phase !== 'waiting') state.cancelling = false
            }
            return
        }
        if (!['changed', 'failed', 'needs_trust', 'cancelled'].includes(frame.phase)) return
        // A status lookup can fail without learning the outcome.
        if (frame.code === 'move_recovery_unavailable' && !frame.destination_id) {
            if (active) {
                state.phase = 'checking'
                state.error = frame
            }
            return
        }
        // A tab can reconnect before the sidebar is opened. Let the user
        // recover a terminal failure and its selected destination on opening.
        if (!active) return
        persist(receipts.filter(item => item.request_id !== record.request_id))
        owned.delete(record.request_id)
        const cancelledHere = state.cancelling && frame.phase === 'cancelled'
        state.owner = state.cancelling = false
        state.progress = null
        state.copy.report = frame.copy_report ?? null
        if (cancelledHere && !current()) {
            dismiss()
            return
        }
        state.error = frame
        if (current()) checkStatus()
        else if (frame.phase === 'needs_trust') {
            state.challenge = frame
            if (frame.challenge_id) fetchPreview()
            else fetchTargets()
        } else if (frame.preview) {
            lookup = frame.request_id
            setPreview(frame.preview)
        } else fetchTargets()
    }

    return reactive({
        state, showTrustFields, trustNotice, canSubmit, canCreateDestination, canRetryCreatedDestination,
        open, selectDestination, submit, cancel, receiveMoveResult, dismiss, checkStatus, disconnect, reconnect,
        rowChanged, destinationChanged, releaseSend, chooseAnother, refresh: () => fetchTargets(),
        setCopyEnabled, setCopyTarget, toggleOverwrite, selectAllOverwrite, clearOverwrite,
        beginCreation, cancelCreation, resolveCreation, retryCreatedDestination, invalidateCreation, resumeTargetDiscovery,
    })
}
