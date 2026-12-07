<script setup>
// Home module: the usage quotas of every enabled provider that has some, in
// their compact form (the sidebar footer's card, UsageQuotaCard), one under
// the other in one home card. Each row opens its detailed tooltip; "View graph"
// opens the usage graph of that provider. Without usage data, the module is
// hidden.
import { computed, nextTick, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { providerHasUsage, useUsageProviders } from '../../../composables/useProviderQuota'
import UsageGraphDialog from '../../app/UsageGraphDialog.vue'
import UsageQuotaCard from '../../usage/UsageQuotaCard.vue'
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
    <div v-if="providers.length" class="quotas-module">
        <HomeModuleHeader :label="t('home.modules.quotas.label')" />
        <div class="quotas-module-card">
            <UsageQuotaCard
                v-for="provider in providers"
                :key="provider"
                class="quotas-module-provider"
                :provider="provider"
                tooltip-placement="top"
                @open-graph="openGraph(provider, $event)"
            />
        </div>
        <UsageGraphDialog v-if="graphProvider" ref="graphRef" :provider="graphProvider" />
    </div>
</template>

<style scoped>
/* The home cards' look; the inset is the sidebar card's own (ProjectView, .sidebar-footer-usage). */
.quotas-module-card {
    padding: var(--wa-space-xs) var(--wa-space-s);
    background-color: var(--block-card-bg);
    border: var(--wa-panel-border-width) var(--wa-panel-border-style) var(--block-card-border);
    border-radius: var(--wa-panel-border-radius);
}

/* One provider under the other, split by a line. */
.quotas-module-provider + .quotas-module-provider {
    margin-top: var(--wa-space-xs);
    padding-top: var(--wa-space-xs);
    border-top: 1px solid var(--divider-color);
}
</style>
