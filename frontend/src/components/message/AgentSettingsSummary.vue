<script setup>
// Compact one-line summary of the session's effective agent settings, rendered
// inside the composer's settings chip (the trigger of the agent-settings
// popover). The provider's helpers compute the parts from the session's
// ``summaryState`` via ``getSummaryParts(state, { compact: true })``: the model
// (with its effort level), the permission as its glyph only, and the fast flag
// when on. No context size, thinking nor Chrome MCP in this compact form. The
// chevron that hints the popover is part of the summary.
//
// When the chip lacks room (``availableWidth``, given by the composer), the
// summary gives space back in a fixed order:
//   1. the provider icon goes (the chip's tint already carries the provider);
//   2. the model name shrinks with an ellipsis (CSS: the model is the only
//      item allowed to shrink) down to its first two letters and the ellipsis,
//      then to its first letter alone;
//   3. the settings icons and the chevron go, the last one first; the model
//      name stays at its first letter then.
// An item that goes is removed, not hidden, so the chip always has the width
// of what it shows. Steps 1 and 3 need the natural width of each item: an
// invisible copy of the full summary gives it, whatever is shown.
//
// The gaps grow with the composer's width, within bounds. A value changed in
// the popover and not applied yet (its selection differs from the session's
// active value) gets a dashed underline; a value that only differs from the
// defaults does not. Not in a draft (``markPending``): nothing is applied
// before the session starts.
import { computed, ref, useId, watch } from 'vue'
import { useResizeObserver } from '@vueuse/core'
import AppTooltip from '../ui/AppTooltip.vue'
import PermissionModeIcon from '../ui/PermissionModeIcon.vue'
import ProviderIcon from '../ui/ProviderIcon.vue'
import SettingFlagIcon from '../ui/SettingFlagIcon.vue'

const props = defineProps({
    session: { type: Object, default: null },
    settings: { type: Object, required: true },
    // Width (CSS px) the summary may take. ``null``: no limit, everything shows.
    availableWidth: { type: Number, default: null },
    // Dashed underline on the values changed and not applied yet. Off for a
    // draft: nothing is applied before the session starts.
    markPending: { type: Boolean, default: true },
})

const helpers = computed(() => props.settings.providerHelpers.value)

// A setting changed in the popover and not applied yet: its selection differs
// from the session's active value. The context size, not shown here, marks nothing.
function isPending(field) {
    if (!props.markPending || !field) return false
    const { SELECTED_REFS, ACTIVE_REFS } = props.settings
    return SELECTED_REFS[field].value !== ACTIVE_REFS[field].value
}

const provider = computed(() => helpers.value?.constructor.provider ?? null)

const parts = computed(() => {
    if (!helpers.value) return []
    return helpers.value.getSummaryParts(props.settings.summaryState.value, { compact: true }) ?? []
})

// The first part is always the model (with its effort); the others are the
// permission glyph and the flags.
const modelPart = computed(() => parts.value[0] ?? null)

// Split on code points, so a name that starts with a non-BMP character keeps it whole.
const modelFirst = computed(() => Array.from(modelPart.value?.text ?? '')[0] ?? '')
const modelRest = computed(() => Array.from(modelPart.value?.text ?? '').slice(1).join(''))
const modelSecond = computed(() => Array.from(modelRest.value)[0] ?? '')

// Every settings icon shows the same ink height as the effort bars, centred
// on one line, so the row reads as one even band. All the icons (the chevron
// too) get the same 1.1em box: the browser paints each SVG snapped to a whole
// CSS pixel from its box's top, so boxes of different heights would land up to
// half a pixel apart. The effort bars, the provider glyphs and the permission
// glyphs fill their box exactly (measured on the rendered pixels, the stroke
// included). The bolt overflows its box (GLYPH_INK: share of the box height
// its ink covers): a ``scale`` (paint only, the box stays) brings its ink back
// to the box height. All in em: the result follows the user's font size. Here
// only: these icons keep their size elsewhere.
const GLYPH_INK = {
    fast_mode: 1.0625,
}
function glyphStyle(ink) {
    return ink ? { scale: `${1 / ink}` } : null
}

