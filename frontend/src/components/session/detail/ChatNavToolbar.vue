<script setup>
/**
 * Transcript navigation toolbar: jump to the extremes, or block by block.
 *
 * The compact toggle stays in the bottom-right corner when its actions open.
 * The chat and the share viewer both use this control.
 */
import { ref } from 'vue'
import { useDisclosureToolbar } from '../../../composables/useDisclosureToolbar.js'
import navigationSvg from '../../../../public/icons/chat-navigation.svg?raw'
import topSvg from '../../../../public/icons/chat-top.svg?raw'
import bottomSvg from '../../../../public/icons/chat-bottom.svg?raw'

const topIcon = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(topSvg)}`
const bottomIcon = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(bottomSvg)}`
const navigationIcon = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(navigationSvg)}`

const props = defineProps({
    navigation: { type: Object, required: true },
    // The scrolling element the toolbar covers. The toolbar is a sibling of the
    // scroller, not a descendant, so a wheel event over it would otherwise find
    // no scrollable ancestor and do nothing — see onWheel.
    scrollElement: { type: Object, default: null },
})

const toolbar = ref(null)
const trigger = ref(null)
const actions = ref(null)
const { opened, open, close, toggle } = useDisclosureToolbar(toolbar, trigger)

function onPointerEnter(event) {
    if (event.pointerType === 'mouse') open(true)
}

function onPointerLeave(event) {
    if (event.pointerType === 'mouse' && !toolbar.value.querySelector(':focus-visible')) close()
}

// Rough line height used to convert a line-based wheel delta into pixels.
const WHEEL_LINE_HEIGHT_PX = 16

/** Forward the wheel to the scroller so the toolbar isn't a dead zone. */
function onWheel(event) {
    // On a short viewport the actions have their own scrollbar.
    const panel = actions.value
    if (panel?.contains(event.target) && panel.scrollHeight > panel.clientHeight) return
    const el = props.scrollElement
    if (!el) return
    const factor = event.deltaMode === 1 ? WHEEL_LINE_HEIGHT_PX : 1
    el.scrollTop += event.deltaY * factor
    event.preventDefault()
}
</script>

<template>
    <div ref="toolbar" class="chat-nav-toolbar" :class="{ 'is-open': opened }" @wheel="onWheel"
        @pointerenter="onPointerEnter" @pointerleave="onPointerLeave">
        <wa-button ref="trigger" class="nav-toggle" size="small" variant="neutral" appearance="filled"
            :aria-label="$t('session.chatNavigation.label')" :title="$t('session.chatNavigation.label')"
            :aria-expanded="opened" @click="toggle">
            <wa-icon :src="navigationIcon"></wa-icon>
        </wa-button>
        <div v-if="opened" ref="actions" class="nav-actions">
            <wa-button-group orientation="vertical" :label="$t('session.chatNavigation.label')">
                <wa-button
                    size="small"
                    variant="neutral"
                    appearance="filled"
                    :title="$t('session.chatNavigation.first')"
                    :disabled="!navigation.canGoTop.value"
                    @click="navigation.goTop()"
                >
                    <wa-icon :src="topIcon"></wa-icon>
                </wa-button>
                <wa-button
                    size="small"
                    variant="neutral"
                    appearance="filled"
                    :title="$t('session.chatNavigation.previous')"
                    :disabled="!navigation.canGoPrev.value"
                    @click="navigation.goPrevToolbarBlock()"
                >
                    <wa-icon :name="navigation.textNavigation.value ? 'angles-up' : 'chevron-up'"></wa-icon>
                </wa-button>
                <wa-button
                    v-if="navigation.textNavigation.value"
                    size="small"
                    variant="neutral"
                    appearance="filled"
                    :title="$t('session.chatNavigation.previousText')"
                    :disabled="!navigation.canGoPrevText.value"
                    @click="navigation.goPrevText()"
                >
                    <wa-icon name="chevron-up"></wa-icon>
                </wa-button>
                <wa-button
                    v-if="navigation.textNavigation.value"
                    size="small"
                    variant="neutral"
                    appearance="filled"
                    :title="$t('session.chatNavigation.nextText')"
                    :disabled="!navigation.canGoNextText.value"
                    @click="navigation.goNextText()"
                >
                    <wa-icon name="chevron-down"></wa-icon>
                </wa-button>
                <wa-button
                    size="small"
                    variant="neutral"
                    appearance="filled"
                    :title="$t('session.chatNavigation.next')"
                    :disabled="!navigation.canGoNext.value"
                    @click="navigation.goNextToolbarBlock()"
                >
                    <wa-icon :name="navigation.textNavigation.value ? 'angles-down' : 'chevron-down'"></wa-icon>
                </wa-button>
                <wa-button
                    size="small"
                    variant="neutral"
                    appearance="filled"
                    :title="$t('session.chatNavigation.last')"
                    :disabled="!navigation.canGoBottom.value"
                    @click="navigation.goBottom()"
                >
                    <wa-icon :src="bottomIcon"></wa-icon>
                </wa-button>
            </wa-button-group>
        </div>
    </div>
</template>

<style scoped>
/* The docked activity uses the same dimensions even when the toggle is hidden. */
:global(.chat-stage),
.chat-nav-toolbar {
    --chat-nav-inset: max(0px, calc(var(--wa-space-s) - var(--wa-focus-ring-width) - var(--wa-focus-ring-offset)));
    --chat-nav-scale: 0.8;
}

/* Mirrors `.markdown-toolbar`, anchored to the opposite corner. It stays
   readable at rest rather than fading out completely: unlike a message's own
   toolbar, this one has no block to hover to bring it back. */
.chat-nav-toolbar {
    position: absolute;
    /* Clear of the composer by the same gap the composer keeps from the right
       edge (its own `padding`), so the corner reads as one consistent inset.
       The composer also reserves room above itself for its focus ring, which
       widens the gap the eye actually sees — so that is taken back out here.
       Tuned for the ordinary case, a plain composer below the conversation;
       the footer occasionally holds something else (a read-only banner, or
       nothing at all on a subagent) and the gap is then 4px tight. `max` keeps
       the toolbar inside the scroll area whatever a theme does to the ring. */
    bottom: var(--chat-nav-inset);
    /* Flush right: the squared corners below only make sense against the edge. */
    right: 0;
    display: flex;
    flex-direction: column-reverse;
    align-items: flex-end;
    max-height: calc(100% - var(--wa-space-s));
    padding: 0;
    background: transparent;
    border: none;
    opacity: 0.55;
    pointer-events: none;
    transition: opacity 0.15s ease;
    z-index: 2;
}

.chat-nav-toolbar.is-open,
.chat-nav-toolbar:focus-within {
    opacity: 1;
}

.chat-nav-toolbar.is-open,
.nav-toggle {
    pointer-events: auto;
}

.nav-toggle {
    flex: none;
    /* Its original scale leaves a gap above the visible button. The parent's
       hover area covers that gap all the way to the larger actions. */
    transform: scale(var(--chat-nav-scale));
    transform-origin: bottom right;
}

.nav-toggle wa-icon {
    width: 0.6rem;
    height: 0.6rem;
    transform: scale(2);
}

.nav-toggle::part(base) {
    /* A button in the original group sized itself to its icon and padding. */
    width: max-content;
    aspect-ratio: auto;
}

.nav-actions {
    min-height: 0;
    overflow-y: auto;
    overscroll-behavior: contain;
    line-height: 0;
}

.nav-actions wa-button::part(base) {
    min-width: 2.75rem;
    min-height: 2.75rem;
}

/* Flush against the right edge of the scroll area: the two outer corners that
   touch it stay square, so the group reads as anchored rather than floating. */
.nav-toggle::part(base),
.nav-actions wa-button:first-child::part(base) {
    border-start-end-radius: 0;
}
.nav-toggle::part(base),
.nav-actions wa-button:last-child::part(base) {
    border-end-end-radius: 0;
}

.nav-actions wa-icon {
    width: 1rem;
}

@media print {
    .chat-nav-toolbar {
        display: none;
    }
}
</style>
