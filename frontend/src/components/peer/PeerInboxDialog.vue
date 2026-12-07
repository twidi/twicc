<script setup>
/**
 * PeerInboxDialog — the peer inbox: pending requests, pending inbound
 * messages, recent history. A missed toast must never lose a message — this
 * panel (plus the badge button) is the persistent surface. Every message row
 * is clickable, history included: a resolved message reopens read-only, and a
 * delivered one can be routed again from there.
 *
 * The body (filters, sections, search) is PeerInboxContent, shared with the
 * home's "Peer inbox" module. This dialog adds the title and the footer
 * actions.
 *
 * Mounted once in App.vue, opened by `twicc:open-peer-inbox` (optionally with
 * `detail.messageId` → App.vue opens the review dialog directly).
 */
import { ref, computed } from 'vue'
import { usePeersStore } from '../../stores/peers'
import { useDeferredBody } from '../../composables/useDeferredBody'
import PeerInboxContent from './PeerInboxContent.vue'
import PeerHelpLink from './PeerHelpLink.vue'

const props = defineProps({ open: Boolean })
const emit = defineEmits(['close', 'review'])

const peersStore = usePeersStore()
const dialogRef = ref(null)
const contentRef = ref(null)
// The filters and message lists are built at the first idle period or when `open` goes true,
// whichever comes first (useDeferredBody), then stay mounted. They send no request while the
// dialog is closed (PeerInboxContent's `active`).
const { bodyMounted } = useDeferredBody(() => props.open)

function openManager() {
    emit('close')
    window.dispatchEvent(new CustomEvent('twicc:open-peers-manager'))
}

const hasActivePeer = computed(() => peersStore.peers.some(p => p.state === 'active'))

function composeNew() {
    // Replaced, not dismissed: neutralize wa-dialog's focus restoration, which
    // would land after the composer focused its first field and steal it
    // (same internal as CommandPalette.vue).
    if (dialogRef.value) dialogRef.value.originalTrigger = null
    emit('close')
    window.dispatchEvent(new CustomEvent('twicc:open-peer-compose', {
        // The peer filter, when set, is the obvious default recipient.
        detail: { peerId: contentRef.value?.selectedPeerId || null, returnTo: 'inbox' },
    }))
}

function review(messageId) {
    emit('review', messageId)
}

function onHide(event) {
    if (event.target !== dialogRef.value) return
    emit('close')
}
</script>

<template>
    <wa-dialog
        ref="dialogRef" :open="open" :label="$t('peer.inbox.title')"
        style="--width: min(680px, calc(100vw - 2rem))"
        @wa-hide="onHide"
    >
        <div slot="label" class="peer-dialog-title">
            <span>{{ $t('peer.inbox.title') }}</span>
            <PeerHelpLink />
        </div>

        <PeerInboxContent
            v-if="bodyMounted" ref="contentRef" :active="open"
            @review="review" @open-manager="openManager"
        />

        <div slot="footer" class="pi-footer">
            <wa-button v-if="hasActivePeer" appearance="outlined" @click="composeNew">
                <wa-icon name="paper-plane" slot="start"></wa-icon>
                {{ $t('peer.inbox.newMessage') }}
            </wa-button>
            <wa-button appearance="outlined" @click="openManager">
                <wa-icon name="user-group" slot="start"></wa-icon>
                {{ $t('peer.inbox.manage') }}
            </wa-button>
            <wa-button @click="emit('close')">{{ $t('common.actions.close') }}</wa-button>
        </div>
    </wa-dialog>
</template>

<style scoped>
.peer-dialog-title {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: var(--wa-space-3xs);
}

.pi-footer {
    display: flex;
    justify-content: flex-end;
    gap: var(--wa-space-s);
    width: 100%;
}
</style>
