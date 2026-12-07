/** Browser-owned one-shot entries. This module never reads server session rows. */
import { retainsAsyncQuestionSend } from './asyncQuestions.js'
import { isUntakenMidTurnFailure } from './midTurnBubbles.js'
import { isProjectlessSession } from './projectless.js'

export const isLaunchedEphemeral = session => session?.ephemeral === true && !session.draft

export function ephemeralFields(session) {
    const fields = { draft: session.draft !== false && !session.ephemeralPhase }
    for (const key of ['ephemeral', 'ephemeralPhase', 'ephemeralStartedAt', 'ephemeralDraftId', 'ephemeralBound', 'ephemeralPrompt', 'ephemeralResult']) {
        if (session[key] !== undefined) fields[key] = JSON.parse(JSON.stringify(session[key]))
    }
    return fields
}

/** Shared whole-record writer for both normal drafts and launched ephemeral entries. */
export function serializeDraftSession(session) {
    const record = {
        ...ephemeralFields(session), projectId: session.project_id, title: session.title,
        provider: session.provider, hybrid: session.hybrid, layout: session.layout,
        peerMessageIds: session.peerMessageIds,
    }
    for (const key of ['selected_model', 'permission_mode', 'effort', 'thinking_enabled', 'claude_in_chrome', 'fast_mode', 'context_max']) record[key] = session[key] ?? null
    return JSON.parse(JSON.stringify(record))
}

/**
 * Local prompt summary of the attachments of an ephemeral send: name, MIME
 * type and kind, never bytes nor preview URLs. Composer attachment metadata
 * (`{bucket, id, name, mimeType, kind}`, spec 2026-10-03 §9.4) keeps its
 * display kind; a legacy media (old snapshot) maps to `image` / `document`.
 */
export function summarizeEphemeralAttachments(items = []) {
    return items.map(item => ({
        name: item.name || item.filename || 'Attachment',
        ...(!item.name && !item.filename ? { name_key: 'session.messages.attachmentFile' } : {}),
        media_type: item.mimeType || item.media_type || '',
        kind: typeof item.bucket === 'string' ? item.kind : (item.type === 'image' ? 'image' : 'document'),
    }))
}

/** Send failure consumption is shared with Pinia, including persistent snapshot disposal. */
export function createSendFailureActions(inflightSends, { deleteInflight } = {}) {
    return {
        forgetAsyncQuestionSends(sessionId) {
            for (const [id, entry] of inflightSends) {
                if (entry.sessionId === sessionId && retainsAsyncQuestionSend(entry)) inflightSends.delete(id)
            }
            for (const [id, entry] of Object.entries(this.localState.failedSends[sessionId] || {})) {
                if (retainsAsyncQuestionSend(entry)) delete this.localState.failedSends[sessionId][id]
            }
            if (this.localState.failedSends[sessionId] && !Object.keys(this.localState.failedSends[sessionId]).length) {
                delete this.localState.failedSends[sessionId]
            }
            this.recomputeVisualItems?.(sessionId)
        },
        markInflightSendAccepted(sessionId, requestId) {
            let entry = inflightSends.get(requestId)
            if (!entry) {
                const failed = this.localState.failedSends[sessionId]?.[requestId]
                // A mid-turn message the agent did not take stays failed: only its real line heals it.
                if (failed && !isUntakenMidTurnFailure(failed)) {
                    entry = { ...failed, sessionId }
                    inflightSends.set(requestId, entry)
                    this.removeFailedSend(sessionId, requestId, { preserveSnapshot: true })
                }
            }
            if (entry) { entry.status = 'accepted'; entry.acceptancePending = true }
        },
        _dropInflightSend(requestId, { acceptancePersisted = false } = {}) {
            const entry = inflightSends.get(requestId)
            if (retainsAsyncQuestionSend(entry) && !acceptancePersisted) return false
            delete this.localState?.sharedSendChecks?.[requestId]
            inflightSends.delete(requestId)
            if (entry) this.releaseAsyncQuestionSendLock?.(entry.sessionId, requestId)
            Promise.resolve(deleteInflight(requestId)).catch(error => console.warn('Failed to delete in-flight send snapshot:', error))
            return true
        },
        confirmInflightSend(sessionId, requestId, options) {
            // A late ack of a mid-turn message the agent did not take keeps its
            // failed bubble and its stored snapshot: only its real line heals it.
            if (!inflightSends.has(requestId) && isUntakenMidTurnFailure(this.localState.failedSends?.[sessionId]?.[requestId])) return
            if (!this._dropInflightSend(requestId, options)) return
            if (sessionId) this.removeFailedSend(sessionId, requestId)
        },
        shouldAuditInflightSend(requestId) {
            const entry = inflightSends.get(requestId)
            return !!entry && !entry.movePending && !retainsAsyncQuestionSend(entry) && entry.status !== 'accepted'
        },
        failPendingSendsForSession(sessionId, info) {
            let any = false
            for (const [id, entry] of inflightSends) {
                if (entry.sessionId !== sessionId || entry.movePending || entry.status === 'accepted' || retainsAsyncQuestionSend(entry)) continue
                if (this.localState.sharedSendChecks?.[id]) {
                    this.checkSharedSend(sessionId, id, false)
                    continue
                }
                inflightSends.delete(id)
                this._applySendFailure(id, entry, info)
                any = true
            }
            return any
        },
        dropDiscardedSendFailure(requestId, entry) {
            if (!this.isEphemeralDiscarded(entry.sessionId)
                && !(entry.ephemeral && !this.sessions[this.localState.draftAliases[entry.sessionId] || entry.sessionId])) return false
            this._dropInflightSend(requestId)
            return true
        },
        failInflightSend(requestId, info) {
            const entry = inflightSends.get(requestId)
            if (!entry) return false
            if (entry.status === 'accepted') return true
            inflightSends.delete(requestId)
            if (!this.dropDiscardedSendFailure(requestId, entry)) this._applySendFailure(requestId, entry, info)
            return true
        },
    }
}

