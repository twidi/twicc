// useProviderQuota.js - The usage quota readings of one provider, shared by
// the sidebar's quota card and the home's quota modules (UsageQuotaCard,
// UsageQuotaDetails). It reads the provider's store (`usage`, pushed by the
// `usage_updated` WebSocket message) and derives what both views show: the 5h
// and 7d quotas with their colors, costs and burn chips, the extra usage, the
// staleness of the data, and the manual refresh.
import { computed, onScopeDispose, ref, toValue } from 'vue'
import { useI18n } from 'vue-i18n'
import { SESSION_TIME_FORMAT } from '../constants'
import { getProviderHelpers, getProviderLabel, getProviderStore, getRegisteredProviders } from '../providers'
import { useSettingsStore } from '../stores/settings'
import { formatDate } from '../utils/date'
import { formatBurnChip, formatExtraUsageAmount, getUsageRingColor } from '../utils/usage'

/** Data older than this is flagged as stale. */
const STALE_THRESHOLD_MS = 15 * 60 * 1000
/** How often the staleness is re-evaluated. */
const STALE_CHECK_INTERVAL_MS = 60 * 1000

// Safety net: clear the refresh spinner if no manual usage_updated arrives
// (e.g. a WS hiccup) within the backend's worst-case refresh window (SDK
// refresh timeout is 30s; 40s leaves margin).
const USAGE_REFRESH_SAFETY_MS = 40000

// One clock for every reader: a minute tick that re-evaluates the staleness,
// running only while at least one reader is alive.
const staleNow = ref(Date.now())
let staleReaders = 0
let staleTimer = null
function useStaleClock() {
    if (staleReaders++ === 0) {
        staleNow.value = Date.now()
        staleTimer = setInterval(() => { staleNow.value = Date.now() }, STALE_CHECK_INTERVAL_MS)
    }
    onScopeDispose(() => {
        if (--staleReaders === 0) {
            clearInterval(staleTimer)
            staleTimer = null
        }
    })
    return staleNow
}

/**
 * The enabled providers that expose a usage quota (`helpers.tracksUsage()`),
 * in registry order.
 */
export function useUsageProviders() {
    const settingsStore = useSettingsStore()
    return computed(() => {
        const enabled = new Set(settingsStore.enabledProviders)
        return getRegisteredProviders().filter(
            provider => enabled.has(provider) && getProviderHelpers(provider).tracksUsage()
        )
    })
}

/** Whether a provider has usage data to show (the source can be OAuth credentials or a local file). */
export function providerHasUsage(provider) {
    const usage = provider ? getProviderStore(provider)?.usage : null
    return !!(usage?.raw && usage.computed)
}

/**
 * The inline usage times (last update, resets) honor the global "session
 * time format" setting, as the session list does: relative short/narrow, or an
 * absolute clock/date under the "time" setting.
 */
export function useUsageTimeFormat() {
    const settingsStore = useSettingsStore()
    const useRelativeTime = computed(() =>
        settingsStore.getSessionTimeFormat === SESSION_TIME_FORMAT.RELATIVE_SHORT ||
        settingsStore.getSessionTimeFormat === SESSION_TIME_FORMAT.RELATIVE_NARROW
    )
    const relativeFormat = computed(() =>
        settingsStore.getSessionTimeFormat === SESSION_TIME_FORMAT.RELATIVE_SHORT ? 'short' : 'narrow'
    )
    // Absolute rendering of a JS Date under the "time" setting (formatDate takes seconds).
    function formatAbsolute(date) {
        return date ? formatDate(date.getTime() / 1000, { smart: true }) : ''
    }
    return { useRelativeTime, relativeFormat, formatAbsolute }
}

/** The reset date of a quota (now when the period has not started). */
export function resetsAtToDate(resetsAt) {
    return resetsAt ? new Date(resetsAt) : new Date()
}

