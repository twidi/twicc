<script setup>
// HomeModuleHeader.vue - Section header of a home module whose component has
// none of its own. Same look as the workspaces and projects list headers.
// The `after-label` slot sits right after the label (a "show archived"
// switch), the default slot holds the actions, at the right. The header then
// keeps one line whatever the module's width: a second line would widen the
// gap to the content. When the label, the slot's full width and the actions
// do not fit, the slot gets `compact` (a switch then hides its text, kept as
// its tooltip and accessible name). As the actions, the slot is one line of
// text high: a taller switch overflows it, the gap stays the same.
//
// With `to`, the label and an arrow after it are one link to the full page of
// the module (the Timeline or Stats tab of "All projects"), with the look of
// the plain label. A plain click runs `navigate` when given (a navigation the
// router cannot express, e.g. a scope's Timeline whatever its remembered tab),
// else pushes `to`; a modified or middle click keeps the browser's behavior
// (a new tab on the link's href). With `navigate` alone (a full view with no
// URL, as the peer inbox dialog), the label and its arrow are a button that
// runs it, with the same look.
//
// The gap to the module's content is measured from the bottom of the title's
// capitals: the action buttons overflow the title's line. With `controls` (the
// actions hold a control, e.g. the statistics' period switch), the gap is
// measured from the header's box instead: the control keeps its full height.
import { computed, ref, useSlots } from 'vue'
import { useRouter } from 'vue-router'
import { useResizeObserver } from '@vueuse/core'

const props = defineProps({
    label: { type: String, required: true },
    /** The route the label leads to, or null for a plain label. */
    to: { type: [Object, String], default: null },
    /** Run on a plain click instead of pushing `to`. */
    navigate: { type: Function, default: null },
    /** The actions hold a control (a switch): the gap is measured from the header's box. */
    controls: { type: Boolean, default: false },
    /** A tooltip on the label only (not on the actions, which have their own). */
    labelTitle: { type: String, default: null },
})

const router = useRouter()
const href = computed(() => (props.to ? router.resolve(props.to).href : null))

const slots = useSlots()
const headerRef = ref(null)
const startRef = ref(null)
const afterRef = ref(null)
const actionsRef = ref(null)
const compact = ref(false)
// The slot's width with its full content, measured while it is not compact
// (compact, it is narrower: comparing that width would switch back and forth).
let afterFullWidth = 0

function updateCompact() {
    const header = headerRef.value
    const after = afterRef.value
    if (!header || !after) return
    if (!compact.value) afterFullWidth = after.offsetWidth
    const gap = parseFloat(getComputedStyle(header).columnGap) || 0
    const labelWidth = startRef.value?.firstElementChild?.offsetWidth ?? 0
    const needed = labelWidth + gap + afterFullWidth + gap + (actionsRef.value?.offsetWidth ?? 0)
    compact.value = needed > header.clientWidth
}

useResizeObserver([headerRef, afterRef, actionsRef], updateCompact)

function onClick(event) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    if (props.navigate) props.navigate()
    else router.push(props.to)
}
</script>

<template>
    <div
        ref="headerRef"
        class="home-module-header"
        :class="{ 'home-module-header--controls': controls, 'home-module-header--after': slots['after-label'] }"
    >
        <span ref="startRef" class="home-module-header-start">
            <a v-if="href" :href="href" class="home-module-header-label home-module-header-link" :title="labelTitle || undefined" @click="onClick">
                <span class="home-module-header-text">{{ label }}</span><wa-icon name="arrow-right" class="home-module-header-arrow" aria-hidden="true"></wa-icon>
            </a>
            <button v-else-if="navigate" type="button" class="home-module-header-label home-module-header-link home-module-header-link--button" :title="labelTitle || undefined" @click="navigate()">
                <span class="home-module-header-text">{{ label }}</span><wa-icon name="arrow-right" class="home-module-header-arrow" aria-hidden="true"></wa-icon>
            </button>
            <span v-else class="home-module-header-label" :title="labelTitle || undefined"><span class="home-module-header-text">{{ label }}</span></span>
            <span v-if="slots['after-label']" ref="afterRef" class="home-module-header-after"><slot name="after-label" :compact="compact" /></span>
        </span>
        <div ref="actionsRef" class="home-module-header-actions"><slot /></div>
    </div>
</template>

<style scoped>
.home-module-header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    column-gap: var(--wa-space-m);
    /* Room for the actions' overflow (below) when they wrap to a line of their own. */
    row-gap: var(--wa-space-2xs);
    /* One line of text high (the actions are too, below): the title's capitals sit in its middle. */
    min-height: 1lh;
    /* The gap between the title and the module's content, measured from the bottom of the title's
       capitals (an uppercase title: nothing goes below them): the gap between the tiles and between the
       statistics cards. The capitals end (1lh - 1cap) / 2 above the header's bottom. */
    margin-bottom: calc(var(--wa-space-s) - (1lh - 1cap) / 2);
    font-size: var(--wa-font-size-s);
    font-weight: 600;
    color: var(--wa-color-text-quiet);
    padding-block-start: var(--wa-space-xs);
}

.home-module-header-start {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    column-gap: var(--wa-space-m);
    row-gap: var(--wa-space-2xs);
    flex: 1 1 auto;
    min-width: 0;
}

/* With an after-label slot, one line whatever the width (see the script): the slot turns compact
   rather than wrap. */
.home-module-header--after {
    flex-wrap: nowrap;
}

/* One line of text high, as the actions (below): a switch overflows it, above and below. */
.home-module-header-after {
    display: flex;
    align-items: center;
    height: 1lh;
}

.home-module-header-label {
    display: inline-flex;
    align-items: center;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--wa-color-text-normal);
}

/* The title's text, trimmed to its capitals (cap height to baseline): it is centred on them, and the
   gap to the content (above) is measured from them. */
.home-module-header-text {
    display: block;
    text-box: trim-both cap alphabetic;
}

/* The link looks like the plain label: no color change, no underline. */
.home-module-header-link {
    display: inline-flex;
    align-items: center;
    gap: 0.4em;
    text-decoration: none;
    border-radius: var(--wa-border-radius-s);
}
/* The button form looks as the link (WA's native.css sizes bare buttons as form controls). */
.home-module-header-link--button {
    height: auto;
    padding: 0;
    border: none;
    background: none;
    font: inherit;
    cursor: pointer;
}
.home-module-header-link:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
}

.home-module-header-arrow {
    font-size: 0.9em;
}

/* Always at the right, also on a line of its own when the header wraps (a narrow module). One line of
   text high: the buttons keep their size (easy to tap) but overflow it, above and below, so the header
   is as high as its title and the gap to the content is measured from the title. */
.home-module-header-actions {
    margin-inline-start: auto;
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    height: 1lh;
}

/* A control in the actions (a switch): it keeps its full height, and the gap to the content is the
   normal one (between the tiles, between the statistics cards), from the header's box. */
.home-module-header--controls {
    margin-bottom: var(--wa-space-s);
}
.home-module-header--controls .home-module-header-actions {
    height: auto;
}
</style>
