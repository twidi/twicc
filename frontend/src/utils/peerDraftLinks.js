/**
 * The link between a draft and the peer messages delivered to it (design
 * 6.7b). A draft has no server row, so each delivery is recorded with no
 * target; the store keeps the message ids and links each one once the real
 * session exists (`_tryLinkPeerDelivery` in `stores/data.js`). A draft can
 * receive several messages: the link is a list.
 */

/**
 * The ids with `messageId` appended, as a new array. A message already in the
 * list (a redelivery to the same draft) is not added twice. Ids compare as
 * strings: the REST pk is a number, a prop can carry it as a string.
 *
 * @param {?Array<number|string>} ids - the current list (absent: empty).
 * @param {?(number|string)} messageId - `PeerMessage.id`; null adds nothing.
 * @returns {Array<number|string>}
 */
export function addPeerMessageLink(ids, messageId) {
    const list = Array.isArray(ids) ? [...ids] : []
    if (messageId == null) return list
    if (!list.some(id => String(id) === String(messageId))) list.push(messageId)
    return list
}

/**
 * The ids without `messageId`, as a new array (same string comparison as
 * `addPeerMessageLink`). Absent ids read as empty.
 *
 * @param {?Array<number|string>} ids
 * @param {number|string} messageId
 * @returns {Array<number|string>}
 */
export function removePeerMessageLink(ids, messageId) {
    const list = Array.isArray(ids) ? ids : []
    return list.filter(id => String(id) !== String(messageId))
}

/**
 * The message ids of a stored draft record. Records written before the list
 * existed hold one scalar `peerMessageId`: it reads as a one-item list. The
 * IndexedDB draft records are schemaless, so no migration is needed.
 *
 * @param {?object} record - the IndexedDB draft record.
 * @returns {Array<number|string>}
 */
export function restorePeerMessageIds(record) {
    if (Array.isArray(record?.peerMessageIds)) return [...record.peerMessageIds]
    if (record?.peerMessageId != null) return [record.peerMessageId]
    return []
}
