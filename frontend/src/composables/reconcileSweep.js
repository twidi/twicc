// frontend/src/composables/reconcileSweep.js
//
// Post-reconnect coverage sweep over EVERY session whose items are loaded.
//
// The reconciliation's mtime-based change-set only guarantees the focused
// session; any other loaded session can slip through (see the baseline note
// in utils/syncBaseline.js). This sweep is the safety net that does not
// depend on that detection at all: for each loaded session, re-fetch its
// record (an authoritative `last_line`, which the coverage scan is bounded
// by) and then let ensureSessionItemsCoverage fill whatever is missing. The
// scan is a pure local pass when nothing is missing, so sweeping everything
// is cheap — exactly like refreshAllLoadedToolStates does for spinners.
//
// Pure function over a duck-typed store so it can be unit-tested without
// Pinia.

/**
 * @param {Object} store - data store (localState.sessions, sessions,
 *   refreshSessionRecord, ensureSessionItemsCoverage)
 * @param {number|null} reconnectAt - Read the remaining roots in a batch after a real outage.
 * @returns {Promise<string[]>} ids of the sessions whose refresh or coverage
 *   fetch failed (their lines may still be missing).
 */
export async function sweepLoadedSessions(store, reconnectAt = null) {
    const sessionIds = Object.entries(store.localState.sessions)
        .filter(([sessionId, local]) => local?.itemsFetched && store.sessions[sessionId] && !store.sessions[sessionId].ephemeral)
        .map(([sessionId]) => sessionId)

    const failed = new Set()
    async function readRecord(sessionId) {
        try {
            // A failed refresh is not fatal for the scan: the record may
            // already be current (refreshed by a live frame), and the scan
            // costs nothing when it finds no hole.
            return await store.refreshSessionRecord(sessionId)
        } catch {
            return false
        }
    }
    const roots = new Set(sessionIds.filter(id => !store.sessions[id].parent_session_id))
    if (reconnectAt === null) {
        // First connect has no batch read. Resolve cached parent rows directly.
        for (const id of sessionIds) {
            const parentId = store.sessions[id].parent_session_id
            if (parentId && store.sessions[parentId] && !store.sessions[parentId].ephemeral) roots.add(parentId)
        }
    }
    await Promise.all([...roots].map(async id => {
        if (!await readRecord(id)) failed.add(id)
    }))
    if (reconnectAt !== null) {
        // A successful direct read is already current. The batch recovers missed
        // roots, including failed direct reads, before any child builds its URL.
        const batchFailed = await store.rereadRootRowsReadBefore(reconnectAt)
        failed.clear()
        for (const id of batchFailed) failed.add(id)
    }
    const failedRoots = new Set(failed)
    await Promise.all(sessionIds.map(async id => {
        if (failedRoots.has(store.sessions[id]?.parent_session_id)) {
            failed.add(id)
            return
        }
        let ok = roots.has(id) || await readRecord(id)
        try {
            ok = (await store.ensureSessionItemsCoverage(id)) && ok
        } catch {
            ok = false
        }
        if (!ok) failed.add(id)
    }))
    return [...failed]
}
