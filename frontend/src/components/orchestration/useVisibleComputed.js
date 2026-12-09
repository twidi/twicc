import { computed } from 'vue'

// Preserve the rendered value while hidden. Reading visibility before the getter
// drops its live dependencies, so store updates no longer run presentation work.
// Reopening restores those dependencies and computes the current value.
//
// With `seedWhenHidden`, a computed that has never run its getter runs it once
// even while hidden, so a component that mounts while its view is suspended
// shows current data. After that first run it freezes like the default.
// Seed mode takes no `initial` value: a second argument is ignored.
export function useVisibleComputed(active, { seedWhenHidden = false } = {}) {
    if (!seedWhenHidden) {
        return (getter, initial) => computed(previous => {
            if (active.value) return getter(previous)
            return previous === undefined ? initial : previous
        })
    }
    return getter => {
        // Per-computed flag: a getter may return `undefined`, so `previous`
        // cannot tell whether it already ran.
        let seeded = false
        return computed(previous => {
            if (active.value || !seeded) {
                // Set after the getter returns, so a throwing run retries on the next read.
                const value = getter(previous)
                seeded = true
                return value
            }
            return previous
        })
    }
}
