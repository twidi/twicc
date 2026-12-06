<script setup>
// ProjectlessSessionTrustDialog.vue - Shows and changes the trust decision of a
// projectless session.
//
// Internally the decision belongs to the session folder, so the sessions that
// share it (a session created by an agent from this one) share the decision. The
// user sees only "this session": the dialog shows no path and no session count.
//
// Mounted once in App.vue, opened by the `twicc:open-session-trust-dialog` window
// event (session menu). The POST saves in the background: the store follows the
// `projectless_folder_updated` WebSocket frame, never this dialog.
// Trust is a human-only decision: nothing else than this dialog changes it.
import { ref, nextTick, onBeforeUnmount, useId } from 'vue'
import { apiFetch } from '../../utils/api'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import { remoteUiMessage } from '../../i18n/remoteMessages.js'

const dialogRef = ref(null)
const switchRef = ref(null)
const saveButtonRef = ref(null)

// Decision read at open: { trusted }, or null while loading or after a failure.
const decision = ref(null)
const sessionId = ref(null)
const localTrusted = ref(false)
const isLoading = ref(false)
const isSaving = ref(false)
const errorMessage = ref('')
// The focus goes to the switch once the dialog is shown AND the decision is read, whichever ends last.
let shown = false

// A request started for an earlier open must not touch the state of a later one.
let opening = 0
onBeforeUnmount(() => { opening++ })

// Unique form ID per instance to avoid conflicts when several instances coexist in the DOM.
const formId = `projectless-session-trust-form-${useId()}`

/**
 * Set the form attribute on the save button: wa-button does not expose `form`
 * as a property, so it needs setAttribute.
 */
function syncFormState() {
    nextTick(() => {
        if (saveButtonRef.value) {
            saveButtonRef.value.setAttribute('form', formId)
        }
    })
}

function focusSwitch() {
    if (!shown) return
    nextTick(() => switchRef.value?.focus())
}

// Scope the dialog handlers to the dialog itself: the custom events of a nested
// wa-* element bubble up to it.
function handleDialogShow(event) {
    if (event.target !== dialogRef.value) return
    syncFormState()
}

function handleDialogAfterShow(event) {
    if (event.target !== dialogRef.value) return
    shown = true
    focusSwitch()
}

function handleDialogHide(event) {
    if (event.target !== dialogRef.value) return
    opening++
    shown = false
}

/**
 * Read the trust decision of the session, then show it.
 * @param {string} id - The projectless session whose trust to show
 */
async function open(id) {
    const requestOpening = ++opening
    const isCurrent = () => opening === requestOpening
    sessionId.value = id || null
    decision.value = null
    localTrusted.value = false
    errorMessage.value = ''
    isSaving.value = false
    isLoading.value = true
    syncFormState()
    if (dialogRef.value) {
        dialogRef.value.open = true
    }

    let response
    try {
        response = await apiFetch(`/api/projectless/folder-trust/?session_id=${encodeURIComponent(sessionId.value || '')}`)
    } catch (error) {
        if (!isCurrent()) return
        errorMessage.value = localUiMessage('session.projectless.trustLoadFailed')
        isLoading.value = false
        return
    }
    const data = await response.json().catch(() => ({}))
    if (!isCurrent()) return
    if (!response.ok) {
        errorMessage.value = remoteUiMessage(data, data.error || localUiMessage('session.projectless.trustLoadFailed'))
        isLoading.value = false
        return
    }
    decision.value = { trusted: data.trusted === true }
    localTrusted.value = decision.value.trusted
    isLoading.value = false
    focusSwitch()
}

function close() {
    opening++
    if (dialogRef.value) {
        dialogRef.value.open = false
    }
}

/**
 * Save the trust decision. Without a change, only close the dialog.
 */
async function handleSave() {
    if (isSaving.value || isLoading.value || !decision.value) return
    const trusted = localTrusted.value === true
    if (trusted === decision.value.trusted) {
        close()
        return
    }
    const requestOpening = opening
    const isCurrent = () => opening === requestOpening
    isSaving.value = true
    errorMessage.value = ''

    let response
    try {
        response = await apiFetch('/api/projectless/folder-trust/', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: sessionId.value, trusted }),
        })
    } catch (error) {
        if (!isCurrent()) return
        errorMessage.value = localUiMessage('session.projectless.trustSaveFailed')
        isSaving.value = false
        return
    }
    if (!response.ok) {
        const data = await response.json().catch(() => ({}))
        if (!isCurrent()) return
        errorMessage.value = remoteUiMessage(data, data.error || localUiMessage('session.projectless.trustSaveFailed'))
        isSaving.value = false
        return
    }
    if (!isCurrent()) return
    isSaving.value = false
    close()
}

defineExpose({ open, close })
</script>

<template>
    <wa-dialog
        ref="dialogRef"
        :label="$t('session.projectless.trustTitle')"
        class="projectless-session-trust-dialog"
        @wa-show="handleDialogShow"
        @wa-after-show="handleDialogAfterShow"
        @wa-hide="handleDialogHide"
    >
        <form :id="formId" class="dialog-content" @submit.prevent="handleSave">
            <div v-if="isLoading" class="session-trust-loading">
                <wa-spinner></wa-spinner>
            </div>
            <wa-switch
                v-else-if="decision"
                ref="switchRef"
                :checked="localTrusted"
                :disabled="isSaving"
                :hint="$t('session.projectless.trustDescription')"
                size="small"
                @change="localTrusted = $event.target.checked"
            >{{ $t('session.projectless.trustSwitch') }}</wa-switch>

            <wa-callout v-if="errorMessage" variant="danger" size="small">
                {{ resolveUiMessage(errorMessage) }}
            </wa-callout>
        </form>

        <div slot="footer" class="dialog-footer">
            <wa-button variant="neutral" appearance="outlined" :disabled="isSaving" @click="close">
                {{ $t('common.actions.cancel') }}
            </wa-button>
            <wa-button ref="saveButtonRef" type="submit" variant="brand" :loading="isSaving" :disabled="isSaving || isLoading || !decision">
                {{ $t('common.actions.save') }}
            </wa-button>
        </div>
    </wa-dialog>
</template>

<style scoped>
.projectless-session-trust-dialog {
    --width: min(480px, calc(100vw - 2rem));
}

.dialog-content {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-m);
}

.session-trust-loading {
    display: flex;
    justify-content: center;
    padding: var(--wa-space-m) 0;
}

.dialog-footer {
    display: flex;
    gap: var(--wa-space-s);
    justify-content: flex-end;
    width: 100%;
}
</style>
