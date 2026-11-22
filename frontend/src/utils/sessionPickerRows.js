/**
 * Rows of the session picker (peer-message review dialog, Android share
 * dialog): the sidebar's natural block, with the same ordering, section labels
 * and text matching. Pure: every input is explicit, so `node --test` imports
 * this file directly. `useSessionPickerRows` feeds it from the stores.
 */
import { dateBucketSeparator } from './datePresets.js'
import { recoverReplyTargetPagination } from './peerReplyTarget.js'
import { matchQuery } from './textFilter.js'

/**
 * Build the picker rows.
 *
 * @param {object} options
 * @param {{ natural: object[] }} options.blocks - `computeSidebarSessionBlocks` output.
 * @param {object} options.processStates - live process state by session id.
 * @param {Function} options.compareSessions - the sidebar order (`sessionSortComparator`).
 * @param {Function} options.isRowEligible - `(session, archivedProjectIds) => boolean`, the row rule.
 * @param {Set<string>} options.archivedProjectIds
 * @param {?object} options.recoveryTarget - a hydrated session the current page
 *   bound may omit; inserted at its sorted place when `inScope` accepts it and
 *   it is a valid reply target (`recoverReplyTargetPagination`).
 * @param {Function} options.inScope - `(session) => boolean`, whether a session
 *   belongs to the picker scope before any pagination bound.
 * @param {string} options.textFilter - the sidebar filter grammar (`matchQuery`).
 * @param {{ pinned: string, active: string }} options.labels - section labels.
 * @param {number} options.nowMs - reference "now" for the date buckets.
 * @returns {{ session: object, sectionKey: string, separator: ?object }[]}
 */
export function buildSessionPickerRows({
    blocks,
    processStates,
    compareSessions,
    isRowEligible,
    archivedProjectIds,
    recoveryTarget,
    inScope,
    textFilter,
    labels,
    nowMs,
}) {
    const normalCandidates = blocks.natural.filter(session =>
        isRowEligible(session, archivedProjectIds),
    )
    const target = recoveryTarget && inScope(recoveryTarget) ? recoveryTarget : null
    const candidates = target
        ? recoverReplyTargetPagination(normalCandidates, target, archivedProjectIds, compareSessions)
        : normalCandidates
    const entries = candidates.map((session) => {
        if (session.pinned) {
            return { session, sectionKey: 'n-pinned', separator: { label: labels.pinned } }
        }
        if (processStates[session.id] != null) {
            return { session, sectionKey: 'n-active', separator: { label: labels.active } }
        }
        const bucket = dateBucketSeparator(session.mtime, nowMs)
        return { session, sectionKey: `n-${bucket.key}`, separator: bucket.entry }
    })
    // Same matching as the sidebar's filter: fuzzy by default, exact
    // substring when the query is wrapped/prefixed with a quote.
    const query = textFilter.trim()
    const visible = query
        ? entries.filter(e => matchQuery(query, e.session.title || e.session.id))
        : entries
    // A separator lands on the first VISIBLE session of each section.
    let prevSection = null
    return visible.map((entry) => {
        const withSeparator = entry.sectionKey !== prevSection
        prevSection = entry.sectionKey
        return { ...entry, separator: withSeparator ? entry.separator : null }
    })
}

/** The session of the visible row `sessionId` names, else null: a selection
 *  the filter hides selects nothing. */
export function selectedRowSession(rows, sessionId) {
    return rows.find(row => row.session.id === sessionId)?.session || null
}
