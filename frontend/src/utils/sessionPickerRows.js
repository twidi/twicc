/**
 * Rows of the session picker (peer-message review dialog, Android share
 * dialog): the sidebar's natural block, with the same ordering, section labels
 * and text matching. Pure: every input is explicit, so `node --test` imports
 * this file directly. `useSessionPickerRows` feeds it from the stores.
 */
import { dateBucketSeparator } from './datePresets.js'
import { recoverReplyTargetPagination } from './peerReplyTarget.js'
import { matchQuery } from './textFilter.js'
import { buildSessionTree, flattenTree, treeActivity, sharesProjectWithParent } from './sessionTree.js'
import { getSessionDisplayName } from './sessionTitle.js'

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
 * @param {?object} [options.tree] - "Show as tree" mode (null = flat rows). Ignored
 *   while the text filter is active, like in the sidebar. Fields: `lookup(id)`,
 *   `isUnread(session, processState)`, `rootKey(id)` (see `buildSessionTree`),
 *   `isExpanded(id)`, and `selectedId` (its ancestors are shown expanded, so the
 *   selection stays visible).
 * @returns {{ session: object, sectionKey: string, separator: ?object, treeRow: ?object }[]}
 *   `treeRow` is the `SessionListItem` tree metadata (null in flat mode).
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
    tree = null,
}) {
    const normalCandidates = blocks.natural.filter(session =>
        isRowEligible(session, archivedProjectIds),
    )
    const target = recoveryTarget && inScope(recoveryTarget) ? recoveryTarget : null
    const candidates = target
        ? recoverReplyTargetPagination(normalCandidates, target, archivedProjectIds, compareSessions)
        : normalCandidates
    const query = textFilter.trim()
    if (tree && !query) {
        return buildTreeRows(candidates, { processStates, labels, nowMs, tree })
    }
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
    const visible = query
        ? entries.filter(e => matchQuery(query, e.session.title || e.session.id))
        : entries
    // A separator lands on the first VISIBLE session of each section.
    let prevSection = null
    return visible.map((entry) => {
        const withSeparator = entry.sectionKey !== prevSection
        prevSection = entry.sectionKey
        return { ...entry, separator: withSeparator ? entry.separator : null, treeRow: null }
    })
}

/** Tree mode rows: the roots are classified from their effective state (like the
 *  sidebar), the children follow their parent when it is expanded. */
function buildTreeRows(candidates, { processStates, labels, nowMs, tree }) {
    const built = buildSessionTree(candidates, {
        lookup: tree.lookup,
        processStates,
        isUnread: tree.isUnread,
        rootKey: tree.rootKey,
    })
    const revealed = new Set()
    for (let id = built.nodes.get(tree.selectedId)?.parentId; id; id = built.nodes.get(id).parentId) {
        revealed.add(id)
    }
    const isExpanded = id => revealed.has(id) || tree.isExpanded(id)
    let prevSection = null
    return flattenTree(built, isExpanded).map(({ id, depth, isLast, through }) => {
        const node = built.nodes.get(id)
        const { session } = node
        let sectionKey = null
        let separator = null
        if (depth === 0) {
            const { effective } = node
            let entry
            if (effective.pinned) {
                sectionKey = 'n-pinned'
                entry = { label: labels.pinned }
            } else if (effective.active) {
                sectionKey = 'n-active'
                entry = { label: labels.active }
            } else {
                const bucket = dateBucketSeparator(effective.dateKey, nowMs)
                sectionKey = `n-${bucket.key}`
                entry = bucket.entry
            }
            if (sectionKey !== prevSection) separator = entry
            prevSection = sectionKey
        }
        const hasChildren = node.childIds.length > 0
        const expanded = isExpanded(id)
        return {
            session,
            sectionKey,
            separator,
            treeRow: {
                depth,
                isLast,
                through,
                hasChildren,
                expanded,
                sameProjectAsParent: sharesProjectWithParent(built, id),
                activity: hasChildren && !expanded
                    ? treeActivity([id, ...node.descendantIds], {
                        processStates,
                        sessions: tree.lookup,
                        viewedId: null,
                        isUnread: tree.isUnread,
                    })
                    : null,
                hint: depth === 0 && node.hintParent ? getSessionDisplayName(node.hintParent) : null,
            },
        }
    })
}

/** The session of the visible row `sessionId` names, else null: a selection
 *  the filter hides selects nothing. */
export function selectedRowSession(rows, sessionId) {
    return rows.find(row => row.session.id === sessionId)?.session || null
}
