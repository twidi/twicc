<script setup>
// Home module: the workspaces as compact tiles, with the "manage" and "new
// workspace" buttons. Archived workspaces are left out unless the app-wide
// "show archived workspaces" setting is on (its switch shows in the header
// when one exists). Each tile's menu
// manages or archives its workspace. The workspace dialogs
// belong to the home page: the module asks for them with the window events the
// command palette also uses.
import { computed, useId } from 'vue'
import { useRouter } from 'vue-router'
import { useSettingsStore } from '../../../stores/settings'
import { useWorkspacesStore } from '../../../stores/workspaces'
import HomeModuleHeader from '../HomeModuleHeader.vue'
import HomeWorkspaceTile from '../HomeWorkspaceTile.vue'
import HelpIconButton from '../../help/HelpIconButton.vue'
import AppTooltip from '../../ui/AppTooltip.vue'

const router = useRouter()
const workspacesStore = useWorkspacesStore()
const settingsStore = useSettingsStore()
const idPrefix = `home-workspaces-${useId()}`

const showArchived = computed(() => settingsStore.isShowArchivedWorkspaces)
const workspaces = computed(() => workspacesStore.getAllWorkspaces.filter(workspace => showArchived.value || !workspace.archived))

function handleSelect(workspace) {
    router.push({ name: 'projects-all', query: { workspace: workspace.id } })
}

function handleMenuSelect(event, workspace) {
    const value = event.detail?.item?.value
    if (value === 'manage') {
        window.dispatchEvent(new CustomEvent('twicc:open-edit-workspace-dialog', { detail: { workspaceId: workspace.id } }))
    } else if (value === 'archive') {
        workspacesStore.updateWorkspace(workspace.id, { archived: true })
    } else if (value === 'unarchive') {
        workspacesStore.updateWorkspace(workspace.id, { archived: false })
    }
}

function openManage() {
    window.dispatchEvent(new CustomEvent('twicc:open-manage-workspaces-dialog'))
}

function openCreate() {
    window.dispatchEvent(new CustomEvent('twicc:open-new-workspace-dialog'))
}
</script>

<template>
    <div class="workspaces-module">
        <HomeModuleHeader :label="$t('common.entities.workspaces')">
            <template v-if="workspacesStore.hasArchivedWorkspaces" #after-label="{ compact }">
                <wa-switch
                    size="small"
                    class="home-show-archived"
                    :title="compact ? $t('common.filters.showArchived') : null"
                    :checked="showArchived"
                    @change="(event) => settingsStore.setShowArchivedWorkspaces(event.target.checked)"
                >
                    <span :class="{ 'wa-visually-hidden-force': compact }">{{ $t('common.filters.showArchived') }}</span>
                </wa-switch>
            </template>
            <HelpIconButton help-key="workspaces" :label="$t('help.workspaces')" />
            <wa-button :id="`${idPrefix}-manage`" variant="neutral" appearance="plain" size="small" @click="openManage">
                <wa-icon name="gear" :label="$t('workspace.actions.manage')"></wa-icon>
            </wa-button>
            <AppTooltip :for="`${idPrefix}-manage`">{{ $t('workspace.actions.manage') }}</AppTooltip>
            <wa-button :id="`${idPrefix}-create`" variant="neutral" appearance="plain" size="small" @click="openCreate">
                <wa-icon name="plus" :label="$t('workspace.actions.create')"></wa-icon>
            </wa-button>
            <AppTooltip :for="`${idPrefix}-create`">{{ $t('workspace.actions.create') }}</AppTooltip>
        </HomeModuleHeader>

        <div v-if="workspaces.length" class="workspaces-module-body">
            <div class="home-tile-grid">
                <HomeWorkspaceTile v-for="workspace in workspaces" :key="workspace.id" :workspace="workspace" @select="handleSelect" @menu-select="handleMenuSelect" />
            </div>
        </div>
        <wa-callout v-else variant="brand" size="small">
            <wa-icon slot="icon" name="lightbulb"></wa-icon>
            <i18n-t keypath="workspace.list.intro" scope="global">
                <template #createIcon><wa-icon name="plus" auto-width></wa-icon></template>
            </i18n-t>
        </wa-callout>
    </div>
</template>

<style scoped>
/* The header's text is bold and quiet: the switch keeps the normal look. */
.home-show-archived {
    font-weight: normal;
    color: var(--wa-color-text-normal);
}

.home-tile-grid {
    --home-tile-gap: var(--wa-space-s);
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 13rem), 1fr));
    gap: var(--home-tile-gap);
}

/* As the projects module: the tiles are as high as their rows, up to the module's maximum height (30rem by
   default). Past it, they scroll under the header. The padding, taken back by the margin, keeps the tiles' focus
   ring, shadow and hover lift out of the scroll clip. Never a horizontal scroll. */
.workspaces-module-body {
    --workspaces-module-bleed: var(--wa-space-xs);
    --workspaces-module-bleed-top: var(--wa-space-2xs);
    max-height: var(--home-module-max-height, 30rem);
    overflow-x: hidden;
    overflow-y: auto;
    padding: var(--workspaces-module-bleed);
    padding-top: var(--workspaces-module-bleed-top);
    margin: calc(-1 * var(--workspaces-module-bleed));
    margin-top: calc(-1 * var(--workspaces-module-bleed-top));
}

/* Same sizes as the named project tiles (ProjectsModule): two per row at least from 20rem
   (320px: a phone), more as soon as 13rem tiles fit; narrower, one per row. Both modules
   then show their tiles the same way, side by side or one above the other. */
.workspaces-module {
    container: workspaces-module / inline-size;
}

@container workspaces-module (width >= 20rem) {
    .home-tile-grid {
        grid-template-columns: repeat(auto-fill, minmax(min(calc((100% - var(--home-tile-gap)) / 2), 13rem), 1fr));
    }
}
</style>
