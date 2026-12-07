<script setup>
// HomeViewAllLink.vue - The "view all" link at the end of a home module's
// shortened list (the timeline, the projectless sessions): it leads to the
// full page. A plain click runs `navigate` when given (a navigation the router
// cannot express), else pushes `to`; a modified or middle click keeps the
// browser's behavior (a new tab on the link's href).
import { computed } from 'vue'
import { useRouter } from 'vue-router'

const props = defineProps({
    to: { type: [Object, String], required: true },
    /** Run on a plain click instead of pushing `to`. */
    navigate: { type: Function, default: null },
})

const router = useRouter()
const href = computed(() => router.resolve(props.to).href)

function onClick(event) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    if (props.navigate) props.navigate()
    else router.push(props.to)
}
</script>

<template>
    <a :href="href" class="home-view-all" @click="onClick">
        <slot />
        <wa-icon name="arrow-right" aria-hidden="true"></wa-icon>
    </a>
</template>

<style scoped>
.home-view-all {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    width: fit-content;
    margin: var(--wa-space-m) auto var(--wa-space-s);
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-link);
    text-decoration: none;
    border-radius: var(--wa-border-radius-s);
}
.home-view-all:hover {
    text-decoration: underline;
}
.home-view-all:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
}
</style>
