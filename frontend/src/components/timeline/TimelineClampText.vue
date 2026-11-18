<script setup>
// TimelineClampText.vue - One piece of text of the answers block (a question, an option, a free text...), shown on a
// single line and cut with an ellipsis when it does not fit. Only a text that does not fit becomes a control: a click
// opens the full text, another click closes it. A text that fits stays plain text.
// The full text is always in the DOM (the ellipsis is CSS only), so a copied row keeps every word.

import { onBeforeUnmount, ref, watch } from 'vue'

defineProps({
    /** A line of its own (a question, a message) instead of an inline piece (an option chip, a free text). */
    block: { type: Boolean, default: false },
})

const element = ref(null)
const expanded = ref(false)
const overflowing = ref(false)
let observer = null

// Measured only while closed: an open text wraps, so its own widths say nothing about the single line.
function measure() {
    const node = element.value
    if (!node || expanded.value) return
    overflowing.value = node.scrollWidth > node.clientWidth + 1
}

// The element changes when the text becomes a control (span -> button): observe the new one.
watch(element, node => {
    observer?.disconnect()
    observer = null
    if (node && typeof ResizeObserver !== 'undefined') {
        observer = new ResizeObserver(measure)
        observer.observe(node)
    }
    measure()
}, { flush: 'post' })
onBeforeUnmount(() => observer?.disconnect())

function toggle() {
    expanded.value = !expanded.value
    if (!expanded.value) measure()
}
</script>

<template>
    <button
        v-if="overflowing || expanded"
        ref="element"
        type="button"
        class="timeline-clamp timeline-clamp--control"
        :class="{ 'timeline-clamp--block': block, 'timeline-clamp--open': expanded }"
        :aria-expanded="expanded ? 'true' : 'false'"
        @click="toggle"
    ><slot /></button>
    <span v-else ref="element" class="timeline-clamp" :class="{ 'timeline-clamp--block': block }"><slot /></span>
</template>

<style scoped>
/* One line, cut with an ellipsis. An inline piece never gets wider than its line. */
.timeline-clamp {
    display: inline-block;
    max-width: 100%;
    min-width: 0;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    vertical-align: top;
}

.timeline-clamp--block {
    display: block;
}

/* Open: the whole text, line breaks kept, long words broken. */
.timeline-clamp--open {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}

/* A text that does not fit: a plain-looking control (the look of the text it holds, not of a button). Web Awesome's
   native.css styles every <button> (in a layer, so these rules win); its `user-select: none` would stop the copy. */
.timeline-clamp--control {
    -webkit-user-select: text;
    user-select: text;
    appearance: none;
    border: none;
    background: none;
    padding: 0;
    margin: 0;
    height: auto;
    font: inherit;
    color: inherit;
    letter-spacing: inherit;
    text-transform: inherit;
    text-align: start;
    cursor: pointer;
}

.timeline-clamp--control:hover {
    text-decoration: underline;
}

.timeline-clamp--control:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
}
</style>
