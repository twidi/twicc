<script setup>
// One view's list in the Orchestration tab: its rows in a VirtualScroller (only the rows near the viewport are
// mounted), and the two scroll-to-edge buttons. The panel builds the rows (OrchestrationPanel.vue) and renders the
// rows that belong to one view through the ``row`` slot (the cards, the "Spawned by" line, the hidden-session note);
// this component renders the others (the header, the loading / empty states, the empty lines, the error banner).
// The list is its own scroll container in every layout. Spec: docs/plans/2026-12-09-orchestration-virtual-scroller-design.md.
import { ref, computed, toRef, useId } from 'vue'
import VirtualScroller from '../virtual-scroller/VirtualScroller.vue'
import OrchestrationHeader from './OrchestrationHeader.vue'
import AppTooltip from '../ui/AppTooltip.vue'
import { useVisibleComputed } from './useVisibleComputed.js'

const props = defineProps({
    // 'sessions' | 'agents', set as the scroller's ``data-view``.
    name: { type: String, required: true },
    items: { type: Array, required: true },
    // The panel shows this view (frozen with the panel while the tab is hidden): the edge buttons render.
    shown: { type: Boolean, default: false },
    // The panel is visible and shows this view: the overflow check runs.
    active: { type: Boolean, default: false },
    // The header's props and listeners for a ``header`` row (narrow pane), else ``null``.
    header: { type: Object, default: null },
})

const scroller = ref(null)
const rowKey = item => item.key

// The look of a row's wrapper. Vertical spacing lives in the rows (the scroller lays them out from 0): the list's
// padding in the first and last rows, and the gap above every other row. A card owns its gap (treeNode.css),
// except the tree's first card, which follows the rows before it like any other row. The header row, when present,
// spans the list's width and comes before the list's padding.
function rowClass(item, index) {
    const start = props.items[0]?.type === 'header' ? 1 : 0
    return {
        'orch-row--header': item.type === 'header',
        'orch-row--node': item.type === 'node',
        'orch-row--first': index === start,
        'orch-row--last': index === props.items.length - 1,
        'orch-row--spaced': index > start && (item.type !== 'node' || item.isFirst),
    }
}

// ── Scroll-to-edge buttons ──────────────────────────────────────────────────
// Shown only when the list actually scrolls, and only in the shown view. Each list has its own scroller, which keeps
// its own position when hidden and shown again, and its own button ids.
const scrollBottomButtonId = useId()
const scrollTopButtonId = useId()
const visibleComputed = useVisibleComputed(toRef(props, 'active'))
const hasOverflow = visibleComputed(() => !!scroller.value && scroller.value.scrollableHeight > scroller.value.viewportHeight + 1, false)
// The "scroll to bottom" button floats at the top of the list: under the header row when there is one (its measured
// height, 0 until measured), not over the header's Refresh button. A computed: the button re-renders only when the
// offset changes.
const headerRowHeight = computed(() => (props.items[0]?.type === 'header' ? (scroller.value?.getItemHeight('header') ?? 0) : 0))

// The bottom: rows not measured yet count at the estimated height, so one scroll to the estimated bottom can stop
// short of the real one once the last rows mount and measure. ``scrollToEdge`` jumps, waits for the heights to
// settle and checks, until the bottom holds. It jumps without animation: the scroller gives no end signal for a
// smooth scroll (a smooth scroll followed by a settle would need a ``scrollend`` listener with user-scroll and
// no-scroll guards). The top sits at 0 whatever the heights: a smooth scroll lands there.
function scrollListTo(toBottom) {
    if (toBottom) scroller.value?.scrollToEdge('bottom')
    else scroller.value?.scrollToTop({ behavior: 'smooth' })
}
</script>

