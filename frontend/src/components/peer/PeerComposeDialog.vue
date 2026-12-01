<script setup>
import { remoteUiErrors } from '../../i18n/remoteMessages.js'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages'
/**
 * PeerComposeDialog — the owner writes a peer message directly.
 *
 * The deliberately minimal counterpart of the agent path (`peer-send`): title
 * + text to one active peer, nothing else. No attachments, no draft — when
 * the need outgrows this, the user asks an agent, which composes and sends
 * with the full surface. Server-side the send goes through the same service
 * as the agent path, with `author="human"` on the wire (settable only by the
 * owner endpoint), so the receiving side can show and frame the authorship.
 *
 * Mounted once in App.vue, opened by the `twicc:open-peer-compose`
 * CustomEvent (peers manager row, inbox footer, review dialog's Reply).
 * `peerId` preselects the peer; `replyTo` locks it (a reply cannot change
 * peer) and threads the message.
 */
import { ref, computed, watch, nextTick } from 'vue'
import { useRoute } from 'vue-router'
import { useDataStore } from '../../stores/data'
import { usePeersStore } from '../../stores/peers'
import { apiFetch } from '../../utils/api'
import { PEER_MESSAGE_TITLE_MAX_CHARS, replySubject } from '../../utils/peerReplyTarget'
import { useProjectMark } from '../../composables/useProjectMark'
import { useDeferredBody } from '../../composables/useDeferredBody'
import ProjectMark from '../project/ProjectMark.vue'
import ProjectSelectOptions from '../project/ProjectSelectOptions.vue'

const props = defineProps({
    open: Boolean,
    // Initial peer selection (manager row, inbox filter, replied message).
    peerId: { type: String, default: null },
    // Message id (pm_…) this one answers; locks the peer select.
    replyTo: { type: String, default: null },
    replyToTitle: { type: String, default: '' },
    // True when the replied message is still awaiting the delivery decision:
    // the dialog then states that replying resolves nothing.
    replyPending: Boolean,
})
const emit = defineEmits(['close'])

const dataStore = useDataStore()
const peersStore = usePeersStore()
const route = useRoute()
const dialogRef = ref(null)
// The form is built at the first idle period or when `open` goes true, whichever comes first
// (useDeferredBody), then stays mounted.
const { bodyMounted } = useDeferredBody(() => props.open)
const titleInputRef = ref(null)
const textInputRef = ref(null)
const sendButtonRef = ref(null)
const formId = 'peer-compose-form'

const selectedPeerId = ref('')
const title = ref('')
const proposedTitle = ref('')   // what the dialog filled in, to tell it from typing
const text = ref('')
const busy = ref(false)
const error = ref('')
const confirmingDiscard = ref(false)

const activePeers = computed(() => peersStore.peers.filter(p => p.state === 'active'))
const isReply = computed(() => !!props.replyTo)

// The project a direct message is filed under, attached by hand: no session
// sends from here, and a reply inherits its thread's instead of asking. The
// same picker as the review dialog's delivery pickers (non-stale,
// non-archived, worktrees nested), preset to the project the user is looking
// at when the select offers it. Optional: "None" is a normal answer.
const selectedProjectId = ref('')
const selectableProjects = computed(() =>
    dataStore.getListableProjects.filter(p => !p.archived && !p.stale)
)
function offeredProjectId(projectId) {
    const project = projectId ? dataStore.getProject(projectId) : null
    if (!project || project.archived || project.stale) return ''
    const listedId = project.worktree_of || project.id
    return selectableProjects.value.some(p => p.id === listedId) ? project.id : ''
}
const { iconUrl: projectIconUrl, dotColor: projectDotColor } = useProjectMark(selectedProjectId)
// What becomes of the answered message once the reply is out (design of
// 2026-09-01): kept open (default), marked done, or refused. Only meaningful
// while it still awaits a decision — a delivered message being answered from
// history must not be flipped. Applied server-side, after the peer accepted
// the reply, so a reply that never left resolves nothing.
const canResolveAnswered = computed(() => isReply.value && props.replyPending)
const resolution = ref('open')   // 'open' | 'done' | 'refused'
// The proposed subject is not something the user typed: closing right after
// opening a reply must not ask them to discard a message they never wrote.
const dirty = computed(() =>
    !!text.value.trim() || title.value.trim() !== proposedTitle.value,
)

