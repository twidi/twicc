/**
 * Deferred bodies for closed overlays (wa-dialog, wa-drawer, wa-popover, wa-dropdown).
 *
 * A closed overlay keeps its whole body in the DOM. Building these bodies costs about 1 s of main
 * thread on a page load, and about 160 ms more on each session view mount (the MessageInput
 * overlays). This composable moves that work off the critical path, with no visible change:
 *
 * - The overlay HOST stays mounted. Web Awesome 3.3.1 skips the open animation and the
 *   `wa-show` / `wa-after-show` events when a host is created already open, so only the body
 *   is deferred: `<template v-if="bodyMounted">…</template>` inside the host.
 * - The body mounts at the FIRST of:
 *   1. a browser idle period after the owner's setup (`requestIdleCallback`, 2 s timeout;
 *      `setTimeout` where it is missing). The idle queue is shared and mounts ONE body per
 *      callback, so the mounts never stack into one long task. Bodies of the overlays opened
 *      most often pass `priority: 'high'`: they go before every normal entry (FIFO within a
 *      priority), so they are rarely built on their first opening;
 *   2. the open state going true (`isOpen` source): a `sync` watcher sets the flag in the same
 *      tick, so the body renders in the same patch as the host's `open` binding;
 *   3. an explicit `mountBody()`: call it BEFORE an imperative open (`host.open = true`,
 *      `host.show()`), or before any code that needs the body while the overlay is closed.
 *      Bind `@wa-show="mountBody"` on the host as the safety net for opens that come from
 *      Web Awesome itself (popover anchors, dropdown triggers): the body then renders in the
 *      microtask after `wa-show`, before the first frame.
 * - Once mounted, the body stays mounted: its state survives close / reopen as before.
 */
import { getCurrentScope, onScopeDispose, readonly, ref, toValue, watch } from 'vue'

/** Longest wait for an idle period before a queued body mounts anyway (ms). */
export const IDLE_TIMEOUT_MS = 2000

/** Idle time a callback must still have to mount a body without a timeout (ms). */
export const MIN_IDLE_BUDGET_MS = 10

/** Delay between two mounts where `requestIdleCallback` does not exist (ms). */
export const FALLBACK_DELAY_MS = 200

function browserEnv() {
    const g = globalThis
    const now = () => g.performance?.now?.() ?? Date.now()
    if (typeof g.requestIdleCallback === 'function') {
        return { now, requestIdle: (callback, timeout) => g.requestIdleCallback(callback, { timeout }) }
    }
    return {
        now,
        requestIdle: (callback) => g.setTimeout(
            () => callback({ didTimeout: true, timeRemaining: () => 0 }),
            FALLBACK_DELAY_MS,
        ),
    }
}

/** Queue priorities: a `high` entry goes before every `normal` one. */
export const PRIORITIES = Object.freeze(['high', 'normal'])

/**
 * A queue of pending body mounts, drained one entry per idle callback: `high` entries first,
 * FIFO within a priority.
 *
 * An entry mounts when the callback still has `MIN_IDLE_BUDGET_MS` of idle time, or when the
 * callback timed out. The timeout counts from the moment the entry became the head of the
 * queue, so a busy page still mounts one body every `IDLE_TIMEOUT_MS` at most, never a burst.
 *
 * @param {{ now: () => number, requestIdle: (callback: Function, timeout: number) => unknown }} [env]
 */
export function createIdleMountQueue(env) {
    const pending = []
    let resolvedEnv = env ?? null
    let scheduled = false
    let headSince = 0

    const getEnv = () => (resolvedEnv ??= browserEnv())

    function schedule() {
        if (scheduled || pending.length === 0) return
        scheduled = true
        const waited = getEnv().now() - headSince
        getEnv().requestIdle(run, Math.max(1, Math.round(IDLE_TIMEOUT_MS - waited)))
    }

    function run(deadline) {
        scheduled = false
        if (pending.length === 0) return
        if (deadline.didTimeout || deadline.timeRemaining() >= MIN_IDLE_BUDGET_MS) {
            const entry = pending.shift()
            headSince = getEnv().now()
            entry.mount()
        }
        schedule()
    }

    function enqueue(mount, { priority = 'normal' } = {}) {
        if (!PRIORITIES.includes(priority)) throw new Error(`Unknown deferred body priority: ${priority}`)
        const entry = { mount, high: priority === 'high' }
        if (pending.length === 0) headSince = getEnv().now()
        const firstNormal = entry.high ? pending.findIndex(other => !other.high) : -1
        if (firstNormal < 0) pending.push(entry)
        else pending.splice(firstNormal, 0, entry)
        schedule()
        return function cancel() {
            const index = pending.indexOf(entry)
            if (index < 0) return
            pending.splice(index, 1)
            if (index === 0) headSince = getEnv().now()
        }
    }

    return { enqueue, get size() { return pending.length } }
}

let defaultQueue = null

function getDefaultQueue() {
    return (defaultQueue ??= createIdleMountQueue())
}

/**
 * @param {import('vue').MaybeRefOrGetter<boolean>|null} [isOpen] The overlay's open state, when
 *   the component owns it. The body mounts in the same tick as it goes true.
 * @param {{ queue?: ReturnType<typeof createIdleMountQueue>, priority?: 'high'|'normal' }} [options]
 *   `priority: 'high'` for the overlays opened most often (see createIdleMountQueue).
 * @returns {{ bodyMounted: Readonly<import('vue').Ref<boolean>>, mountBody: () => void }}
 */
export function useDeferredBody(isOpen = null, { queue, priority = 'normal' } = {}) {
    const mounted = ref(false)
    let cancel = null

    function mountBody() {
        if (mounted.value) return
        mounted.value = true
        cancel?.()
        cancel = null
    }

    if (isOpen !== null && isOpen !== undefined) {
        watch(() => !!toValue(isOpen), (open) => {
            if (open) mountBody()
        }, { flush: 'sync', immediate: true })
    }

    if (!mounted.value) cancel = (queue ?? getDefaultQueue()).enqueue(mountBody, { priority })

    if (getCurrentScope()) {
        onScopeDispose(() => {
            cancel?.()
            cancel = null
        })
    }

    return { bodyMounted: readonly(mounted), mountBody }
}
