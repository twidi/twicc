<script setup>
// ProjectlessHomeSection.vue - The home block of the projectless sessions: one card,
// above the workspaces, once the projectless project holds a session. No block
// title: the card itself reads "Projectless sessions" (ProjectBadge group).
// The projectless project is never listable (see utils/projectLists.js), so it is
// read on its own, not through the project list.
import { computed } from 'vue'
import { useDataStore } from '../../stores/data'
import ProjectCard from './ProjectCard.vue'

const store = useDataStore()

const emit = defineEmits(['select'])

const projectlessProject = computed(() => {
    const project = store.projectlessProject
    return project && project.sessions_count > 0 ? project : null
})
</script>

<template>
    <!-- No menu and no directory on this card (see ProjectCard). The home's
         content gap spaces it from the workspaces block. -->
    <div v-if="projectlessProject">
        <ProjectCard :project="projectlessProject" @select="emit('select', $event)" />
    </div>
</template>
