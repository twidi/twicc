// wa-progress-ring: the indicator offset comes from the component's own CSS, never from a style read.
//
// On every `value` change, `WaProgressRing.updated()` reads `getComputedStyle(indicator).r` to set the
// indicator's `stroke-dashoffset` inline, in px. That read forces a style recalculation of the whole page,
// and each ring's previous update has invalidated the styles again: mounting N rings costs N full
// recalculations. The Orchestration tab mounts one ring per card (207 subagents: 55 s of frozen tab), and
// the drag-hover indicator (`useDragHover.js`) changes its value on every animation frame.
//
// The inline value is redundant: the component's stylesheet already sets the same offset from the
// `--percentage` variable that `render()` writes,
// `stroke-dashoffset: calc(var(--circumference) - var(--percentage) * var(--circumference))`,
// with `--circumference` derived from the same `r`. Without the inline value, that rule applies, with the
// same transition (`transition-property: stroke-dashoffset`). Only the read and the inline value go.

import WaProgressRing from '@awesome.me/webawesome/dist/components/progress-ring/progress-ring.js'

const CSS_OFFSET = Symbol('progress ring CSS offset')

/** Replace `updated` of each target with its parent's (idempotent). Called by the SPA entry. */
export function installProgressRingCssOffset(targets = [WaProgressRing]) {
    for (const target of targets) {
        const proto = target?.prototype
        if (proto?.updated?.[CSS_OFFSET]) continue
        const parentUpdated = proto && Object.getPrototypeOf(proto)?.updated
        if (typeof proto?.updated !== 'function' || typeof parentUpdated !== 'function') {
            throw new Error(
                `installProgressRingCssOffset: ${target?.name}.prototype.updated or its parent's is not a function; `
                + 'Web Awesome changed how wa-progress-ring sets its indicator offset',
            )
        }
        const updated = function (changedProperties) {
            return parentUpdated.call(this, changedProperties)
        }
        updated[CSS_OFFSET] = true
        proto.updated = updated
    }
}