// Fresh form on every open — nothing survives a close, by design.
watch(() => props.open, (open) => {
    if (!open) return
    selectedPeerId.value = props.peerId || (activePeers.value.length === 1 ? activePeers.value[0].id : '')
    // A reply proposes the parent's subject: a thread rarely needs a new one,
    // and typing one by hand for "ok, noted" is the friction this composer
    // exists to remove. It stays editable, and required if the parent had none.
    proposedTitle.value = props.replyTo ? replySubject(props.replyToTitle) : ''
    title.value = proposedTitle.value
    resolution.value = 'open'
    selectedProjectId.value = isReply.value ? '' : offeredProjectId(route.params.projectId)
    text.value = ''
    error.value = ''
    confirmingDiscard.value = false
})

function errorText(payload) {
    return remoteUiErrors(payload, localUiMessage('peer.compose.errors.request'))
}

async function handleSend() {
    error.value = ''
    const cleanTitle = title.value.trim()
    const cleanText = text.value.trim()
    if (!selectedPeerId.value) {
        error.value = localUiMessage('peer.compose.errors.peerRequired')
        return
    }
    if (!cleanTitle || !cleanText) {
        error.value = localUiMessage('peer.compose.errors.contentRequired')
        return
    }
    busy.value = true
    try {
        const response = await apiFetch('/api/peer-messages/send/', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                peer_id: selectedPeerId.value,
                title: cleanTitle,
                text: cleanText,
                reply_to: props.replyTo || undefined,
                project_id: !isReply.value && selectedProjectId.value ? selectedProjectId.value : undefined,
                resolve_reply_to: canResolveAnswered.value && resolution.value !== 'open'
                    ? resolution.value
                    : undefined,
            }),
        })
        const payload = await response.json().catch(() => null)
        if (!response.ok) {
            error.value = errorText(payload)
            return
        }
        // No confirmation toast: a failed send KEEPS the dialog open on its
        // error, so the dialog closing already means "it left". The rare
        // `payload.resolution.ok === false` is silent for the same reason it
        // is rare — resolving the answered message elsewhere at the same
        // instant is something the user did on purpose, and the message is
        // still in the inbox, in its unchanged state, to fix.
        // `proposedTitle` too: `dirty` compares the title against it, and a
        // cleared title next to a surviving proposal reads as "typed content"
        // — the close underneath then gets silently vetoed and the emptied
        // dialog lurks under the next modals until it resurfaces.
        title.value = ''
        text.value = ''
        proposedTitle.value = ''
        emit('close')
    } catch {
        error.value = localUiMessage('peer.compose.errors.request')
    } finally {
        busy.value = false
    }
}

// Closing with typed content requires a confirmation — there is no draft to
// come back to. `discard` clears first so the hide fired by the parent's
// open=false passes the dirty check.
function attemptClose() {
    if (busy.value) return
    if (dirty.value && !confirmingDiscard.value) {
        confirmingDiscard.value = true
        return
    }
    emit('close')
}

function discard() {
    title.value = ''
    text.value = ''
    proposedTitle.value = ''
    confirmingDiscard.value = false
    emit('close')
}

// Guard against wa-hide bubbling from the nested wa-select, and veto the
// dialog's own hide (Esc, overlay) while content would be lost.
function onHide(event) {
    if (event.target !== dialogRef.value) return
    if (busy.value) {
        event.preventDefault()
        return
    }
    if (dirty.value) {
        event.preventDefault()
        confirmingDiscard.value = true
        return
    }
    emit('close')
}

// wa-button doesn't expose `form` as a property — set the attribute so the
// footer button submits the form (ProjectEditDialog pattern).
function onShow(event) {
    if (event.target !== dialogRef.value) return
    nextTick(() => {
        sendButtonRef.value?.setAttribute('form', formId)
    })
}

function onAfterShow(event) {
    if (event.target !== dialogRef.value) return
    // With a subject already proposed, the message is what is left to write.
    if (title.value) textInputRef.value?.focus()
    else titleInputRef.value?.focus()
}
</script>

