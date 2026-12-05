// frontend/src/utils/rootRowsReread.js
//
// After a WebSocket outage, or a `resync_required` that keeps the page (its
// "ask" state), every frame a root row missed is lost. The reconciliation
// reads again the rows with loaded items (reconcileSweep.js) and the session
// lists of the current project and of the projects whose `mtime` changed. A
// root row without loaded items in another project keeps its old values: a
// rename, an archive, a pin, a mute, `last_viewed_at` (unread state), a
// start or stop, a compute that became ready, new settings.
//
// This module reads those rows again: every root row in the store whose last
// merged REST read started before the reconnect, in one
// `POST /api/sessions/rows/` (split into requests of ROOT_ROWS_PER_READ ids).
// It reads exactly the skipped rows, whatever their project: a reload of each
// fetched project's session list would read again the rows this pass already
// read, would read only the first page of each list, and would miss the rows
// of a project whose list is not fetched (sticky sessions).
//
// A `session_updated` frame that arrives while a reread is in flight can carry
// a change committed after the server read the row (a rename, a stop, a
// `last_viewed_at`): the reread then skips that row, the rule `recordedCostsFor`
// applies to costs (utils/statisticsCosts.js).
//
// Pure module (no store import): the store notes each merged read
// (`noteRowRead`, in `updateSessionFromServer`), the WebSocket handler each
// `session_updated` frame (`noteRowFrame`), and the reconciliation calls
// `rereadRootRows`.

/** The most ids one request carries (`SESSION_ROWS_MAX_IDS`, src/twicc/views.py). */
export const ROOT_ROWS_PER_READ = 1000

// sessionId -> `performance.now()` at the start of the latest REST read of its
// row that was merged. Not reactive: only this module reads it.
const readStartedAt = new Map()
// sessionId -> `performance.now()` at the arrival of its latest `session_updated` frame.
const frameArrivedAt = new Map()
// Keep removal times for the life of the page. A pending list can contain a
// removed row even after the row reappears or the reconnect prunes other notes.
const removedAt = new Map()

/**
 * Note that a REST read of a session row, started at `startedAt`, was merged.
 * @param {string} sessionId
 * @param {number} startedAt - `performance.now()` just before the request.
 */
export function noteRowRead(sessionId, startedAt) {
    if (!(readStartedAt.get(sessionId) >= startedAt)) readStartedAt.set(sessionId, startedAt)
}

/**
 * Note the arrival of a `session_updated` frame of a session row.
 * @param {string} sessionId
 * @param {number} [arrivedAt] - `performance.now()` at its arrival.
 */
export function noteRowFrame(sessionId, arrivedAt = performance.now()) {
    frameArrivedAt.set(sessionId, arrivedAt)
}

/** Note that the server removed a row. */
export function noteRowRemoval(sessionId) {
    removedAt.set(sessionId, performance.now())
}

/** Skip reads started before a removal, even when both share one clock tick. */
export function rowReadPredatesRemoval(sessionId, requestStartedAt) {
    return requestStartedAt != null && requestStartedAt <= removedAt.get(sessionId)
}

/** Reuse only a visible root read during this pass and after its last removal. */
export function hasFreshRootProject(row, since) {
    if (!row?.project_id || row.type !== 'session' || row.hidden || row.draft || row.ephemeral) return false
    const started = readStartedAt.get(row.id)
    return started >= since && !rowReadPredatesRemoval(row.id, started)
}

/** Forget every noted read, frame and removal (tests). */
export function resetRowReads() {
    readStartedAt.clear()
    frameArrivedAt.clear()
    removedAt.clear()
}

/** Drop the notes of the rows that left the store. */
function pruneRowNotes(sessions) {
    for (const notes of [readStartedAt, frameArrivedAt]) {
        for (const sessionId of notes.keys()) {
            if (!sessions[sessionId]) notes.delete(sessionId)
        }
    }
}

/**
 * The ids of the root rows of `sessions` whose last merged REST read started
 * before `since` (or that were never read through REST). Subagent rows have
 * their own repair (`markSubagentRowsAfterReconnect`); draft and ephemeral
 * rows have no server row.
 * @param {Object<string, Object>} sessions - The store's `sessions`.
 * @param {number} since - `performance.now()` of the reconnect.
 * @returns {string[]}
 */
export function rootRowsReadBefore(sessions, since) {
    const ids = []
    for (const session of Object.values(sessions)) {
        if (!session || session.parent_session_id || session.draft || session.ephemeral) continue
        if ((readStartedAt.get(session.id) ?? -Infinity) < since) ids.push(session.id)
    }
    return ids
}

/**
 * Read again the root rows not read since `since` (`rootRowsReadBefore`) and
 * merge each one still in the store, unless a `session_updated` frame of the
 * row arrived after the request started (the frame can be newer than the
 * server read). Requests run one after the other.
 * @param {Object} options
 * @param {Object<string, Object>} options.sessions - The store's `sessions`.
 * @param {number} options.since - `performance.now()` of the reconnect.
 * @param {Function} options.apiFetch - `utils/api.js` `apiFetch`.
 * @param {(row: Object, requestStartedAt: number) => void} options.merge - Merges a row
 *   (`updateSessionFromServer`).
 * @returns {Promise<string[]>} The ids whose request failed. Never rejects.
 */
export async function rereadRootRows({ sessions, since, apiFetch, merge }) {
    pruneRowNotes(sessions)
    const ids = rootRowsReadBefore(sessions, since)
    const failed = []
    for (let start = 0; start < ids.length; start += ROOT_ROWS_PER_READ) {
        const chunk = ids.slice(start, start + ROOT_ROWS_PER_READ)
        try {
            const requestStartedAt = performance.now()
            const res = await apiFetch('/api/sessions/rows/', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ids: chunk }),
            })
            if (!res.ok) throw new Error(`HTTP ${res.status}`)
            const data = await res.json()
            for (const row of data.sessions) {
                // A row removed during the read (hidden, deleted) must not come back.
                if (!sessions[row.id]) continue
                // A frame that arrived during the read may hold a newer value.
                if (frameArrivedAt.get(row.id) > requestStartedAt) continue
                merge(row, requestStartedAt)
            }
        } catch (error) {
            console.warn('Failed to read root rows again:', error)
            failed.push(...chunk)
        }
    }
    return failed
}
