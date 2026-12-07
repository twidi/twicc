/**
 * Which sessions the home's session modules show (design:
 * docs/plans/2026-12-06-home-modules-design.md, "Session modules"). A module is
 * the sidebar's own list (`SessionList`, embedded) of "All projects", with a
 * `sessionFilter`: given the sidebar's natural block, in its order, it returns
 * the sessions to keep, in that order. The block already applies the sidebar's
 * rules (no archived or hidden session, no archived project, the projectless
 * setting). Pure: `node --test` imports this file directly.
 */
import { isRailActiveSession, isRailSessionProcess } from './railActiveSessions.js'
import { isSessionUnread } from './sessions.js'

/** The number of sessions of the "Recent sessions" module. */
export const RECENT_SESSIONS_LIMIT = 10

/**
 * The last touched sessions (`mtime`), without drafts (a draft waits in the
 * composer, it was never touched), kept in the order of `sessions`.
 *
 * @param {object[]} sessions
 * @param {number} [limit]
 */
export function recentSessions(sessions, limit = RECENT_SESSIONS_LIMIT) {
    const kept = new Set(sessions
        .filter(session => !session.draft)
        .sort((a, b) => (b.mtime || 0) - (a.mtime || 0))
        .slice(0, limit))
    return sessions.filter(session => kept.has(session))
}

/**
 * Whether a session waits for the user: a live process with a pending request
 * (an approval, a question; ephemeral sessions included), or new content to
 * read (`isSessionUnread`).
 *
 * @param {object} session
 * @param {?object} processState - the session's live process state.
 */
export function needsAttention(session, processState) {
    if (isRailSessionProcess(processState, session) && processState.pending_requests?.length) return true
    return isSessionUnread(session, processState)
}

/**
 * The sessions waiting for the user, kept in the order of `sessions`.
 *
 * @param {object[]} sessions
 * @param {Object<string, object>} processStates - live process state by session id.
 */
export function attentionSessions(sessions, processStates) {
    return sessions.filter(session => needsAttention(session, processStates[session.id]))
}

/**
 * The sessions with a live process, as the rail lists them (an idle session
 * whose only activity is a cron is left out), kept in the order of `sessions`.
 *
 * @param {object[]} sessions
 * @param {Object<string, object>} processStates - live process state by session id.
 */
export function activeSessions(sessions, processStates) {
    return sessions.filter(session => isRailActiveSession(processStates[session.id], session, session.id))
}

/**
 * The pinned sessions, kept in the order of `sessions`.
 *
 * @param {object[]} sessions
 */
export function pinnedSessions(sessions) {
    return sessions.filter(session => session.pinned)
}
