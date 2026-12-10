// Owner-side link-opening options of the broker host for a bookmarked artifact
// (design docs/plans/2026-12-10-artifact-link-opening-design.md §7.1). Shared by
// every owner run context so each one wires the same three options.
//
// `post(path, body)` is injected: the SPA passes an `apiFetch` wrapper, the
// dedicated artifact page a plain same-origin `fetch` (its bundle must not
// import the SPA).

/**
 * @param {() => (object|null)} getBookmark  The live bookmark (or null).
 * @param {(path: string, body: object) => Promise<unknown>} post
 * @returns {{ getLinkAllowedHosts: () => object, getLinkDeniedHosts: () => object, persistLinkAllow: (url: string) => Promise<void> }}
 */
export function bookmarkLinkConsent(getBookmark, post) {
    return {
        getLinkAllowedHosts: () => getBookmark()?.link_allowed_hosts ?? {},
        getLinkDeniedHosts: () => getBookmark()?.link_denied_hosts ?? {},
        async persistLinkAllow(url) {
            const id = getBookmark()?.id
            if (id == null) return
            await post(`/api/artifact-bookmarks/${id}/link-allowed-hosts/`, { url })
        },
    }
}

/** A `post` for `bookmarkLinkConsent` over a fetch-like function; throws on an HTTP error. */
export function jsonPoster(fetchLike) {
    return async (path, body) => {
        const res = await fetchLike(path, {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify(body),
        })
        if (res && res.ok === false) throw new Error(`request failed (${res.status})`)
        return res
    }
}
