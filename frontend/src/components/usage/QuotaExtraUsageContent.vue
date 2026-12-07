<script setup>
// QuotaExtraUsageContent.vue - Body of the extra usage quota tooltip: the
// spent amount (money when the provider gives a currency, else credits), the
// monthly limit and the reset (a percentage-based extra usage), or the
// remaining balance (a balance-only one, Codex), then the provider's usage page.
import { useI18n } from 'vue-i18n'
import { extraUsageResetDate } from '../../composables/useProviderQuota'
import { formatCreditCount, formatResetTime } from '../../utils/usage'

defineProps({
    /** A useProviderQuota() result, with an extra usage to show. */
    quota: { type: Object, required: true },
})

const { locale } = useI18n()
</script>

<template>
    <div class="quota-tooltip">
        <template v-if="quota.extraUsage.value.utilization != null">
            <template v-if="quota.extraMoney.value">
                <div class="quota-tooltip-row"><span class="quota-tooltip-label">{{ $t('usage.extra.used') }}</span><span>{{ quota.extraMoney.value.used }} {{ quota.extraMoney.value.currency }}</span></div>
                <div class="quota-tooltip-row"><span class="quota-tooltip-label">{{ $t('usage.extra.monthlyLimit') }}</span><span><template v-if="quota.extraMoney.value.limit != null">{{ quota.extraMoney.value.limit }} {{ quota.extraMoney.value.currency }}</template><template v-else>?</template></span></div>
                <div class="quota-tooltip-row"><span class="quota-tooltip-label">{{ $t('usage.extra.usage') }}</span><span>{{ new Intl.NumberFormat(locale, { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(quota.extraUsage.value.utilization / 100) }}</span></div>
            </template>
            <template v-else>
                <div class="quota-tooltip-row"><span class="quota-tooltip-label">{{ $t('usage.extra.used') }}</span><span>{{ $t('usage.extra.credits', { count: formatCreditCount(quota.extraUsage.value.usedCredits ?? 0) }, quota.extraUsage.value.usedCredits ?? 0) }}</span></div>
                <div class="quota-tooltip-row"><span class="quota-tooltip-label">{{ $t('usage.extra.monthlyLimit') }}</span><span>{{ $t('usage.extra.credits', { count: formatCreditCount(quota.extraUsage.value.monthlyLimit ?? '?') }, quota.extraUsage.value.monthlyLimit ?? 2) }}</span></div>
            </template>
        </template>
        <template v-else-if="quota.extraUsage.value.remainingCredits != null">
            <div class="quota-tooltip-row"><span class="quota-tooltip-label">{{ $t('usage.extra.remaining') }}</span><span>{{ $t('usage.extra.credits', { count: formatCreditCount(Math.round(quota.extraUsage.value.remainingCredits)) }, Math.round(quota.extraUsage.value.remainingCredits)) }}</span></div>
        </template>
        <div v-if="quota.extraUsage.value.utilization != null" class="quota-tooltip-row"><span class="quota-tooltip-label">{{ $t('usage.extra.reset') }}</span><span>{{ formatResetTime(extraUsageResetDate()) }}</span></div>
        <div class="quota-tooltip-buttons">
            <wa-button v-if="quota.externalLink.value" size="small" variant="brand" appearance="outlined" :href="quota.externalLink.value.url" target="_blank" rel="noopener"><wa-icon slot="start" name="up-right-from-square"></wa-icon>{{ quota.externalLink.value.label }}</wa-button>
        </div>
    </div>
</template>

<style scoped src="./quotaTooltip.css"></style>
