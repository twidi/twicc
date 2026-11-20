import { i18n } from '../../i18n/index.js'

// frontend/src/utils/timeline/peerEvents.js
//
// The wording, icon, severity, tags and click action of the 18 peer kinds (timeline peer events spec, sections 4 and
// 8). Pure: describeEvent.js calls it and merges the result into the row's view model.
//
// Every field has a fallback: a malformed or future payload (a missing label, an unknown reason) still gives a row.
// The peer label, the address and the message title come from data (some from an unauthenticated request): they stay
// plain strings in value parts, never message syntax, and the components render them as TEXT.

import { TITLE_MAX, truncateText } from './eventTime.js'
import { messageParts, textPart, valuePart } from './parts.js'

/** The 18 peer kinds: relation (`peer_request.*`, `peer.*`) and message (`peer_message.*`) rows. */
export const PEER_KINDS = new Set([
    'peer_request.received', 'peer_request.sent', 'peer_request.verified', 'peer_request.refused', 'peer_request.cancelled',
    'peer.accepted', 'peer.revoked', 'peer.broken', 'peer.renamed',
    'peer_message.received', 'peer_message.delivered', 'peer_message.done', 'peer_message.refused',
    'peer_message.session_linked', 'peer_message.project_changed', 'peer_message.sent', 'peer_message.failed',
    'peer_message.resolved',
])

const key = (name) => `session.timeline.peer.${name}`

function asString(value) {
    return typeof value === 'string' && value !== '' ? value : null
}

/** `map[name]` for an own key only: a reason named "constructor" must not read the prototype. */
function lookup(map, name) {
    return typeof name === 'string' && Object.hasOwn(map, name) ? map[name] : undefined
}

/** [key, icon] of a `peer_request.cancelled` row, by its reason. */
const CANCELLED_REASONS = {
    withdrawn: () => ['reconnectWithdrawn', 'xmark'],
    deleted: (data) => [data.direction === 'sent' ? 'requestRemovedSent' : 'requestRemovedReceived', 'trash'],
    reconnect_cancelled: () => ['reconnectCancelled', 'xmark'],
    revoked: () => ['reconnectCancelled', 'xmark'],
    local_address_changed: () => ['requestCancelledAddressChanged', 'xmark'],
    local_address_disabled: () => ['requestCancelledAddressDisabled', 'xmark'],
}

const BROKEN_REASONS = {
    remote_credential_rejected: 'brokenRejected',
    local_address_changed: 'brokenAddressChanged',
    local_address_disabled: 'brokenAddressDisabled',
}

const RESOLVED_STATUSES = { delivered: 'resolvedDelivered', done: 'resolvedDone', refused: 'resolvedRefused' }

const MESSAGE_KEYS = {
    'peer_message.received': ['messageReceived', 'envelope'],
    'peer_message.delivered': ['messageDelivered', 'share'],
    'peer_message.done': ['messageDone', 'check'],
    'peer_message.refused': ['messageRefused', 'xmark'],
    'peer_message.session_linked': ['messageLinked', 'link'],
    'peer_message.sent': ['messageSent', 'paper-plane'],
    'peer_message.failed': ['messageFailed', 'triangle-exclamation'],
}

/**
 * The label of the peer: its stored label, else the address the user typed (request rows), else "a peer".
 *
 * The label can come from an unauthenticated request (a claimed name, up to 255 characters): the wording shows it cut
 * like a title, and `tooltip` holds the full text when it is cut (empty otherwise).
 *
 * @returns {{part: Object, claimed: boolean, isAddress: boolean, tooltip: string[]}}
 */
function peerLabel(label, claimed, address) {
    const shown = (text) => {
        const cut = truncateText(text, TITLE_MAX)
        return { part: valuePart(cut.text), tooltip: cut.truncated ? [text] : [] }
    }
    if (label) return { ...shown(label), claimed: claimed === true, isAddress: false }
    if (address) return { ...shown(address), claimed: false, isAddress: true }
    return { part: valuePart(i18n.global.t(key('unknownPeer'))), claimed: false, isAddress: false, tooltip: [] }
}

