<script setup>
import { remoteUiMessage } from '../../../../i18n/remoteMessages.js'
import { localUiMessage, resolveUiMessage } from '../../../../i18n/uiMessages.js'
import { useI18n } from 'vue-i18n'
const { t, te } = useI18n()
// Failure banner shown under a failed-send bubble (messaging pattern: an
// undeliverable message stays in the conversation flow, marked failed, with
// Retry / Edit / Delete actions). Provider-agnostic — the bubble itself is
// rendered by the provider's user-message renderer; this banner only reads
// the synthetic parsed content's ``failedSend`` field and the store entry.

import { computed, inject, ref } from 'vue'
import { useDataStore } from '../../../../stores/data'
import { sendWsMessage } from '../../../../composables/useWebSocket'
import { asyncQuestionRetryState } from '../../../../utils/asyncQuestions.js'
import { toast } from '../../../../composables/useToast'
import { generateUUID } from '../../../../utils/crypto'
import { mediasToSdkFormat, resizeMediasForSend } from '../../../../utils/fileUtils'
import { snapshotAttachmentRefs } from '../../../../utils/composerAttachments'
import { getProviderHelpers, getProviderStore } from '../../../../providers'

const props = defineProps({
    // Parsed content of the synthetic item (carries ``failedSend``)
    content: {
        type: Object,
        required: true
    },
    projectId: {
        type: String,
        required: true
    },
    sessionId: {
        type: String,
        required: true
    }
})

const store = useDataStore()
const insertTextAtCursor = inject('insertTextAtCursor', null)

const retryState = computed(() => asyncQuestionRetryState(getEntry() || {}, store.getAsyncQuestionSnapshot(props.sessionId)))
const uncertain = computed(() => getEntry()?.code === 'send_uncertain')
const failedSend = computed(() => props.content?.failedSend || null)

// A hybrid send rejected because the CLI composer was busy (a TUI dialog was
// open, or the user had text typed) carries a now-or-never reason. The backend
// polls every 2.5s and clears ``terminal_blocked`` once the composer is ready
// again — at which point the original "resolve the dialog" wording is stale and
// confusing. Detect that positive unblock (strict ``=== false``: a hybrid agent
// always reports the flag, so this is real knowledge, not "no state") and swap
// the message for a ready-to-retry one. Purely presentational; the user still
// drives the actual resend with Retry.
const composerReadyAgain = computed(() =>
    failedSend.value?.code === 'hybrid_composer_busy'
    && store.getProcessState(props.sessionId)?.extra?.terminal_blocked === false
)

const displayMessage = computed(() =>
    composerReadyAgain.value
        ? t('session.failedSend.readyAgain')
        : resolveUiMessage(remoteUiMessage(failedSend.value,
            failedSend.value?.messageKey && te(failedSend.value.messageKey)
                ? localUiMessage(failedSend.value.messageKey, failedSend.value.messageParams || {})
                : failedSend.value?.message || ''))
)

// A message made only of attachments whose attachments could not be preserved
// (too large for IndexedDB, dropped on the reload that rediscovered it) has
// nothing left to send: Retry and Edit would both be no-ops. Only Delete stays.
const nothingLeftToSend = computed(() =>
    !!failedSend.value?.mediasDropped && !(failedSend.value?.text || '').trim()
        && !getEntry()?.attachments?.length
)

// A Retry or an Edit in progress (both await before consuming the entry):
// every action waits for it, so a concurrent Delete never releases the refs
// an Edit is putting back into the composer.
const actionInProgress = ref(false)

/** Run Retry or Edit alone: no other action starts until it settles. */
async function guarded(action) {
    if (actionInProgress.value) return
    actionInProgress.value = true
    try {
        await action()
    } finally {
        actionInProgress.value = false
    }
}

function getEntry() {
    const requestId = failedSend.value?.requestId
    return requestId ? store.getFailedSend(props.sessionId, requestId) : null
}

