<script setup>
// ShareDialogsHost.vue - The app's one mount of the share dialogs (App.vue), so
// they open from any page: the session menu of the sidebar and of the home's
// session lists, the command palette, the artifact entry points.
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { getSessionGrantsForBookmark } from '../../artifact-broker/host'
import { useDataStore } from '../../stores/data'
import { useHelpStore } from '../../stores/help'
import { useSettingsStore } from '../../stores/settings'
import { useSharesStore } from '../../stores/shares'
import ShareDialog from './ShareDialog.vue'
import ShareTargetDialog from './ShareTargetDialog.vue'

const store = useDataStore()
const sharesStore = useSharesStore()
const helpStore = useHelpStore()
const settingsStore = useSettingsStore()

// Share entry points driven by the twicc:open-share-dialog window event — the
// session menu (sidebar and home lists), the "Share Session…" command, and every artifact entry
// point (browser-view header, bookmark-list row, FilePane bookmark button). The
// session header and the bookmark-edit dialog own their own instances for their
// currently-open target; everything else routes here so there's one mount for the
// whole app (any page), not one per row. Detail shape: { sessionId } for a session, or
// { bookmarkId, allowedHosts, title } for an artifact.
//
// The target's existing links decide which surface opens: none yet → the create
// ShareDialog directly; at least one (any status) → ShareTargetDialog, the
// per-target manager (list + a "Create new share" button). Both read the same
// target refs below.
const shareDialogOpen = ref(false)
const shareTargetOpen = ref(false)
const shareDialogKind = ref('session')
const shareDialogSessionId = ref(null)
const shareDialogBookmarkId = ref(null)
const shareDialogAllowedHosts = ref({})
const shareDialogSessionGrants = ref({})
const shareDialogTitle = ref('')
function openShareDialog(e) {
    const d = e?.detail || {}
    let hasShares = false
    if (d.bookmarkId != null) {
        shareDialogKind.value = 'artifact'
        shareDialogBookmarkId.value = d.bookmarkId
        shareDialogAllowedHosts.value = d.allowedHosts || {}
        // Session-only broker grants of the (currently/last) open artifact,
        // resolved from the broker host registry — the create dialog offers to
        // promote them so viewers aren't left with an empty allowlist.
        shareDialogSessionGrants.value = getSessionGrantsForBookmark(d.bookmarkId)
        shareDialogTitle.value = d.title || ''
        hasShares = sharesStore.forBookmark(d.bookmarkId).length > 0
    } else if (d.sessionId) {
        shareDialogKind.value = 'session'
        shareDialogSessionId.value = d.sessionId
        shareDialogSessionGrants.value = {}
        shareDialogTitle.value = store.getSession(d.sessionId)?.title || d.title || ''
        hasShares = sharesStore.forSession(d.sessionId).length > 0
    } else {
        return
    }
    if (hasShares) shareTargetOpen.value = true
    else shareDialogOpen.value = true
    // First time someone reaches sharing, surface the help page on top of the
    // dialog that just opened (with the dismiss switch). Every share button
    // funnels through here, so this is the single trigger. maybeAutoShow no-ops
    // once seen or if another help is already open.
    helpStore.maybeAutoShow('sharing', {
        platform: settingsStore._isTouchDevice ? 'mobile' : 'desktop',
        os: settingsStore.os,
        enabledProviders: settingsStore.enabledProviders,
    })
}

onMounted(() => window.addEventListener('twicc:open-share-dialog', openShareDialog))
onBeforeUnmount(() => window.removeEventListener('twicc:open-share-dialog', openShareDialog))
</script>

<template>
    <!-- Global share surfaces (session menus + command palette + artifact entry
         points), driven by the twicc:open-share-dialog event. The create
         ShareDialog opens for a target with no links yet; ShareTargetDialog (the
         per-target manager) opens when the target already has links. -->
    <ShareDialog v-if="shareDialogKind === 'session' && shareDialogSessionId"
                 :open="shareDialogOpen" kind="session"
                 :session-id="shareDialogSessionId" :default-title="shareDialogTitle"
                 @close="shareDialogOpen = false" />
    <ShareDialog v-if="shareDialogKind === 'artifact' && shareDialogBookmarkId != null"
                 :open="shareDialogOpen" kind="artifact"
                 :bookmark-id="shareDialogBookmarkId" :allowed-hosts="shareDialogAllowedHosts"
                 :session-grants="shareDialogSessionGrants"
                 :default-title="shareDialogTitle" @close="shareDialogOpen = false" />
    <ShareTargetDialog v-if="shareDialogKind === 'artifact' ? shareDialogBookmarkId != null : !!shareDialogSessionId"
                       :open="shareTargetOpen" :kind="shareDialogKind"
                       :session-id="shareDialogSessionId" :bookmark-id="shareDialogBookmarkId"
                       :allowed-hosts="shareDialogAllowedHosts" :session-grants="shareDialogSessionGrants"
                       :default-title="shareDialogTitle"
                       @close="shareTargetOpen = false" />
</template>
