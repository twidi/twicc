<script setup>
// UsageQuotaCard.vue - The compact usage quota card of one provider, as the
// sidebar footer shows it: a header (provider, last update, stale warning),
// then one bar row per quota (5h, 7d, extra usage). Each row opens its
// detailed tooltip (QuotaTooltipContent, QuotaExtraUsageContent).
//
// Used by the sidebar footer (one provider at a time, which the user can cycle:
// `canCycleProvider`) and by the home's "Usage quotas" module (one card per
// provider). The readings come from useProviderQuota().
import { computed, ref, useId } from 'vue'
import { useSettingsStore } from '../../stores/settings'
import { getProviderIcon } from '../../providers'
import { extraUsageResetDate, resetsAtToDate, useProviderQuota, useUsageTimeFormat } from '../../composables/useProviderQuota'
import { formatCreditCount } from '../../utils/usage'
import AppTooltip from '../ui/AppTooltip.vue'
import ProviderIcon from '../ui/ProviderIcon.vue'
import QuotaTooltipContent from '../app/QuotaTooltipContent.vue'
import QuotaExtraUsageContent from './QuotaExtraUsageContent.vue'
import QuotaStaleContent from './QuotaStaleContent.vue'

const props = defineProps({
    provider: { type: String, required: true },
    /** The header and the tooltips offer to show the next provider (`cycle-provider`). */
    canCycleProvider: { type: Boolean, default: false },
    /** Placement of the row tooltips. */
    tooltipPlacement: { type: String, default: 'right' },
})

const emit = defineEmits(['cycle-provider', 'open-graph'])

const settingsStore = useSettingsStore()
const quota = useProviderQuota(() => props.provider)
const { label, externalLink, fiveHour, sevenDay, fiveHourCost, sevenDayCost, fiveHourColor, sevenDayColor,
    fiveHourChip, sevenDayChip, extraUsage, extraColor, extraRingValue, extraChipText, canCyclePeriod,
    periodData, fetchedDate, isStale } = quota
const { useRelativeTime, relativeFormat, formatAbsolute } = useUsageTimeFormat()

const providerIcon = computed(() => getProviderIcon(props.provider))
const showCosts = computed(() => settingsStore.areCostsShown)

// Unique anchors: several cards can live in the page (the sidebar, the home).
const uid = useId()
const ids = {
    provider: `${uid}-provider`,
    stale: `${uid}-stale`,
    fiveHour: `${uid}-five-hour`,
    sevenDay: `${uid}-seven-day`,
    extra: `${uid}-extra`,
}

// Tooltip trigger: a pointer that hovers keeps hover/focus; a touch pointer uses
// click only, so a tap toggles the tooltip (re-tapping the same row hides it,
// freeing the view to reach another row). Mixing hover with click on touch would
// race (synthetic mouseover re-shows what the click just hid), hence click-only.
//
// The condition is the pointer's hover capability, NOT the viewport width: a wide
// touch screen (unfolded foldable, tablet) would otherwise keep the hover trigger,
// where the tap-emulated mouseover opens the tooltip and nothing ever closes it —
// the sticky :hover stays on the anchor, so wa-tooltip's mouseout handler returns
// before it schedules the hide.
const tooltipTrigger = computed(() => (settingsStore.isTouchDevice ? 'click' : 'hover focus'))

// Each row's tooltip can cycle to the other period; it opens on its own row's period.
const fiveHourTooltipPeriod = ref('five-hour')
const sevenDayTooltipPeriod = ref('seven-day')
const fiveHourTooltipData = computed(() => periodData(fiveHourTooltipPeriod.value))
const sevenDayTooltipData = computed(() => periodData(sevenDayTooltipPeriod.value))
function resetTooltipPeriod(event, period) {
    if (event.target.localName !== 'wa-tooltip') return
    if (period === 'five-hour') fiveHourTooltipPeriod.value = period
    else sevenDayTooltipPeriod.value = period
}

