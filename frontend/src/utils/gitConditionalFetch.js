/**
 * Conditional requests of the Git panel polls (`git-index-files` for the pane
 * and for the tab label, `git-log`). Design:
 * docs/plans/2026-11-30-git-panel-cached-polling-design.md §5.
 *
 * The backend sends an `ETag` (digest of the exact body) and answers 304 when
 * the request's `If-None-Match` names it. A 304 stands for a 200 that carries
 * the body of the validator the request was sent with (`sent`): the panel
 * applies that body through its usual code, unless the panel state is still
 * the one that body produced (fast path: no parse, no compare).
 *
 * A validator: `{ url, etag, text, tokens, applied }`
 * - `etag`: the header value, verbatim (it may be `W/"…"`);
 * - `text`: the raw 200 body, never shared with the panel state;
 * - `tokens`: the `diff_tokens` of that body (pane kind, set by the caller);
 * - `applied`: null until the apply step ran, then `{ state, epoch }`
 *   (see appliedRecord). Written only to the validator the body came from.
 *
 * Each GitPanel instance holds its own validators (createGitValidators).
 */

export const GIT_VALIDATOR_KIND = Object.freeze({
    PANE_INDEX: 'paneIndex',
    LABEL_INDEX: 'labelIndex',
    GIT_LOG: 'gitLog',
})

/** One validator slot per kind, all empty. */
export function createGitValidators() {
    return {
        [GIT_VALIDATOR_KIND.PANE_INDEX]: null,
        [GIT_VALIDATOR_KIND.LABEL_INDEX]: null,
        [GIT_VALIDATOR_KIND.GIT_LOG]: null,
    }
}

/**
 * Send a request, conditional when the kind's validator is for the same URL.
 *
 * The validator is captured when the request is sent. A 200 with an `ETag`
 * replaces the kind's validator; a 200 without `ETag`, an error status, a
 * network failure, an invalid body or a 304 without a sent condition drops
 * it. A 304 never touches the kind's current validator: it returns `sent`.
 *
 * @param {Function} apiFetch
 * @param {object} validators - from createGitValidators (mutated)
 * @param {string} kind - a GIT_VALIDATOR_KIND value
 * @param {string} url
 * @returns {Promise<{ failed: boolean, notModified: boolean, res: Response,
 *   sent?: object, body?: any, validator?: object|null }>}
 *   - failed: today's `!res.ok` (the caller stops);
 *   - notModified: `sent` holds the validated body;
 *   - else `body` is the parsed 200 body and `validator` the new validator
 *     (null without `ETag`).
 *   Throws on a network failure or an invalid JSON body (as `res.json()`).
 */
export async function conditionalGitFetch(apiFetch, validators, kind, url) {
    const current = validators[kind]
    const sent = current && current.url === url ? current : null
    let res
    try {
        res = sent
            ? await apiFetch(url, { headers: { 'If-None-Match': sent.etag }, cache: 'no-store' })
            : await apiFetch(url)
    } catch (error) {
        validators[kind] = null
        throw error
    }
    if (res.status === 304) {
        if (sent) return { failed: false, notModified: true, res, sent }
        validators[kind] = null
        return { failed: true, notModified: false, res }
    }
    validators[kind] = null
    if (!res.ok) return { failed: true, notModified: false, res }
    const text = await res.text()
    const body = JSON.parse(text)
    const etag = res.headers?.get('ETag') || null
    const validator = etag ? { url, etag, text, tokens: null, applied: null } : null
    validators[kind] = validator
    return { failed: false, notModified: false, res, body, validator }
}

/**
 * The body a validator stands for, parsed afresh (never shared with the state).
 *
 * @param {{ text: string }} validator
 */
export function validatedBody(validator) {
    return JSON.parse(validator.text)
}

/**
 * What the apply step left: the raw value of each state ref, and the panel's
 * in-place epoch at that moment.
 *
 * @param {Object<string, { value: any }>} refs
 * @param {number} epoch
 * @param {Function} toRaw - Vue's toRaw (injected: tests pass plain refs)
 * @returns {{ state: object, epoch: number }}
 */
export function appliedRecord(refs, epoch, toRaw) {
    const state = {}
    for (const [name, ref] of Object.entries(refs)) state[name] = toRaw(ref.value)
    return { state, epoch }
}

/**
 * Fast path of a 304: the panel state is still exactly what the validated
 * body produced. Needs a record (the apply step ran), no in-place write since
 * (same epoch), and the same value in every ref (no assignment since).
 *
 * @param {{ applied: { state: object, epoch: number }|null }} sent
 * @param {Object<string, { value: any }>} refs
 * @param {number} epoch - the panel's in-place epoch now
 * @param {Function} toRaw
 */
export function canSkipApply(sent, refs, epoch, toRaw) {
    const applied = sent.applied
    if (!applied || applied.epoch !== epoch) return false
    return Object.entries(refs).every(([name, ref]) => toRaw(ref.value) === applied.state[name])
}
