import { localUiError } from '../i18n/uiMessages.js'

/** The Android share-only file prompt answers an `accept` that holds this token plus the share id. */
export const SHARE_TOKEN_PREFIX = '.twicc-share-'
export const HANDLED_SHARES_KEY = 'twicc.android.handledShares'
const HANDLED_SHARES_LIMIT = 20

export function shareAcceptToken(shareId) {
    return `${SHARE_TOKEN_PREFIX}${shareId}`
}

function readHandled(storage) {
    try {
        const value = JSON.parse(storage?.getItem(HANDLED_SHARES_KEY) ?? '[]')
        return Array.isArray(value) ? value.filter(id => typeof id === 'string') : []
    } catch {
        return [] // Malformed or unavailable storage reads as an empty set.
    }
}

/** True when this page already attached the share, even before a reload or a rebuilt browser. */
export function isShareHandled(storage, id) {
    return readHandled(storage).includes(id)
}

/** Records the share id among the last 20 handled ids (newest last). */
export function markShareHandled(storage, id) {
    const ids = [...readHandled(storage).filter(item => item !== id), id].slice(-HANDLED_SHARES_LIMIT)
    try { storage?.setItem(HANDLED_SHARES_KEY, JSON.stringify(ids)) }
    catch { /* Storage can be full or denied; the native replay guard still protects the share. */ }
}

/** Resolves with the combined inline text of the share (`""` when it has none). */
export async function readShareText(client, shareId) {
    const state = await client.request('share.text', { shareId })
    if (typeof state?.text !== 'string') throw localUiError('common.android.errors.actionFailed')
    return state.text
}

export async function completeShare(client, shareId) {
    await client.request('share.complete', { shareId })
}

export async function cancelShare(client, shareId) {
    await client.request('share.cancel', { shareId })
}
