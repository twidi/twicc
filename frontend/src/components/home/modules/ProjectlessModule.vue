<script setup>
// Home module: the projectless sessions, as one compact tile (shown once a
// projectless session exists). No module title: the tile itself reads
// "Projectless sessions" (ProjectBadge group). The projectless project is
// never listable (see utils/projectLists.js), so it is read on its own.
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { useDataStore } from '../../../stores/data'
import HomeProjectTile from '../HomeProjectTile.vue'

const router = useRouter()
const store = useDataStore()

const projectlessProject = computed(() => {
    const project = store.projectlessProject
    return project && project.sessions_count > 0 ? project : null
})

function handleSelect(project) {
    router.push({ name: 'project', params: { projectId: project.id } })
}
</script>

<template>
    <HomeProjectTile v-if="projectlessProject" :project-id="projectlessProject.id" @select="handleSelect" />
</template>
