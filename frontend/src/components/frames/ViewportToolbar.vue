<script setup>
// Sub-toolbar of the responsive-viewport mode, shared by the Browser pane and
// the artifact HTML preview. Preset list, manual dimension fields and the
// swap button all drive the same width/height pair the stage's drag handles
// update — everything stays in sync whichever way the size changes. The zoom
// controls drive the zoom/fit pair the stage reads (and updates in fit mode).
import { computed, useId } from 'vue'
import AppTooltip from '../ui/AppTooltip.vue'
import {
    VIEWPORT_MAX,
    VIEWPORT_MIN,
    VIEWPORT_PRESETS,
    VIEWPORT_ZOOM_MAX,
    VIEWPORT_ZOOM_MIN,
    clampViewportSize,
    nextViewportZoom,
    previousViewportZoom,
} from './viewport'

const props = defineProps({
    width: { type: Number, required: true },
    height: { type: Number, required: true },
    zoom: { type: Number, default: 1 },
    fit: { type: Boolean, default: false },
    pan: { type: Boolean, default: false },
})
const emit = defineEmits(['update:width', 'update:height', 'update:zoom', 'update:fit', 'update:pan', 'close'])

const instanceId = useId()

// The preset matching the current dimensions in either orientation (a rotated
// device is still that device); '' → the select shows its "Custom" placeholder.
const presetValue = computed(() => {
    const match = VIEWPORT_PRESETS.find(
        (p) =>
            (p.width === props.width && p.height === props.height) ||
            (p.width === props.height && p.height === props.width)
    )
    return match ? `${match.width}x${match.height}` : ''
})

function onPresetChange(event) {
    const match = VIEWPORT_PRESETS.find((p) => `${p.width}x${p.height}` === event.target.value)
    if (!match) return
    emit('update:width', match.width)
    emit('update:height', match.height)
}

function onSizeChange(axis, event) {
    const current = axis === 'w' ? props.width : props.height
    const parsed = Number.parseInt(event.target.value, 10)
    const applied = Number.isFinite(parsed) ? clampViewportSize(parsed) : current
    if (applied !== current) emit(axis === 'w' ? 'update:width' : 'update:height', applied)
    // Reflect the applied value back into the field (covers clamping and
    // garbage input, which leave the binding unchanged).
    event.target.value = String(applied)
}

function swap() {
    emit('update:width', props.height)
    emit('update:height', props.width)
}

const zoomPercent = computed(() => Math.round(props.zoom * 100))

// Every manual zoom leaves the fit mode; the fit button turns it on.
function setZoom(zoom) {
    emit('update:fit', false)
    emit('update:zoom', zoom)
}
</script>

