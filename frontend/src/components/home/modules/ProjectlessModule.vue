<script setup>
// Home module: the projectless sessions block (shown once a projectless session exists).
import { useRouter } from 'vue-router'
import ProjectlessHomeSection from '../../project/ProjectlessHomeSection.vue'

const router = useRouter()

function handleSelect(project) {
    router.push({ name: 'project', params: { projectId: project.id } })
}
</script>

<template>
    <ProjectlessHomeSection @select="handleSelect" />
</template>
