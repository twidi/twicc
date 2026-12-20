<script setup>
// How full the session's context window is: a ring with the percentage, and a tooltip with the
// window's size. It sits in the composer, beside the agent-settings chip.
import { computed, useId } from 'vue'
import { useI18n } from 'vue-i18n'
import { useDataStore } from '../../stores/data'
import { getProviderHelpers } from '../../providers'
import AppTooltip from '../ui/AppTooltip.vue'

const props = defineProps({
    sessionId: { type: String, required: true },
})

const { t } = useI18n()
const store = useDataStore()
const session = computed(() => store.getSession(props.sessionId))
const ringId = `context-usage-ring-${useId()}`

// The session's effective context_max (the store getter applies the auto-force-to-1M rule when
// usage exceeds 85% of the 200K window with no active process).
const contextMax = computed(() => store.getEffectiveContextMax(props.sessionId))

const contextUsagePercentage = computed(() => {
    const usage = session.value?.context_usage
    if (usage == null) return null
    return Math.round((usage / contextMax.value) * 100)
})

// Resolve the choice label through the session's own provider helpers so non-Claude providers can
// render their own ``context_max`` choice catalogue (e.g. "272K" for gpt-5). Falls back to a rounded
// "XK" label when the helper returns nothing.
const contextUsageTooltip = computed(() => {
    const helpers = getProviderHelpers(session.value?.provider)
    const label = helpers?.getChoiceLabel('context_max', contextMax.value) || `${Math.round(contextMax.value / 1000)}K`
    return t('session.stats.context.usageTooltip', { maximum: label })
})

const contextUsageColor = computed(() => {
    const pct = contextUsagePercentage.value
    if (pct == null) return null
    if (pct > 70) return 'var(--wa-color-danger)'
    if (pct > 50) return 'var(--wa-color-warning)'
    return 'var(--glow-context-ring)'
})
</script>

<template>
    <template v-if="contextUsagePercentage != null">
        <wa-progress-ring
            :id="ringId"
            class="context-usage-ring"
            :value="Math.min(contextUsagePercentage, 100)"
            :style="{ '--indicator-color': contextUsageColor }"
        ><span class="wa-font-weight-bold">{{ contextUsagePercentage }}%</span></wa-progress-ring>
        <AppTooltip :for="ringId">{{ contextUsageTooltip }}</AppTooltip>
    </template>
</template>

<style scoped>
.context-usage-ring {
    --size: 2rem;
    --track-width: 3px;
    font-size: var(--wa-font-size-2xs);
    flex-shrink: 0;
}
</style>
