/**
 * useAndroidShareFlow — the state and the attempts of the Android share dialog
 * (spec 2026-11-21-android-share-to-session, section 6.6).
 *
 * The dialog (`AndroidShareDialog.vue`) only renders this state. Every
 * dependency is injected, so `node --test` drives the whole flow with stubs.
 *
 * Open state. `open` is a ref the flow sets: the handled set lives in
 * `localStorage`, which is not reactive. The dialog is open while the app is
 * ready and a pending share is neither handled (a previous page attached it)
 * nor closed in this page (cancelled or attached). `ready` turning false only
 * hides the dialog: the share stays pending and a running attempt goes on.
 * Everything is keyed on `share.id`: the menu re-emits a new object with the
 * same id on each refresh. A handled id still pending gets `share.complete`
 * again each time the flow looks at it (spec 6.6).
 *
 * Text. `share.text` is requested once per displayed share while the dialog
 * is open. A failed request shows `textError` and keeps Attach disabled; the
 * next look at the same share (a ready toggle, a same-id re-emit) or
 * `retryText()` asks again.
 *
 * Previews (spec 6.11). While the dialog is open, the first 20 image files of
 * the displayed share get their native preview (`share.preview`), one request
 * at a time. A `pending` answer is asked again after `retryMs`; `timeoutMs`
 * without progress (a `ready` or `none` answer) ends the loop. A bridge
 * timeout skips that image. A bridge without the command (a 0.5.36 APK answers
 * `actionFailed`; such an APK sends no `mimeType`, so nothing is asked in
 * practice) or an ended share (`unknownShare`) ends the loop, silently. Each
 * ready data URL becomes a Blob behind an object URL once: `previews` (index →
 * object URL) belongs to the displayed share. A share change revokes and
 * empties it, `dispose()` (the dialog unmount) too, and an answer for another
 * share is dropped. A close stops the requests; the next opening resumes with
 * the images not loaded yet.
 *
 * Attempts. Each confirm starts one attempt with its own identity, the share
 * id frozen at its start and the text loaded at that moment. Events of an
 * older attempt are ignored. `phase` is `files` while the hidden input waits
 * for the shared files (Cancel enabled), `attaching` from the files to the
 * end (Cancel and close disabled), else `idle`. The dialog shows the
 * attempt's share until the attempt ends (`displayedShare`): a newer share
 * replaces it only then.
 */
import { computed, getCurrentScope, onScopeDispose, reactive, ref, shallowRef, toValue, watch } from 'vue'
import { localUiMessage } from '../i18n/uiMessages.js'
import {
    cancelShare, completeShare, isPreviewableShareFile, isShareHandled, markShareHandled, previewDataUrlToBlob,
    readSharePreview, readShareText, shareAcceptToken,
} from '../utils/androidShare.js'
import { formatSharedTextBlock } from '../utils/sharedTextBlock.js'

const CLOSED_IDS_LIMIT = 20
const ERROR_NO_FILES = 'android.shareDialog.errors.noFiles'
const ERROR_ATTACH_FAILED = 'android.shareDialog.errors.attachFailed'
const ERROR_NO_PROVIDER = 'android.shareDialog.errors.noProvider'
const ERROR_PREVIOUS_SHARE_FAILED = 'android.shareDialog.errors.previousShareFailed'
// Only the first image files get a preview: each one is a Blob in memory.
const PREVIEW_LIMIT = 20
// The bridge answers that end the preview loop: no such command (a 0.5.36 APK
// answers actionFailed, a bridge without the share family updateApp), an ended
// share, a closed client. Anything else (a timeout) skips one image only.
const PREVIEW_STOP_KEYS = new Set([
    'common.android.errors.actionFailed', 'android.share.errors.updateApp',
    'android.share.errors.unknownShare', 'common.android.errors.closed',
])
const OBJECT_URLS = {
    create: blob => URL.createObjectURL(blob),
    revoke: url => URL.revokeObjectURL(url),
}
const PREVIEW_TIMING = {
    retryMs: 300,
    timeoutMs: 20_000,
    now: () => Date.now(),
    delay: ms => new Promise(resolve => setTimeout(resolve, ms)),
}

