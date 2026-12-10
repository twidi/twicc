import { computed, inject, provide, shallowRef, watch } from 'vue'

/**
 * Page-level queue of widget consent prompts (artifact widgets design, "One
 * dialog at a time per page"). A board or a home shows widgets of several
 * bookmarks; each widget frame has its own broker binding with its own pending
 * prompt. The page renders ONE `ArtifactBrokerPrompt` from `current`: the
 * pending prompt that arrived first. The shown prompt therefore stays until it
 * settles (a later request of another widget never swaps the open dialog), and
 * then the next one shows, in arrival order.
 *
 * Entry: `{ prompt: Ref<object|null>, source: { bookmarkName, widgetName },
 * decide: (decision) => void }`.
 */
export function createWidgetPromptQueue() {
    // Replaced (never mutated) on each change: a shallowRef tracks the list only,
    // while `current` tracks each record's own arrival stamp.
    const entries = shallowRef([])
    let arrivals = 0

    const current = computed(() => {
        let first = null
        for (const record of entries.value) {
            const arrival = record.arrival.value
            if (arrival && (!first || arrival < first.arrival.value)) first = record
        }
        if (!first) return null
        const { entry } = first
        return { prompt: entry.prompt.value, source: entry.source, decide: entry.decide }
    })

    /**
     * Add `entry` under `id` (replacing a previous one); returns its removal
     * function. A replacement is a new entry: re-registering the same id moves
     * the entry to the end of the list, and its pending prompt queues after the
     * prompts already pending.
     */
    function register(id, entry) {
        const record = { id, entry, arrival: shallowRef(0), stop: null }
        // Each new prompt gets the next arrival stamp; no prompt clears it.
        record.stop = watch(entry.prompt, prompt => {
            record.arrival.value = prompt ? ++arrivals : 0
        }, { immediate: true, flush: 'sync' })
        for (const replaced of entries.value) if (replaced.id === id) replaced.stop()
        entries.value = [...entries.value.filter(r => r.id !== id), record]
        return () => {
            // Identity check: a stale removal never drops a newer entry of the same id.
            if (!entries.value.includes(record)) return
            record.stop()
            entries.value = entries.value.filter(r => r !== record)
        }
    }

    return { current, register }
}

/** Injection key of the page's widget prompt queue. */
export const WIDGET_PROMPT_QUEUE = Symbol('widgetPromptQueue')

/** Create the page's queue and provide it to its widgets. */
export function provideWidgetPromptQueue() {
    const queue = createWidgetPromptQueue()
    provide(WIDGET_PROMPT_QUEUE, queue)
    return queue
}

/** The enclosing page's queue, or `null` outside a provider. */
export function useWidgetPromptQueue() {
    return inject(WIDGET_PROMPT_QUEUE, null)
}