<template>
    <VirtualScroller
        ref="scroller"
        class="orch-list"
        :data-view="name"
        :items="items"
        :item-key="rowKey"
        :min-item-height="120"
        :follow-bottom="false"
        prevent-auto-scroll-to-bottom
        keep-anchor-on-items-change
    >
        <template #before>
            <!-- Edge-to-edge scroll buttons, only when the list scrolls: "down" floats over the top-right corner of the
                 list and scrolls away with it (no room taken); "up" follows the last row. -->
            <Transition name="orch-scroll-fade">
                <wa-button
                    v-if="shown && hasOverflow"
                    :id="scrollBottomButtonId"
                    class="orch-scroll-btn orch-scroll-btn--top floating-over-text"
                    :style="{ '--orch-header-row-height': `${headerRowHeight}px` }"
                    size="small"
                    variant="neutral"
                    appearance="filled"
                    :aria-label="$t('session.orchestration.scrollBottom')"
                    @click="scrollListTo(true)"
                >
                    <wa-icon name="arrow-down"></wa-icon>
                </wa-button>
            </Transition>
            <AppTooltip
                v-if="shown && hasOverflow"
                :for="scrollBottomButtonId"
                placement="left"
            >{{ $t('session.orchestration.scrollBottom') }}</AppTooltip>
        </template>
        <template #default="{ item, index }">
            <div class="orch-row" :class="rowClass(item, index)">
                <OrchestrationHeader v-if="item.type === 'header'" v-bind="header" />
                <div
                    v-else-if="item.type === 'state'"
                    class="orch-state"
                    :class="{ 'orch-state-empty': item.state === 'empty' }"
                >
                    <wa-spinner v-if="item.state === 'loading'"></wa-spinner>
                    <wa-icon v-else :name="item.icon"></wa-icon>
                    <span>{{ $t(item.message) }}</span>
                </div>
                <div v-else-if="item.type === 'empty-line'" class="orch-empty-line">
                    <wa-icon :name="item.icon"></wa-icon>
                    {{ $t(item.message) }}
                </div>
                <!-- A failed read never replaces a tree already shown: the banner is a row above it. -->
                <wa-callout v-else-if="item.type === 'error'" variant="danger" size="small">
                    <wa-icon slot="icon" name="triangle-exclamation"></wa-icon>
                    {{ $t(item.message) }}
                </wa-callout>
                <slot v-else name="row" :item="item" />
            </div>
        </template>
        <template #after>
            <Transition name="orch-scroll-fade">
                <wa-button
                    v-if="shown && hasOverflow"
                    :id="scrollTopButtonId"
                    class="orch-scroll-btn orch-scroll-btn--bottom floating-over-text"
                    size="small"
                    variant="neutral"
                    appearance="filled"
                    :aria-label="$t('session.orchestration.scrollTop')"
                    @click="scrollListTo(false)"
                >
                    <wa-icon name="arrow-up"></wa-icon>
                </wa-button>
            </Transition>
            <AppTooltip
                v-if="shown && hasOverflow"
                :for="scrollTopButtonId"
                placement="left"
            >{{ $t('session.orchestration.scrollTop') }}</AppTooltip>
        </template>
    </VirtualScroller>
</template>

<style scoped>
/* The list's scroller is the scroll container of its rows (and the anchor of the floating "scroll to bottom"
   button: the scroller is ``position: relative``). The rows are laid out from 0: the vertical spacing lives in the
   rows (``.orch-row--*``), only the horizontal padding sits here. */
.orch-list {
    flex: 1;
    min-height: 0;
    padding-inline: var(--wa-space-m);
}

/* The header row spans the whole width, like the header above the list in a wide pane. */
.orch-row--header {
    margin-inline: calc(-1 * var(--wa-space-m));
}

.orch-row--first {
    padding-top: var(--wa-space-m);
}

.orch-row--last {
    padding-bottom: var(--wa-space-m);
}

/* The gap above a row that is not a card (a card owns its gap, see treeNode.css) or that is the tree's first card. */
.orch-row--spaced {
    padding-top: var(--wa-space-s);
}

.orch-row--node {
    line-height: 1.5;
}

.orch-empty-line {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--wa-space-xs);
    padding: var(--wa-space-m);
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}

.orch-state {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--wa-space-s);
    height: 200px;
    color: var(--wa-color-text-quiet);
}

.orch-state-empty {
    flex-direction: column;
    font-size: var(--wa-font-size-l);
}

/* Scroll-to-edge buttons: same look as the Plan tab's "scroll to top" (FilePane.vue
   .preview-action-btn / .preview-scroll-top-btn, scoped there, hence repeated here): a small round
   button, subtle at rest and solid on hover, on the translucent .floating-over-text surface
   (styles/transcript-tokens.css). Unlike it, they sit in the list's scroller, right-aligned. */
.orch-scroll-btn {
    align-self: flex-end;
    flex: none;
    opacity: 0.6;
    transition: opacity 0.15s ease;
}
/* The top button ("scroll to bottom") takes no line of its own: it floats over the top-right corner of the
   list, in the first row's padding band (under the header row, if any), and scrolls away with the list. */
.orch-scroll-btn--top {
    position: absolute;
    top: calc(var(--orch-header-row-height, 0px) + var(--wa-space-2xs));
    right: var(--wa-space-2xs);
    z-index: 2;
}
/* The bottom button ("scroll to top") follows the last row: the same gap above it as between rows (the last row
   ends with the list's bottom padding), and the list's bottom padding below it. */
.orch-scroll-btn--bottom {
    margin-top: calc(var(--wa-space-s) - var(--wa-space-m));
    margin-bottom: var(--wa-space-m);
}
.orch-scroll-btn:hover {
    opacity: 1;
}
.orch-scroll-btn::part(base) {
    border-radius: 50%;
    aspect-ratio: 1;
    padding: 0;
}
.orch-scroll-fade-enter-active,
.orch-scroll-fade-leave-active {
    transition: opacity 0.2s ease;
}
.orch-scroll-fade-enter-from,
.orch-scroll-fade-leave-to {
    opacity: 0 !important;
}
</style>