/**
 * Composer attachment state that the generic per-session map moves below must
 * never touch: `attachmentRecords` is keyed by session id but its records also
 * carry their owner and live in IndexedDB, so only `rebindDraftAttachments`
 * (move) and `clearContent` (forget) handle it; `attachmentRuntime` is keyed
 * by attachment id.
 */
const ATTACHMENT_STATE_KEYS = new Set(['attachmentRecords', 'attachmentRuntime'])

/**
 * Dependencies are storage/transport boundaries; actions run unchanged in Pinia and tests.
 *
 * `collectAttachmentRefs(ids)` returns a promise of every staged ref held for
 * those ids (draft records, in-flight and failed snapshots, memory then
 * storage); it reads memory synchronously when called. `releaseAttachmentRefs`
 * releases explicit refs (spec 2026-10-03 §6.1.4). `clearContent(id)` forgets
 * the local content of one id, attachment records included.
 */
export function createEphemeralActions({ saveControl, deleteControl, deleteSession, clearContent, stop, navigate, buildPrompt, rekeySession, uuid, collectAttachmentRefs, releaseAttachmentRefs }) {
    const persist = promise => Promise.resolve(promise).catch(error => console.warn('Ephemeral storage operation failed:', error))
    // Move the unsent attachment records before the old id disappears.
    function rebindAttachments(store, oldId, newId) {
        return persist(store.rebindDraftAttachments?.(oldId, newId))
    }
    return {
        isEphemeralDiscarded(id) {
            const session = this.sessions[id]
            const originalId = session?.ephemeralDraftId || id
            const alias = this.localState.draftAliases[id]
            return Object.entries(this.localState.ephemeralControls).some(([key, control]) =>
                control.discard && (key === id || key === originalId || control.canonicalId === id || (alias && control.canonicalId === alias)))
        },
        isEphemeralSessionId(id) {
            return isLaunchedEphemeral(this.sessions[id]) || !!this.localState.ephemeralIds?.[id]
                || !!this.localState.ephemeralControls[id]
        },
        setDraftEphemeral(id, value) {
            const session = this.sessions[id]
            // A new projectless draft runs in a new temporary folder (case A). A draft that
            // joins an existing folder (plan implementation) cannot: the server refuses it.
            if (!session?.draft || (isProjectlessSession(session) && session.projectless_folder)) return
            session.ephemeral = !!value
            if (value) session.hybrid = false
            this._saveDraftToIndexedDB(id)
        },
        applyCreationSendMode(payload) {
            const session = this.sessions[payload.session_id]
            if (!session?.draft) return payload
            payload.hybrid = session.hybrid === true
            payload.ephemeral = session.ephemeral === true
            if (payload.ephemeral) delete payload.layout
            else payload.layout = session.layout || {}
            if (session.title) payload.title = session.title
            // A projectless draft that joins an existing folder (plan implementation) keeps it on
            // every creation frame, retries included. Without it the server gives a new folder.
            if (session.projectless_folder) payload.projectless_folder = session.projectless_folder
            return payload
        },
        promoteEphemeralSession(id, { text, attachments = [], medias = [] }) {
            const session = this.sessions[id]
            if (!session?.draft || !session.ephemeral) return false
            const known = this.localState.ephemeralIds ||= {}
            known[id] = true
            Object.assign(session, {
                draft: false, ephemeralPhase: 'running', ephemeralStartedAt: new Date().toISOString(),
                ephemeralDraftId: id, ephemeralBound: false,
                ephemeralPrompt: { text, attachments: summarizeEphemeralAttachments(attachments?.length ? attachments : (medias || [])) },
            })
            this.localState.optimisticMessages[id] = buildPrompt(session, session.ephemeralPrompt)
            this._saveDraftToIndexedDB(id)
            this.recomputeVisualItems(id)
            return true
        },
        async bindEphemeralSession(draftId, id) {
            const controls = this.localState.ephemeralControls
            const control = controls[draftId] || Object.values(controls).find(value => value.canonicalId === draftId)
            const session = this.sessions[draftId]
            if (!isLaunchedEphemeral(session) && !control) return false
            const known = this.localState.ephemeralIds ||= {}
            known[draftId] = true
            known[id] = true
            if (control) {
                control.canonicalId = id
                persist(saveControl(control.draftId, control))
                persist(stop(id))
            }
            if (!session || control?.discard) return true
            session.ephemeralBound = true
            this.localState.draftAliases[draftId] = id
            if (draftId !== id) {
                this.sessions[id] = { ...session, id }
                delete this.sessions[draftId]
                const rebinding = rebindAttachments(this, draftId, id)
                for (const [key, map] of [['processStates', this.processStates], ['sessionItems', this.sessionItems], ...Object.entries(this.localState)]) {
                    if (map && typeof map === 'object' && !Array.isArray(map) && Object.hasOwn(map, draftId)
                        && !ATTACHMENT_STATE_KEYS.has(key)
                        && map !== controls && map !== this.localState.ephemeralIds && map !== this.localState.draftAliases) {
                        map[id] = map[draftId]
                        delete map[draftId]
                    }
                }
                this._rekeyEphemeralInflight(draftId, id)
                this.rekeyMruSession(draftId, id)
                const record = serializeDraftSession(this.sessions[id])
                persist(rebinding.then(() => (rekeySession ? rekeySession(draftId, id, record) : deleteSession(draftId))))
            }
            this._saveDraftToIndexedDB(id)
            this.recomputeVisualItems(id)
            await navigate(draftId, id, session.project_id)
            return true
        },
        recoverEphemeralDraft(id) {
            const session = this.sessions[id]
            if (!isLaunchedEphemeral(session)) return id
            const newId = uuid()
            const draft = { ...session, id: newId, draft: true }
            for (const key of ['ephemeralPhase', 'ephemeralStartedAt', 'ephemeralDraftId', 'ephemeralBound', 'ephemeralPrompt', 'ephemeralResult']) delete draft[key]
            this.sessions[newId] = draft
            delete this.sessions[id]
            const rebinding = rebindAttachments(this, id, newId)
            for (const [key, map] of Object.entries(this.localState)) {
                if (map && typeof map === 'object' && !Array.isArray(map) && !ATTACHMENT_STATE_KEYS.has(key)
                    && map !== this.localState.draftAliases && map !== this.localState.ephemeralControls
                    && map !== this.localState.ephemeralIds && Object.hasOwn(map, id)) {
                    map[newId] = map[id]
                    delete map[id]
                }
            }
            delete this.localState.optimisticMessages[newId]
            delete this.processStates[id]
            delete this.sessionItems[id]
            this.localState.draftAliases[id] = newId
            this._rekeyEphemeralInflight(id, newId)
            this.rekeyMruSession(id, newId)
            const record = serializeDraftSession(draft)
            persist(rebinding.then(() => (rekeySession ? rekeySession(id, newId, record) : deleteSession(id))))
            this._saveDraftToIndexedDB(newId)
            persist(navigate(id, newId, session.project_id))
            return newId
        },
        receiveEphemeralResult(frame) {
            const session = this.sessions[frame.session_id]
            if (!isLaunchedEphemeral(session) || session.ephemeralResult) return
            if (!['done', 'error', 'stopped'].includes(frame.status)) return
            session.ephemeralPhase = frame.status
            session.ephemeralResult = {
                text: frame.text || '', error: frame.error || null,
                ...(frame.error_ui_message ? { error_ui_message: frame.error_ui_message } : {}),
                ...(frame.error_key ? { error_key: frame.error_key } : {}),
                cost_usd: frame.cost_usd ?? null, duration_ms: frame.duration_ms ?? null,
                finished_at: frame.finished_at || new Date().toISOString(),
            }
            this.clearEphemeralControl(frame.session_id)
            this._saveDraftToIndexedDB(frame.session_id)
            this.recomputeVisualItems(frame.session_id)
        },
        failEphemeralAdmission(frame) {
            const id = this.localState.draftAliases[frame.draft_session_id] || frame.draft_session_id
            this.clearEphemeralControl(frame.draft_session_id)
            const session = this.sessions[id]
            if (!isLaunchedEphemeral(session) || session.ephemeralPhase !== 'running') return
            this.receiveEphemeralResult({
                session_id: id, status: 'error', error: frame.error || null,
                ...(frame.ui_message ? { error_ui_message: frame.ui_message } : {}),
                ...(!frame.error ? { error_key: 'session.ephemeral.startFailed' } : {}),
            })
        },
        clearEphemeralControl(id) {
            for (const [key, control] of Object.entries(this.localState.ephemeralControls)) {
                if (key === id || control.canonicalId === id) {
                    delete this.localState.ephemeralControls[key]
                    persist(deleteControl(key))
                }
            }
        },
        async stopEphemeralSession(id) {
            const session = this.sessions[id]
            if (!isLaunchedEphemeral(session) || session.ephemeralPhase !== 'running') return
            const draftId = session.ephemeralDraftId || id
            const control = this.localState.ephemeralControls[draftId] ||= { draftId, discard: false }
            if (session.ephemeralBound) control.canonicalId = id
            await persist(saveControl(draftId, control))
            if (control.canonicalId) await stop(control.canonicalId)
        },
        /**
         * Retire every local trace of some ids, synchronously in memory.
         * `releaseAttachments` (explicit user discard, or its persisted
         * intention at hydrate) collects the held staged refs BEFORE anything
         * is removed and releases them; otherwise attachments are only
         * forgotten locally (by `clearContent`).
         */
        purgeEphemeralContent(ids, { releaseAttachments = false } = {}) {
            const unique = [...new Set(ids.filter(Boolean))]
            const collecting = releaseAttachments ? persist(collectAttachmentRefs(unique)) : null
            const writes = []
            for (const id of unique) {
                this._clearEphemeralInflight(id)
                delete this.sessions[id]
                delete this.sessionItems[id]
                delete this.processStates[id]
                for (const [key, map] of Object.entries(this.localState)) {
                    if (key !== 'ephemeralControls' && key !== 'ephemeralIds' && !ATTACHMENT_STATE_KEYS.has(key)
                        && map && typeof map === 'object' && !Array.isArray(map)) delete map[id]
                }
                this.removeMruSession(id)
                writes.push(persist(deleteSession(id)))
            }
            if (!collecting) {
                writes.push(...unique.map(id => persist(clearContent(id))))
                return Promise.all(writes)
            }
            // Release first (its local part runs at once: it cancels this tab's
            // uploads by attachment id), then forget whatever local content is
            // left. The server requests are not awaited: they must never delay
            // the purge (app boot, navigation after Discard).
            writes.push((async () => {
                const refs = await collecting
                if (refs?.length) persist(releaseAttachmentRefs(refs))
                await Promise.all(unique.map(id => persist(clearContent(id))))
            })())
            return Promise.all(writes)
        },
        async discardEphemeralSession(id) {
            const session = this.sessions[id]
            if (!session || (!session.draft && !isLaunchedEphemeral(session))) return
            const draftId = session.ephemeralDraftId || id
            let canonicalId = null
            if (session.ephemeralPhase === 'running') {
                const control = { draftId, discard: true, ...(session.ephemeralBound ? { canonicalId: id } : {}) }
                this.localState.ephemeralControls[draftId] = control
                persist(saveControl(draftId, control))
                canonicalId = control.canonicalId
            }
            // Retire content synchronously. A late error during Stop cannot restore it.
            // An explicit discard releases every staged ref the entry holds.
            const cleanup = this.purgeEphemeralContent([id, draftId], { releaseAttachments: true })
            const stopping = canonicalId ? persist(stop(canonicalId)) : Promise.resolve()
            await cleanup
            await navigate(id, null, session.project_id)
            await stopping
        },
        async reconcileEphemeralProcesses(processes, admissions = []) {
            const live = new Set(processes.map(process => process.session_id))
            const pending = new Set(admissions.map(entry => entry.draft_session_id || entry.session_id))
            for (const process of processes) {
                if (process.extra?.ephemeral) {
                    const known = this.localState.ephemeralIds ||= {}
                    known[process.session_id] = true
                    this.bindEphemeralSession(process.extra.ephemeral_draft_id || process.session_id, process.session_id)
                }
            }
            for (const [id, session] of Object.entries(this.sessions)) {
                if (isLaunchedEphemeral(session) && session.ephemeralPhase === 'running'
                    && !live.has(id) && !pending.has(session.ephemeralDraftId || id)) {
                    session.ephemeralPhase = 'lost'
                    this._saveDraftToIndexedDB(id)
                    this.recomputeVisualItems(id)
                }
            }
            for (const [key, control] of Object.entries(this.localState.ephemeralControls)) {
                if (!pending.has(key) && !live.has(control.canonicalId) && !live.has(key)) this.clearEphemeralControl(key)
            }
        },
    }
}