/**
 * Re-send the message as-is. The payload re-sends the session's CURRENT
 * settings untouched: the backend overwrites the stored settings bundle with
 * whatever the payload carries, so omitting them would reset the session's
 * forced settings to "use global default".
 *
 * A composer send resends the same staged refs (the server reuses its
 * promotion tombstones); a legacy snapshot (medias) keeps the legacy path.
 */
async function retry() {
    const entry = getEntry()
    if (!entry || !retryState.value.canRetry) return
    try {
        const session = store.getSession(props.sessionId)
        // A move may still own this ordinary send after a lost ACK. Reuse its
        // identity so the gate can return its ticket status or its saved ACK.
        const replay = !retryState.value.asyncQuestions
            && ['delivery_unconfirmed', 'mid_turn_not_taken', 'agent_died'].includes(entry.code)
        const requestId = replay ? entry.requestId : generateUUID()
        const refs = snapshotAttachmentRefs(entry)
        // Same send-time resize as the composer for legacy medias. The model is
        // the one the payload below re-sends: the session's stored model, else
        // the provider's default.
        const medias = refs.length ? [] : await resizeMediasForSend(
            entry.medias || [],
            getProviderHelpers(session?.provider),
            session?.selected_model ?? getProviderStore(session?.provider)?.defaultModel,
        )
        // A concurrent Retry / Edit / Delete may have consumed the entry meanwhile.
        if (getEntry() !== entry || !retryState.value.canRetry) return
        const { images, documents } = mediasToSdkFormat(medias)
        const payload = {
            type: 'send_message',
            session_id: props.sessionId,
            project_id: props.projectId,
            provider: session?.provider,
            text: retryState.value.text,
            permission_mode: session?.permission_mode ?? null,
            selected_model: session?.selected_model ?? null,
            effort: session?.effort ?? null,
            thinking_enabled: session?.thinking_enabled ?? null,
            claude_in_chrome: session?.claude_in_chrome ?? null,
            fast_mode: session?.fast_mode ?? null,
            context_max: session?.context_max ?? null,
            request_id: requestId,
        }
        if (entry.switchToHybrid) payload.switch_to_hybrid = true
        if (retryState.value.asyncQuestions) payload.async_questions = retryState.value.asyncQuestions
        if (refs.length) payload.attachments = refs
        if (images.length) payload.images = images
        if (documents.length) payload.documents = documents
        store.applyCreationSendMode(payload)
        // The staged refs travel with the new send (their snapshot keeps them);
        // nothing is released: the server reuses its promotion tombstones.
        if (payload.async_questions) {
            await store.sendAsyncQuestionMessage(props.sessionId, props.projectId, requestId, payload, {
                ...entry,
                asyncQuestions: payload.async_questions,
                attachments: entry.attachments || [],
                medias: refs.length ? [] : (entry.medias || []),
                images,
                documents,
            }, { retryRequestId: entry.requestId })
            return
        }
        // WebSocket down: keep the failed bubble, the user can retry later
        if (!sendWsMessage(payload)) return
        store.registerOutgoingSend(props.sessionId, props.projectId, requestId, {
            text: entry.text,
            ...(entry.moveSend ? { moveSend: true } : {}),
            ...(entry.switchToHybrid ? { switchToHybrid: true } : {}),
            attachments: entry.attachments || [],
            medias: refs.length ? [] : (entry.medias || []),
            images,
            documents,
        })
        store.removeFailedSend(props.sessionId, entry.requestId, { preserveSnapshot: replay })
    } catch {
        toast.error(t('session.failedSend.retrySaveFailed'))
    }
}

