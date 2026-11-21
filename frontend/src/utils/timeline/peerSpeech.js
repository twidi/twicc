// frontend/src/utils/timeline/peerSpeech.js
//
// Which peer rows timeline speech reads, with which sentence, and how their context is announced (timeline speech
// peer events spec, sections 4 to 6). Pure: it reads a timeline event and the facts the caller read when the
// sentence is built (the peer's current local name, whether a "needs you" row is settled, whether the request a
// withdrawal closes was heard).
//
// The native reader holds a copy in src/twicc/tts/peer_speech.py; tests/test_timeline_peer_speech_sync.py runs both
// on one case table. The sentences are the catalog keys `session.timelineSpeech.peer.<key>`.

import { TITLE_MAX, truncateText } from './eventTime.js'

/** The 41 keys, in catalog order. */
export const PEER_SPEECH_KEYS = [
    'intro',
    'received', 'receivedNoPeer',
    'reply', 'replyNoPeer', 'replyNoTitle', 'replyNoPeerNoTitle',
    'requestReceived', 'reconnectReceived', 'requestVerified',
    'acceptedByPeer', 'acceptedByPeerNoPeer', 'reconnectAccepted', 'reconnectAcceptedNoPeer',
    'resolvedDelivered', 'resolvedDeliveredNoPeer', 'resolvedDeliveredNoTitle', 'resolvedDeliveredNoPeerNoTitle',
    'resolvedDone', 'resolvedDoneNoPeer', 'resolvedDoneNoTitle', 'resolvedDoneNoPeerNoTitle',
    'resolvedRefused', 'resolvedRefusedNoPeer', 'resolvedRefusedNoTitle', 'resolvedRefusedNoPeerNoTitle',
    'broken', 'brokenNoPeer',
    'failed', 'failedNoPeer', 'failedNoTitle', 'failedNoPeerNoTitle',
    'sentByAgent', 'sentByAgentNoPeer', 'sentByAgentNoTitle', 'sentByAgentNoPeerNoTitle',
    'sentByExternal', 'sentByExternalNoPeer', 'sentByExternalNoTitle', 'sentByExternalNoPeerNoTitle',
    'reconnectWithdrawn',
]

/**
 * The key bases that take the `peer` slot. Without a local name, they take the `NoPeer` variant. The other bases
 * never name the peer: a new pairing request has no local name yet.
 */
export const PEER_SLOT_BASES = new Set([
    'received', 'reply', 'acceptedByPeer', 'reconnectAccepted', 'resolvedDelivered', 'resolvedDone',
    'resolvedRefused', 'broken', 'failed', 'sentByAgent', 'sentByExternal',
])

/** The key bases that take the `title` slot. Without a title, they take the `NoTitle` variant. */
const TITLED_BASES = new Set([
    'reply', 'resolvedDelivered', 'resolvedDone', 'resolvedRefused', 'failed', 'sentByAgent', 'sentByExternal',
])

/** Rows that wait for the listener: dropped when they are settled at the time their sentence is built. */
const NEEDS_YOU_KINDS = new Set(['peer_request.received', 'peer_request.verified', 'peer_message.received'])

const RESOLVED_BASES = new Map([['delivered', 'resolvedDelivered'], ['done', 'resolvedDone'], ['refused', 'resolvedRefused']])

/** The session part of the context of a row announced with the introduction (no session, or a hidden one). */
export const INTRO_CONTEXT = 'peer-messaging'

function dataOf(event) {
    const data = event.data
    return data !== null && typeof data === 'object' && !Array.isArray(data) ? data : {}
}

/** The other instance caused the row. */
const byPeer = (event) => event.actor === 'external' && event.via === 'peer'

/**
 * Whether the row is read, from its kind, author and reason alone (spec section 4).
 *
 * @param {object} event
 * @returns {boolean}
 */
export function isPeerSpeechRow(event) {
    const kind = event.kind
    if (NEEDS_YOU_KINDS.has(kind) || kind === 'peer_message.resolved') return true
    if (kind === 'peer.accepted') return byPeer(event)
    if (kind === 'peer.broken') return event.reason === 'remote_credential_rejected'
    if (kind === 'peer_message.failed') return event.actor !== 'user'
    if (kind === 'peer_message.sent') {
        return event.actor === 'agent' || (event.actor === 'external' && event.via === 'mcp_external')
    }
    if (kind === 'peer_request.cancelled') return byPeer(event) && event.reason === 'withdrawn'
    return false
}

