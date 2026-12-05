// frontend/src/composables/useChatNavigation.js

import { computed, ref } from 'vue'
import { blockTargets, nextBlockTarget, prevBlockTarget, textBlockTargets, BLOCK_REACHED_TOLERANCE_PX, TEXT_BLOCK_REACHED_TOLERANCE_PX } from '../utils/chatBlocks'

/**
 * Transcript navigation: jump to the extremes, or block by block.
 *
 * Shared by the session chat and the read-only share viewer. Everything that
 * differs between them is injected: how an item's content is loaded before the
 * scroller can land on it, and how an extreme is reached. What stays here is
 * the block arithmetic, the enabled/disabled states, and the serialization of
 * overlapping navigations.
 *
 * @param {Object} options
 * @param {import('vue').Ref} options.scrollerRef - Ref on the VirtualScroller component.
 * @param {import('vue').Ref<Array>} options.visualItems - The rendered items.
 * @param {import('vue').Ref<Array>} [options.displayItems] - Rows including retained exits.
 * @param {import('vue').Ref<boolean>} [options.textNavigation] - Enable text-block jumps.
 * @param {() => void} [options.onNavigate] - Record user intent before a request queues.
 * @param {(lineNum: any, offset: number) => Promise<any>} options.scrollToItem - Bring one
 *   item to the top of the viewport, stopping `offset` pixels short of it, and
 *   loading whatever it needs first.
 * @param {(edge: 'top' | 'bottom') => Promise<any>} options.scrollToEdge - Reach an extreme.
 */
