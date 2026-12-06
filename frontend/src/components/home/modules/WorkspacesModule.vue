<script setup>
// Home module: the workspace cards. The workspace dialogs belong to the home
// page: the module asks for them with the window events the command palette
// also uses.
import { useRouter } from 'vue-router'
import { useWorkspacesStore } from '../../../stores/workspaces'
import WorkspaceList from '../../workspace/WorkspaceList.vue'

const router = useRouter()
const workspacesStore = useWorkspacesStore()

function handleSelect(workspace) {
    router.push({ name: 'projects-all', query: { workspace: workspace.id } })
}

function handleMenuSelect(event, workspace) {
    const item = event.detail?.item
    if (!item) return
    if (item.value === 'manage') {
        window.dispatchEvent(new CustomEvent('twicc:open-edit-workspace-dialog', { detail: { workspaceId: workspace.id } }))
    } else if (item.value === 'archive') {
        workspacesStore.updateWorkspace(workspace.id, { archived: true })
    } else if (item.value === 'unarchive') {
        workspacesStore.updateWorkspace(workspace.id, { archived: false })
    } else if (item.value === 'delete') {
        workspacesStore.deleteWorkspace(workspace.id)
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
    <WorkspaceList
        @select="handleSelect"
        @menu-select="handleMenuSelect"
        @manage="openManage"
        @create="openCreate"
    />
</template>
