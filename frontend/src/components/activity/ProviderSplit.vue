<script setup>
// ProviderSplit.vue - The sessions created per provider over the chosen period: one stacked bar
// and one legend chip per registered provider (count and share). It is also the provider
// filter of every statistics card, like the metric chips of the history: every provider is on
// by default, a click (on its chip or its segment) turns one off or on again, and the last one
// on stays on. The counts never follow the filter: they come from the `providers` split of
// /api/daily-activity/, so the providers turned off stay visible and selectable.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { getProviderIconColor, getProviderOptions } from '../../providers'
import { periodWindows } from '../../utils/activityPeriods.js'
import ProviderIcon from '../ui/ProviderIcon.vue'

const { t, locale } = useI18n()

const props = defineProps({
    /** The `providers` split of the API: { [provider]: { daily: [{ date, session_count }], session_count } } */
    providers: { type: Object, default: () => ({}) },
    /** The overview period: 'daily' | 'weekly' | 'monthly' | 'total' */
    period: { type: String, required: true },
    /** The provider filter: the providers on */
    modelValue: { type: Array, required: true },
})

const emit = defineEmits(['update:modelValue'])

const isOn = (provider) => props.modelValue.includes(provider)

const parts = computed(() => {
    const windows = periodWindows(props.period)
    return getProviderOptions().map(({ value, label }) => {
        const split = props.providers[value]
        let count = 0
        if (!windows) {
            count = split?.session_count || 0
        } else {
            for (const row of split?.daily ?? []) {
                if (row.date >= windows.start && row.date < windows.end) count += row.session_count || 0
            }
        }
        return { provider: value, label, color: getProviderIconColor(value), count }
    })
})

const total = computed(() => parts.value.reduce((sum, part) => sum + part.count, 0))

const shares = computed(() => parts.value.map((part) => ({
    ...part,
    share: total.value ? new Intl.NumberFormat(locale.value, { style: 'percent' }).format(part.count / total.value) : null,
    formattedCount: new Intl.NumberFormat(locale.value).format(part.count),
})))

/** Turn a provider off or on (in the order of the options); the last one on stays on. */
function toggle(provider) {
    if (isOn(provider) && props.modelValue.length === 1) return
    const on = new Set(props.modelValue)
    if (on.has(provider)) on.delete(provider)
    else on.add(provider)
    emit('update:modelValue', getProviderOptions().map((option) => option.value).filter((value) => on.has(value)))
}

const segmentLabel = (part) => `${part.label}: ${t('activity.graph.sessionCount', { count: part.count }, part.count)}`
</script>

<template>
    <wa-card class="provider-split">
        <div class="split-body">
            <span class="split-title">{{ $t(`activity.split.title.${period}`) }}</span>
            <div class="split-bar" :class="{ 'is-empty': !total }">
                <button
                    v-for="part in shares"
                    :key="part.provider"
                    type="button"
                    class="split-segment"
                    :class="{ 'is-dim': !isOn(part.provider) }"
                    :style="{ flexGrow: total ? part.count : 1, '--provider-color': part.color }"
                    :title="segmentLabel(part)"
                    :aria-label="segmentLabel(part)"
                    :aria-pressed="isOn(part.provider)"
                    @click="toggle(part.provider)"
                ></button>
            </div>
            <div class="split-legend">
                <button
                    v-for="part in shares"
                    :key="part.provider"
                    type="button"
                    class="split-item"
                    :class="{ 'is-on': isOn(part.provider), 'is-dim': !isOn(part.provider) }"
                    :aria-pressed="isOn(part.provider)"
                    @click="toggle(part.provider)"
                >
                    <ProviderIcon :provider="part.provider" />
                    <span>{{ part.label }}</span>
                    <b class="split-count">{{ part.formattedCount }}</b>
                    <span v-if="part.share !== null" class="split-share">{{ part.share }}</span>
                </button>
            </div>
        </div>
    </wa-card>
</template>

<style scoped>
.provider-split {
    --spacing: var(--wa-space-s);
    min-width: 0;
}

.split-body {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-xs);
}

.split-title {
    font-size: var(--wa-font-size-xs);
    font-weight: 600;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    color: var(--wa-color-text-quiet);
}

/* The stacked bar: one segment per provider, as wide as its share. */
.split-bar {
    display: flex;
    gap: 2px;
    height: 0.85rem;
    border-radius: var(--wa-border-radius-pill);
    overflow: hidden;
    background: var(--wa-color-surface-lowered);
}

.split-segment {
    all: unset;
    box-sizing: border-box;
    flex-basis: 0;
    min-width: 3px;
    height: 100%;
    cursor: pointer;
    background: var(--provider-color, var(--wa-color-brand-60));
    transition: opacity var(--wa-transition-fast), flex-grow var(--wa-transition-normal);
    &:focus-visible {
        outline: var(--wa-focus-ring);
        outline-offset: -2px;
    }
}

.split-segment.is-dim {
    opacity: 0.28;
}

.split-bar.is-empty .split-segment {
    opacity: 0.2;
}

.split-legend {
    display: flex;
    flex-wrap: wrap;
    gap: var(--wa-space-2xs) var(--wa-space-s);
}

/* A chip per provider: on (raised), or off (dimmed). */
.split-item {
    all: unset;
    display: inline-flex;
    align-items: center;
    gap: 0.25rem;
    padding: 0.15rem 0.5rem;
    border: 1px solid transparent;
    border-radius: var(--wa-border-radius-pill);
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-normal);
    cursor: pointer;
    transition: opacity var(--wa-transition-fast), background var(--wa-transition-fast), border-color var(--wa-transition-fast);
    &:hover {
        background: var(--wa-color-neutral-fill-quiet);
    }
    &:focus-visible {
        outline: var(--wa-focus-ring);
    }
}

.split-item.is-on {
    border-color: var(--wa-color-surface-border);
    background: var(--wa-color-surface-raised);
    box-shadow: var(--wa-shadow-s);
}

.split-item.is-dim {
    opacity: 0.55;
}

/* The figures keep a little more room from the name. */
.split-count {
    margin-inline-start: 0.15rem;
    font-variant-numeric: tabular-nums;
}

.split-share {
    color: var(--wa-color-text-quiet);
    font-variant-numeric: tabular-nums;
}
</style>