export function useChatNavigation({ scrollerRef, visualItems, displayItems = visualItems, textNavigation, onNavigate = () => {}, scrollToItem, scrollToEdge }) {
    const targets = computed(() => blockTargets(visualItems.value))

    // ── Leading gap ──────────────────────────────────────────────────────────
    // Blocks do not all carry the space that separates them. A user card holds
    // its own top margin, so pinning it to the viewport top shows that margin
    // first. Everything the agent writes spaces itself with padding instead:
    // pinned the same way, it would sit flush against the top edge. So those
    // blocks stop short by the gap, and the two read alike.
    //
    // The value is the scroll container's `scroll-padding-top` — declared in
    // SessionItem.vue, which is also where the gap itself is defined, and
    // already resolved to pixels whatever the container query decided.

    function readGap() {
        const el = scrollerRef.value?.$el
        if (!el) return 0
        return parseFloat(getComputedStyle(el).scrollPaddingTop) || 0
    }

    // Button bounds share one lazy style read. A click refreshes the gap
    // from the DOM and invalidates the bounds only when its value changes.
    const actionGap = ref(null)
    const scrollGap = computed(() => actionGap.value ?? readGap())

    /** True when the item already carries the inter-block space above itself. */
    function carriesOwnGap(item) {
        return !item || item.isDaySeparator || item.kind === 'user_message'
    }

    // `positions` and `scrollTop` come off the scroller's exposed object, which
    // Vue runs through `proxyRefs` — the refs arrive already unwrapped, and
    // reading them here still registers the dependency.

    // Only retained exits shift visual indices. Their index depends on row
    // order, so new height measurements can reuse it.
    const displayIndexByKey = computed(() => {
        const rows = displayItems.value
        if (rows === visualItems.value) return null
        const indices = new Map()
        for (let i = 0; i < rows.length; i++) indices.set(rows[i].lineNum, i)
        return indices
    })

    function displayIndex(index) {
        const indices = displayIndexByKey.value
        return indices ? indices.get(visualItems.value[index].lineNum) : index
    }

    // The scroller publishes a dense prefix. A height change moves targets
    // but does not change which ones have a position.
    const positionCount = computed(() => scrollerRef.value?.positions?.length ?? 0)
    function placed(targetList) {
        const count = positionCount.value
        if (!count) return []
        const list = targetList.value
        if (!list.length || (!displayIndexByKey.value && list.at(-1) < count)) return list
        return list.filter(index => displayIndex(index) < count)
    }
    const placedTargets = computed(() => placed(targets))
    const textTargets = computed(() => textBlockTargets(visualItems.value))
    const placedTextTargets = computed(() => textNavigation?.value ? placed(textTargets) : [])

    function makeTopOf(gap) {
        const positions = scrollerRef.value?.positions
        const items = visualItems.value
        return (index) => {
            const top = positions?.[displayIndex(index)]?.top
            if (top == null) return null
            return Math.max(0, top - (carriesOwnGap(items[index]) ? 0 : gap))
        }
    }

    // The double chevrons land at the last text start inside each assistant
    // block. Conversation mode has no text targets, so its landings stay put.
    function computeToolbarLandings(lastStart = Infinity) {
        const landings = new Map()
        const text = placedTextTargets.value
        if (!text.length) return landings
        const blocks = targets.value
        const items = visualItems.value
        let textIndex = 0
        for (let index = 0; index < blocks.length; index++) {
            const start = blocks[index]
            if (start > lastStart) break
            const end = blocks[index + 1] ?? items.length
            const first = items[items[start].isDaySeparator ? start + 1 : start]
            while (textIndex < text.length && text[textIndex] < end) {
                const target = text[textIndex++]
                if (target >= start && first.kind !== 'user_message' && items[target].kind === 'assistant_message') {
                    landings.set(start, target)
                }
            }
        }
        return landings
    }
    const toolbarLandings = computed(() => computeToolbarLandings())

    // Reactive, updated on every scroll frame. Good enough to drive the buttons'
    // enabled state. Actions read the DOM instead — see currentScrollTop.
    const scrollTop = computed(() => scrollerRef.value?.scrollTop ?? 0)

    /**
     * The scroll position as the browser actually has it.
     *
     * The scroller's ref is written optimistically by its own jumps and only
     * reconciled on the next scroll event, which never fires when a jump lands
     * where the container already was. A navigation decided on a stale value
     * targets the block it is already on, and the press does nothing.
     */
    function currentScrollTop() {
        return scrollerRef.value?.getScrollState?.().scrollTop ?? scrollTop.value
    }

    // Asymmetric on purpose. The top is an exact position, so a few pixels are
    // enough to call it reached. The bottom is only ever an estimate while items
    // below the viewport are unmeasured, so it uses the scroller's own
    // near-bottom sentinel — the same "at bottom" the rest of the app follows.
    const atTop = computed(() => scrollerRef.value?.isAtTop?.(4) ?? true)
    const atBottom = computed(() => scrollerRef.value?.isAtBottom?.() ?? true)

    const canGoTop = computed(() => !atTop.value)
    const canGoBottom = computed(() => !atBottom.value)
    // isAtTop uses 4px, below both navigation tolerances. When both edges are
    // reached, no previous action can be enabled and the bottom gates all next actions.
    const hasNavigation = computed(() => canGoBottom.value || canGoTop.value)

    const firstBlockLanding = computed(() => {
        const first = placedTargets.value[0]
        if (first === undefined || !textNavigation?.value) return first
        const items = visualItems.value
        const head = items[items[first].isDaySeparator ? first + 1 : first]
        return head?.kind !== 'user_message'
            ? computeToolbarLandings(first).get(first) ?? first : first
    })

    function firstTop(index) {
        if (index === undefined) return Infinity
        return makeTopOf(carriesOwnGap(visualItems.value[index]) ? 0 : scrollGap.value)(index)
    }

    function furthestTop(list) {
        // Raw tops increase in display order. Subtracting the gap can put an
        // assistant landing above its predecessor. Inspect only the tail that
        // can still beat the best adjusted top.
        if (!list.length) return -Infinity
        let best = -Infinity
        const items = visualItems.value
        const positions = scrollerRef.value?.positions
        for (let i = list.length - 1; i >= 0; i--) {
            const index = list[i]
            const rawTop = positions[displayIndex(index)].top
            if (rawTop <= best) break
            if (carriesOwnGap(items[index])) return rawTop
            best = Math.max(best, 0, rawTop - scrollGap.value)
        }
        return best
    }

    const firstBlockTop = computed(() => firstTop(firstBlockLanding.value))
    const lastBlockTop = computed(() => furthestTop(placedTargets.value))
    const firstTextTop = computed(() => firstTop(placedTextTargets.value[0]))
    const lastTextTop = computed(() => furthestTop(placedTextTargets.value))
    const canGoPrev = computed(() => scrollTop.value > BLOCK_REACHED_TOLERANCE_PX
        && firstBlockTop.value < scrollTop.value - BLOCK_REACHED_TOLERANCE_PX)
    const canGoNext = computed(() => canGoBottom.value
        && lastBlockTop.value > scrollTop.value + BLOCK_REACHED_TOLERANCE_PX)
    const canGoPrevText = computed(() => scrollTop.value > TEXT_BLOCK_REACHED_TOLERANCE_PX
        && firstTextTop.value < scrollTop.value - TEXT_BLOCK_REACHED_TOLERANCE_PX)
    const canGoNextText = computed(() => canGoBottom.value
        && lastTextTop.value > scrollTop.value + TEXT_BLOCK_REACHED_TOLERANCE_PX)

    // ── Serialization ────────────────────────────────────────────────────────
    // A navigation takes a few hundred ms (the scroller jumps, waits for the
    // heights to settle, corrects). Letting a second one start meanwhile makes
    // the two fight over the scroll position, so requests queue instead. The
    // queue holds one entry, and repeated clicks in the same direction add up
    // into it: hitting "next block" five times moves five blocks, in one scroll.

    let running = false
    /** @type {{ kind: 'block' | 'toolbar-block' | 'text', dir: 1 | -1, count: number } | { kind: 'edge', edge: string } | null} */
    let queued = null

    async function run(request) {
        onNavigate()
        if (running) {
            queued = mergeRequest(queued, request)
            return
        }
        running = true
        try {
            let current = request
            while (current) {
                queued = null
                await perform(current)
                current = queued
            }
        } finally {
            running = false
            queued = null
        }
    }

    /** Fold a new request into the queued one: same-direction block steps add up. */
    function mergeRequest(pending, request) {
        if (
            request.kind !== 'edge' && pending?.kind === request.kind
            && pending.dir === request.dir
        ) {
            return { ...pending, count: pending.count + request.count }
        }
        return request
    }

    async function perform(request) {
        if (request.kind === 'edge') {
            await scrollToEdge(request.edge)
            return
        }
        const gap = readGap()
        actionGap.value = gap
        const index = stepBlocks(request.dir, request.count, gap, request.kind)
        if (index === null) return
        const item = visualItems.value?.[index]
        if (!item) return
        await scrollToItem(item.lineNum, carriesOwnGap(item) ? 0 : gap)
    }

    /**
     * Walk `count` blocks in `dir` from the current position and return the
     * index to land on (null when already at the end of that direction).
     * Walking in one go means repeated clicks cost a single scroll.
     */
    function stepBlocks(dir, count, gap, kind) {
        const text = kind === 'text'
        const list = text ? placedTextTargets.value : placedTargets.value
        const topOf = makeTopOf(gap)
        const landings = kind === 'toolbar-block' ? toolbarLandings.value : null
        const landingFor = index => landings?.get(index) ?? index
        // Down leaves the current whole block. Up compares landings so it
        // cannot jump downward or get stuck on the text it just reached.
        const previousTopOf = index => topOf(landingFor(index))
        const tolerance = text ? TEXT_BLOCK_REACHED_TOLERANCE_PX : undefined
        let position = currentScrollTop()
        let target = null

        for (let step = 0; step < count; step++) {
            const next = dir > 0
                ? nextBlockTarget(list, topOf, position, tolerance)
                : prevBlockTarget(list, previousTopOf, position, tolerance)
            if (next === null) break
            target = landingFor(next)
            position = topOf(target)
        }
        return target
    }

    return {
        hasNavigation,
        textNavigation,
        canGoTop,
        canGoBottom,
        canGoPrev,
        canGoNext,
        canGoPrevText,
        canGoNextText,
        goTop: () => run({ kind: 'edge', edge: 'top' }),
        goBottom: () => run({ kind: 'edge', edge: 'bottom' }),
        goPrevBlock: () => run({ kind: 'block', dir: -1, count: 1 }),
        goNextBlock: () => run({ kind: 'block', dir: 1, count: 1 }),
        goPrevToolbarBlock: () => run({ kind: 'toolbar-block', dir: -1, count: 1 }),
        goNextToolbarBlock: () => run({ kind: 'toolbar-block', dir: 1, count: 1 }),
        goPrevText: () => run({ kind: 'text', dir: -1, count: 1 }),
        goNextText: () => run({ kind: 'text', dir: 1, count: 1 }),
    }
}
