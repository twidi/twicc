// Artifact network-broker HOST (design §9). The trusted side of the penpal RPC
// whose other end is the injected shim (shim.js). It owns the broker decision:
// serve the artifact's own assets locally, gate cross-origin requests behind the
// per-artifact allow/deny lists (read live through getters, so a dialog change
// applies to an open preview) + an honest user prompt, and call the server
// proxy — which pins the resolved IP and blocks the cloud metadata address.
//
// Framework-agnostic on purpose: both mounts (the SPA's FilePane wrapper and the
// dedicated shell page, phase 5) call `mountBrokerHost`, passing a `showPrompt`
// that renders in their own UI.

import { WindowMessenger, connect } from 'penpal'

const DEFAULT_PROXY_URL = '/api/artifact-proxy/'

function bytesToBase64(bytes) {
    let binary = ''
    const chunk = 0x8000
    for (let i = 0; i < bytes.length; i += chunk) {
        binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk))
    }
    return btoa(binary)
}

function base64ToBytes(b64) {
    const binary = atob(b64)
    const bytes = new Uint8Array(binary.length)
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)
    return bytes
}

// The canonical allowlist key — must match the backend's normalize_host_key
// (scheme://host:port, effective port explicit, lower-cased, IPv6 bracketed).
const DEFAULT_PORTS = { 'http:': '80', 'https:': '443' }

function normalizeHostKey(url) {
    const u = new URL(url)
    const scheme = u.protocol.replace(':', '').toLowerCase()
    const port = u.port || DEFAULT_PORTS[u.protocol]
    // u.host already lower-cases and brackets IPv6; strip any explicit port to
    // re-append the effective one.
    const host = u.hostname.toLowerCase()
    const bracketed = host.includes(':') ? `[${host}]` : host
    return `${scheme}://${bracketed}:${port}`
}

async function callProxy(proxyUrl, body) {
    const res = await fetch(proxyUrl, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(body),
        credentials: 'same-origin',
    })
    if (res.status === 401) throw new Error('not authenticated')
    return await res.json()
}

// Module-level "This session" grant cache, keyed by consent unit (the bookmark) or, without one, artifact identity. It
// deliberately OUTLIVES a single host instance. The in-SPA preview re-mounts the
// host on every edit (a cache-bust query forces the iframe to reload), and the
// dedicated page re-mounts on reload — which would otherwise wipe the in-memory
// grants and make the user re-approve every already-approved host each time the
// agent iterates on the artifact. Holding the grants in MODULE scope (never on
// `window` / in DOM storage) lets them survive the reload while staying
// unreachable AND unforgeable by the same-origin artifact iframe — `sessionStorage`
// would let a malicious artifact pre-approve hosts and bypass the prompt entirely
// (design §13). Cleared only when the host page itself reloads (this module
// re-evaluates) or the tab closes. Shared by both run contexts (this file is the
// one host core).
// One map per consent channel (design 2026-12-10 §4.2): `fetch` (network
// requests, `{ kind }` values) and `link` (link opening, `{}` values). A grant
// on one channel never covers the other.
const sessionGrants = { fetch: new Map(), link: new Map() } // channel -> consentKey ?? artifactKey -> { "scheme://host:port": {...} }

// Tab-lifetime "this page may write its data/" grants for documents OUTSIDE an
// artifacts root (design 2026-08-05 §6). Module scope like sessionGrants: a
// preview re-mount must not re-prompt; a page reload starts fresh.
const writeGrants = new Set() // artifactKey

function artifactKeyFor(documentUrl) {
    const u = new URL(documentUrl)
    // The cache-bust token lives in the query (`?_=…`), so origin + pathname is
    // stable across reloads of the *same* artifact (and distinct per artifact).
    return u.origin + u.pathname
}

/**
 * The directory a document's own files and `data/` resolve under: the
 * document's folder, or its parent when that folder is `twicc_widgets` (a
 * widget shares its artifact's files and data store; the server maps
 * `<dir>/twicc_widgets/data/…` to `<dir>/data/…` the same way).
 */
