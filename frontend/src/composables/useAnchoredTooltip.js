// useAnchoredTooltip - A tooltip anchored above one item of a set (a heatmap cell, a bar...):
// shown while a mouse hovers the item, or on a tap on a touch screen (a second tap on it, or a
// tap anywhere else, closes it). The items are found by delegation: bind `listeners` on the
// host, an element with `position: relative` that also holds the tooltip.
// `dataOf(item)` gives the tooltip's data (null: no tooltip for this item). The item under the
// tooltip gets the `is-tooltip-target` class.
import { onBeforeUnmount, ref } from 'vue'
import { useEventListener } from '@vueuse/core'

/** The space between the item and the tooltip, in px. */
const GAP = 6

export function useAnchoredTooltip(hostRef, selector, dataOf) {
    /** { data, style } while shown, else null */
    const tooltip = ref(null)
    let target = null
    let lastPointerType = 'mouse'

    function setTarget(item) {
        target?.classList.remove('is-tooltip-target')
        target = item
        target?.classList.add('is-tooltip-target')
    }

    function hide() {
        tooltip.value = null
        setTarget(null)
    }

    // Above the item, centered on it. The percent shift keeps the tooltip inside the host: at
    // the left edge it starts at the item, at the right edge it ends there.
    function show(item) {
        const host = hostRef.value
        const data = host ? dataOf(item) : null
        if (!data) return hide()
        const hostRect = host.getBoundingClientRect()
        const rect = item.getBoundingClientRect()
        const pct = Math.min(100, Math.max(0, ((rect.left + rect.width / 2 - hostRect.left) / hostRect.width) * 100))
        tooltip.value = {
            data,
            style: { left: `${pct}%`, top: `${rect.top - hostRect.top}px`, transform: `translate(-${pct}%, calc(-100% - ${GAP}px))` },
        }
        setTarget(item)
    }

    function itemOf(event) {
        const item = event.target.closest?.(selector)
        return item && hostRef.value?.contains(item) ? item : null
    }

    // Mouse: the hovered item. Between two items (a gap), the tooltip stays.
    function onPointerOver(event) {
        if (event.pointerType !== 'mouse') return
        const item = itemOf(event)
        if (item && item !== target) show(item)
    }

    function onPointerLeave(event) {
        if (event.pointerType === 'mouse') hide()
    }

    function onPointerDown(event) {
        lastPointerType = event.pointerType
    }

    // Touch (or pen): a tap shows the item's tooltip, a second tap on it closes it.
    function onClick(event) {
        if (lastPointerType === 'mouse') return
        const item = itemOf(event)
        if (!item || item === target) hide()
        else show(item)
    }

    // A tap outside the host closes the tooltip.
    useEventListener(document, 'pointerdown', (event) => {
        if (tooltip.value && !hostRef.value?.contains(event.target)) hide()
    }, { capture: true, passive: true })

    onBeforeUnmount(hide)

    return {
        tooltip,
        hide,
        listeners: { pointerover: onPointerOver, pointerleave: onPointerLeave, pointerdown: onPointerDown, click: onClick },
    }
}
