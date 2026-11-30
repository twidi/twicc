/**
 * When the Git panel re-fetches the open file's diff after an index refresh.
 *
 * `git-index-files?diff_tokens=1` returns, next to the tree, one change token
 * per file (`diff_tokens: { path: token }`). A token covers everything the
 * index diff shows: the file's blob at HEAD, the file on disk (inode, size,
 * mtime, ctime) and its staged/unstaged statuses. The panel records the token
 * a diff was fetched with, and re-fetches only when the token changes.
 *
 * Any doubt keeps the old behaviour (re-fetch on each refresh): no recorded
 * fetch, a file without a token (conflicts and the cases the backend cannot
 * cover), a payload without tokens, or another URL (file or git root).
 */

/**
 * Split a `git-index-files` payload into the data the panel renders and the
 * change tokens. The tokens stay out of the rendered data: a token change
 * alone must not count as a tree change (it would clear the tree search and
 * re-render the tree).
 *
 * @param {object|null} payload
 * @returns {{ data: object|null, diffTokens: object|null }} `diffTokens` is
 *   null when the payload has none.
 */
export function splitIndexFilesPayload(payload) {
    if (!payload) return { data: null, diffTokens: null }
    const { diff_tokens: diffTokens, ...data } = payload
    return { data, diffTokens: diffTokens && typeof diffTokens === 'object' ? diffTokens : null }
}

/**
 * Look up a file's token in a token map, or null when unknown.
 *
 * @param {object|null} diffTokens
 * @param {string} file - path relative to the git root
 * @returns {string|null}
 */
export function diffTokenFor(diffTokens, file) {
    if (!diffTokens || !file) return null
    const token = diffTokens[file]
    return typeof token === 'string' && token ? token : null
}

/**
 * The record of a diff fetch: its URL and the file's token when it started.
 * Null when there is no token (nothing to compare against later).
 *
 * @param {string} url
 * @param {string|null} token
 * @returns {{ url: string, token: string }|null}
 */
export function indexDiffRecord(url, token) {
    return url && token ? { url, token } : null
}

/**
 * Whether the open file's diff must be fetched again.
 *
 * @param {{ url: string, token: string }|null} lastFetched - record of the
 *   last successful index diff fetch, see indexDiffRecord
 * @param {string} url - the index diff URL for the open file now
 * @param {string|null} currentToken - the open file's token in the fresh payload
 * @returns {boolean}
 */
export function shouldRefetchIndexDiff(lastFetched, url, currentToken) {
    if (!lastFetched || !currentToken) return true
    return lastFetched.url !== url || lastFetched.token !== currentToken
}
