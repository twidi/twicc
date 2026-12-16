// How far a row of a header has to collapse so that it still fits on one line.
//
// A row has an ordered list of collapse steps (level 0 = everything shown; each next level removes
// one more thing: a button's name, a secondary figure...). The level is measured, not a table of
// widths: the texts are translated and the font size is a setting, so any constant goes stale. The
// current level is tried; when the row wraps onto a second line (detected right after the render
// and before the paint), the width of its container is recorded as "this level wrapped here" and
// the next level takes over. A wider container tries the lower level again, so everything comes
// back in the reverse order. Past the last level the row wraps, as it did before.
//
// The record of a level is forgotten when `resetKey` (a getter returning what the row shows, or
// anything else that changes its natural width) changes. The row's own size is watched too, so a
// value that grows by itself (a clock text, a counter) is caught without a resize of the container.

import { computed, ref, watch } from 'vue'
import { useElementSize, useResizeObserver } from '@vueuse/core'

/**
 * @param {import('vue').Ref<HTMLElement|null>} containerRef - the element whose width decides (the header)
 * @param {import('vue').Ref<HTMLElement|null>} rowRef - the row that must stay on one line
 * @param {object} options
 * @param {number} options.maxLevel - the last collapse level (0 = nothing collapses)
 * @param {(row: HTMLElement) => boolean} options.wraps - whether the row, as laid out now, is on more than one line
 * @param {() => unknown[]} [options.resetKey] - getter of what, when it changes, forgets the records
 * @returns {import('vue').ComputedRef<number>} the level to apply, from 0 to maxLevel
 */
export function useCollapseLevels(containerRef, rowRef, { maxLevel, wraps, resetKey = () => [] }) {
    const { width } = useElementSize(containerRef, undefined, { box: 'border-box' })
    // wrappedAt[l]: the widest container width at which the row wrapped while level l was applied.
    const wrappedAt = ref(Array(maxLevel).fill(0))
    const level = computed(() => {
        // Not measured yet: nothing collapses; the first measure settles it before the paint.
        if (!width.value) return 0
        const i = wrappedAt.value.findIndex(w => width.value > w)
        return i === -1 ? maxLevel : i
    })

    function check() {
        const row = rowRef.value
        if (!row || level.value >= maxLevel || !wraps(row)) return
        // The row can change size (and call this) before the container's new width reached `width`: a
        // record made then would carry the old width. The width watcher checks again once it has.
        if (Math.abs(containerRef.value.getBoundingClientRect().width - width.value) > 0.5) return
        wrappedAt.value[level.value] = Math.max(wrappedAt.value[level.value], width.value)
    }

    watch([width, level, resetKey], check, { flush: 'post' })
    watch(resetKey, () => { wrappedAt.value = Array(maxLevel).fill(0) })
    useResizeObserver(rowRef, check)

    return level
}

/**
 * Whether the visible items of a row (the ones that match `selector`) do not share one line: an item
 * that starts below the bottom of another one is on a later line. Items of different heights, centred
 * on the row, still overlap vertically, so they count as one line. Items that are not laid out
 * (display: none) or that have no size yet are ignored.
 *
 * @param {HTMLElement} row
 * @param {string} selector
 * @returns {boolean}
 */
export function rowWrapsOnto(row, selector) {
    const boxes = [...row.querySelectorAll(selector)]
        .filter(el => el.getClientRects().length)
        .map(el => el.getBoundingClientRect())
        // An element that is not upgraded yet has no size: it takes no part in the layout.
        .filter(box => box.height > 0)
    return boxes.some(a => boxes.some(b => b.top >= a.bottom - 0.5))
}
