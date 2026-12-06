<script setup>
// HomeModuleHeader.vue - Section header of a home module whose component has
// none of its own. Same look as the workspaces and projects list headers.
defineProps({
    label: { type: String, required: true },
})
</script>

<template>
    <div class="home-module-header">
        <span class="home-module-header-label">{{ label }}</span>
        <div class="home-module-header-actions"><slot /></div>
    </div>
</template>

<style scoped>
.home-module-header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    column-gap: var(--wa-space-m);
    margin-bottom: var(--wa-space-xs);
    font-size: var(--wa-font-size-s);
    font-weight: 600;
    color: var(--wa-color-text-quiet);
    padding: var(--wa-space-xs) 0;
}

.home-module-header-label {
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--wa-color-text-normal);
}

.home-module-header-actions {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
}
</style>
