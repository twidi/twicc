import { computed, inject, provide, shallowRef } from 'vue'

/**
 * Page-level queue of widget consent prompts (artifact widgets design, "One
 * dialog at a time per page"). A board or a home shows widgets of several
 * bookmarks; each widget frame has its own broker binding with its own pending
 * prompt. The page renders ONE `ArtifactBrokerPrompt` from `current`: the
 * first registered entry (registration order) whose prompt is pending. Once
 * the user answers it, the binding clears its prompt and the next one shows.
 *
 * Entry: `{ prompt: Ref<object|null>, source: { bookmarkName, widgetName },
 * decide: (decision) => void }`.
 */
export function createWidgetPromptQueue() {
    // Replaced (never mutated) on each change: a shallowRef tracks the list only,
    // while `current` tracks each entry's own prompt ref.
    const entries = shallowRef([])

    const current = computed(() => {
        for (const { entry } of entries.value) {
            const prompt = entry.prompt.value
            if (prompt) return { prompt, source: entry.source, decide: entry.decide }
        }
        return null
    })

    /** Add `entry` under `id` (replacing a previous one); returns its removal function. */
    function register(id, entry) {
        const record = { id, entry }
        entries.value = [...entries.value.filter(r => r.id !== id), record]
        return () => {
            // Identity check: a stale removal never drops a newer entry of the same id.
            if (!entries.value.includes(record)) return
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