// Inline style for a burn chip: severity-tinted fill + severity text (read through a variable,
// so a stylesheet rule can still darken the text for one severity).
function burnChipStyle(color) {
    return { '--chip-color': color, background: `color-mix(in srgb, ${color} 20%, transparent)` }
}
// Text nudged per severity and scheme (all tuned by eye): light, the yellow is too pale (a lot), the
// green and the red a little; dark, the green and the red are a little too deep.
function burnChipClass(color) {
    return {
        'usage-burn-chip-warning': color === 'var(--wa-color-warning)',
        'usage-burn-chip-success': color === 'var(--wa-color-success)',
        'usage-burn-chip-danger': color === 'var(--wa-color-danger)',
    }
}

// Bar width helpers (clamped percentages) for the dual usage/time lanes.
function usageLaneWidth(period) {
    return `${Math.min(period?.utilization ?? 0, 100)}%`
}
function timeLaneWidth(period) {
    return `${Math.max(0, Math.min(period?.timePct ?? 0, 100))}%`
}
</script>

<template>
    <div class="usage-card">
        <div class="usage-header">
            <div
                :id="ids.provider"
                class="usage-provider-group"
                :class="{ 'usage-provider-group-clickable': canCycleProvider }"
                @click="canCycleProvider && emit('cycle-provider')"
            >
                <ProviderIcon
                    v-if="providerIcon"
                    class="usage-provider-icon"
                    :provider="provider"
                />
                <span class="usage-provider-name">{{ label }}</span>
                <wa-icon v-if="canCycleProvider" class="usage-switch" name="arrow-right-arrow-left"></wa-icon>
            </div>
            <AppTooltip :for="ids.provider" hoist>
                <div class="usage-provider-tooltip">
                    <span class="usage-provider-tooltip-name">{{ $t('usage.provider.label', { provider: label }) }}</span>
                    <span v-if="canCycleProvider" class="usage-provider-tooltip-hint">{{ $t('usage.provider.next') }}</span>
                </div>
            </AppTooltip>
            <div class="usage-header-when">
                <wa-icon v-if="isStale" :id="ids.stale" name="triangle-exclamation" class="quota-stale-icon"></wa-icon>
                <span v-if="fetchedDate" class="usage-when-time">
                    <wa-relative-time v-if="useRelativeTime" :date.prop="fetchedDate" :format="relativeFormat" numeric="always" sync></wa-relative-time>
                    <template v-else>{{ formatAbsolute(fetchedDate) }}</template>
                </span>
            </div>
            <AppTooltip v-if="isStale" :for="ids.stale" hoist force interactive :placement="tooltipPlacement" :trigger="tooltipTrigger">
                <QuotaStaleContent :quota="quota" />
            </AppTooltip>
        </div>
        <div :id="ids.fiveHour" class="usage-quota" v-if="fiveHour">
            <div class="usage-bar">
                <div class="usage-lane">
                    <div class="usage-lane-fill" :style="{ width: usageLaneWidth(fiveHour), '--usage-fill': fiveHourColor }"></div>
                </div>
                <div class="usage-lane">
                    <div class="usage-lane-fill usage-lane-time" :style="{ width: timeLaneWidth(fiveHour) }"></div>
                    <template v-if="fiveHourCost && fiveHourCost.cutoffPct != null">
                        <div class="usage-cutoff-hatch" :style="{ left: fiveHourCost.cutoffPct + '%' }"></div>
                        <div class="usage-cutoff-tick" :style="{ left: fiveHourCost.cutoffPct + '%' }"></div>
                    </template>
                </div>
            </div>
            <span v-if="fiveHourChip" class="usage-burn-chip" :class="burnChipClass(fiveHourColor)" :style="burnChipStyle(fiveHourColor)">{{ fiveHourChip.text }}</span>
            <div class="usage-quota-info">
                <span class="usage-quota-label">{{ $t('usage.period.fiveHoursShort') }}</span>
                <span v-if="fiveHour.resetsAt" class="usage-quota-reset">
                    <wa-relative-time v-if="useRelativeTime" :date.prop="resetsAtToDate(fiveHour.resetsAt)" :format="relativeFormat" numeric="always" sync></wa-relative-time>
                    <template v-else>{{ formatAbsolute(resetsAtToDate(fiveHour.resetsAt)) }}</template>
                </span>
            </div>
        </div>
        <AppTooltip v-if="fiveHour" :for="ids.fiveHour" hoist force interactive :keep-open-on="ids.provider" class="quota-tooltip-wide" :placement="tooltipPlacement" :trigger="tooltipTrigger" @wa-show="resetTooltipPeriod($event, 'five-hour')">
            <QuotaTooltipContent
                v-bind="fiveHourTooltipData"
                :provider="provider"
                :provider-label="label"
                :can-cycle-provider="canCycleProvider"
                :can-cycle-period="canCyclePeriod"
                :show-costs="showCosts"
                :external-link="externalLink"
                @cycle-provider="emit('cycle-provider')"
                @cycle-period="fiveHourTooltipPeriod = fiveHourTooltipData.roundToHour ? 'five-hour' : 'seven-day'"
                @open-graph="emit('open-graph', fiveHourTooltipData.roundToHour ? 'seven-day' : 'five-hour')"
            />
        </AppTooltip>
        <div :id="ids.sevenDay" class="usage-quota" v-if="sevenDay">
            <div class="usage-bar">
                <div class="usage-lane">
                    <div class="usage-lane-fill" :style="{ width: usageLaneWidth(sevenDay), '--usage-fill': sevenDayColor }"></div>
                </div>
                <div class="usage-lane">
                    <div class="usage-lane-fill usage-lane-time" :style="{ width: timeLaneWidth(sevenDay) }"></div>
                    <template v-if="sevenDayCost && sevenDayCost.cutoffPct != null">
                        <div class="usage-cutoff-hatch" :style="{ left: sevenDayCost.cutoffPct + '%' }"></div>
                        <div class="usage-cutoff-tick" :style="{ left: sevenDayCost.cutoffPct + '%' }"></div>
                    </template>
                </div>
            </div>
            <span v-if="sevenDayChip" class="usage-burn-chip" :class="burnChipClass(sevenDayColor)" :style="burnChipStyle(sevenDayColor)">{{ sevenDayChip.text }}</span>
            <div class="usage-quota-info">
                <span class="usage-quota-label">{{ $t('usage.period.sevenDaysShort') }}</span>
                <span v-if="sevenDay.resetsAt" class="usage-quota-reset">
                    <wa-relative-time v-if="useRelativeTime" :date.prop="resetsAtToDate(sevenDay.resetsAt)" :format="relativeFormat" numeric="always" sync></wa-relative-time>
                    <template v-else>{{ formatAbsolute(resetsAtToDate(sevenDay.resetsAt)) }}</template>
                </span>
            </div>
        </div>
        <AppTooltip v-if="sevenDay" :for="ids.sevenDay" hoist force interactive :keep-open-on="ids.provider" class="quota-tooltip-wide" :placement="tooltipPlacement" :trigger="tooltipTrigger" @wa-show="resetTooltipPeriod($event, 'seven-day')">
            <QuotaTooltipContent
                v-bind="sevenDayTooltipData"
                :provider="provider"
                :provider-label="label"
                :can-cycle-provider="canCycleProvider"
                :can-cycle-period="canCyclePeriod"
                :show-costs="showCosts"
                :external-link="externalLink"
                @cycle-provider="emit('cycle-provider')"
                @cycle-period="sevenDayTooltipPeriod = sevenDayTooltipData.roundToHour ? 'five-hour' : 'seven-day'"
                @open-graph="emit('open-graph', sevenDayTooltipData.roundToHour ? 'seven-day' : 'five-hour')"
            />
        </AppTooltip>
        <div :id="ids.extra" class="usage-quota" v-if="extraUsage">
            <div class="usage-bar usage-bar-extra">
                <div v-if="extraUsage.utilization != null" class="usage-lane usage-lane-solo">
                    <div class="usage-lane-fill" :style="{ width: extraRingValue + '%', '--usage-fill': extraColor }"></div>
                </div>
                <span v-else-if="extraUsage.remainingCredits != null" class="usage-balance">
                    <span class="usage-balance-dot" :style="{ background: extraColor }"></span>{{ $t('usage.extra.credits', { count: formatCreditCount(Math.round(extraUsage.remainingCredits)) }, Math.round(extraUsage.remainingCredits)) }}
                </span>
            </div>
            <span v-if="extraChipText" class="usage-burn-chip usage-burn-chip-neutral">{{ extraChipText }}</span>
            <div class="usage-quota-info">
                <span class="usage-quota-label">{{ $t('usage.extra.label') }}</span>
                <span v-if="extraUsage.utilization != null" class="usage-quota-reset">
                    <wa-relative-time v-if="useRelativeTime" :date.prop="extraUsageResetDate()" :format="relativeFormat" numeric="always" sync></wa-relative-time>
                    <template v-else>{{ formatAbsolute(extraUsageResetDate()) }}</template>
                </span>
            </div>
        </div>
        <AppTooltip v-if="extraUsage" :for="ids.extra" hoist force interactive :placement="tooltipPlacement" :trigger="tooltipTrigger">
            <QuotaExtraUsageContent :quota="quota" />
        </AppTooltip>
    </div>
