// frontend/src/utils/codeCommentsStorage.js
// IndexedDB CRUD for code comments (inline annotations on code lines).
// Uses the shared 'twicc' database managed by draftStorage.js.

import { getDb, CODE_COMMENTS_STORE } from './draftStorage.js'

/**
 * Build the compound key array for IndexedDB operations (delete, get).
 */
export function buildKeyArray({ projectId, sessionId, filePath, source, sourceRef, lineNumber }) {
    return [projectId, sessionId, filePath, source, sourceRef, lineNumber]
}

/**
 * Save (create or update) a code comment.
 * The store uses a compound keyPath, so the key is extracted from the object automatically.
 * @param {Object} comment - The comment data object (must include all keyPath fields)
 * @returns {Promise<void>}
 */
export async function saveCodeComment(comment) {
    const db = await getDb()
    return new Promise((resolve, reject) => {
        const tx = db.transaction(CODE_COMMENTS_STORE, 'readwrite')
        const store = tx.objectStore(CODE_COMMENTS_STORE)
        const request = store.put(comment)
        request.onsuccess = () => resolve()
        request.onerror = () => reject(request.error)
    })
}

/**
 * Delete a code comment by compound key array.
 * @param {Array} keyArray - [projectId, sessionId, filePath, source, sourceRef, lineNumber]
 * @returns {Promise<void>}
 */
export async function deleteCodeComment(keyArray, previousKeys) {
    if (previousKeys) {
        await moveCodeComments([{ sourceKeys: [...previousKeys], targetKey: keyArray, remove: true }])
        return
    }
    const db = await getDb()
    return new Promise((resolve, reject) => {
        const tx = db.transaction(CODE_COMMENTS_STORE, 'readwrite')
        const store = tx.objectStore(CODE_COMMENTS_STORE)
        tx.oncomplete = () => resolve()
        tx.onabort = () => reject(tx.error || new Error('Comment deletion aborted'))
        store.delete(keyArray)
    })
}

/**
 * Get all code comments (used at app startup to hydrate the store).
 * @returns {Promise<Array>} Array of comment data objects
 */
export async function getAllCodeComments() {
    const db = await getDb()
    return new Promise((resolve, reject) => {
        const tx = db.transaction(CODE_COMMENTS_STORE, 'readonly')
        const store = tx.objectStore(CODE_COMMENTS_STORE)
        const request = store.getAll()
        request.onsuccess = () => resolve(request.result || [])
        request.onerror = () => reject(request.error)
    })
}

/**
 * Read both sides under the write lock. Another tab may already have edited,
 * deleted, or moved a comment since this tab hydrated its copy.
 * Return the committed value for each move, or null if both sides disappeared.
 */
export async function moveCodeComments(moves) {
    const db = await getDb()
    return new Promise((resolve, reject) => {
        const tx = db.transaction(CODE_COMMENTS_STORE, 'readwrite')
        const store = tx.objectStore(CODE_COMMENTS_STORE)
        const results = []
        tx.oncomplete = () => resolve(results)
        tx.onabort = () => reject(tx.error || new Error('Comment move aborted'))
        const missing = new Map()
        let scan
        function apply(index, latest, keysToDelete) {
            const { comment, edited, targetKey, remove } = moves[index]
            for (const key of keysToDelete) store.delete(key)
            if (remove) {
                store.delete(targetKey)
                results[index] = null
                return
            }
            if (edited && (comment.updatedAt ?? 0) >= (latest.updatedAt ?? 0)) latest = comment
            const updated = { ...latest, projectId: comment.projectId }
            if (keysToDelete.length || edited) store.put(updated)
            results[index] = updated
        }
        // Only a miss on every known key needs a scan. Share it across the
        // transaction and compare the five identity fields after projectId.
        function findIntermediate(index, targetKey) {
            missing.set(JSON.stringify(targetKey.slice(1)), index)
            results[index] = null
            if (scan) return
            scan = store.getAll()
            scan.onsuccess = () => {
                const found = new Map()
                for (const stored of scan.result) {
                    const key = buildKeyArray(stored)
                    const id = missing.get(JSON.stringify(key.slice(1)))
                    if (id === undefined) continue
                    const match = found.get(id) ?? { latest: stored, keys: [] }
                    if ((stored.updatedAt ?? 0) > (match.latest.updatedAt ?? 0)) match.latest = stored
                    match.keys.push(key)
                    found.set(id, match)
                }
                for (const [id, match] of found) apply(id, match.latest, match.keys)
            }
        }
        for (const [index, { sourceKeys, targetKey }] of moves.entries()) {
            // IndexedDB delivers requests in order. The destination wins timestamp ties.
            const reads = [...sourceKeys, targetKey].map(key => store.get(key))
            reads.at(-1).onsuccess = () => {
                let latest = null
                for (const read of reads) {
                    const value = read.result
                    if (value && (!latest || (value.updatedAt ?? 0) >= (latest.updatedAt ?? 0))) latest = value
                }
                if (latest) apply(index, latest, sourceKeys)
                else findIntermediate(index, targetKey)
            }
        }
    })
}
