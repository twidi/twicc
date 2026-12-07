<script setup>
// HomeModuleHeader.vue - Section header of a home module whose component has
// none of its own. Same look as the workspaces and projects list headers.
// With `to`, the label and an arrow after it are one link to the full page of
// the module (the Timeline or Stats tab of "All projects"), with the look of
// the plain label. A plain click runs `navigate` when given (a navigation the
// router cannot express, e.g. a scope's Timeline whatever its remembered tab),
// else pushes `to`; a modified or middle click keeps the browser's behavior
// (a new tab on the link's href).
import { computed } from 'vue'
import { useRouter } from 'vue-router'

const props = defineProps({
    label: { type: String, required: true },
    /** The route the label leads to, or null for a plain label. */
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
    <div class="home-module-header">
        <a v-if="href" :href="href" class="home-module-header-label home-module-header-link" @click="onClick">
            {{ label }}<wa-icon name="arrow-right" class="home-module-header-arrow" aria-hidden="true"></wa-icon>
        </a>
        <span v-else class="home-module-header-label">{{ label }}</span>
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

/* The link looks like the plain label: no color change, no underline. */
.home-module-header-link {
    display: inline-flex;
    align-items: center;
    gap: 0.4em;
    text-decoration: none;
    border-radius: var(--wa-border-radius-s);
}
.home-module-header-link:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
}

.home-module-header-arrow {
    font-size: 0.9em;
}

/* Always at the right, also on a line of its own when the header wraps (a narrow module). */
.home-module-header-actions {
    margin-inline-start: auto;
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
}
</style>
