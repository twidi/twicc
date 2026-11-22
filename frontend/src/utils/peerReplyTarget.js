import { i18n } from '../i18n/index.js'

/**
 * The hard cap the backend enforces on a peer message title
 * (`peer_messages.PEER_MESSAGE_TITLE_MAX_CHARS`): an over-long title is
 * REJECTED, never truncated server-side, so the composer must not exceed it.
 */
export const PEER_MESSAGE_TITLE_MAX_CHARS = 100

/**
 * The subject proposed when replying: the parent's, prefixed once.
 *
 * Email's convention — a thread carries one "Re:" whatever its depth, so a
 * reply to a reply does not grow a prefix chain. The result is flattened to a
 * single line and truncated to the backend's cap (an ellipsis, since a
 * proposal the user can still edit beats a rejected send).
 */
export function replySubject(parentTitle, maxChars = PEER_MESSAGE_TITLE_MAX_CHARS) {
    const flat = String(parentTitle || '').replace(/\s+/g, ' ').trim()
    if (!flat) return ''
    const subject = /^re:\s/i.test(flat) ? flat : `Re: ${flat}`
    if (subject.length <= maxChars) return subject
    return `${subject.slice(0, maxChars - 1)}…`
}

/**
 * Choose whether reply-target initialization can use a normal picker candidate
 * or must ask the store's by-id loader for the session.
 */
export function chooseReplyTargetSource(sessionId, candidates) {
    const session = candidates.find(candidate => candidate.id === sessionId)
    if (session) return { kind: 'candidate', session }
    return { kind: 'load', sessionId }
}

/**
 * The session picker's row rule (peer review dialog, Android share dialog):
 * its non-pagination exclusions. Project list membership and project
 * staleness are deliberately absent: the normal picker can render a worktree
 * or stale-project row when its explicit scope produces that row. Drafts are
 * listed (design 6.7b): the owner may fill a draft prepared in advance.
 */
export function isSessionPickerRowEligible(session, archivedProjectIds) {
    return !!session
        && !session.parent_session_id
        && !session.hidden
        && !session.archived
        && !archivedProjectIds.has(session.project_id)
}

/**
 * Whether a session is a valid reply target: the picker row rule, without
 * drafts. A reply target is always a server session, never a draft. Used for
 * the reply-target warnings, seeding and pagination recovery.
 */
export function isReplyTargetPickerEligible(session, archivedProjectIds) {
    return isSessionPickerRowEligible(session, archivedProjectIds) && !session.draft
}

/**
 * Restore an eligible hydrated target omitted only by the current page bound.
 * Existing and ineligible targets preserve the exact input array reference.
 */
export function recoverReplyTargetPagination(
    candidates,
    target,
    archivedProjectIds,
    compareSessions,
) {
    // Deliberately the reply-target rule, not the picker's row rule: the
    // recovered target is a reply target, a server session, never a draft.
    if (!isReplyTargetPickerEligible(target, archivedProjectIds)) return candidates
    if (candidates.some(candidate => candidate.id === target.id)) return candidates
    return [...candidates, target].sort(compareSessions)
}

/**
 * Let one browser paint complete before mounting work that can block the main
 * thread. The first frame paints; the second frame resumes the caller.
 */
export function waitForNextPaint(
    scheduleFrame = callback => globalThis.requestAnimationFrame(callback),
) {
    return new Promise(resolve => {
        scheduleFrame(() => scheduleFrame(resolve))
    })
}

/** Whether a pending inbound reply still waits for its local target lookup. */
export function shouldShowReplyTargetPreparation(detail, settled) {
    return !settled
        && detail?.direction === 'in'
        && detail?.status === 'pending'
        && detail?.reply_target != null
}

/** Switch to a delivery mode (`null` closes both pickers) and identify the first
 *  allowed existing-picker activation. */
export function deliveryPickerTransition(
    mode,
    existingPickerMounted,
    deliveryBlocked = false,
) {
    return {
        mode,
        prepareExisting: mode === 'existing' && !existingPickerMounted && !deliveryBlocked,
        dismissRefusalConfirmation: true,
    }
}

/**
 * Choose which resolution actions the review dialog can expose.
 *
 * The two delivery actions are always offered: a resolved message can be
 * placed in a composer again (wrong session picked, draft cleared). "Done"
 * and "refuse" are answers to the sender, who only ever learns the first
 * one: offered while the message is pending only, since a later one would
 * change a local label while reading as an answer.
 */
export function peerDeliveryActionVisibility(deliveryBlocked, status) {
    const pending = status === 'pending'
    return {
        delivery: !deliveryBlocked,
        done: pending,
        refusal: pending,
    }
}

/** Identify the one resolution button that owns progress while an action runs. */
export function activePeerResolutionAction(busy, confirmingRefuse, mode, markingDone = false) {
    if (!busy) return null
    if (markingDone) return 'done'
    if (confirmingRefuse) return 'refuse'
    if (mode === 'existing' || mode === 'new') return mode
    return null
}

/**
 * The "answered by" line of a message that received replies — `null` without
 * any. A reply always sits on the other side of its parent: replies to an
 * outbound message are the peer's, replies to an inbound one are the owner's.
 */
export function answeredByLabel(direction, latestReplyAuthor, peerLabel) {
    if (!latestReplyAuthor) return null
    const human = latestReplyAuthor === 'human'
    if (direction === 'out') {
        return human ? i18n.global.t('workspace.peers.answeredBy.peer', { peer: peerLabel }) : i18n.global.t('workspace.peers.answeredBy.peerAgent', { peer: peerLabel })
    }
    return human ? i18n.global.t('workspace.peers.answeredBy.you') : i18n.global.t('workspace.peers.answeredBy.yourAgent')
}