// The icons after the model, in display order; the last ones go first.
const tailItems = computed(() => {
    const items = []
    const model = modelPart.value
    if (model?.effortSrc) {
        items.push({ key: 'effort', kind: 'effort', src: model.effortSrc, label: model.effortLabel, pending: isPending('effort') })
    }
    parts.value.slice(1).forEach((part, i) => {
        if (part.field) {
            items.push({ key: `flag-${i}`, kind: 'flag', part, label: part.label, pending: isPending(part.field), glyphStyle: glyphStyle(GLYPH_INK[part.field]) })
        } else if (part.permissionIcon) {
            items.push({ key: `permission-${i}`, kind: 'permission', part, label: part.text, pending: isPending('permission_mode') })
        }
    })
    items.push({ key: 'chevron', kind: 'chevron' })
    return items
})

const showProvider = ref(true)
const tailCount = ref(Infinity)
const visibleTail = computed(() => tailItems.value.slice(0, tailCount.value))
// The model name alone: set when even the shortest cut name (first two letters
// and the ellipsis) no longer fits, so a cut ellipsis never shows. It stays so
// once an icon has gone: the room the icon leaves does not grow the name back,
// the chip just gets narrower.
const modelInitialOnly = ref(false)

const rootRef = ref(null)
const measureRef = ref(null)

function relayout() {
    const root = rootRef.value
    const measure = measureRef.value
    if (!root || !measure || props.availableWidth == null) {
        showProvider.value = true
        modelInitialOnly.value = false
        tailCount.value = Infinity
        return
    }
    const widthOf = (name) => measure.querySelector(`[data-measure="${name}"]`)?.getBoundingClientRect().width ?? 0
    const tailWidths = [...measure.querySelectorAll('[data-measure="tail"]')].map(el => el.getBoundingClientRect().width)
    const gap = parseFloat(getComputedStyle(root).columnGap) || 0
    const total = (widths) => widths.reduce((sum, w) => sum + w, 0) + gap * Math.max(0, widths.length - 1)
    // Half a pixel of margin against sub-pixel rounding: an item that goes half
    // a pixel early is not seen, a name cut by half a pixel shows an ellipsis.
    const room = props.availableWidth - 0.5

    tailCount.value = Infinity
    if (total([widthOf('provider'), widthOf('model'), ...tailWidths]) <= room) {
        showProvider.value = true
        modelInitialOnly.value = false
        return
    }
    showProvider.value = false
    if (total([widthOf('ellipsis'), ...tailWidths]) <= room) {
        // The name shrinks in CSS, down to its first two letters and the ellipsis.
        modelInitialOnly.value = false
        return
    }
    modelInitialOnly.value = true
    let count = tailWidths.length
    while (count > 0 && total([widthOf('first'), ...tailWidths.slice(0, count)]) > room) count--
    tailCount.value = count === tailWidths.length ? Infinity : count
}

watch(() => props.availableWidth, relayout)
// The copy changes size with the content, the icons' late loading and the
// user's font size.
useResizeObserver(measureRef, relayout)

const uid = useId()
const iconId = (key) => `${uid}-icon-${key}`
</script>

<template>
    <span ref="rootRef" class="agent-settings-chip-summary">
        <ProviderIcon v-if="modelPart && showProvider" :provider="provider" class="summary-provider-icon" />
        <span
            v-if="modelPart"
            class="summary-model"
            :class="{ 'setting-pending': isPending('selected_model') }"
        ><span>{{ modelFirst }}</span><span v-if="!modelInitialOnly" class="summary-model-rest">{{ modelRest }}</span></span>

        <span
            v-for="item in visibleTail"
            :id="iconId(item.key)"
            :key="item.key"
            class="summary-item"
            :class="{ 'setting-pending': item.pending }"
        >
            <wa-icon v-if="item.kind === 'effort'" auto-width :src="item.src" :label="item.label" class="summary-effort-icon"></wa-icon>
            <SettingFlagIcon v-else-if="item.kind === 'flag'" :field="item.part.field" :on="item.part.on" :label="item.part.label" class="summary-flag" :style="item.glyphStyle" />
            <PermissionModeIcon v-else-if="item.kind === 'permission'" :icon="item.part.permissionIcon" :color="item.part.permissionColor" :label="item.part.text" class="summary-permission-icon" />
            <!-- Affordance hinting the button opens the settings popover (upward). -->
            <wa-icon v-else name="chevron-up" class="summary-chevron"></wa-icon>
        </span>
        <template v-for="item in visibleTail" :key="`tooltip-${item.key}`">
            <AppTooltip v-if="item.label" :for="iconId(item.key)">{{ item.label }}</AppTooltip>
        </template>

        <!-- Invisible copy of the full summary, for the natural width of each
             item (see relayout). -->
        <span v-if="modelPart" ref="measureRef" class="summary-measure" aria-hidden="true">
            <ProviderIcon data-measure="provider" :provider="provider" class="summary-provider-icon" />
            <!-- Same structure as the shown name: the split can change the
                 kerning between the first letter and the rest. -->
            <span data-measure="model" class="summary-model"><span>{{ modelFirst }}</span><span>{{ modelRest }}</span></span>
            <span data-measure="first" class="summary-model"><span>{{ modelFirst }}</span></span>
            <!-- The shortest cut name: Blink keeps at least one character
                 before the ellipsis, below that it clips the ellipsis. -->
            <span data-measure="ellipsis" class="summary-model"><span>{{ modelFirst }}</span><span>{{ modelSecond }}…</span></span>
            <span v-for="item in tailItems" :key="item.key" data-measure="tail" class="summary-item">
                <wa-icon v-if="item.kind === 'effort'" auto-width :src="item.src" class="summary-effort-icon"></wa-icon>
                <SettingFlagIcon v-else-if="item.kind === 'flag'" :field="item.part.field" :on="item.part.on" class="summary-flag" :style="item.glyphStyle" />
                <PermissionModeIcon v-else-if="item.kind === 'permission'" :icon="item.part.permissionIcon" :color="item.part.permissionColor" class="summary-permission-icon" />
                <wa-icon v-else name="chevron-up" class="summary-chevron"></wa-icon>
            </span>
        </span>
    </span>
