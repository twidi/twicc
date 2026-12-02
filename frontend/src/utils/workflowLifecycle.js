// When the Workflows pane must read its runs again because the owner session's
// lifecycle moved.
//
// `/workflows/` computes a synthetic run's status at request time: a STATE 0/1
// run older than the session cutoff (max of last_started_at and
// last_stopped_at) shows as "interrupted" (`apply_orphan_status`,
// src/twicc/providers/claude_code/workflow_synthesis.py). A stop or a resume
// writes no wf_*.json, so no `workflow_changed` comes: the pane reads again when
// the cutoff fields of its session change in the store.

/**
 * The lifecycle fields of `session` that move the cutoff, or null without a row.
 * @param {string} sessionId
 * @param {?{last_started_at?: ?string, last_stopped_at?: ?string}} session
 * @returns {?{sessionId: string, startedAt: ?string, stoppedAt: ?string}}
 */
export function workflowLifecycleKey(sessionId, session) {
    if (!session) return null
    return { sessionId, startedAt: session.last_started_at ?? null, stoppedAt: session.last_stopped_at ?? null }
}

/**
 * Whether a change from `previous` to `next` (two `workflowLifecycleKey` values)
 * must read the runs again: same session, both rows known, a cutoff field moved.
 * A session switch or a row that just entered the store reads nothing here (the
 * pane loads on a session switch itself).
 */
export function workflowLifecycleMoved(previous, next) {
    if (!previous || !next || previous.sessionId !== next.sessionId) return false
    return previous.startedAt !== next.startedAt || previous.stoppedAt !== next.stoppedAt
}