/**
 * @param {object} options
 * @param {*} options.share - ref or getter: the pending share `{ id, files, hasText }`, or null.
 * @param {*} options.ready - ref or getter: the app is connected and the projects are loaded.
 * @param {{ request: Function }} options.client - the Android bridge client.
 * @param {Storage|null} options.storage - where the handled set lives (`localStorage`).
 * @param {(sessionId: string, file: File) => Promise<{ record: Object } | { error: Error }>} options.attachFile
 * @param {object} options.store - the data store (`getSession`, `createDraftSession`,
 *   `deleteDraftSession`, `releaseAttachments`, `appendDraftMessage`).
 * @param {(projectId: string) => Promise<{ state: (boolean|null) } | false>} options.ensureTrust
 * @param {(projectId: string) => (string|null)} options.providerFor - the active provider of a new draft.
 * @param {(target: { id: string, project_id: string }) => void} options.navigate - open the session composer.
 * @param {{ retryMs?: number, timeoutMs?: number, now?: () => number, delay?: (ms: number) => Promise }} [options.previewTiming]
 *   - the preview retry pace (tests replace the clock).
 * @param {{ create: (blob: Blob) => string, revoke: (url: string) => void }} [options.objectUrls]
 *   - the object URL functions (tests replace them).
 */
export function useAndroidShareFlow({
    share, ready, client, storage, attachFile, store, ensureTrust, providerFor, navigate, previewTiming,
    objectUrls = OBJECT_URLS,
}) {
    const timing = { ...PREVIEW_TIMING, ...previewTiming }
    const open = ref(false)
    const mode = ref('existing')
    const target = reactive({ sessionId: null, projectId: null })
    const text = ref('')
    const textLoaded = ref(false)
    const textError = ref(null)
    const phase = ref('idle')
    const error = ref(null)
    // The share the dialog shows: the pending share, or the running attempt's.
    const displayedShare = shallowRef(null)
    // Counts the fresh openings (empty target): the dialog resets its pickers on each.
    const freshOpens = ref(0)
    // Object URLs of the ready previews of the displayed share's image files, by file index.
    const previews = shallowRef({})

    // The id of `displayedShare`, whose text state (`text`, `textLoaded`, `textError`) is held.
    let currentShareId = null
    // `share.text` was asked (or not needed) for `currentShareId`; a failure clears it.
    let textRequested = false
    // The identity of the latest `share.text` request: an older answer is ignored.
    let textRequest = null
    // The previews were asked (or are being asked) for `currentShareId`; a close clears it.
    let previewsRequested = false
    // The identity of the running preview loop: a newer loop or a share change ends it.
    let previewRun = null
    // Ids cancelled in this page: the menu reports them until its next
    // refresh, and the dialog must not reopen on them.
    const closedIds = []
    // Ids attached in this page: handled even when the storage write failed
    // (storage denied or full), so the same files are never attached twice.
    const attachedIds = []
    // The error names a previous share that failed after a newer one arrived:
    // a share switch keeps it; a new attempt or a close clears it.
    let errorSticky = false
    // Handled ids whose `share.complete` is in flight: not sent twice at once.
    const completing = new Set()
    // The next opening starts with an empty target: true at start, after a
    // close of the flow's own (cancel, success) and when the share ends.
    let fresh = true
    let attempt = null
    const boundInputs = new WeakSet()

    const canAttach = computed(() =>
        open.value
        && phase.value === 'idle'
        && textLoaded.value
        && !textError.value
        && (mode.value === 'existing' ? !!target.sessionId : !!target.projectId),
    )

    function shareId() {
        return toValue(share)?.id ?? null
    }

    function remember(ids, id) {
        if (!ids.includes(id)) ids.push(id)
        if (ids.length > CLOSED_IDS_LIMIT) ids.shift()
    }

    function isHandled(id) {
        return attachedIds.includes(id) || isShareHandled(storage, id)
    }

    function clearError() {
        error.value = null
        errorSticky = false
    }

    /** Send `share.complete`; a failed one is sent again the next time the id shows. */
    function sendComplete(id) {
        if (completing.has(id)) return
        completing.add(id)
        completeShare(client, id).catch(() => {}).finally(() => completing.delete(id))
    }

    function loadText(current) {
        textRequested = true
        textError.value = null
        if (!current.hasText) {
            textLoaded.value = true
            return
        }
        const request = {}
        textRequest = request
        readShareText(client, current.id).then((value) => {
            if (textRequest !== request) return
            textRequest = null
            text.value = value
            textLoaded.value = true
        }, (failure) => {
            if (textRequest !== request) return
            textRequest = null
            // Asked again on the next look at this share, or by `retryText()`.
            textRequested = false
            // A local message keeps its identity (it follows the UI language);
            // a plain remote text is shown as it came.
            textError.value = failure?.uiMessage
                || (typeof failure?.message === 'string' && failure.message)
                || localUiMessage('common.android.errors.actionFailed')
        })
    }

    /** Revoke every preview object URL and empty `previews`. */
    function clearPreviews() {
        for (const url of Object.values(previews.value)) objectUrls.revoke(url)
        previews.value = {}
    }

    /**
     * Ask the preview of each of the first image files of `current` not loaded
     * yet, in file order, one request at a time. Ends on a share change, a
     * close, a stop answer, or `timeoutMs` without progress.
     */
    async function loadPreviews(current) {
        const run = {}
        previewRun = run
        previewsRequested = true
        const files = Array.isArray(current.files) ? current.files : []
        const targets = [...files.keys()].filter(index => isPreviewableShareFile(files[index])).slice(0, PREVIEW_LIMIT)
        let lastProgress = timing.now()
        const stalled = () => timing.now() - lastProgress >= timing.timeoutMs
        const end = () => { if (previewRun === run) previewRun = null }
        for (const index of targets) {
            if (previews.value[index]) continue
            for (;;) {
                if (previewRun !== run) return
                if (!open.value) {
                    // Resumed by the next opening of the same share.
                    previewRun = null
                    previewsRequested = false
                    return
                }
                let result
                try {
                    result = await readSharePreview(client, current.id, index)
                } catch (failure) {
                    // No preview, silently. A missing command or an ended share
                    // ends the loop; a timeout skips this image only.
                    if (PREVIEW_STOP_KEYS.has(failure?.uiMessage?.key) || stalled()) return end()
                    break
                }
                if (previewRun !== run) return
                if (result.status === 'ready') {
                    let url = null
                    try { url = objectUrls.create(previewDataUrlToBlob(result.dataUrl)) }
                    catch { /* An unreadable preview: the tile keeps its kind icon. */ }
                    if (url) previews.value = { ...previews.value, [index]: url }
                    lastProgress = timing.now()
                    break
                }
                if (result.status !== 'pending') {
                    lastProgress = timing.now()
                    break
                }
                // The native side made no progress for too long: give up the rest.
                if (stalled()) return end()
                await timing.delay(timing.retryMs)
            }
        }
        end()
    }

    /** The dialog unmount: revoke the previews and stop asking. */
    function dispose() {
        previewRun = null
        clearPreviews()
    }
    if (getCurrentScope()) onScopeDispose(dispose)

    /**
     * Bring `open`, the displayed share and its text state in line with the
     * pending share and readiness. A running attempt keeps its own share
     * displayed; `finish` calls this again when it ends.
     */
    function sync() {
        const current = attempt ? attempt.share : (toValue(share) ?? null)
        const id = current?.id ?? null
        if (id !== currentShareId) {
            currentShareId = id
            displayedShare.value = current
            textRequested = false
            textRequest = null
            text.value = ''
            textLoaded.value = false
            textError.value = null
            clearPreviews()
            previewsRequested = false
            previewRun = null
            // The old share's error does not show over the new share; a
            // previous-share failure does, and a closed dialog drops it.
            if (!errorSticky || !id) clearError()
            if (!id) fresh = true
        }
        if (!id) {
            open.value = false
            return
        }
        if (isHandled(id)) {
            // Attached already (this page or a previous one): the native side
            // still holds it, so its complete was missed or failed.
            sendComplete(id)
            open.value = false
            return
        }
        if (closedIds.includes(id) || !toValue(ready)) {
            open.value = false
            return
        }
        if (fresh) {
            mode.value = 'existing'
            target.sessionId = null
            target.projectId = null
            freshOpens.value += 1
        }
        fresh = false
        open.value = true
        if (!textRequested) loadText(current)
        if (!previewsRequested) void loadPreviews(current)
    }

    watch([shareId, () => !!toValue(ready)], sync, { immediate: true })
    // A same-id re-emit (the menu refresh) is a new look at the share: it
    // retries a failed text load. Otherwise it changes nothing.
    watch(() => toValue(share), (next, previous) => {
        if (textError.value && next?.id && next.id === previous?.id) sync()
    })

    /** The "Try again" button of the text error: ask `share.text` again. */
    function retryText() {
        if (!open.value || attempt || textRequested || !displayedShare.value) return
        loadText(displayedShare.value)
    }

    function onInputEvent(event) {
        const current = attempt
        if (!current?.waiting) return
        current.waiting = false
        const files = event.type === 'change' ? Array.from(event.target?.files ?? []) : []
        if (files.length) phase.value = 'attaching'
        current.resolveFiles(files)
    }

    /** Register the hidden input's listeners (once per input; call it on mount). */
    function bindInput(input) {
        if (!input || boundInputs.has(input)) return
        boundInputs.add(input)
        input.addEventListener('change', onInputEvent)
        input.addEventListener('cancel', onInputEvent)
    }

    /**
     * End `current` when it is still the running attempt, then show a newer
     * share if any. `errorKey`: the failure to show (none for a trust
     * back-out); `succeeded`: the share was attached.
     */
    function finish(current, errorKey = null, { succeeded = false } = {}) {
        if (attempt !== current) return
        attempt = null
        phase.value = 'idle'
        if (errorKey) error.value = localUiMessage(errorKey)
        sync()
        // Any end but a success, with a newer share shown: the native side
        // already ended the old share as replaced. Say so over the newer one,
        // or the old share is lost without a word (a trust back-out too).
        if (!succeeded && currentShareId && currentShareId !== current.shareId) {
            error.value = localUiMessage(ERROR_PREVIOUS_SHARE_FAILED)
            errorSticky = true
        }
    }

    /** Put the target composer back as it was (same mapping as the peer dialog's rollbackDelivery). */
    async function rollback(sessionId, added, ownDraft) {
        if (ownDraft) {
            store.deleteDraftSession(sessionId, { releaseAttachments: true })
            return
        }
        try {
            await store.releaseAttachments(added.map(record => ({ bucket: record.bucket, id: record.id })))
        } catch { /* Best effort, like the peer dialog: the attempt already failed. */ }
    }

    async function run(current) {
        let files = []
        if (current.hasFiles) {
            files = await current.files
            if (attempt !== current) return
            if (!files?.length) return finish(current, ERROR_NO_FILES)
        }
        let sessionId = null
        let projectId = null
        let ownDraft = false
        const added = []
        try {
            if (current.mode === 'new') {
                const provider = providerFor(current.projectId)
                if (!provider) return finish(current, ERROR_NO_PROVIDER)
                const gate = await ensureTrust(current.projectId)
                // Backed out of the trust dialog: the files are dropped, the dialog stays.
                if (!gate) return finish(current)
                sessionId = store.createDraftSession(current.projectId, gate.state, provider)
                projectId = current.projectId
                ownDraft = true
            } else {
                const session = store.getSession(current.sessionId)
                if (!session) return finish(current, ERROR_ATTACH_FAILED)
                sessionId = session.id
                projectId = session.project_id
            }
            // All or nothing: one local failure rolls back every file added here.
            for (const picked of files) {
                const result = await attachFile(sessionId, picked)
                if (!result?.record) throw result?.error ?? new Error('attach failed')
                added.push(result.record)
            }
            if (current.text) await store.appendDraftMessage(sessionId, formatSharedTextBlock(current.text))
        } catch {
            if (sessionId != null) await rollback(sessionId, added, ownDraft)
            return finish(current, ERROR_ATTACH_FAILED)
        }
        // Handled first: a failed complete undoes nothing, and a later page
        // sends it again instead of attaching twice.
        markShareHandled(storage, current.shareId)
        remember(attachedIds, current.shareId)
        sendComplete(current.shareId)
        const id = shareId()
        if (!id || id === current.shareId) fresh = true
        // Closes the dialog, or keeps it open on a newer pending share.
        finish(current, null, { succeeded: true })
        navigate({ id: sessionId, project_id: projectId })
    }

    /**
     * Start an attempt. Synchronous up to `input.click()`: the file prompt
     * needs the user activation of the click that calls it.
     */
    function confirm(input) {
        const current = displayedShare.value
        if (!canAttach.value || !current) return
        const started = {
            share: current,
            shareId: current.id,
            text: text.value,
            hasFiles: (current.files?.length ?? 0) > 0,
            mode: mode.value,
            sessionId: target.sessionId,
            projectId: target.projectId,
            waiting: false,
            files: null,
            resolveFiles: null,
        }
        attempt = started
        clearError()
        if (started.hasFiles) {
            started.files = new Promise((resolve) => { started.resolveFiles = resolve })
            started.waiting = true
            phase.value = 'files'
            // Chromium fires `cancel`, not `change`, when the same files come back.
            input.value = ''
            input.accept = shareAcceptToken(started.shareId)
            input.click()
        } else {
            phase.value = 'attaching'
        }
        void run(started)
    }

    /**
     * The Cancel button: end the attempt, cancel the displayed share, close.
     * Ignored while attaching. A newer share pending behind the attempt opens next.
     */
    function cancel() {
        if (!open.value || phase.value === 'attaching') return
        const current = attempt
        if (current) {
            attempt = null
            current.waiting = false
            current.resolveFiles?.(null)
        }
        phase.value = 'idle'
        clearError()
        const id = currentShareId
        if (id) {
            remember(closedIds, id)
            cancelShare(client, id).catch(() => {})
        }
        fresh = true
        open.value = false
        sync()
    }

    /**
     * The dialog's `wa-after-hide`: reopen it when the flow opened it again
     * during the hide (a cancel that shows a newer share, a share that came
     * back). Web Awesome's `requestClose` sets `open = false` and fires
     * `wa-after-hide` in the same task: an `open = true` set there lands in
     * the same Lit update, whose change map still holds the old `true`, so
     * the `open` watcher (old !== new) never calls `show()`. Wait for that
     * update to complete first; then `open = true` is a real change.
     *
     * @param {{ open: boolean, updateComplete: Promise }} dialog - the `wa-dialog` element
     */
    async function onAfterHide(dialog) {
        if (!dialog) return
        await dialog.updateComplete
        if (open.value) dialog.open = true
    }

    /**
     * The dialog's `wa-hide`: Escape, the close button, or the flow's own
     * `open = false`. Returns whether to prevent the close.
     */
    function onHide() {
        if (!open.value) return { prevent: false }
        if (phase.value === 'attaching') return { prevent: true }
        cancel()
        return { prevent: false }
    }

    return {
        open, mode, target, text, textLoaded, textError, phase, error, canAttach, displayedShare, freshOpens, previews,
        bindInput, dispose, confirm, cancel, retryText, onHide, onAfterHide,
    }
}
