// frontend/src/stores/artifactWidgets.js
/**
 * Widget discovery cache: the widgets each bookmarked artifact offers, kept in
 * memory until the browser tab reloads (design 2026-12-09, "Discovery").
 *
 * Every `request()` made in the same microtask merges into one
 * `GET /api/artifact-bookmarks/widgets/` (200 ids at most per request, the
 * backend limit). An id already in flight is never requested twice: a later
 * caller awaits the same request. An id requested but absent from a successful
 * answer (a deleted bookmark) is cached empty: ids are never reused, so it is
 * not fetched again without `force`.
 */

import { defineStore } from 'pinia'
import { ref } from 'vue'

/** The backend refuses more ids in one request. */
const MAX_IDS_PER_REQUEST = 200

/** A bookmark id as the backend accepts it: a positive integer. */
const BOOKMARK_ID_PATTERN = /^[1-9]\d*$/

export const widgetsTransport = {
    /**
     * Fetch the widgets of these bookmarks.
     * @param {Array<number|string>} ids
     * @returns {Promise<Object<string, Array<{path, name, span, height}>>>} keyed by string id
     */
    async fetch(ids) {
        // Lazy: api.js pulls the auth store and the router.
        const { apiFetch } = await import('../utils/api.js')
        const response = await apiFetch(`/api/artifact-bookmarks/widgets/?ids=${ids.join(',')}`)
        if (!response.ok) throw new Error(`Widget discovery failed (HTTP ${response.status})`)
        const payload = await response.json()
        return payload.widgets || {}
    },
}

export const useArtifactWidgetsStore = defineStore('artifactWidgets', () => {
    /** Bookmark id (string) -> its widgets. Present once a result arrived for it. */
    const byBookmark = ref({})

    /** Bookmark id (string) -> the promise of the request that carries it. */
    const inFlight = new Map()
    /** Requests not sent yet (this microtask), each `{ ids, resolve, reject }`. */
    let pending = []

    function flush() {
        const batches = pending
        pending = []
        for (const batch of batches) {
            // A synchronous throw is a failure like a rejection: it must still clean
            // the in-flight ids and reject the callers (and never stop the other batches).
            let result
            try {
                result = widgetsTransport.fetch(batch.ids)
            } catch (error) {
                result = Promise.reject(error)
            }
            Promise.resolve(result).then(
                (widgets) => {
                    const cache = byBookmark.value
                    for (const id of batch.ids) {
                        const key = String(id)
                        cache[key] = widgets?.[key] || []
                        inFlight.delete(key)
                    }
                    batch.resolve()
                },
                (error) => {
                    for (const id of batch.ids) inFlight.delete(String(id))
                    batch.reject(error)
                },
            )
        }
    }

    /** Put `id` in the request being built and return that request's promise. */
    function enqueue(id) {
        let batch = pending[pending.length - 1]
        if (!batch || batch.ids.length >= MAX_IDS_PER_REQUEST) {
            if (!pending.length) queueMicrotask(flush)
            batch = { ids: [] }
            batch.promise = new Promise((resolve, reject) => {
                batch.resolve = resolve
                batch.reject = reject
            })
            pending.push(batch)
        }
        batch.ids.push(id)
        return batch.promise
    }

    /**
     * Load the widgets of these bookmarks. Cached ids are skipped unless `force`.
     * Invalid ids (not a positive integer) are skipped: never requested, and
     * `known()` stays false for them.
     * Rejects if a request carrying one of the ids fails (the cache is then left
     * unchanged for those ids, which a later call requests again).
     * @param {Array<number|string>} ids
     * @param {{ force?: boolean }} [options]
     * @returns {Promise<void>}
     */
    function request(ids, { force = false } = {}) {
        const waits = new Set()
        for (const id of ids) {
            const key = String(id)
            if (!BOOKMARK_ID_PATTERN.test(key)) continue
            const running = inFlight.get(key)
            if (running) {
                waits.add(running)
                continue
            }
            if (!force && key in byBookmark.value) continue
            const promise = enqueue(id)
            inFlight.set(key, promise)
            waits.add(promise)
        }
        if (!waits.size) return Promise.resolve()
        return Promise.all(waits).then(() => undefined)
    }

    /** The discovered widget at `path` of this bookmark, or null. */
    function widget(bookmarkId, path) {
        return byBookmark.value[String(bookmarkId)]?.find((entry) => entry.path === path) || null
    }

    /** Whether a discovery result arrived for this bookmark. */
    function known(bookmarkId) {
        return String(bookmarkId) in byBookmark.value
    }

    return { byBookmark, request, widget, known }
})
