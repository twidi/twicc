// frontend/src/utils/sharedComputed.js
import { computed, onScopeDispose, shallowRef, watch } from 'vue'

/**
 * A computed shared by every consumer with the same inputs: one computation per
 * key, whatever the number of consumers.
 *
 * Each key holds one `computed(() => compute(inputs))`. It tracks exactly the
 * reactive reads of `compute` (as a computed in the consumer would), and it works
 * only while a live effect (a render) reads it through a consumer: once the last
 * reader is gone, Vue unsubscribes it from its sources, and a change runs nothing.
 * A consumer holds its key while its own effect scope lives (a component's setup):
 * when its inputs move to another key, it holds the new one and releases the old
 * one. The last release forgets the key: a later consumer gets a new computation.
 * The computed needs no effect scope of its own (stopping a scope does not stop a
 * Vue 3.5 computed: its subscriptions do the work).
 *
 * A disposed consumer keeps the last value it read (`initial` if it never read one):
 * a read after unmount never gets `undefined`.
 *
 * Consumers share the computed value: they must not mutate it.
 *
 * @template Inputs, Value
 * @param {(inputs: Inputs) => string} keyOf  The identity of the inputs: equal keys share one computation.
 * @param {(inputs: Inputs) => Value} compute  Run inside the shared computed, with the inputs of the consumer that created the key.
 * @param {{ initial?: Value }} [options]
 * @returns {(getInputs: () => Inputs) => import('vue').ComputedRef<Value>}  Call it in an effect scope (a component's setup). `getInputs` is reactive: a change of key moves the consumer.
 */
export function sharedComputed(keyOf, compute, { initial } = {}) {
    const entries = new Map()

    function acquire(inputs) {
        const key = keyOf(inputs)
        let entry = entries.get(key)
        if (!entry) {
            entry = { key, value: computed(() => compute(inputs)), users: 0 }
            entries.set(key, entry)
        }
        entry.users++
        return entry
    }

    function release(entry) {
        if (--entry.users > 0) return
        entries.delete(entry.key)
    }

    return function useShared(getInputs) {
        const held = shallowRef(null)
        let last = initial
        // Sync: the consumer never reads the computation of its previous inputs.
        watch(() => keyOf(getInputs()), () => {
            const previous = held.value
            held.value = acquire(getInputs())
            if (previous) release(previous)
        }, { immediate: true, flush: 'sync' })
        onScopeDispose(() => {
            if (held.value) release(held.value)
            held.value = null
        })
        return computed(() => {
            if (held.value) last = held.value.value.value
            return last
        })
    }
}