/** The extra usage resets with the month. */
export function extraUsageResetDate() {
    const now = new Date()
    return new Date(now.getFullYear(), now.getMonth() + 1, 1)
}

/**
 * @param {import('vue').MaybeRefOrGetter<?string>} provider - the provider id.
 */
export function useProviderQuota(provider) {
    const { t, locale } = useI18n()
    const settingsStore = useSettingsStore()
    const now = useStaleClock()

    const providerId = computed(() => toValue(provider) ?? null)
    const helpers = computed(() => providerId.value ? getProviderHelpers(providerId.value) : null)
    const store = computed(() => providerId.value ? getProviderStore(providerId.value) : null)
    const label = computed(() => providerId.value ? getProviderLabel(providerId.value) : null)
    const externalLink = computed(() => helpers.value?.getUsageExternalLink() ?? null)

    const quotaComputed = computed(() => store.value?.usage?.computed ?? null)

    const fiveHour = computed(() => settingsStore.isFiveHourUsageHidden ? null : quotaComputed.value?.fiveHour ?? null)
    const sevenDay = computed(() => quotaComputed.value?.sevenDay ?? null)
    const fiveHourCost = computed(() => quotaComputed.value?.fiveHourCost ?? null)
    const sevenDayCost = computed(() => quotaComputed.value?.sevenDayCost ?? null)
    const fiveHourColor = computed(() => getUsageRingColor(fiveHour.value))
    const sevenDayColor = computed(() => getUsageRingColor(sevenDay.value))
    // Burn-rate chip shown at the end of each paced quota bar (5h / 7d).
    const fiveHourChip = computed(() => formatBurnChip(fiveHour.value))
    const sevenDayChip = computed(() => formatBurnChip(sevenDay.value))

    const extraUsage = computed(() => {
        const extra = quotaComputed.value?.extraUsage
        if (!extra || !extra.isEnabled) return null
        // "Only when needed" mode: show if a standard quota is saturated, OR if
        // extra usage was consumed in the last ~hour (fast mode can burn extra
        // credits mid-period before the 5h / 7d quotas reach 100%).
        if (settingsStore.isExtraUsageOnlyWhenNeeded) {
            const fh = fiveHour.value
            const sd = sevenDay.value
            const saturated = (fh && fh.utilization >= 100) || (sd && sd.utilization >= 100)
            if (!saturated && !extra.recentlyActive) return null
        }
        return extra
    })

    const extraColor = computed(() => {
        const extra = extraUsage.value
        if (!extra) return 'var(--wa-color-neutral)'
        // Remaining-only mode (Codex): no utilization to tier on — color reflects
        // whether there's any balance left, not how much of a limit was consumed.
        if (extra.utilization == null && extra.remainingCredits != null) {
            return extra.remainingCredits > 0 ? 'var(--wa-color-success)' : 'var(--wa-color-danger)'
        }
        if (extra.utilization == null) return 'var(--wa-color-neutral)'
        if (extra.utilization >= 75) return 'var(--wa-color-danger)'
        if (extra.utilization >= 50) return 'var(--wa-color-warning)'
        return 'var(--wa-color-success)'
    })

    const extraRingValue = computed(() => {
        const extra = extraUsage.value
        if (!extra || extra.utilization == null) return 0
        return Math.min(extra.utilization, 100)
    })

    // Money figures for the extra usage, when the provider reports a currency
    // alongside the credit counts (Anthropic does, Codex doesn't yet). Null keeps
    // every call site on the bare-credits rendering.
    const extraMoney = computed(() => {
        const extra = extraUsage.value
        if (!extra || !extra.currency) return null
        const used = formatExtraUsageAmount(extra.usedCredits ?? 0, extra.decimalPlaces)
        if (used == null) return null
        return {
            used,
            limit: formatExtraUsageAmount(extra.monthlyLimit, extra.decimalPlaces),
            currency: extra.currency,
        }
    })

    // Chip at the end of the extra-usage bar: the spent amount over its monthly
    // limit ("44.19 EUR / 80") when money figures are available, else the raw
    // percentage.
    const extraChipText = computed(() => {
        const extra = extraUsage.value
        if (!extra || extra.utilization == null) return null
        const money = extraMoney.value
        if (!money) return new Intl.NumberFormat(locale.value, { style: 'percent', maximumFractionDigits: 0 }).format(extra.utilization / 100)
        return money.limit != null
            ? `${money.used} ${money.currency} / ${money.limit}`
            : `${money.used} ${money.currency}`
    })

    const canCyclePeriod = computed(() => !!fiveHour.value && !!sevenDay.value)

    /**
     * The QuotaTooltipContent props of a period. Without the asked period, the
     * other one (the sidebar's tooltips cycle between both).
     *
     * @param {'five-hour'|'seven-day'} period
     */
    function periodData(period) {
        const isSevenDay = period === 'seven-day' ? !!sevenDay.value : !fiveHour.value
        return {
            quota: isSevenDay ? sevenDay.value : fiveHour.value,
            cost: isSevenDay ? sevenDayCost.value : fiveHourCost.value,
            color: isSevenDay ? sevenDayColor.value : fiveHourColor.value,
            periodLabel: isSevenDay ? t('usage.period.sevenDays') : t('usage.period.fiveHours'),
            periodShort: isSevenDay ? t('usage.period.sevenDaysShort') : t('usage.period.fiveHoursShort'),
            roundToHour: isSevenDay,
        }
    }

    const fetchedDate = computed(() => {
        const fetchedAt = quotaComputed.value?.fetchedAt
        return fetchedAt ? new Date(fetchedAt) : null
    })
    const isStale = computed(() => !!fetchedDate.value && (now.value - fetchedDate.value.getTime()) > STALE_THRESHOLD_MS)
    const lastUpdateFormatted = computed(() => {
        const date = fetchedDate.value
        if (!date) return '?'
        return date.toLocaleString(locale.value, {
            day: '2-digit',
            month: '2-digit',
            year: 'numeric',
            hour: '2-digit',
            minute: '2-digit',
        })
    })

    // Manual usage refresh is a per-provider capability: the helper exposes
    // ``supportsUsageRefresh()`` (gates the "Refresh now" button) and
    // ``requestUsageRefresh()`` (fires the provider's own check_usage WS action).
    // On macOS the background loop never auto-refreshes the Claude OAuth token
    // (it would pop an unprompted Keychain dialog), so the data goes stale once
    // the token expires: the button lets the user refresh deliberately. The
    // spinner shows until the matching usage_updated (reason === 'manual').
    const canRefresh = computed(() => helpers.value?.supportsUsageRefresh() ?? false)
    const refreshing = computed(() => store.value?.usageRefreshing ?? false)
    let refreshTimer = null
    async function refresh() {
        const providerHelpers = helpers.value
        const providerStore = store.value
        if (!providerHelpers || !providerStore || providerStore.usageRefreshing || !providerHelpers.supportsUsageRefresh()) return
        providerStore.setUsageRefreshing(true)
        if (refreshTimer) clearTimeout(refreshTimer)
        refreshTimer = setTimeout(() => providerStore.setUsageRefreshing(false), USAGE_REFRESH_SAFETY_MS)
        await providerHelpers.requestUsageRefresh()
    }
    onScopeDispose(() => {
        if (refreshTimer) clearTimeout(refreshTimer)
    })

    return {
        providerId,
        label,
        externalLink,
        quotaComputed,
        fiveHour,
        sevenDay,
        fiveHourCost,
        sevenDayCost,
        fiveHourColor,
        sevenDayColor,
        fiveHourChip,
        sevenDayChip,
        extraUsage,
        extraColor,
        extraRingValue,
        extraMoney,
        extraChipText,
        canCyclePeriod,
        periodData,
        fetchedDate,
        isStale,
        lastUpdateFormatted,
        canRefresh,
        refreshing,
        refresh,
    }
}