<template>
    <wa-dialog
        ref="dialogRef" :open="open"
        :label="$t('peer.compose.title')"
        style="--width: min(560px, calc(100vw - 2rem))"
        @wa-show="onShow"
        @wa-after-show="onAfterShow"
        @wa-hide="onHide"
    >
        <form v-if="bodyMounted" :id="formId" class="pc-form" @submit.prevent="handleSend">
            <p v-if="isReply" class="pc-reply">
                <i18n-t v-if="replyToTitle" scope="global" keypath="peer.compose.replyToTitle" tag="span" class="pc-reply__label" style="display: contents">
                    <template #title><span class="pc-reply__title" style="color: var(--wa-color-text-normal)">“{{ replyToTitle }}”</span></template>
                </i18n-t>
                <span v-else class="pc-reply__label">{{ $t('peer.compose.replyToMessage') }}</span>
            </p>
            <!-- The answered message's fate rides with the reply. Radios: three
                 exclusive choices, all visible — the default is the one that
                 changes nothing. -->
            <wa-radio-group
                v-if="canResolveAnswered"
                size="small" :label="$t('peer.compose.answeredMessage')"
                :value="resolution" :disabled="busy"
                @change="resolution = $event.target.value"
            >
                <wa-radio value="open">{{ $t('peer.compose.keepOpen') }}</wa-radio>
                <wa-radio value="done">{{ $t('peer.compose.markDone') }}</wa-radio>
                <wa-radio value="refused">{{ $t('peer.compose.refuse') }}</wa-radio>
            </wa-radio-group>

            <wa-select
                v-model="selectedPeerId" size="small" :label="$t('peer.compose.peer')"
                :disabled="isReply || busy"
            >
                <wa-option
                    v-for="peer in activePeers" :key="peer.id"
                    :value="peer.id" :label="peersStore.peerLabel(peer.id)"
                >{{ peersStore.peerLabel(peer.id) }}</wa-option>
            </wa-select>
            <p v-if="!activePeers.length" class="pc-hint">{{ $t('peer.compose.noActivePeer') }}</p>

            <!-- A reply inherits its thread's project: no select for it. -->
            <wa-select
                v-if="!isReply"
                v-model="selectedProjectId" size="small" :label="$t('common.entities.project')"
                :hint="$t('peer.compose.projectHint')"
                :disabled="busy"
            >
                <ProjectMark
                    v-if="selectedProjectId"
                    slot="start"
                    style="--project-mark-icon-size: var(--wa-space-m); --project-mark-size: 0.75em"
                    :icon-url="projectIconUrl"
                    :color="projectDotColor"
                />
                <wa-option value="">{{ $t('peer.compose.noProject') }}</wa-option>
                <ProjectSelectOptions :projects="selectableProjects" include-worktrees />
            </wa-select>

            <wa-input
                ref="titleInputRef"
                size="small" :label="$t('peer.compose.subject')" :maxlength="PEER_MESSAGE_TITLE_MAX_CHARS"
                :placeholder="$t('peer.compose.subjectPlaceholder')"
                :value="title" :disabled="busy"
                @input="title = $event.target.value"
            ></wa-input>

            <wa-textarea
                ref="textInputRef"
                size="small" :label="$t('peer.compose.message')" rows="6"
                :placeholder="$t('peer.compose.messagePlaceholder')"
                :value="text" :disabled="busy"
                @input="text = $event.target.value"
            ></wa-textarea>

            <p class="pc-hint">
                {{ $t('peer.compose.manualHint') }}
            </p>

            <wa-callout v-if="error" variant="danger" size="small">{{ resolveUiMessage(error) }}</wa-callout>
            <wa-callout v-if="confirmingDiscard" variant="warning" size="small">
                <div class="pc-confirm-body">
                    <span>{{ $t('peer.compose.discardConfirmation') }}</span>
                    <span class="pc-confirm__actions">
                        <wa-button size="small" variant="danger" @click="discard">{{ $t('peer.compose.discard') }}</wa-button>
                        <wa-button size="small" appearance="outlined" @click="confirmingDiscard = false">{{ $t('peer.compose.keepWriting') }}</wa-button>
                    </span>
                </div>
            </wa-callout>
        </form>

        <div slot="footer" class="pc-footer">
            <wa-button :disabled="busy" @click="attemptClose">{{ $t('common.actions.cancel') }}</wa-button>
            <wa-button
                ref="sendButtonRef"
                variant="brand" type="submit"
                :disabled="busy || !activePeers.length"
                :loading="busy"
            >
                <wa-icon name="paper-plane" slot="start"></wa-icon>
                {{ $t('peer.compose.send') }}
            </wa-button>
        </div>
    </wa-dialog>
</template>

<style scoped>
.pc-form {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
}
.pc-reply {
    display: flex;
    align-items: baseline;
    gap: var(--wa-space-2xs);
    margin: 0;
    font-size: var(--wa-font-size-s);
}
.pc-reply__label { color: var(--wa-color-text-quiet); }
.pc-reply__title { font-weight: var(--wa-font-weight-semibold); }
.pc-hint {
    margin: 0;
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
}
/* Confirmation callouts: breathing room between the text and the buttons,
   and between the buttons themselves (PeersManagerDialog's recipe). */
.pc-confirm-body {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
}
.pc-confirm__actions {
    display: flex;
    gap: var(--wa-space-s);
}
.pc-footer {
    display: flex;
    justify-content: flex-end;
    gap: var(--wa-space-s);
    width: 100%;
}
</style>
