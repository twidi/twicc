// frontend/src/utils/peerFocus.js
//
// Focus one peer row of the peers manager (PeersManagerDialog.vue), opened from a timeline row on that peer: scroll
// it into view and highlight it for a moment. Pure DOM: the rows carry `data-peer-id`, and the id is compared with
// each row's dataset, never put in a selector (an id from data must not be selector syntax).

export const FOCUS_CLASS = 'pm-row--focus'
export const FOCUS_DURATION_MS = 2000

// The pending end of each row's highlight: a second focus restarts it instead of ending early.
const timers = new WeakMap()

/**
 * @param {ParentNode|null} root - The dialog element.
 * @param {string|null} peerId
 * @returns {Element|null} The focused row; null when no row has this id (a deleted peer): nothing happens then.
 */
export function focusPeerRow(root, peerId) {
    if (!root || peerId == null) return null
    const wanted = String(peerId)
    const row = Array.from(root.querySelectorAll('[data-peer-id]')).find((element) => element.dataset.peerId === wanted) ?? null
    if (!row) return null
    row.scrollIntoView({ block: 'nearest' })
    row.classList.add(FOCUS_CLASS)
    clearTimeout(timers.get(row))
    timers.set(row, setTimeout(() => {
        timers.delete(row)
        row.classList.remove(FOCUS_CLASS)
    }, FOCUS_DURATION_MS))
    return row
}
