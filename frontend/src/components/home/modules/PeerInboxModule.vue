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
// actions. The history keeps its HISTORY_LIMIT newest rows, about 3 heights
// of the box on a phone (the box scrolls), then a link opens the full inbox
// dialog, with its filters and search. The title opens it too.
//
// The header's only action is the peers manager. A message row opens its review dialog;
// closing it comes back to the home (not to the inbox dialog). A pending
// request row opens the peers manager.
//
// Shown only when the peer system is configured (usePeerSystemConfigured, the
// condition of every other inbox entry point): an instance without peers
// grows no module. An empty inbox still shows, with its empty message.
//
// The peers and messages are in the store from the websocket connection: the
// module loads nothing itself (the content fetches the project filter list).
import { useId } from 'vue'
import { useI18n } from 'vue-i18n'
import { usePeerSystemConfigured } from '../../../composables/usePeerSystemConfigured'
import PeerInboxContent from '../../peer/PeerInboxContent.vue'
import HomeModuleHeader from '../HomeModuleHeader.vue'
import HomeViewAllLink from '../HomeViewAllLink.vue'
import AppTooltip from '../../ui/AppTooltip.vue'

const HISTORY_LIMIT = 15

const { t } = useI18n()
const configured = usePeerSystemConfigured()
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
</script>

<template>
    <div v-if="configured" class="peer-inbox-module">
        <HomeModuleHeader :label="t('home.modules.peerInbox.label')" :navigate="openInbox">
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
/* No frame around the inbox: each entry (a message, a pending request) is its
   own card on the home's background, with the home cards' look, as the
   projects, the shared objects or the timeline's sessions. As high as its
   content, up to the module's maximum height (30rem by default): past it, the body
   scrolls. */
.peer-inbox-module-body {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-xs);
    max-height: var(--home-module-max-height, 30rem);
    overflow-y: auto;
    /* The rows' peer, title and message at the session rows' size (PeerInboxRow). */
    --pir-text-size: var(--wa-font-size-s);
    /* The "view all" link comes after the body's gap, as one more card. */
    --home-view-all-gap: 0px;
}

/* The entries keep their own height: in a column with a maximum height, flex items
   would shrink to fit it and clip their content. Past the maximum height, the body scrolls. */
.peer-inbox-module-body :deep(.peer-inbox-content > *) {
    flex-shrink: 0;
}

/* The class prefix outweighs the rows' own `:last-of-type` border rule. */
.peer-inbox-module .peer-inbox-module-body :deep(.pir),
.peer-inbox-module .peer-inbox-module-body :deep(.pi-row) {
    padding: var(--wa-space-s);
    background-color: var(--block-card-bg);
    border: var(--wa-panel-border-width) var(--wa-panel-border-style) var(--block-card-border);
    border-radius: var(--wa-panel-border-radius);
}
.peer-inbox-module .peer-inbox-module-body :deep(.pir:hover),
.peer-inbox-module .peer-inbox-module-body :deep(.pi-row--clickable:hover) {
    background-color: var(--glass-item-hover);
}

/* The body's gap spaces the blocks: no margins of their own. */
.peer-inbox-module-body :deep(.peer-inbox-content > wa-callout) {
    margin-block: 0;
}

/* Reduced-height tags (the rows' status): WA sizes a tag from the form
   controls' height, too tall beside the rows' smaller text. */
.peer-inbox-module-body :deep(wa-tag) {
    font-size: var(--wa-font-size-xs);
    height: 1.6em;
    line-height: 1;
    padding-inline: 0.5em;
}

/* The section titles, one step smaller than the dialog's (h4: size l), and
   spaced by the body's gap (plus a step above the second one). */
.peer-inbox-module-body :deep(.pi-section-title) {
    font-size: var(--wa-font-size-m);
    margin: var(--wa-space-s) 0 0;
}
.peer-inbox-module-body :deep(.pi-section-title:first-child) {
    margin-top: 0;
}
</style>
