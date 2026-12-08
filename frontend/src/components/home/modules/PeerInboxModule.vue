<script setup>
// Home module: the peer inbox, through the dialog's own body
// (PeerInboxContent): its pending requests, the messages awaiting review and
// the history. A change to the inbox reaches both places. No filters here, and
// a section alone shows no title: the titles only tell the sections apart,
// one step smaller than in the dialog. The rows drop their routing lines
// ("In reply to…", "Sent from session…", "in <project>"): the peer, the
// status, the title and the message's start are enough here.
//
// The pending requests and the messages awaiting review all show: they are the
// actions. The history keeps its HISTORY_LIMIT newest rows (a row is tall: it
// carries the text's start), then a link opens the full inbox dialog, with its
// filters and search.
//
// The header's actions are the dialog's footer ones: a new message (with an
// active peer, no recipient preset) and the peers manager. A message row opens its review dialog;
// closing it comes back to the home (not to the inbox dialog). A pending
// request row opens the peers manager.
//
// Shown only when the peer system is configured (usePeerSystemConfigured, the
// condition of every other inbox entry point): an instance without peers
// grows no module. An empty inbox still shows, with its empty message.
//
// The peers and messages are in the store from the websocket connection: the
// module loads nothing itself (the content fetches the project filter list).
import { computed, useId } from 'vue'
import { useI18n } from 'vue-i18n'
import { usePeersStore } from '../../../stores/peers'
import { usePeerSystemConfigured } from '../../../composables/usePeerSystemConfigured'
import PeerInboxContent from '../../peer/PeerInboxContent.vue'
import HomeModuleHeader from '../HomeModuleHeader.vue'
import HomeViewAllLink from '../HomeViewAllLink.vue'
import AppTooltip from '../../ui/AppTooltip.vue'

const HISTORY_LIMIT = 5

const { t } = useI18n()
const peersStore = usePeersStore()
const configured = usePeerSystemConfigured()
const hasActivePeer = computed(() => peersStore.peers.some(p => p.state === 'active'))
const composeButtonId = useId()
const managerButtonId = useId()

function review(messageId) {
    // No inbox chain: closing the review comes back here.
    window.dispatchEvent(new CustomEvent('twicc:open-peer-inbox', { detail: { messageId } }))
}

function openInbox() {
    window.dispatchEvent(new CustomEvent('twicc:open-peer-inbox'))
}

function openManager() {
    window.dispatchEvent(new CustomEvent('twicc:open-peers-manager'))
}

function composeNew() {
    // No recipient preset (no peer filter here), no return dialog: closing the
    // composer comes back here.
    window.dispatchEvent(new CustomEvent('twicc:open-peer-compose'))
}
</script>

<template>
    <div v-if="configured" class="peer-inbox-module">
        <HomeModuleHeader :label="t('home.modules.peerInbox.label')">
            <template v-if="hasActivePeer">
                <wa-button :id="composeButtonId" variant="neutral" appearance="plain" size="small" @click="composeNew">
                    <wa-icon name="paper-plane" :label="t('peer.inbox.newMessage')"></wa-icon>
                </wa-button>
                <AppTooltip :for="composeButtonId">{{ t('peer.inbox.newMessage') }}</AppTooltip>
            </template>
            <wa-button :id="managerButtonId" variant="neutral" appearance="plain" size="small" @click="openManager">
                <wa-icon name="user-group" :label="t('peer.inbox.manage')"></wa-icon>
            </wa-button>
            <AppTooltip :for="managerButtonId">{{ t('peer.inbox.manage') }}</AppTooltip>
        </HomeModuleHeader>
        <div class="peer-inbox-module-body">
            <PeerInboxContent
                active :filters="false" :solo-title="false" :routes="false" :history-limit="HISTORY_LIMIT"
                @review="review" @open-manager="openManager"
            >
                <template #history-more>
                    <HomeViewAllLink :navigate="openInbox">{{ t('home.modules.peerInbox.viewAll') }}</HomeViewAllLink>
                </template>
            </PeerInboxContent>
        </div>
    </div>
</template>

<style scoped>
/* The home cards' look. As high as its content, up to the box of the list
   modules (600px): past it, the body scrolls. */
.peer-inbox-module-body {
    max-height: 600px;
    overflow-y: auto;
    padding: var(--wa-space-s);
    background-color: var(--block-card-bg);
    border: var(--wa-panel-border-width) var(--wa-panel-border-style) var(--block-card-border);
    border-radius: var(--wa-panel-border-radius);
    /* The rows' peer, title and message at the session rows' size (PeerInboxRow). */
    --pir-text-size: var(--wa-font-size-s);
}

/* The content's last block keeps no margin under it: the card's padding is the gap. */
.peer-inbox-module-body :deep(.peer-inbox-content > :last-child) {
    margin-bottom: 0;
}

/* Reduced-height tags (the rows' status): WA sizes a tag from the form
   controls' height, too tall beside the rows' smaller text. */
.peer-inbox-module-body :deep(wa-tag) {
    font-size: var(--wa-font-size-xs);
    height: 1.6em;
    line-height: 1;
    padding-inline: 0.5em;
}

/* The section titles, one step smaller than the dialog's (h4: size l). */
.peer-inbox-module-body :deep(.pi-section-title) {
    font-size: var(--wa-font-size-m);
}
</style>