function baseOf(event, data, facts) {
    switch (event.kind) {
        case 'peer_message.received': return data.reply_to_ours === true ? 'reply' : 'received'
        case 'peer_request.received': return data.reconnect === true ? 'reconnectReceived' : 'requestReceived'
        case 'peer_request.verified': return 'requestVerified'
        case 'peer.accepted': return data.reconnect === true ? 'reconnectAccepted' : 'acceptedByPeer'
        case 'peer_message.resolved': return RESOLVED_BASES.get(data.status) ?? null
        case 'peer.broken': return 'broken'
        case 'peer_message.failed': return 'failed'
        case 'peer_message.sent': return event.actor === 'agent' ? 'sentByAgent' : 'sentByExternal'
        // peer_request.cancelled: only the withdrawal of a request the listener heard.
        default: return facts.request_heard === true ? 'reconnectWithdrawn' : null
    }
}

/** Our title only: the outbound title of a send, failure or resolution, or the title a reply answers. */
function ourTitle(base, data) {
    let title = null
    if (base === 'reply') title = data.reply_to_title
    else if (data.direction === 'out') title = data.title
    return typeof title === 'string' ? title : ''
}

/**
 * The sentence of a peer row, or `null` when it is not read.
 *
 * `facts`: `peer_name` (the peer's current local name), `settled` (a "needs you" row no longer needs the listener),
 * `request_heard` (the request a withdrawal closes was read). `null`: not a read row, a settled "needs you" row, a
 * withdrawal of a request never heard, an unknown resolution status.
 *
 * @param {object} event
 * @param {{peer_name: string, settled: boolean, request_heard: boolean}} facts
 * @returns {{key: string, slots: {peer?: string, title?: string}} | null}
 */
export function peerSpeechSentence(event, facts) {
    if (!isPeerSpeechRow(event)) return null
    if (NEEDS_YOU_KINDS.has(event.kind) && facts.settled === true) return null
    const data = dataOf(event)
    const base = baseOf(event, data, facts)
    if (base === null) return null
    let key = base
    const slots = {}
    if (PEER_SLOT_BASES.has(base)) {
        const name = facts.peer_name
        if (typeof name === 'string' && name !== '') slots.peer = truncateText(name, TITLE_MAX).text
        else key += 'NoPeer'
    }
    if (TITLED_BASES.has(base)) {
        const title = ourTitle(base, data)
        if (title !== '') slots.title = truncateText(title, TITLE_MAX).text
        else key += 'NoTitle'
    }
    return { key, slots }
}

/**
 * The session part of the context of a peer speech row: `INTRO_CONTEXT` for a row without a session or with a
 * session hidden when the sentence is built (the announcement does not name it); else the row's session id.
 *
 * @param {object} event
 * @param {{sessionHidden: boolean}} options
 * @returns {string}
 */
export function contextSession(event, { sessionHidden }) {
    const sessionId = event.session_id
    if (sessionHidden || !sessionId) return INTRO_CONTEXT
    return sessionId
}

/**
 * What announces a row: `'project'`, `'session'`, `'intro'`, in order (spec section 6).
 *
 * `context`: the `{project, session}` of the previous spoken row, `null` at the start. `project`: the spoken project
 * of this row, `null` when it has none. `session`: its session id, or `INTRO_CONTEXT`. A change of either part is a
 * context change; the long silence resets the context.
 *
 * @param {{project: string|null, session: string}|null} context
 * @param {{project: string|null, session: string, silenceReset?: boolean}} row
 * @returns {string[]}
 */
export function announcementParts(context, { project, session, silenceReset = false }) {
    const reset = silenceReset || context === null
    const projectChanged = reset || context.project !== project
    const sessionChanged = reset || context.session !== session
    const parts = project !== null && projectChanged ? ['project'] : []
    if (session === INTRO_CONTEXT) {
        if (projectChanged || sessionChanged) parts.push('intro')
    } else if (sessionChanged) {
        parts.push('session')
    }
    return parts
}