<template>
    <div class="viewport-toolbar">
        <span class="subbar-label">{{ $t('preview.viewport.title') }}</span>
        <wa-select
            class="viewport-preset reduced-height"
            size="small"
            :placeholder="$t('preview.viewport.customSize')"
            :value="presetValue"
            @change="onPresetChange"
        >
            <wa-option
                v-for="preset in VIEWPORT_PRESETS"
                :key="`${preset.width}x${preset.height}`"
                :value="`${preset.width}x${preset.height}`"
            >{{ preset.labelKey ? $t(preset.labelKey) : preset.label }} — {{ preset.width }}×{{ preset.height }}</wa-option>
        </wa-select>
        <div class="viewport-dimensions">
            <wa-input
                class="viewport-size-input reduced-height"
                size="small"
                type="number"
                :min="VIEWPORT_MIN"
                :max="VIEWPORT_MAX"
                :value="String(width)"
                @change="onSizeChange('w', $event)"
            ></wa-input>
            <span class="viewport-glue">×</span>
            <wa-input
                class="viewport-size-input reduced-height"
                size="small"
                type="number"
                :min="VIEWPORT_MIN"
                :max="VIEWPORT_MAX"
                :value="String(height)"
                @change="onSizeChange('h', $event)"
            ></wa-input>
            <!-- eslint-disable-next-line @intlify/vue-i18n/no-raw-text -- px is the standard CSS pixel unit. -->
            <span class="viewport-glue">px</span>
            <wa-button :id="`viewport-swap-${instanceId}`" appearance="plain" size="small" class="subbar-btn reduced-height" @click="swap">
                <wa-icon name="right-left"></wa-icon>
            </wa-button>
            <AppTooltip :for="`viewport-swap-${instanceId}`">{{ $t('preview.viewport.swapDimensions') }}</AppTooltip>
        </div>
        <div class="viewport-zoom">
            <wa-button
                :id="`viewport-zoom-out-${instanceId}`"
                appearance="plain"
                size="small"
                class="subbar-btn reduced-height"
                :disabled="zoom <= VIEWPORT_ZOOM_MIN"
                @click="setZoom(previousViewportZoom(zoom))"
            >
                <wa-icon name="magnifying-glass-minus"></wa-icon>
            </wa-button>
            <AppTooltip :for="`viewport-zoom-out-${instanceId}`">{{ $t('preview.viewport.zoomOut') }}</AppTooltip>
            <span class="viewport-zoom-value">{{ $t('preview.viewport.zoomValue', { percent: zoomPercent }) }}</span>
            <wa-button
                :id="`viewport-zoom-in-${instanceId}`"
                appearance="plain"
                size="small"
                class="subbar-btn reduced-height"
                :disabled="zoom >= VIEWPORT_ZOOM_MAX"
                @click="setZoom(nextViewportZoom(zoom))"
            >
                <wa-icon name="magnifying-glass-plus"></wa-icon>
            </wa-button>
            <AppTooltip :for="`viewport-zoom-in-${instanceId}`">{{ $t('preview.viewport.zoomIn') }}</AppTooltip>
            <wa-button
                :id="`viewport-zoom-fit-${instanceId}`"
                appearance="plain"
                size="small"
                class="subbar-btn reduced-height"
                :class="{ active: fit }"
                @click="$emit('update:fit', !fit)"
            >
                <wa-icon name="expand"></wa-icon>
            </wa-button>
            <AppTooltip :for="`viewport-zoom-fit-${instanceId}`">{{ $t('preview.viewport.zoomFit') }}</AppTooltip>
            <wa-button
                :id="`viewport-zoom-reset-${instanceId}`"
                appearance="plain"
                size="small"
                class="subbar-btn reduced-height viewport-zoom-reset"
                @click="setZoom(1)"
            >
                <!-- eslint-disable-next-line @intlify/vue-i18n/no-raw-text -- 1:1 is the universal "actual size" mark. -->
                1:1
            </wa-button>
            <AppTooltip :for="`viewport-zoom-reset-${instanceId}`">{{ $t('preview.viewport.zoomReset') }}</AppTooltip>
            <wa-button
                :id="`viewport-pan-${instanceId}`"
                appearance="plain"
                size="small"
                class="subbar-btn reduced-height"
                :class="{ active: pan }"
                @click="$emit('update:pan', !pan)"
            >
                <wa-icon name="hand"></wa-icon>
            </wa-button>
            <AppTooltip :for="`viewport-pan-${instanceId}`">{{ $t('preview.viewport.pan') }}</AppTooltip>
        </div>
        <wa-button :id="`viewport-close-${instanceId}`" appearance="plain" size="small" class="subbar-btn reduced-height subbar-close" @click="$emit('close')">
            <wa-icon name="xmark"></wa-icon>
        </wa-button>
        <AppTooltip :for="`viewport-close-${instanceId}`">{{ $t('preview.viewport.exitResponsive') }}</AppTooltip>
    </div>
</template>

<style scoped>
.viewport-toolbar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--wa-space-2xs);
    padding: var(--wa-space-2xs);
    border-bottom: 1px solid var(--wa-color-border-quiet);
    flex-shrink: 0;
}

.subbar-label {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
    padding-inline: var(--wa-space-2xs);
}

.subbar-btn {
    flex-shrink: 0;
}

/* Exit button pinned to the far right, away from the mode's controls. */
.subbar-close {
    margin-left: auto;
}

.viewport-preset {
    flex: 1;
    min-width: min(5rem, 50%);
}

.viewport-dimensions {
    display: flex;
    align-items: center;
    gap: var(--wa-space-3xs);
}

.viewport-size-input {
    width: 5rem;
}

/* reduced-height shrinks the whole control through its font-size; the typed
   dimension (native input part) and the select's displayed value get the
   small size back. */
.viewport-size-input::part(input),
.viewport-preset::part(display-input) {
    font-size: var(--wa-font-size-s);
}

.viewport-zoom {
    display: flex;
    align-items: center;
    gap: var(--wa-space-3xs);
}

/* Fixed width: the buttons around it do not move when the value changes. */
.viewport-zoom-value {
    min-width: 3.25em;
    text-align: center;
    font-size: var(--wa-font-size-xs);
    font-variant-numeric: tabular-nums;
}

.viewport-zoom-reset::part(label) {
    font-size: var(--wa-font-size-xs);
    font-weight: var(--wa-font-weight-semibold);
}

/* Fit or move mode on: brand colour, like the pane's other mode toggles. */
.subbar-btn.active wa-icon {
    color: var(--wa-color-brand-fill-loud);
}

/* The "×" between the fields and the trailing "px" unit. */
.viewport-glue {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
}
</style>
