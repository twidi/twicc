<script setup>
// Home module: the public links, through the "Shared links" dialog's own body
// (ShareLinksContent): grouped by the object they share, each group with its
// kind, title, project and links (copy, edit, revoke, delete). A change to the
// list reaches both places.
//
// The newest GROUP_LIMIT objects show (a group holds all its links), about 3
// heights of the box on a phone (the box scrolls), then a link opens the full
// dialog. The title opens it too.
//
// Shown only when a share host is configured (the command palette's condition
// for this screen) and at least one link exists: links are created from a
// session or an artifact, the module has nothing to start from.
//
// The links are in the store from the websocket connection: the module loads
// nothing.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useSettingsStore } from '../../../stores/settings'
import { useSharesStore } from '../../../stores/shares'
import ShareLinksContent from '../../share/ShareLinksContent.vue'
import HomeModuleHeader from '../HomeModuleHeader.vue'
import HomeViewAllLink from '../HomeViewAllLink.vue'

const GROUP_LIMIT = 20

const { t } = useI18n()
const settingsStore = useSettingsStore()
const sharesStore = useSharesStore()
const visible = computed(() => !!settingsStore.getUsableShareBaseUrl && sharesStore.list.length > 0)

function openAll() {
    window.dispatchEvent(new CustomEvent('twicc:open-share-manager'))
}
</script>

<template>
    <div v-if="visible" class="shares-module">
        <HomeModuleHeader :label="t('home.modules.shares.label')" :navigate="openAll" />
        <div class="shares-module-body">
            <ShareLinksContent :group-limit="GROUP_LIMIT" actions-menu>
                <template #more>
                    <HomeViewAllLink :navigate="openAll">{{ t('home.modules.shares.viewAll') }}</HomeViewAllLink>
                </template>
            </ShareLinksContent>
        </div>
    </div>
</template>

<style scoped>
/* No frame around the list: each shared object's card sits on the home's
   background, with the home cards' look. As high as its content, up to the
   module's maximum height (30rem by default): past it, the body scrolls. */
.shares-module-body {
    max-height: var(--home-module-max-height, 30rem);
    overflow-y: auto;
    /* The "view all" link at the gap between the cards (ShareLinksContent). */
    --home-view-all-gap: var(--wa-space-xs);
}
.shares-module-body :deep(.sm-group) {
    background-color: var(--block-card-bg);
    border: var(--wa-panel-border-width) var(--wa-panel-border-style) var(--block-card-border);
    border-radius: var(--wa-panel-border-radius);
}
</style>