</template>

<style scoped>
.usage-card {
    display: flex;
    flex-direction: column;
}

.usage-header {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    padding: var(--wa-space-3xs) 0;
}

/* Provider icon + name + switch icon: one clickable group that cycles providers. */
.usage-provider-group {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    min-width: 0;
    padding: var(--wa-space-3xs) var(--wa-space-2xs);
    margin: calc(-1 * var(--wa-space-3xs)) calc(-1 * var(--wa-space-2xs));
    border-radius: var(--wa-border-radius-m);
    transition: background 0.12s;
}
.usage-provider-group-clickable {
    cursor: pointer;
}
.usage-provider-group-clickable:hover {
    background: var(--wa-color-neutral-fill-quiet);
}

.usage-provider-name {
    font-size: var(--wa-font-size-xs);
    font-weight: var(--wa-font-weight-semibold);
    color: var(--wa-color-text-normal);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

.usage-switch {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
    transition: color 0.12s;
}
.usage-provider-group-clickable:hover .usage-switch {
    color: var(--wa-color-text-normal);
}

.usage-header-when {
    margin-left: auto;
    display: flex;
    align-items: center;
    gap: var(--wa-space-3xs);
}

.usage-when-time {
    font-size: var(--wa-font-size-2xs);
    color: var(--wa-color-text-quiet);
}

.usage-quota {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    max-width: 100%;
    padding: var(--wa-space-3xs) 0;
    position: relative;
}
.usage-quota + .usage-quota {
    border-top: 1px solid var(--divider-color);
}

/* Hover-safe bridge for the interactive quota tooltips.
 *
 * These tooltips hold buttons ("View graph", the external link) on their last
 * row, i.e. right at the ~8px gap wa-tooltip leaves between the anchor and the
 * tooltip body (its `distance` default). To reach a button the pointer must
 * cross that gap. wa-tooltip bridges it with its own "hover-bridge" — but that
 * bridge is a `position: fixed` element clipped via `clip-path` to viewport
 * coordinates from getBoundingClientRect(), while the tooltip body itself is
 * rendered in the browser top layer (native popover). The two only line up when
 * nothing displaces the fixed element: any ancestor establishing a containing
 * block for fixed descendants (a page-level `filter`/`transform`, e.g. injected
 * by an extension such as Dark Reader) or fractional display scaling shifts the
 * bridge off the gap, so the tooltip is dismissed the instant the pointer leaves
 * the ring — before it reaches the buttons. Reported by users on Chromium; not
 * reproducible on a plain 100%/integer-DPR setup.
 *
 * In the sidebar on desktop the quota tooltips are placed to the right of their
 * row, so the gap to bridge is on the right edge. Extending the anchor's own
 * hit-area rightward keeps `anchor:matches(':hover')` true across the gap (the
 * condition wa-tooltip re-checks on mouseout), independent of that coordinate
 * math. The strip is transparent, sits beside the row (never over it), and stays
 * below the top-layer tooltip, so it never blocks the buttons. (On a touch device
 * the tooltip is shown on tap, not on hover, so this bridge is a no-op there.)
 *
 * This strip only covers the row's own height, so it misses a diagonal move
 * towards a button further down a tall tooltip. AppTooltip's `interactive` prop
 * is what actually makes the crossing safe, whatever its shape; the strip stays
 * because it keeps the straight-across move instant, with no timer involved. */
.usage-quota::after,
.quota-stale-icon::after {
    content: '';
    position: absolute;
    top: 0;
    bottom: 0;
    left: 100%;
    /* Slightly wider than the tooltip's 8px distance so it overlaps the
       tooltip body with no bare pixel in between. */
    width: 12px;
}

.usage-provider-icon {
    font-size: var(--wa-font-size-l);
    color: var(--wa-color-text-normal);
    flex: 0 0 auto;
}

.usage-provider-tooltip {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--wa-space-3xs);
}