export function artifactBaseDir(documentUrl) {
    const dir = new URL('.', documentUrl)
    if (dir.pathname.endsWith('/twicc_widgets/')) return new URL('..', dir).href
    return dir.href
}

// Pending consent decisions shared by every host of one consent unit (a
// bookmark: the artifact and all its widgets), keyed "<channel>|<consentKey>|<hostKey>".
// Each host that needs the host key JOINS the entry and shows the prompt
// through its OWN showPrompt (a prompt only a hidden view shows must never
// leave a joiner waiting). The first USER answer ('session', 'forever',
// 'deny') from any participant settles the entry and aborts the other
// participants' prompts; every waiting request follows it. A participant's
// 'dismiss' (teardown) is not an answer: it only removes that participant.
// The entry is dropped once its outcome is known (a "Forever" persists
// first), or when its last participant leaves before any answer.
// Module scope, like the grants: unreachable from the artifact iframe.
const sharedDecisions = new Map() // "<channel>|<consentKey>|<hostKey>" -> entry

// "Deny" remembered per consent unit until the page reloads (symmetric to the
// "This session" grant): a self-refreshing widget must not re-prompt.
const sessionDenials = { fetch: new Map(), link: new Map() } // channel -> consentKey -> Set<hostKey>

const USER_ANSWERS = new Set(['session', 'forever', 'deny'])
// A participant's early exit that does not depend on the shared answer.
const ALREADY_ALLOWED = Symbol('already allowed')

function createSharedDecision(decisions, entryKey) {
    let resolveDecision
    const entry = {
        decision: new Promise(resolve => { resolveDecision = resolve }),
        participants: new Set(), // AbortController per joined host instance
        settled: false,
        /** Settle once with a decision (or a promise of one); abort every prompt. */
        settle(decision) {
            if (entry.settled) return
            entry.settled = true
            for (const controller of entry.participants) controller.abort()
            entry.participants.clear()
            resolveDecision(decision)
            // Joinable until the outcome is known (a "Forever" persists first):
            // a request arriving meanwhile follows it instead of prompting again.
            entry.decision.finally(() => {
                if (decisions.get(entryKey) === entry) decisions.delete(entryKey)
            })
        },
        /** Remove a participant without settling; drop the entry when it was the last one. */
        leave(controller) {
            entry.participants.delete(controller)
            if (!entry.settled && entry.participants.size === 0 && decisions.get(entryKey) === entry) {
                decisions.delete(entryKey)
            }
        },
    }
    return entry
}

// Owner hosts, consent unit or artifactKey -> the host's live `getBookmarkId` getter. Lets the
// owner UI (the share dialog) look up an open artifact's "This session" grants
// from just a bookmark id, whichever entry point asked — no per-component
// plumbing. Entries are overwritten per mount and deliberately never removed:
// a getter from a torn-down host still resolves the live bookmark, and the
// grants it points at outlive the host by design (module cache above).
const hostBookmarkGetters = new Map() // consentKey ?? artifactKey -> () => (number|null)

/**
 * The "This session" broker grants of the artifact(s) bound to this bookmark:
 * `{ "scheme://host:port": { kind } }`. Feeds the share dialog's "allow for
 * viewers" promotion list — the share proxy only honours the PERSISTED
 * allowlist, so session-only grants are invisible to viewers until promoted.
 * Empty when the artifact hasn't run in this tab since the last page load
 * (the cache is in-memory only).
 */
export function getSessionGrantsForBookmark(bookmarkId) {
    if (bookmarkId == null) return {}
    const out = {}
    for (const [key, getBookmarkId] of hostBookmarkGetters) {
        let id = null
        try { id = getBookmarkId() } catch { continue } // stale getter
        if (id !== bookmarkId) continue
        Object.assign(out, sessionGrants.fetch.get(key))
    }
    return out
}

/**
 * The "This session" link-opening decisions of the artifact(s) bound to this
 * bookmark, not persisted: `{ allowed: [hostKey…], denied: [hostKey…] }`. Feeds
 * the bookmark dialog's Links section (a snapshot: module state is not
 * reactive). Denials exist only for a consent unit (design 2026-12-10 §4.2).
 */
