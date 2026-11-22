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

// Only the formats the native preview writes (spec 6.11): never another scheme or type in an `<img>`.
const PREVIEW_DATA_URL = /^data:image\/(?:jpeg|png);base64,/
const NO_PREVIEW = Object.freeze({ status: 'none', dataUrl: null })

/** A shared file gets a native preview only when its MIME type is `image/…` (spec 6.11). */
export function isPreviewableShareFile(file) {
    return typeof file?.mimeType === 'string' && file.mimeType.trim().toLowerCase().startsWith('image/')
}

/**
 * Resolves with the preview of image file `index` of the share: `{ status: 'ready', dataUrl }`,
 * `{ status: 'pending' }` while the native job runs, else `{ status: 'none' }`. A bridge error
 * (an old APK, an ended share) rejects.
 */
export async function readSharePreview(client, shareId, index) {
    const state = await client.request('share.preview', { shareId, index })
    if (state?.status === 'ready' && typeof state.dataUrl === 'string' && PREVIEW_DATA_URL.test(state.dataUrl)) {
        return { status: 'ready', dataUrl: state.dataUrl }
    }
    if (state?.status === 'pending') return { status: 'pending', dataUrl: null }
    return { ...NO_PREVIEW }
}

/**
 * The bytes of a native preview data URL as a Blob of its own type. The page keeps
 * the Blob behind an object URL, not the base64 string (spec 6.11). Throws on any
 * other URL.
 */
export function previewDataUrlToBlob(dataUrl) {
    const match = typeof dataUrl === 'string' ? /^data:(image\/(?:jpeg|png));base64,(.*)$/s.exec(dataUrl) : null
    if (!match) throw new TypeError('Not a preview data URL')
    const binary = atob(match[2])
    const bytes = new Uint8Array(binary.length)
    for (let index = 0; index < binary.length; index++) bytes[index] = binary.charCodeAt(index)
    return new Blob([bytes], { type: match[1] })
}
