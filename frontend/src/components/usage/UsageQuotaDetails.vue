<script setup>
// UsageQuotaDetails.vue - The usage quotas of one provider, in their detailed
// form: the bodies of the quota tooltips (QuotaTooltipContent for the 5h and
// 7d quotas, QuotaExtraUsageContent for the extra usage, QuotaStaleContent when
// the data is stale), each in its own card. The cards are items of the
// parent's layout (`display: contents`): the home's "Usage quota details"
// module puts the cards of every provider in one grid.
//
// With both the 5h and the 7d quotas, one card holds the two periods under the
// provider's name (the bodies without their provider). Each period keeps its
// "View graph" button, which opens the graph on that period; the provider's
// usage page shows once, with the 7d period. With one period, the card holds
// the tooltip's body as is.
//
// The bodies are the tooltips' own: only the card around them is the home's.
// The extra usage and stale bodies have no title in a tooltip (their row says
// what they are): here a title line names the provider and the block.
import { computed } from 'vue'
import { useSettingsStore } from '../../stores/settings'
import { useProviderQuota } from '../../composables/useProviderQuota'
import ProviderIcon from '../ui/ProviderIcon.vue'
import QuotaTooltipContent from '../app/QuotaTooltipContent.vue'
import QuotaExtraUsageContent from './QuotaExtraUsageContent.vue'
import QuotaStaleContent from './QuotaStaleContent.vue'

const props = defineProps({
    provider: { type: String, required: true },
})

const emit = defineEmits(['open-graph'])

const settingsStore = useSettingsStore()
const quota = useProviderQuota(() => props.provider)
const { label, externalLink, fiveHour, sevenDay, extraUsage, periodData, isStale } = quota
const showCosts = computed(() => settingsStore.areCostsShown)
</script>

<template>
    <div class="usage-details">
        <div v-if="isStale" class="usage-details-card">
            <div class="usage-details-title">
                <ProviderIcon class="usage-details-provider-icon" :provider="provider" />
                <span>{{ label }}</span>
            </div>
            <QuotaStaleContent :quota="quota" />
        </div>
        <!-- Both periods: one card, the provider once, the usage page once (with the 7d period). -->
        <div v-if="fiveHour && sevenDay" class="usage-details-card usage-details-periods">
            <div class="usage-details-title">
                <ProviderIcon class="usage-details-provider-icon" :provider="provider" />
                <span>{{ label }}</span>
            </div>
            <QuotaTooltipContent
                v-bind="periodData('five-hour')"
                :provider="provider"
                :provider-label="label"
                :show-costs="showCosts"
                :show-provider="false"
                @open-graph="emit('open-graph', 'five-hour')"
            />
            <div class="usage-details-separator"></div>
            <QuotaTooltipContent
                v-bind="periodData('seven-day')"
                :provider="provider"
                :provider-label="label"
                :show-costs="showCosts"
                :show-provider="false"
                :external-link="externalLink"
                @open-graph="emit('open-graph', 'seven-day')"
            />
        </div>
        <!-- One period (the 5h one hidden by the settings, or not reported): the tooltip's body as is. -->
        <div v-else-if="fiveHour || sevenDay" class="usage-details-card">
            <QuotaTooltipContent
                v-bind="periodData(fiveHour ? 'five-hour' : 'seven-day')"
                :provider="provider"
                :provider-label="label"
                :show-costs="showCosts"
                :external-link="externalLink"
                @open-graph="emit('open-graph', fiveHour ? 'five-hour' : 'seven-day')"
            />
        </div>
        <div v-if="extraUsage" class="usage-details-card">
            <div class="usage-details-title">
                <ProviderIcon class="usage-details-provider-icon" :provider="provider" />
                <span>{{ label }}</span>
                <span class="usage-details-title-quiet">· {{ $t('usage.extra.label') }}</span>
            </div>
            <QuotaExtraUsageContent :quota="quota" />
        </div>
    </div>
</template>

<style scoped>
/* No box of its own: its cards are items of the parent's grid, next to the other providers' ones
   (see QuotaDetailsModule). */
.usage-details {
    display: contents;
}

/* The home cards' look; the inset is the tooltips' own (see UsageQuotaCard, .quota-tooltip-wide). */
.usage-details-card {
    min-width: 0;
    padding: var(--wa-space-m);
    background-color: var(--block-card-bg);
    border: var(--wa-panel-border-width) var(--wa-panel-border-style) var(--block-card-border);
    border-radius: var(--wa-panel-border-radius);
}

/* The 5h / 7d body has a minimum width made for a tooltip: in a narrow card it gives way. */
.usage-details-card :deep(.quota-tip) {
    min-width: 0;
}

/* Both periods in one card: a line between them, the period names read as section titles. */
.usage-details-separator {
    margin-block: var(--wa-space-m);
    border-top: 1px solid var(--divider-color);
}
.usage-details-periods :deep(.quota-tip-period) {
    font-weight: var(--wa-font-weight-semibold);
    color: var(--wa-color-text-normal);
}

/* As the head of the 5h / 7d bodies (QuotaTooltipContent). */
.usage-details-title {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    margin-bottom: var(--wa-space-s);
    font-size: var(--wa-font-size-xs);
    font-weight: var(--wa-font-weight-semibold);
    color: var(--wa-color-text-normal);
}
.usage-details-provider-icon {
    font-size: var(--wa-font-size-l);
    flex: 0 0 auto;
}
.usage-details-title-quiet {
    font-weight: var(--wa-font-weight-normal);
    color: var(--wa-color-text-quiet);
}
</style>
