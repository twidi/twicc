<script setup>
// QuotaStaleContent.vue - Body of the "data may be stale" quota tooltip: the
// last update, a "Refresh now" button (when the provider supports a manual
// refresh) and the provider's usage page. The reader is a
// useProviderQuota() result.
defineProps({
    /** A useProviderQuota() result. */
    quota: { type: Object, required: true },
})
</script>

<template>
    <div class="quota-tooltip">
        <div class="quota-stale-header"><wa-icon name="triangle-exclamation" class="quota-stale-header-icon"></wa-icon><span>{{ $t('usage.staleWarning') }}</span></div>
        <div class="quota-tooltip-row"><span class="quota-tooltip-label">{{ $t('usage.lastUpdate') }}</span><span>{{ quota.lastUpdateFormatted.value }}</span></div>
        <div class="quota-tooltip-buttons">
            <wa-button v-if="quota.canRefresh.value" size="small" variant="brand" appearance="outlined" :loading="quota.refreshing.value" :disabled="quota.refreshing.value" @click="quota.refresh()"><wa-icon slot="start" name="arrow-rotate-right"></wa-icon>{{ $t('usage.refreshNow') }}</wa-button>
            <wa-button v-if="quota.externalLink.value" size="small" variant="brand" appearance="outlined" :href="quota.externalLink.value.url" target="_blank" rel="noopener"><wa-icon slot="start" name="up-right-from-square"></wa-icon>{{ quota.externalLink.value.label }}</wa-button>
        </div>
    </div>
</template>

<style scoped src="./quotaTooltip.css"></style>

<style scoped>
.quota-stale-header {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    font-weight: var(--wa-font-weight-bold);
}

.quota-stale-header-icon {
    color: var(--wa-color-warning);
}
</style>
