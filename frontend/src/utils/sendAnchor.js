// frontend/src/utils/sendAnchor.js
// Pure helpers for the per-session send anchor: the message the user sent from
// this tab, which the chat view keeps at the top of the visible area. The anchor
// follows the message's row (bubble → real line, → failed bubble) and ends when
// that row disappears with no replacement
// (docs/plans/2026-12-04-anchor-sent-message-design.md §B2, §B3).

/**
 * @typedef {Object} SendAnchor
 * @property {number} seq - Send sequence: a new anchor has a new value
 * @property {number} rowLineNum - Line number of the row the anchor follows
 * @property {string} requestId - The send's request id: a failure follows only its own send
 * @property {boolean} clamp - Whether the anchored message is clamped ("Show more", §B4)
 * @property {number|null} clampPx - The clamp height, set when the anchor applies, then grown
 *   with the visible height (never shrunk)
 * @property {boolean} expanded - Whether the user clicked "Show more"
 */

/**
 * Create the anchor of a new send.
 * @param {number} seq
 * @param {number} rowLineNum - The bubble's line number
 * @param {string} requestId
 * @returns {SendAnchor}
 */
export function createSendAnchor(seq, rowLineNum, requestId) {
    return { seq, rowLineNum, requestId, clamp: true, clampPx: null, expanded: false }
}

/**
 * Move the entry of `fromId` to `toId` in a session-keyed map, when present.
 * @param {Object|undefined} map
 * @param {string} fromId
 * @param {string} toId
 */
export function moveSessionKeyed(map, fromId, toId) {
    if (!map || map[fromId] === undefined) return
    map[toId] = map[fromId]
    delete map[fromId]
}

/**
 * True when an anchor exists and no visual item shows its row.
 * @param {SendAnchor|null|undefined} anchor
 * @param {Array<{ lineNum: number }>} visualItems
 * @returns {boolean}
 */
export function anchorRowMissing(anchor, visualItems) {
    if (!anchor) return false
    // From the end: the anchored row is near the end of the list.
    for (let index = visualItems.length - 1; index >= 0; index -= 1) {
        if (visualItems[index].lineNum === anchor.rowLineNum) return false
    }
    return true
}

/**
 * Carry an anchor from a removed row to the row that replaces it.
 * @param {SendAnchor|null|undefined} anchor
 * @param {number|null|undefined} fromLineNum - The removed row's line number
 * @param {number|null} toLineNum - The replacing row's line number, or null when none replaces it
 * @param {{ clamp?: boolean }} [options] - `clamp: false` drops the clamp (a failed bubble)
 * @returns {SendAnchor|null|undefined} The same anchor when it is on another row,
 *   null when the anchor ends, else a new anchor on `toLineNum`
 */
export function followSendAnchor(anchor, fromLineNum, toLineNum, { clamp } = {}) {
    if (!anchor || anchor.rowLineNum !== fromLineNum) return anchor
    if (toLineNum === null) return null
    return { ...anchor, rowLineNum: toLineNum, clamp: clamp ?? anchor.clamp }
}
