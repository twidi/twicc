<script setup>
// Home module: the usage quotas of every enabled provider that has some, in
// their detailed form (the bodies of the sidebar's quota tooltips,
// UsageQuotaDetails), the cards of every provider in one grid. "View graph" opens the
// usage graph of that provider. Without usage data, the module is hidden.
import { computed, nextTick, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { providerHasUsage, useUsageProviders } from '../../../composables/useProviderQuota'
import UsageGraphDialog from '../../app/UsageGraphDialog.vue'
import UsageQuotaDetails from '../../usage/UsageQuotaDetails.vue'
import HomeModuleHeader from '../HomeModuleHeader.vue'

const { t } = useI18n()
const usageProviders = useUsageProviders()
const providers = computed(() => usageProviders.value.filter(providerHasUsage))

// The dialog mounts on first use, for the provider whose graph is asked.
const graphProvider = ref(null)
const graphRef = ref(null)
async function openGraph(provider, period) {
    graphProvider.value = provider
    await nextTick()
    graphRef.value?.open(period)
}
</script>

<template>
    <div v-if="providers.length" class="quota-details-module">
        <HomeModuleHeader :label="t('home.modules.quotaDetails.label')" />
        <div class="quota-details-module-providers">
            <UsageQuotaDetails
                v-for="provider in providers"
                :key="provider"
                :provider="provider"
                @open-graph="openGraph(provider, $event)"
            />
        </div>
        <UsageGraphDialog v-if="graphProvider" ref="graphRef" :provider="graphProvider" />
    </div>
</template>

<style scoped>
/* The cards of every provider in one grid: as many per line as fit at the tooltips' width. */
.quota-details-module-providers {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(19rem, 100%), 1fr));
    align-items: start;
    gap: var(--wa-space-m);
}
</style>