export function getSessionLinkDecisionsForBookmark(bookmarkId) {
    const allowed = new Set()
    const denied = new Set()
    if (bookmarkId == null) return { allowed: [], denied: [] }
    for (const [key, getBookmarkId] of hostBookmarkGetters) {
        let id = null
        try { id = getBookmarkId() } catch { continue } // stale getter
        if (id !== bookmarkId) continue
        for (const host of Object.keys(sessionGrants.link.get(key) || {})) allowed.add(host)
        for (const host of sessionDenials.link.get(key) || []) denied.add(host)
    }
    for (const host of allowed) denied.delete(host)
    return { allowed: [...allowed], denied: [...denied] }
}

const LINK_SCHEMES = new Set(['http:', 'https:'])

function defaultOpenWindow(url) {
    // `noopener`: the opened page gets no handle on TwiCC; `noreferrer`: no
    // Referer. window.open then always returns null, so a popup the browser
    // blocks cannot be detected (design 2026-12-10 §4.1).
    window.open(url, '_blank', 'noopener,noreferrer')
}

// A real click in the artifact frame activates its ancestor frames too, so a
// genuine link click leaves the host with transient activation. A forged call
// without a gesture is refused before any prompt or server request. Browsers
// without the UserActivation API skip the check (their popup blocker still
// applies to window.open).
function hasUserActivation() {
    const activation = globalThis.navigator?.userActivation
    return !activation || activation.isActive
}

/**
 * Build the broker host core.
 *
 * @param {object} opts
 * @param {string} opts.documentUrl  The artifact document's URL (to recognize its own same-origin assets).
 * @param {() => (number|null)} opts.getBookmarkId  Returns the *current* bookmark id (or null). Evaluated per prompt / per call — a bookmark can be created or removed while the artifact stays open (the host is not re-created on a bookmark change), and "Forever" must reflect the live state.
 * @param {() => object} opts.getAllowedHosts  Returns the *current* persisted allowlist `{ "scheme://host:port": { kind } }`. A getter, not a snapshot: an allowlist edit in the bookmark dialog must apply to an open preview without a re-mount.
 * @param {() => object} opts.getDeniedHosts  Returns the *current* persisted denylist, same shape. Read live per request for the same reason.
 * @param {(target: {host: string, ip: string, kind: string, canRemember: boolean}, options?: {signal?: AbortSignal}) => Promise<'session'|'forever'|'deny'|'dismiss'>} opts.showPrompt  On `signal` abort (the decision was settled elsewhere), withdraw the prompt and resolve 'dismiss'. 'dismiss' (teardown) refuses without recording anything. Only 'session'/'forever' grant a network host, only 'session' grants a data write.
 * @param {string} [opts.consentKey]  The consent unit (`bookmark:<id>`): hosts with the same key share "This session" grants, pending decisions and "Deny" until reload. Without it, the per-document key and per-instance decisions (no remembered denial).
 * @param {(url: string, kind: string) => Promise<void>} [opts.persistAllow]  Persist "allow forever" (bookmarked only).
 * @param {(url: string, kind: string) => void} [opts.onDenied]  Owner mode: called (fire-and-forget) when the user denies a network prompt, so the caller can record the denial server-side.
 * @param {() => object} [opts.getLinkAllowedHosts]  Live persisted link-opening allowlist `{ "scheme://host:port": {} }` (separate from the network one).
 * @param {() => object} [opts.getLinkDeniedHosts]  Live persisted link-opening denylist, same shape.
 * @param {(url: string) => Promise<void>} [opts.persistLinkAllow]  Persist a link "allow forever" (bookmarked only).
 * @param {string} [opts.linkCheckUrl]  Share mode: the endpoint answering `{allowed}` for a link URL. Without it, share mode opens nothing.
 * @param {(hostKey: string) => void} [opts.onLinkBlocked]  Share mode: called when the owner never allowed links to that host.
 * @param {(url: string) => void} [opts.openWindow]  Opens a URL in a new tab (injectable for tests).
 * @param {(hostKey: string) => void} [opts.onBlocked]  Share mode only: called with the normalized host key when the server proxy refuses a host the owner never allowed (`not_allowed`).
 * @param {boolean} [opts.inArtifactsRoot]  True when the document lives under a session's artifacts root: its `data/` writes are silent (that folder is the agent's own workspace). False (the default) prompts once per tab (design 2026-08-05 §6).
 * @param {() => string} [opts.getDataDirLabel]  Human-readable location of the store, shown in the data-write prompt (the real directory on disk, not the serving URL). Falls back to the document URL's own `data/`.
 */
