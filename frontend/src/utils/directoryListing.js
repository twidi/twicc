import { remoteUiMessage } from '../i18n/remoteMessages.js'
import { localUiMessage } from '../i18n/uiMessages.js'

/**
 * Read a `directory-tree` answer. A refused listing throws an Error whose
 * `uiMessage` gives the reason, so the tree can show it.
 *
 * @param {Response} res
 * @returns {Promise<object>} the listing
 */
export async function readDirectoryListing(res) {
    if (res.ok) return await res.json()
    const data = await res.json().catch(() => ({}))
    throw Object.assign(new Error(data.error || `HTTP ${res.status}`), {
        uiMessage: remoteUiMessage(data, data.error || localUiMessage('files.errors.loadDirectory')),
    })
}