</template>

<style scoped>
.agent-settings-chip-summary {
    position: relative;
    display: flex;
    align-items: center;
    /* The gap breathes with the composer: it follows the composer's width
       (``cqi`` of the ``message-input`` container) on a line from 2xs at a
       20rem composer to s at 36rem, and stays within these bounds. */
    --summary-gap: clamp(var(--wa-space-2xs), 3.125cqi - 0.375rem, var(--wa-space-s));
    column-gap: var(--summary-gap);
    min-width: 0;
    line-height: 1.2;

    & > * {
        flex-shrink: 0;
    }
}

/* A grid, not inline text: the ``minmax(0, max-content)`` track gives the rest
   of the name a zero min-content contribution despite ``nowrap``, so the
   model's min-content is exactly its first letter. The invisible copy uses the
   same rule, so it measures the same width. */
.summary-model {
    display: inline-grid;
    grid-template-columns: auto minmax(0, max-content);
    font-weight: var(--wa-font-weight-semibold);
    white-space: nowrap;
}

/* The shown model is the only item that shrinks: the rest of its name goes
   with an ellipsis. */
.agent-settings-chip-summary > .summary-model {
    flex: 0 1 auto;
}

.summary-model-rest {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
}

.summary-item {
    display: inline-flex;
    align-items: center;
}

/* One box height for every icon (see GLYPH_INK in the script). */
.summary-effort-icon,
.summary-provider-icon,
.summary-permission-icon,
.summary-flag,
.summary-chevron {
    font-size: 1.1em;
}

/* The flag's wrapper is inline by default: its icon would sit on the text
   baseline, above the centre line. */
.summary-flag {
    display: inline-flex;
    align-items: center;
}

/* Not a setting: a plain chevron, about the xs font size (0.808 = 1 / 1.125 /
   1.1, the ratio of the xs and s sizes over the shared box), only centred: its
   glyph sits 6.25% of its box above the centre. The negative inline margins
   give back the room the scale leaves in its 1.25em wide box. */
.summary-chevron {
    scale: 0.808;
    translate: 0 calc(0.0625em * 0.808);
    margin-inline: calc(-1.25em * (1 - 0.808) / 2);
    color: var(--wa-color-text-quiet);
}

/* Out of the flow, never seen, never clipped narrower than its content. */
.summary-measure {
    position: absolute;
    top: 0;
    left: 0;
    display: flex;
    width: max-content;
    visibility: hidden;
    pointer-events: none;

    & > * {
        flex-shrink: 0;
    }
}

/* A value changed and not applied yet gets a dashed underline, drawn as a
   border-bottom pseudo (not text-decoration) so it renders the same under text
   and under icons. */
.setting-pending {
    position: relative;
}

.setting-pending::before {
    content: '';
    position: absolute;
    left: 0;
    right: 0;
    bottom: -2px;
    border-bottom: 1px dashed currentColor;
    pointer-events: none;
}
</style>