.usage-provider-tooltip-name {
    font-weight: var(--wa-font-weight-bold);
}

.usage-provider-tooltip-hint {
    font-size: var(--wa-font-size-2xs);
    color: var(--wa-color-text-quiet);
}

/* ── C′ quota bar: dual usage/time lanes + burn chip + stacked meta ── */
.usage-bar {
    flex: 1 1 auto;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 3px;
}

.usage-lane {
    position: relative;
    height: 6px;
    border-radius: var(--wa-border-radius-pill);
    /* The shared track token (neutral-tint.css): one step darker than the light canvas the
       footer sits on (fill-quiet has the canvas's own lightness and vanished there), a lifted
       grey in dark so the unfilled part stays readable on the footer. */
    background: var(--progress-track);
}

.usage-lane-fill {
    position: absolute;
    inset: 0 auto 0 0;
    border-radius: var(--wa-border-radius-pill);
}

/* Severity fills: a gradient from a lighter step of the colour, with a soft glow of it. */
.usage-lane-fill:not(.usage-lane-time) {
    background: linear-gradient(90deg, oklch(from var(--usage-fill) calc(l + 0.08) c h), var(--usage-fill));
    box-shadow: 0 0 0.25rem color-mix(in oklab, var(--usage-fill) 30%, transparent);
}

