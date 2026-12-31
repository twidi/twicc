<script setup>
// A share with a simplified ceiling has no group to open.
defineProps({ count: { type: Number, required: true } })
</script>

<template>
    <div class="group-toggle tool-count">
        <span>{{ $t('session.tools.count', { count }, count) }}</span>
    </div>
</template>

<style scoped>
.tool-count {
    display: flex;
    align-items: center;
    gap: var(--wa-space-m);
    margin-block: var(--wa-space-s);
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-xs);
}
.tool-count::before, .tool-count::after {
    content: '';
    flex: 1;
    border-top: var(--wa-border-width-s) solid var(--wa-color-surface-border);
}
.tool-count span {
    padding: 0.05em 0.7em;
    border: 1px solid var(--wa-color-surface-border);
    border-radius: 999px;
    background: var(--field-bg, var(--wa-color-surface-default));
}
</style>
