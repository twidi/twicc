<script setup>
// ProjectlessFolderTrustDialog.vue - Shows and changes the trust decision of the
// session folder of a projectless session. Every session of the folder uses this
// decision, so the dialog says how many sessions share the folder.
//
// Mounted once in App.vue, opened by the `twicc:open-folder-trust-dialog` window
// event (session menu). The POST saves in the background: the store follows the
// `projectless_folder_updated` WebSocket frame, never this dialog.
// Trust is a human-only decision: nothing else than this dialog changes a folder decision.
import { ref, nextTick, onBeforeUnmount, useId } from 'vue'
import { apiFetch } from '../../utils/api'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import { remoteUiMessage } from '../../i18n/remoteMessages.js'
import ProjectlessPathText from './ProjectlessPathText.vue'

const dialogRef = ref(null)
const choiceRef = ref(null)
const saveButtonRef = ref(null)

// Folder read at open: { path, trusted, session_count }, or null while loading or after a failure.
const folder = ref(null)
const sessionId = ref(null)
// 'trusted' | 'untrusted': a folder decision has no "inherit" choice.
const localChoice = ref('untrusted')
const isLoading = ref(false)
const isSaving = ref(false)
const errorMessage = ref('')
// The focus goes to the choice once the dialog is shown AND the folder is read, whichever ends last.
let shown = false

// A request started for an earlier open must not touch the state of a later one.
let opening = 0
onBeforeUnmount(() => { opening++ })

// Unique form ID per instance to avoid conflicts when several instances coexist in the DOM.
const formId = `projectless-folder-trust-form-${useId()}`

function choiceFromTrusted(trusted) {
    return trusted === true ? 'trusted' : 'untrusted'
}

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

function focusChoice() {
    if (!shown) return
    nextTick(() => choiceRef.value?.focus())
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
    focusChoice()
}

function handleDialogHide(event) {
    if (event.target !== dialogRef.value) return
    opening++
    shown = false
}

/**
 * Read the folder decision of the session, then show it.
 * @param {string} id - The projectless session whose folder to show
 */
async function open(id) {
    const requestOpening = ++opening
    const isCurrent = () => opening === requestOpening
    sessionId.value = id || null
    folder.value = null
    localChoice.value = 'untrusted'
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
        errorMessage.value = localUiMessage('session.projectless.folderTrustLoadFailed')
        isLoading.value = false
        return
    }
    const data = await response.json().catch(() => ({}))
    if (!isCurrent()) return
    if (!response.ok) {
        errorMessage.value = remoteUiMessage(data, data.error || localUiMessage('session.projectless.folderTrustLoadFailed'))
        isLoading.value = false
        return
    }
    folder.value = data
    localChoice.value = choiceFromTrusted(data.trusted)
    isLoading.value = false
    focusChoice()
}

function close() {
    opening++
    if (dialogRef.value) {
        dialogRef.value.open = false
    }
}

/**
 * Save the folder decision. Without a change, only close the dialog.
 */
async function handleSave() {
    if (isSaving.value || isLoading.value || !folder.value) return
    const trusted = localChoice.value === 'trusted'
    if (trusted === folder.value.trusted) {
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
        errorMessage.value = localUiMessage('session.projectless.folderTrustSaveFailed')
        isSaving.value = false
        return
    }
    if (!response.ok) {
        const data = await response.json().catch(() => ({}))
        if (!isCurrent()) return
        errorMessage.value = remoteUiMessage(data, data.error || localUiMessage('session.projectless.folderTrustSaveFailed'))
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
        :label="$t('session.projectless.folderTrustTitle')"
        class="projectless-folder-trust-dialog"
        @wa-show="handleDialogShow"
        @wa-after-show="handleDialogAfterShow"
        @wa-hide="handleDialogHide"
    >
        <form :id="formId" class="dialog-content" @submit.prevent="handleSave">
            <div v-if="isLoading" class="folder-trust-loading">
                <wa-spinner></wa-spinner>
            </div>
            <template v-else-if="folder">
                <div class="folder-trust-path">
                    <wa-icon name="folder" class="folder-trust-path-icon"></wa-icon>
                    <ProjectlessPathText :path="folder.path" class="folder-trust-path-text" />
                </div>
                <wa-radio-group
                    ref="choiceRef"
                    :label="$t('project.trust.label')"
                    :value="localChoice"
                    :disabled="isSaving"
                    size="small"
                    @change="localChoice = $event.target.value"
                >
                    <wa-radio value="trusted">{{ $t('project.trust.options.trusted') }}</wa-radio>
                    <wa-radio value="untrusted">{{ $t('project.trust.options.untrusted') }}</wa-radio>
                </wa-radio-group>
                <div class="folder-trust-sessions">
                    <p class="folder-trust-count">{{ $t('session.projectless.folderTrustSessions', { count: folder.session_count }, folder.session_count) }}</p>
                    <p v-if="folder.session_count > 1" class="folder-trust-all">{{ $t('session.projectless.folderTrustAppliesToAll') }}</p>
                </div>
            </template>

            <wa-callout v-if="errorMessage" variant="danger" size="small">
                {{ resolveUiMessage(errorMessage) }}
            </wa-callout>
        </form>

        <div slot="footer" class="dialog-footer">
            <wa-button variant="neutral" appearance="outlined" :disabled="isSaving" @click="close">
                {{ $t('common.actions.cancel') }}
            </wa-button>
            <wa-button ref="saveButtonRef" type="submit" variant="brand" :loading="isSaving" :disabled="isSaving || isLoading || !folder">
                {{ $t('common.actions.save') }}
            </wa-button>
        </div>
    </wa-dialog>
</template>

<style scoped>
.projectless-folder-trust-dialog {
    --width: min(480px, calc(100vw - 2rem));
}

.dialog-content {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-m);
}

.folder-trust-loading {
    display: flex;
    justify-content: center;
    padding: var(--wa-space-m) 0;
}

.folder-trust-path {
    display: flex;
    align-items: baseline;
    gap: var(--wa-space-xs);
    min-width: 0;
    font-family: var(--wa-font-family-code);
    font-size: var(--wa-font-size-s);
}

.folder-trust-path-icon {
    flex: none;
    color: var(--wa-color-text-quiet);
}

.folder-trust-path-text {
    min-width: 0;
    overflow-wrap: anywhere;
}

.folder-trust-sessions {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-3xs);
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}

.folder-trust-sessions p {
    margin: 0;
}

.dialog-footer {
    display: flex;
    gap: var(--wa-space-s);
    justify-content: flex-end;
    width: 100%;
}
</style>
