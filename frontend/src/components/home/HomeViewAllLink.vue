<script setup>
// HomeViewAllLink.vue - The "view all" link at the end of a home module's
// shortened list (the timeline, the projectless sessions, the peer inbox): it
// leads to the full view. A plain click runs `navigate` when given (a
// navigation the router cannot express), else pushes `to`; a modified or
// middle click keeps the browser's behavior (a new tab on the link's href).
// Without `to` (a full view with no URL, as the peer inbox dialog), it is a
// button that runs `navigate`, with the same look.
// The gap above it is `--home-view-all-gap` (default: size m): a module whose
// list ends with cards on the home's background sets the gap between its cards.
import { computed } from 'vue'
import { useRouter } from 'vue-router'

const props = defineProps({
    /** The full view's route. Null: no URL, `navigate` alone opens it. */
    to: { type: [Object, String], default: null },
    /** Run on a plain click instead of pushing `to`. */
    navigate: { type: Function, default: null },
})

const router = useRouter()
const href = computed(() => (props.to ? router.resolve(props.to).href : null))

function onClick(event) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    if (props.navigate) props.navigate()
    else router.push(props.to)
}
</script>

<template>
    <a v-if="href" :href="href" class="home-view-all" @click="onClick">
        <slot />
        <wa-icon name="arrow-right" aria-hidden="true"></wa-icon>
    </a>
    <button v-else type="button" class="home-view-all home-view-all--button" @click="navigate?.()">
        <slot />
        <wa-icon name="arrow-right" aria-hidden="true"></wa-icon>
    </button>
</template>

<style scoped>
.home-view-all {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    width: fit-content;
    margin: var(--home-view-all-gap, var(--wa-space-m)) auto var(--wa-space-s);
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-link);
    text-decoration: none;
    border-radius: var(--wa-border-radius-s);
}
/* The button form looks as the link. */
.home-view-all--button {
    padding: 0;
    border: none;
    background: none;
    font-family: inherit;
    line-height: inherit;
    cursor: pointer;
}
.home-view-all:hover {
    text-decoration: underline;
}
.home-view-all:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
}
</style>