/** Put the message back into the composer for rework, then drop the bubble. */
async function edit() {
    const entry = getEntry()
    if (!entry || !insertTextAtCursor || uncertain.value) return
    try {
        if (entry.asyncQuestions || entry.async_questions) {
            // Restores the draft text, the answers and the staged refs (never released).
            if (!await store.editAsyncQuestionFailure(props.sessionId, entry.requestId)) return
        } else {
            insertTextAtCursor(entry.text)
        }
        if (entry.switchToHybrid) store.setStagedHybrid(props.sessionId, true)
        // insertTextAtCursor only focuses when the composer is already expanded; a
        // collapsed composer just gets the text appended to its draft and stays put
        // (so reading + commenting never pops it open). But Edit is an explicit "I
        // want to rework this now", so open + focus the composer. Mirror the "Expand
        // Message Input" command: dispatch twicc:expand-composer on the collapsed
        // composer — MessageInput expands it, reduces any pending request, and
        // focuses the textarea itself. (Not focusChatPrimary, which would steer focus
        // to a pending request instead of the composer.)
        document
            .querySelector('.message-input.collapsed')
            ?.dispatchEvent(new CustomEvent('twicc:expand-composer'))
        if (!(entry.asyncQuestions || entry.async_questions)) {
            // Staged refs come back as draft records (same id and bucket, appended
            // after the composer's attachments); legacy medias go through the legacy
            // migration (spec 2026-10-03 §9.5, §9.6), appended the same way. Only
            // forgets the snapshot: the refs now belong to the draft.
            if (entry.attachments?.length) {
                await store.restoreDraftAttachmentRefs(props.sessionId, entry.attachments)
            } else if (entry.medias?.length) {
                await store.restoreLegacyDraftMedias(props.sessionId, entry.medias)
            }
            store.removeFailedSend(props.sessionId, entry.requestId)
        }
    } catch {
        toast.error(t('session.failedSend.restoreFailed'))
    }
}

/** Delete the failed message: its staged refs are released (spec §6.1.4). */
function discard() {
    if (actionInProgress.value) return
    const entry = getEntry()
    if (!entry || uncertain.value) return
    const refs = snapshotAttachmentRefs(entry)
    store.removeFailedSend(props.sessionId, entry.requestId)
    if (refs.length) store.releaseAttachments(refs)
}
</script>

<template>
    <!-- Reuse the familiar danger callout (same idiom as ApiError) for the
         undeliverable-message notice + its Retry / Edit / Delete actions. -->
    <wa-callout
        v-if="failedSend"
        variant="danger"
       
        size="small"
        class="failed-send-callout"
    >
        <wa-icon slot="icon" name="circle-exclamation"></wa-icon>
        <div class="failed-send-content">
            <div class="failed-send-message">{{ displayMessage }}</div>
            <div v-if="nothingLeftToSend" class="failed-send-note">
                {{ $t('session.failedSend.attachmentsOnlyLost') }}
            </div>
            <div v-else-if="failedSend.mediasDropped" class="failed-send-note">
                {{ $t('session.failedSend.attachmentsLost') }}
            </div>
            <div class="failed-send-actions">
                <wa-button
                    size="small"
                    variant="danger"
                    appearance="outlined"
                    :disabled="nothingLeftToSend || actionInProgress || !retryState.canRetry"
                    @click="guarded(retry)"
                >
                    <wa-icon slot="start" name="rotate-right"></wa-icon>
                    {{ $t('common.actions.retry') }}
                </wa-button>
                <wa-button
                    v-if="insertTextAtCursor"
                    size="small"
                    variant="neutral"
                    appearance="outlined"
                    :disabled="nothingLeftToSend || actionInProgress || uncertain"
                    @click="guarded(edit)"
                >
                    <wa-icon slot="start" name="pen"></wa-icon>
                    {{ $t('common.actions.edit') }}
                </wa-button>
                <wa-button size="small" variant="neutral" appearance="plain" :disabled="actionInProgress || uncertain" @click="discard">
                    {{ $t('common.actions.delete') }}
                </wa-button>
            </div>
        </div>
    </wa-callout>
</template>

<style scoped>
.failed-send-callout {
    margin-top: var(--wa-space-s);
}

.failed-send-content {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-m);
}

.failed-send-note {
    font-size: var(--wa-font-size-s);
    font-weight: var(--wa-font-weight-semibold);
}

.failed-send-actions {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    flex-wrap: wrap;
    gap: var(--wa-space-xs);
}
</style>