function describeRequest(event, data) {
    const address = asString(data.base_url)
    const peer = peerLabel(asString(data.label), data.claimed, address)
    const reconnect = data.reconnect === true
    let name
    let icon = 'xmark'
    switch (event.kind) {
        case 'peer_request.received': [name, icon] = [reconnect ? 'reconnectReceived' : 'requestReceived', 'handshake']; break
        case 'peer_request.sent': [name, icon] = [reconnect ? 'reconnectSent' : 'requestSent', 'handshake']; break
        case 'peer_request.verified': [name, icon] = ['requestVerified', 'key']; break
        case 'peer_request.refused': name = reconnect ? 'reconnectRefused' : 'requestRefused'; break
        default: [name, icon] = lookup(CANCELLED_REASONS, event.reason)?.(data) ?? ['requestCancelled', 'xmark']
    }
    // The address is a tag, unless it is already the label.
    const tags = [peer.claimed ? i18n.global.t(key('claimedTag')) : null, address && !peer.isAddress ? address : null]
    return { icon, severity: 'neutral', parts: messageParts(key(name), { peer: peer.part }), tags, tooltip: peer.tooltip }
}

function describeRelation(event, data) {
    const peer = peerLabel(asString(data.label), data.claimed, null)
    let name
    let icon
    let severity = 'neutral'
    switch (event.kind) {
        case 'peer.accepted': [name, icon] = [event.actor === 'external' ? 'acceptedByPeer' : 'acceptedByYou', 'handshake']; break
        case 'peer.revoked': [name, icon] = ['revoked', 'ban']; break
        default: [name, icon, severity] = [lookup(BROKEN_REASONS, event.reason) ?? 'broken', 'link-slash', 'warning']
    }
    const tags = [peer.claimed ? i18n.global.t(key('claimedTag')) : null]
    return { icon, severity, parts: messageParts(key(name), { peer: peer.part }), tags, tooltip: peer.tooltip }
}

function describeRenamed(data) {
    const previous = asString(data.old)
    const next = asString(data.new)
    let parts
    if (previous && next) parts = messageParts(key('renamed'), { old: valuePart(previous), new: valuePart(next) })
    else if (next) parts = messageParts(key('named'), { new: valuePart(next) })
    else if (previous) parts = messageParts(key('nameRemoved'), { old: valuePart(previous) })
    else parts = [textPart(i18n.global.t(key('renamedUnknown')))]
    return { icon: 'pen', severity: 'neutral', parts, tags: [] }
}

function describeMessage(event, data) {
    const peer = peerLabel(asString(data.peer_label), data.peer_claimed, null)
    const outbound = data.direction === 'out'
    let name
    let icon
    if (event.kind === 'peer_message.project_changed') {
        const attached = asString(data.new_project_id) !== null
        name = `${attached ? 'projectAttached' : 'projectRemoved'}${outbound ? 'Out' : 'In'}`
        icon = 'folder'
    } else if (event.kind === 'peer_message.resolved') {
        name = lookup(RESOLVED_STATUSES, data.status) ?? 'resolvedOther'
        icon = 'envelope-open'
    } else {
        [name, icon] = MESSAGE_KEYS[event.kind]
    }
    let parts = messageParts(key(name), { peer: peer.part })
    const tooltip = [...peer.tooltip]
    const title = asString(data.title)
    if (title) {
        const cut = truncateText(title, TITLE_MAX)
        if (cut.truncated) tooltip.push(title)
        parts = messageParts(key('withTitle'), { label: parts, title: valuePart(cut.text) })
    }
    const tags = [
        peer.claimed ? i18n.global.t(key('claimedTag')) : null,
        event.kind === 'peer_message.delivered' && data.redelivery === true ? i18n.global.t(key('redeliveredTag')) : null,
    ]
    return {
        icon, severity: event.kind === 'peer_message.failed' ? 'danger' : 'neutral', parts, tags, tooltip,
        action: { type: 'peer-message', messageId: Number.isInteger(data.message_pk) ? data.message_pk : null },
    }
}

/**
 * @param {Object} event - One event of the API, of a kind in `PEER_KINDS`.
 * @param {Object} data - Its payload, an object (describeEvent normalizes it).
 * @returns {{icon: string, severity: string, parts: Array<Object>, tags: Array<string|null>, tooltip: string[],
 *   action: {type: 'peers-manager', peerId: string|null}|{type: 'peer-message', messageId: number|null}}}
 */
export function describePeerEvent(event, data) {
    if (event.kind.startsWith('peer_message.')) return describeMessage(event, data)
    let described
    if (event.kind.startsWith('peer_request.')) described = describeRequest(event, data)
    else if (event.kind === 'peer.renamed') described = describeRenamed(data)
    else described = describeRelation(event, data)
    return { tooltip: [], ...described, action: { type: 'peers-manager', peerId: asString(data.peer_id) } }
}