export function createBrokerHost({ documentUrl, consentKey, getBookmarkId, getAllowedHosts, getDeniedHosts, showPrompt, persistAllow, onDenied, mode = 'owner', proxyUrl = DEFAULT_PROXY_URL, onBlocked, inArtifactsRoot = false, getDataDirLabel,
    getLinkAllowedHosts, getLinkDeniedHosts, persistLinkAllow, linkCheckUrl, onLinkBlocked, openWindow = defaultOpenWindow }) {
    // Per-artifact "This session" grants persist across host re-mounts via the
    // module cache. They pair with the LIVE persisted lists below (never merged
    // into a snapshot): the DB-backed grants are re-read through the getters on
    // every check, so a dialog-side allow/deny applies to an open preview.
    // The data-write grant stays per document; network consent follows the
    // consent unit (the bookmark) when there is one.
    const artifactKey = artifactKeyFor(documentUrl)
    const grantKey = consentKey ?? artifactKey
    function grantsFor(channel) {
        let granted = sessionGrants[channel].get(grantKey)
        if (!granted) {
            granted = {}
            sessionGrants[channel].set(grantKey, granted)
        }
        return granted
    }
    const sessionGranted = grantsFor('fetch')
    // Shared across hosts only for a consent unit; otherwise this instance's own.
    const decisions = consentKey ? sharedDecisions : new Map()
    const isSessionDenied = (key, channel = 'fetch') => !!consentKey && !!sessionDenials[channel].get(consentKey)?.has(key)
    function rememberDenial(key, channel = 'fetch') {
        if (!consentKey) return
        let denied = sessionDenials[channel].get(consentKey)
        if (!denied) sessionDenials[channel].set(consentKey, denied = new Set())
        denied.add(key)
    }
    const read = getter => (typeof getter === 'function' ? getter() : {}) || {}
    const allowedNow = () => read(getAllowedHosts)
    const deniedNow = () => read(getDeniedHosts)
    const canPersist = typeof persistAllow === 'function'
    // The per-channel inputs of the one consent machinery (design 2026-12-10
    // §4.2). `fetch` keeps exactly its previous behavior.
    const channels = {
        fetch: {
            granted: sessionGranted,
            allowed: allowedNow,
            denied: deniedNow,
            covers: (entry, target) => entry.kind === target.kind,
            persist: canPersist ? (url, target) => persistAllow(url, target.kind) : null,
            onDenied: (url, target) => onDenied?.(url, target.kind),
            prompt: (key, target, url, canRemember) => ({
                type: 'network', host: key, ip: target.ip, kind: target.kind, canRemember,
            }),
            grant: target => ({ kind: target.kind }),
        },
        link: {
            granted: grantsFor('link'),
            allowed: () => read(getLinkAllowedHosts),
            denied: () => read(getLinkDeniedHosts),
            covers: () => true, // no kind: the browser opens the link, not the server
            persist: typeof persistLinkAllow === 'function' ? url => persistLinkAllow(url) : null,
            onDenied: null, // the denial-row inbox stays network-only
            prompt: (key, target, url, canRemember) => ({ type: 'link', host: key, url, canRemember }),
            grant: () => ({}),
        },
    }
    const currentBookmarkId = () => (typeof getBookmarkId === 'function' ? getBookmarkId() : null)
    // Owner hosts register for the bookmark-id grant lookup above (a share page
    // has no bookmark and nothing to promote).
    if (mode !== 'share') hostBookmarkGetters.set(grantKey, currentBookmarkId)
    // The directory the artifact lives under; its own assets resolve below it.
    const ownDir = artifactBaseDir(documentUrl)

    // A host is covered iff a grant still resolves to the kind it was approved
    // for (a rebind → re-prompt). Grants come from two places checked in order:
    // this artifact's `sessionGranted` cache (the "This session" grants, which
    // survive a host re-mount — same shape, just not written to the DB) and the
    // live persisted "Forever" allowlist read through `allowedNow()`.
    function isAllowed(key, target, channel = 'fetch') {
        const c = channels[channel]
        const entry = c.granted[key] || c.allowed()[key]
        return !!(entry && c.covers(entry, target))
    }

    // Consent gate. Serializes this instance's prompts (one at a time per host
    // instance: a prompt left pending in a hidden view never blocks another
    // view) AND coalesces a burst to the *same* host into a single decision:
    // every request of this instance to that host shares one participation in
    // the (possibly shared, see `sharedDecisions`) decision. Cleared once
    // settled, so a later request re-evaluates fresh (an approved host passes
    // `isAllowed`; a denied one re-asks, or stays refused for a consent unit).
    let gateChain = Promise.resolve()
    const pendingGate = {}
    function gate(key, target, url, channel = 'fetch') {
        const c = channels[channel]
        const pendingKey = `${channel}|${key}`
        if (pendingGate[pendingKey]) return pendingGate[pendingKey]
        const entryKey = `${channel}|${grantKey}|${key}`
        let entry = decisions.get(entryKey)
        if (!entry) {
            entry = createSharedDecision(decisions, entryKey)
            decisions.set(entryKey, entry)
        }
        const controller = new AbortController()
        if (!entry.settled) entry.participants.add(controller)
        // This instance's own prompt, in its serialized chain. Resolves
        // ALREADY_ALLOWED, throws on its own refusal, or returns undefined to
        // follow the shared answer. Any own exit before the entry is settled
        // leaves the entry (never a stale participant).
        const own = gateChain.then(() => participate().catch(error => {
            entry.leave(controller)
            throw error
        }))
        async function participate() {
            if (entry.settled) return
            // A persisted deny wins over everything (same rule as `proxyFetch`):
            // the owner can refuse the host in the bookmark dialog while this
            // request waits behind another prompt. The catch above leaves the entry.
            if (c.denied()[key]) {
                delete c.granted[key]
                throw new Error('denied by owner')
            }
            // A grant wins over a remembered "Deny": the bookmark dialog can
            // allow the host after the prompt refused it.
            if (isAllowed(key, target, channel)) { // approved while we waited
                entry.leave(controller)
                return ALREADY_ALLOWED
            }
            if (isSessionDenied(key, channel)) throw new Error('denied by user')
            // Evaluated per prompt: "Forever" is offered only if there is a
            // bookmark to persist onto *right now* — un-bookmarking while the
            // artifact stays open must drop the option (and bookmarking must add
            // it) without a reload.
            const canRemember = !!c.persist && currentBookmarkId() != null
            const decision = await showPrompt(c.prompt(key, target, url, canRemember), { signal: controller.signal })
            if (entry.settled) return // answered elsewhere: this prompt was withdrawn
            // 'dismiss' (teardown) or unknown: not an answer. Only this
            // participant leaves; the others keep their prompts.
            if (!USER_ANSWERS.has(decision)) throw new Error('denied by user')
            if (decision === 'deny') {
                rememberDenial(key, channel)
                delete c.granted[key]
                entry.settle('deny')
                // Fire-and-forget: the caller records the denial server-side
                // (once per consent unit: only the answering participant).
                try { c.onDenied?.(url, target) } catch { /* recording is best effort */ }
                return
            }
            // "Forever" additionally persists onto the bookmark (survives a tab
            // close); every grant is also recorded in the module cache so it
            // survives the artifact reloading (but not a page reload / tab close).
            // Settled at once (withdraws the other prompts); the followers get
            // the outcome once the grant is recorded.
            entry.settle((async () => {
                if (decision === 'forever' && canRemember) {
                    try {
                        await c.persist(url, target)
                    } catch (error) {
                        // Nothing granted, nothing denied: every waiting
                        // request rejects with this error (warned once here).
                        console.warn('[artifact broker] "Forever" consent could not be saved', error)
                        return error instanceof Error ? error : new Error('consent could not be saved', { cause: error })
                    }
                }
                c.granted[key] = c.grant(target)
                return decision
            })())
        }
        gateChain = own.then(() => {}, () => {}) // keep the chain alive on either outcome
        // Follow the shared answer as soon as it exists, even while this
        // instance's own prompt still waits in its chain.
        const outcome = new Promise((resolve, reject) => {
            entry.decision.then(resolve)
            own.then(early => { if (early === ALREADY_ALLOWED) resolve(early) }, reject)
        })
        const settled = outcome.then(decision => {
            if (decision instanceof Error) throw decision // "Forever" persist failure
            // Only explicit grants grant.
            if (decision !== ALREADY_ALLOWED && decision !== 'session' && decision !== 'forever') {
                throw new Error('denied by user')
            }
        }).finally(() => {
            if (pendingGate[pendingKey] === settled) delete pendingGate[pendingKey]
        })
        pendingGate[pendingKey] = settled
        return settled
    }

    // Consent for data/ writes outside an artifacts root (design 2026-08-05 §6).
    // Serialized on the SAME gateChain as network prompts (one dialog at a time)
    // and coalesced per artifact: concurrent writes share one prompt/decision.
    // Tab-lifetime only — no "Forever" (nothing to persist onto; design §6).
    let pendingWriteGate = null
    function writeGate() {
        if (writeGrants.has(artifactKey)) return Promise.resolve()
        if (pendingWriteGate) return pendingWriteGate
        const run = gateChain.then(async () => {
            if (writeGrants.has(artifactKey)) return // granted while we waited
            const label = (typeof getDataDirLabel === 'function' && getDataDirLabel())
                || new URL(ownDir).pathname + 'data/'
            const decision = await showPrompt({ type: 'data-write', path: label })
            // Only an explicit grant grants ('deny', 'dismiss', unknown refuse).
            if (decision !== 'session') throw new Error('denied by user')
            writeGrants.add(artifactKey)
        })
        gateChain = run.then(() => {}, () => {}) // keep the chain alive on either outcome
        const settled = run.finally(() => {
            if (pendingWriteGate === settled) pendingWriteGate = null
        })
        pendingWriteGate = settled
        return settled
    }

    async function hostDirectFetch(req) {
        // Run the request in the host's own (SPA) browser context, not through
        // the server proxy. For same-origin targets this is what lets the
        // browser attach your TwiCC session cookie (authenticated) — exactly as
        // for the artifact's own assets. Headers are forwarded unchanged. §6.6.
        const init = { method: req.method, headers: req.headers }
        if (req.body_base64) init.body = base64ToBytes(req.body_base64)
        const resp = await fetch(req.url, init)
        const buf = new Uint8Array(await resp.arrayBuffer())
        return {
            status: resp.status,
            reason: resp.statusText,
            headers: Object.fromEntries(resp.headers.entries()),
            body_base64: buf.length ? bytesToBase64(buf) : undefined,
        }
    }

    async function proxyFetch(req) {
        const url = new URL(req.url)
        const sameOrigin = url.origin === location.origin

        // The artifact's own files → served directly, no prompt (§6.6). Writes
        // and data/ requests additionally carry the data-store protocol
        // (design 2026-08-05): confined to <ownDir>data/, doc header set by US
        // (never trusted from the artifact), consent outside an artifacts root.
        // Behaviour change, deliberate: an own-dir write outside data/ (or on a
        // share) now REJECTS the artifact's fetch instead of surfacing the
        // server's 405 response.
        if (sameOrigin && url.href.startsWith(ownDir)) {
            const isWrite = req.method !== 'GET' && req.method !== 'HEAD'
            // `twicc_widgets/data/` is the same store as `data/` (server rule).
            const inData = [ownDir + 'data/', ownDir + 'twicc_widgets/data/']
                .some(dataDir => url.href.startsWith(dataDir))
            if (isWrite && mode === 'share') throw new Error('broker: shared artifact is read-only')
            if (isWrite && !inData) throw new Error('broker: writes allowed only under data/')
            if (isWrite || inData) {
                if (isWrite && !inArtifactsRoot) await writeGate() // throws on deny
                // Overwrite any artifact-supplied homonym — this header is the
                // server's proof the write comes from a served document.
                req.headers = {
                    ...req.headers,
                    'x-twicc-artifact-doc': new URL(documentUrl).pathname,
                }
            }
            return await hostDirectFetch(req)
        }

        // Share mode (design §9.3/D6): no preflight, no prompt. The server proxy
        // enforces the owner's allowlist; a non-listed host comes back as an error
        // which surfaces to the artifact as a failed fetch. Same-origin non-asset
        // targets are still brokered (never host-direct) — a viewer holds no cookie.
        if (mode === 'share') {
            const res = await callProxy(proxyUrl, { mode: 'fetch', request: req })
            if (res.error) {
                // "The owner never allowed this host" is worth surfacing to the
                // shell: the viewer can't grant anything and the artifact may
                // swallow the rejection. Other errors stay plain fetch failures.
                if (res.reason === 'not_allowed') onBlocked?.(normalizeHostKey(req.url))
                throw new Error(`broker: ${res.reason || res.error}`)
            }
            return res
        }

        // Persisted deny (design 2026-07-10 §5): checked first among egress
        // paths and read live, so a Deny in the bookmark dialog applies to an
        // open preview immediately and overrides an earlier session grant.
        const key = normalizeHostKey(req.url)
        if (deniedNow()[key]) {
            delete sessionGranted[key]
            throw new Error('denied by owner')
        }
        // "Deny" from a prompt of this consent unit, remembered until reload.
        // A later grant (e.g. an allow in the bookmark dialog) wins over it, so
        // it refuses only a host that is not allowed. Without any grant entry
        // the host cannot be allowed: refuse before the preflight round trip.
        if (isSessionDenied(key) && !sessionGranted[key] && !allowedNow()[key]) {
            throw new Error('denied by user')
        }

        // Everything else is brokered the same way — cross-origin AND any other
        // same-origin target (e.g. TwiCC's own API). No target is special-cased:
        // only the cloud metadata address is ever blocked; everything else is
        // reachable with the user's per-host consent. Resolve the true target
        // first (honest prompt + pin for the cross-origin proxy).
        const pre = await callProxy(proxyUrl, { bookmark_id: currentBookmarkId(), mode: 'preflight', request: req })
        if (pre.error) throw new Error(`blocked: ${pre.reason || pre.error}`)
        const target = pre.target // { ip, kind }

        // Already allowed (a persisted "Forever" or a prior "This session" grant)
        // and still the same kind → no prompt, no queue. Otherwise gate it through
        // serialized, per-host-coalesced consent (which may prompt, and throws
        // "denied by user" on refusal). A kind change (rebind) is not "allowed" →
        // it re-prompts.
        if (!isAllowed(key, target)) {
            // Remembered "Deny" (also set during this request's preflight):
            // refuse without a new prompt. Checked again inside the gate's
            // serialized run.
            if (isSessionDenied(key)) throw new Error('denied by user')
            await gate(key, target, req.url)
        }
        // A persisted deny that landed during the preflight round trip (a granted
        // host skips the gate), while the prompt was shown, or while a shared
        // answer was pending wins over every grant, for every follower.
        if (deniedNow()[key]) {
            delete sessionGranted[key]
            throw new Error('denied by owner')
        }

        // Same-origin runs host-direct (browser attaches your TwiCC session →
        // authenticated); cross-origin goes through the pinning server proxy.
        if (sameOrigin) return await hostDirectFetch(req)

        const res = await callProxy(proxyUrl, {
            bookmark_id: currentBookmarkId(),
            mode: 'fetch',
            grant: 'once',
            pinned_ip: target.ip,
            request: req,
        })
        if (res.error) throw new Error(`broker: ${res.reason || res.error}`)
        return res
    }

    // Link opening (design 2026-12-10 §4.1). The shim forwards a real click on
    // an external http(s) link; everything is re-checked here (the artifact can
    // call this RPC directly). Resolves once the tab is opened (or the browser
    // silently blocked it); rejects on refusal.
    async function openLink(req) {
        if (typeof req?.url !== 'string') throw new Error('broker: invalid link')
        let url
        try {
            url = new URL(req.url)
        } catch {
            throw new Error('broker: invalid link')
        }
        if (!LINK_SCHEMES.has(url.protocol) || url.username || url.password) {
            throw new Error('broker: invalid link')
        }
        if (!hasUserActivation()) throw new Error('broker: link without user activation')
        const href = url.href
        const key = normalizeHostKey(href)

        // Share mode: never prompts. Only the owner's persisted link list counts,
        // checked server-side. Only an explicit `allowed: false` is "blocked by
        // the owner"; any other failure (password, revoked, network) just fails.
        if (mode === 'share') {
            if (!linkCheckUrl) throw new Error('broker: links unavailable')
            const res = await fetch(linkCheckUrl, {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ url: href }),
                credentials: 'same-origin',
            })
            if (!res.ok) throw new Error(`broker: link check failed (${res.status})`)
            const body = await res.json()
            if (body?.allowed !== true) {
                if (body?.allowed === false) onLinkBlocked?.(key)
                throw new Error('broker: link not allowed')
            }
            openWindow(href)
            return
        }

        const c = channels.link
        const deniedByOwner = () => {
            if (!c.denied()[key]) return false
            delete c.granted[key]
            return true
        }
        if (deniedByOwner()) throw new Error('denied by owner')
        // Fast path: an allowed host opens at once, never queued behind
        // another prompt (the click's activation would expire meanwhile).
        if (!isAllowed(key, null, 'link')) {
            if (isSessionDenied(key, 'link')) throw new Error('denied by user')
            await gate(key, {}, href, 'link')
        }
        // A dialog-side deny that landed while the prompt was shown wins.
        if (deniedByOwner()) throw new Error('denied by owner')
        openWindow(href)
    }

    return { proxyFetch, openLink }
}