/* Time-elapsed reference lane — a neutral fill, distinct from the severity-colored
   usage fill. A softer mid grey in light (the loud fill reads too heavy there);
   the near-text light grey in dark (kept, reads well against the dark track). */
.usage-lane-time {
    background: var(--wa-color-neutral-border-loud);
}
html.wa-dark .usage-lane-time {
    background: var(--wa-color-neutral-fill-loud);
}

/* Projected cutoff on the time lane (shown when burning over 100%): the tail of
   the window from the forecast cutoff to the reset is hatched red, with a 2px
   vertical tick marking the exact cutoff point. Same "cutoff" the tooltip reports.
   left is set inline to the cutoff percentage on both. */
.usage-cutoff-hatch {
    position: absolute;
    top: 0;
    bottom: 0;
    right: 0;
    background: repeating-linear-gradient(135deg, var(--wa-color-danger) 0 3px, transparent 3px 7px);
    border-radius: 0 var(--wa-border-radius-pill) var(--wa-border-radius-pill) 0;
    pointer-events: none;
}

.usage-cutoff-tick {
    position: absolute;
    top: -1px;
    bottom: -1px;
    width: 2px;
    border-radius: 1px;
    background: var(--wa-color-danger);
    transform: translateX(-50%);
    pointer-events: none;
    z-index: 1;
}

