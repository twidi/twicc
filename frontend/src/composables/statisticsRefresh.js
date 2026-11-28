/** Coalesce queued signals, preserving one refresh after signals during a fetch. */
export function createStatisticsRefresh(fetchCurrent) {
    let running = null
    let pending = false
    return function refresh() {
        pending = true
        if (!running) {
            running = Promise.resolve().then(async () => {
                while (pending) {
                    pending = false
                    await fetchCurrent()
                }
            }).finally(() => { running = null })
        }
        return running
    }
}

const homeRefreshes = new WeakMap()

export function refreshStatisticsHome(store) {
    if (!homeRefreshes.has(store)) {
        homeRefreshes.set(store, createStatisticsRefresh(() => store._fetchHomeData()))
    }
    return homeRefreshes.get(store)()
}