/**
 * Wire the broker host onto an artifact iframe over penpal. Returns the penpal
 * connection (call `.destroy()` to tear down). `opts` are forwarded to
 * `createBrokerHost`.
 */
export function mountBrokerHost(iframe, opts) {
    const host = createBrokerHost(opts)
    const messenger = new WindowMessenger({
        remoteWindow: iframe.contentWindow,
        allowedOrigins: ['*'], // same-origin in practice; the window target is the real bound
    })
    const connection = connect({ messenger, methods: {
        proxyFetch: (req) => host.proxyFetch(req),
        openLink: (req) => host.openLink(req),
        ...createInlineBrokerMethods(opts),
    } })
    // The host only serves methods and never awaits the handshake. Penpal 8
    // rejects `promise` when the connection is destroyed before the shim
    // answers (the artifact unmounts early): swallow it, nothing waits on it.
    connection.promise.catch(() => {})
    return connection
}

/** Optional RPCs share the bound iframe connection, with document generation checks. */
export function createInlineBrokerMethods(opts) {
    const current = report => Number.isInteger(opts.inlineGeneration)
        && report?.inlineGeneration === opts.inlineGeneration
    const mode = () => opts.getInlineMode?.() ?? 'inline'
    return {
        reportInlineReady(report) { if (current(report)) opts.onInlineReady?.() },
        getInlineState(report) {
            if (!current(report)) return null
            return { inlineGeneration: opts.inlineGeneration, mode: mode(), requestedHeight: opts.inlineRequestedHeight ?? 360 }
        },
        reportInlineHeight(report) {
            if (!current(report) || !Number.isFinite(report.height) || report.mode !== 'inline' || mode() !== 'inline') return
            opts.onInlineHeight?.(report.height)
        },
        requestInlineEscape(report) { if (current(report)) opts.onInlineEscape?.() },
        forwardInlineScroll(report) { if (current(report)) opts.onInlineScroll?.(report) },
    }
}
