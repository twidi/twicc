<script setup>
// TimelineMessageLabel.vue - The wording of an event that shows a text like a message: a button that opens and closes
// the text (TimelineMessage), its chevron after the label when there is more to show. Shared by the Timeline row and
// the chat notice, so both expand a text the same way.
import { ref } from 'vue'

defineProps({
    label: { type: String, required: true },
    expanded: { type: Boolean, default: false },
    /** Whether the chevron shows: the text has more than its first line, or the row has an answers block. */
    chevron: { type: Boolean, default: false },
    /** The id of the expanded content, for `aria-controls`. */
    controls: { type: String, default: null },
})
const emit = defineEmits(['toggle'])
const button = ref(null)

defineExpose({ focus: () => button.value?.focus?.() })
</script>

<template>
    <button
        ref="button"
        type="button"
        class="timeline-wording timeline-message-label"
        :aria-expanded="expanded ? 'true' : 'false'"
        :aria-controls="controls"
        @click="emit('toggle')"
    >{{ label }}<wa-icon
        v-if="chevron"
        class="timeline-message-chevron"
        :name="expanded ? 'chevron-up' : 'chevron-down'"
        aria-hidden="true"
    ></wa-icon></button>
</template>

<style scoped>
.timeline-message-label {
    appearance: none;
    display: inline;
    border: none;
    background: none;
    padding: 0;
    margin: 0;
    height: auto;
    font: inherit;
    line-height: inherit;
    color: inherit;
    text-align: start;
    cursor: pointer;
}

.timeline-message-label:hover {
    text-decoration: underline;
}

.timeline-message-label:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
}

.timeline-message-chevron {
    margin-inline-start: var(--wa-space-2xs);
    font-size: 0.75em;
    color: var(--wa-color-text-quiet);
}
</style>
