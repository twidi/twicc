<script setup>
/**
 * SegmentedControl - A single choice drawn as a row of segments in one bordered frame;
 * the checked segment's fill glides from segment to segment (visual refresh step 4c,
 * docs/plans/2026-09-28-gliding-indicators-design.md §7).
 *
 * It wraps a <wa-radio-group> of button radios, so keyboard (arrows), focus and form
 * semantics stay Web Awesome's. The group's label is its accessible name only: the
 * caller shows its own visible label.
 *
 * An option can carry trailing content (an activity indicator, say) through a slot named
 * `option-<value>`, shown after its label, and leading content (a provider icon, say) through
 * a slot named `option-start-<value>`, shown before its icon and label.
 *
 * Usage:
 *   <SegmentedControl label="Favor" v-model="favor"
 *       :options="[{ value: 'cost', label: 'Cost' }, { value: 'speed', label: 'Speed', icon: 'bolt' }]" />
 */
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useGlideInk } from '../../composables/useGlideInk'

const props = defineProps({
    modelValue: { type: String, required: true },
    // [{ value: String, label: String, icon?: String, title?: String, disabled?: Boolean }]. `title`: the full name
    // of an option whose label is shortened, its tooltip and its accessible name (the wa-radio host carries
    // role="radio"). `disabled`: shown, not selectable.
    options: { type: Array, required: true },
    label: { type: String, required: true }, // accessible name of the radiogroup (not shown)
    size: { type: String, default: 'small' },
    // Shrink to fit: when the segments do not fit the width they have (a phone), the control takes the full
    // width instead and the segments share it equally, their labels wrapping if need be. One row, whatever
    // the number of segments.
    fit: { type: Boolean, default: false },
    // Reduced height: a lower frame and segments, for a control among dense content (statistics).
    dense: { type: Boolean, default: false },
})

const emit = defineEmits(['update:modelValue'])

const frameRef = ref(null)
const inkRef = ref(null)
const compact = ref(false)

// Compact mode: set when the segments, each on one line, need more width than the parent offers. The natural
// width is measured with the compact mode off and the frame at its content width. The segments would also
// shrink by themselves (their labels wrapping, unevenly): that is the layout compact mode replaces.
// Measured again whenever the space around the control changes, so it also goes back to the natural layout.
let resizeObserver = null
let measuring = false
let measureAgain = false
async function measureFit() {
    const frame = frameRef.value
    const parent = frame?.parentElement
    if (!frame || !parent) return
    // A change during a measure: measured again right after it, never dropped.
    if (measuring) { measureAgain = true; return }
    measuring = true
    compact.value = false
    await nextTick()
    frame.classList.add('is-measuring')
    const natural = frame.offsetWidth
    frame.classList.remove('is-measuring')
    compact.value = natural > parent.clientWidth
    measuring = false
    if (measureAgain) { measureAgain = false; measureFit() }
}
onMounted(() => {
    if (!props.fit || !frameRef.value?.parentElement) return
    resizeObserver = new ResizeObserver(() => { measureFit() })
    resizeObserver.observe(frameRef.value.parentElement)
    measureFit()
})
onBeforeUnmount(() => resizeObserver?.disconnect())

function onChange(event) {
    // A radio's own change bubbles here too: only the group's counts.
    if (event.target !== event.currentTarget) return
    emit('update:modelValue', event.target.value)
}

useGlideInk({
    container: frameRef,
    flushTarget: inkRef,
    // The `value` property: Vue sets it as a property, Web Awesome reflects it to the
    // attribute only in its own later update, after Vue's post-flush watchers.
    getActive: () => [...(frameRef.value?.querySelectorAll('wa-radio') ?? [])]
        .find((radio) => radio.value === props.modelValue) ?? null,
    getItems: () => [...(frameRef.value?.querySelectorAll('wa-radio') ?? [])],
    sources: [() => props.modelValue, () => props.options, compact],
})
</script>

<template>
    <div ref="frameRef" class="segmented-control" :class="{ 'is-fit': fit, 'is-compact': compact, 'is-dense': dense }">
        <span ref="inkRef" class="glide-ink" aria-hidden="true"></span>
        <wa-radio-group
            :label="label"
            :size="size"
            orientation="horizontal"
            :value.prop="modelValue"
            @change="onChange"
        >
            <wa-radio v-for="option in options" :key="option.value" appearance="button" :value="option.value" :disabled="option.disabled || null" :title="option.title ?? option.label" :aria-label="option.title ?? null">
                <slot :name="`option-start-${option.value}`" :option="option"></slot>
                <wa-icon v-if="option.icon" :name="option.icon" class="segmented-icon"></wa-icon>
                <span class="segmented-label">{{ option.label }}</span>
                <slot :name="`option-${option.value}`" :option="option"></slot>
            </wa-radio>
        </wa-radio-group>
    </div>
