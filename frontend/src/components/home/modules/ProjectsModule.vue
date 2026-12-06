<script setup>
// Home module: the project cards. The create dialog belongs to the home page:
// the module asks for it with the window event the command palette also uses.
import { useRouter } from 'vue-router'
import ProjectList from '../../project/ProjectList.vue'

const router = useRouter()

function handleSelect(project) {
    router.push({ name: 'project', params: { projectId: project.id } })
}

function handleCreate() {
    window.dispatchEvent(new CustomEvent('twicc:open-new-project-dialog'))
}
</script>

<template>
    <ProjectList @select="handleSelect" @create="handleCreate" />
</template>
