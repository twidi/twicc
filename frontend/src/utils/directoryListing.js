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

/**
 * Load an unloaded directory, then every further level its compacted row ends
 * on: a listing can leave a single subdirectory unloaded (no read-ahead on slow
 * mounts), and the row would otherwise open on nothing.
 *
 * @param {() => {effectiveNode: object, effectivePath: string}} chain - the
 *     current end of the compacted row; read again after each listing
 * @param {(path: string) => Promise<object|null>} fetchListing
 * @param {() => boolean} [isCancelled]
 */
export async function loadDirectoryChain(chain, fetchListing, isCancelled = () => false) {
    let { effectiveNode, effectivePath } = chain()
    while (effectiveNode.loaded === false && !isCancelled()) {
        const data = await fetchListing(effectivePath)
        if (!data) return
        effectiveNode.children = data.children || []
        effectiveNode.loaded = true
        ;({ effectiveNode, effectivePath } = chain())
    }
}