</template>

<style scoped>
.segmented-control {
    --segmented-pad: 0.1875rem;
    --glide-ink-bg: var(--wa-color-brand-fill-normal);
    --glide-ink-radius: var(--wa-border-radius-s);
    position: relative;
    display: inline-flex;
    padding: var(--segmented-pad);
    border: var(--wa-form-control-border-width) var(--wa-form-control-border-style) var(--wa-form-control-border-color);
    border-radius: var(--wa-border-radius-m);
    background: var(--wa-form-control-background-color);
}

wa-radio-group {
    position: relative; /* paints above the ink, tree order */
}

wa-radio-group::part(form-control-label) {
    /* the accessible name stays; the caller shows its own visible label */
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0 0 0 0);
    white-space: nowrap;
}

wa-radio-group::part(form-control-input) {
    gap: var(--segmented-pad);
}

/* A document rule on the host beats Web Awesome's :host(...) rules: the checked fill,
   the joined-button radii and the overlap margins are replaced, so a segment's box never
   depends on its checked state. */
wa-radio[appearance='button'] {
    margin: 0;
    border-color: transparent;
    border-radius: var(--glide-ink-radius);
    background-color: transparent;
    color: var(--wa-color-text-quiet);
    /* the frame's padding and border are inside the control height */
    min-height: calc(var(--wa-form-control-height) - 2 * (var(--segmented-pad) + var(--wa-form-control-border-width)));
}

wa-radio[appearance='button']:state(checked) {
    color: var(--wa-color-brand-on-quiet);
}

/* The ink is lit (visual refresh 6a): a thin accent edge and a soft accent shadow. */
.segmented-control > .glide-ink {
    box-shadow: 0 0 0 1px var(--wa-color-brand-border-quiet), 0 2px 8px -2px color-mix(in oklab, var(--wa-color-brand-60) 45%, transparent);
}

/* Until the ink is placed, the checked segment carries the fill itself. */
.segmented-control:not([data-glide-ready]) wa-radio[appearance='button']:state(checked) {
    background-color: var(--glide-ink-bg);
}

@media (hover: hover) {
    wa-radio[appearance='button']:hover:not(:state(checked), :state(disabled)) {
        background-color: var(--glass-item-hover);
    }
}

/* dense: a lower control (its height drives the segments' min-height above), with less room inside
   each segment and between them. */
.segmented-control.is-dense {
    --segmented-pad: 0.125rem;
    --wa-form-control-height: 1.75rem;
}

.segmented-control.is-dense wa-radio[appearance='button'] {
    --wa-form-control-padding-inline: 0.6em;
}

/* fit: one row, never wrapping, so that an overflow is measurable; the frame never grows past its parent. */
.segmented-control.is-fit {
    max-width: 100%;
}

.segmented-control.is-fit wa-radio-group::part(form-control-input) {
    flex-wrap: nowrap;
}

/* Measuring only: the frame at the width its segments need on one line. */
.segmented-control.is-measuring {
    /* !important: a caller's width rules on the control must not shape the measure. */
    width: max-content !important;
    max-width: none !important;
}

.segmented-control.is-measuring wa-radio[appearance='button'] {
    flex: none !important;
}

/* The compact mode: the segments share the full width equally. */
.segmented-control.is-compact {
    display: flex;
    width: 100%;
}

.segmented-control.is-compact wa-radio-group {
    flex: 1 1 0;
    min-width: 0;
}

.segmented-control.is-compact wa-radio-group::part(form-control-input) {
    width: 100%;
}

.segmented-control.is-compact wa-radio[appearance='button'] {
    flex: 1 1 0;
    min-width: 0;
    --wa-form-control-padding-inline: 0.25em;
    font-size: 0.85em;
    justify-content: center;
}

.segmented-control.is-compact .segmented-label {
    display: block;
    text-align: center;
}

.segmented-icon {
    margin-inline-end: var(--wa-space-2xs);
}
</style>
