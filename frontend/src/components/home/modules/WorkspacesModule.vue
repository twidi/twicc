<script setup>
// Home module: the workspaces as compact tiles, with the "manage" and "new
// workspace" buttons. Archived workspaces are left out. Each tile's menu
// manages or archives its workspace. The workspace dialogs
// belong to the home page: the module asks for them with the window events the
// command palette also uses.
import { computed, useId } from 'vue'
import { useRouter } from 'vue-router'
import { useWorkspacesStore } from '../../../stores/workspaces'
import HomeModuleHeader from '../HomeModuleHeader.vue'
import HomeWorkspaceTile from '../HomeWorkspaceTile.vue'
import HelpIconButton from '../../help/HelpIconButton.vue'
import AppTooltip from '../../ui/AppTooltip.vue'

const router = useRouter()
const workspacesStore = useWorkspacesStore()
const idPrefix = `home-workspaces-${useId()}`

const workspaces = computed(() => workspacesStore.getAllWorkspaces.filter(workspace => !workspace.archived))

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
    <div>
        <HomeModuleHeader :label="$t('common.entities.workspaces')">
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

        <div v-if="workspaces.length" class="home-tile-grid">
            <HomeWorkspaceTile v-for="workspace in workspaces" :key="workspace.id" :workspace="workspace" @select="handleSelect" @menu-select="handleMenuSelect" />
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
.home-tile-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 13rem), 1fr));
    gap: var(--wa-space-s);
}
</style>