/* Extra usage has no pace: a single solo lane (Claude %) or a balance readout (Codex). */
.usage-bar-extra {
    justify-content: center;
    min-height: 15px;
}
.usage-lane-solo {
    height: 8px;
}

.usage-balance {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    font-size: var(--wa-font-size-xs);
    font-variant-numeric: tabular-nums;
    color: var(--wa-color-text-normal);
    white-space: nowrap;
}
.usage-balance-dot {
    width: 8px;
    height: 8px;
    border-radius: var(--wa-border-radius-circle);
    flex: 0 0 auto;
}

.usage-burn-chip {
    color: var(--chip-color);
    flex: 0 0 auto;
    font-size: var(--wa-font-size-2xs);
    font-weight: var(--wa-font-weight-bold);
    font-variant-numeric: tabular-nums;
    line-height: 1.4;
    padding: 0 var(--wa-space-2xs);
    border-radius: var(--wa-border-radius-pill);
    white-space: nowrap;
}
.usage-burn-chip-warning {
    color: oklch(from var(--wa-color-warning) 0.38 c h);
}
.usage-burn-chip-success {
    color: oklch(from var(--wa-color-success) calc(l - 0.12) c h);
}
.usage-burn-chip-danger {
    color: oklch(from var(--wa-color-danger) calc(l - 0.08) c h);
}
html.wa-dark .usage-burn-chip-warning {
    color: var(--chip-color);
}
html.wa-dark .usage-burn-chip-success {
    color: oklch(from var(--wa-color-success) calc(l + 0.08) c h);
}
html.wa-dark .usage-burn-chip-danger {
    color: oklch(from var(--wa-color-danger) calc(l + 0.1) c h);
}
.usage-burn-chip-neutral {
    color: var(--wa-color-text-normal);
    background: var(--wa-color-neutral-fill-quiet);
}

/* Two stacked lines (period label + reset time), but the reset line only exists
   once the period has started. Reserve its height and center the block, so a row
   without a reset time keeps the same height (the label stays centered instead of
   jumping up) and the footer no longer resizes when switching provider. */
.usage-quota-info {
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    justify-content: center;
    min-height: calc(1.2 * (var(--wa-font-size-xs) + var(--wa-font-size-2xs)));
    line-height: 1.2;
    flex: 0 0 auto;
}

/* Hide the labels only in a genuinely narrow sidebar. The stacked one-row-per-quota
   layout leaves more horizontal room than the old side-by-side rings, so this kicks
   in much later (150px) than the original ≤13rem breakpoint. Outside the sidebar
   (the home), no `sidebar` container: the labels always show. */
@container sidebar (width <= 150px) {
    .usage-quota-info,
    .usage-provider-name {
        display: none;
    }
}

.usage-quota-label {
    font-size: var(--wa-font-size-xs);
    font-weight: var(--wa-font-weight-bold);
    color: var(--wa-color-text-normal);
}

.usage-quota-reset {
    font-size: var(--wa-font-size-2xs);
    color: var(--wa-color-text-quiet);
}

/* The rich 5h / 7d body sizes the tooltip (wa-tooltip caps it at 30ch by default); it stays
   inside the viewport. */
.quota-tooltip-wide {
    --max-width: min(24rem, calc(100vw - 2rem));
}
/* One even inset all around (the theme's body padding is tighter and uneven). */
.quota-tooltip-wide::part(body) {
    padding: var(--wa-space-m);
}

.quota-stale-icon {
    color: var(--wa-color-warning);
    font-size: var(--wa-font-size-l);
    /* position: relative — see .usage-quota::after (hover-safe tooltip bridge). */
    position: relative;
}
</style>
