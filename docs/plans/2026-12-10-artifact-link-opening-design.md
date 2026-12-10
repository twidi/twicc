# Artifact link opening — design

Date: 2026-12-10. Status: direction approved by the user; design reviewed (2 rounds).

## 1. Problem

An HTML artifact runs in an iframe with
`sandbox="allow-scripts allow-same-origin allow-forms"`. Without
`allow-popups`, a click on `<a href="https://…" target="_blank">` does nothing.
The same applies to every run context: the SPA preview (`FilePane`), home
widgets (`ArtifactWidgetModule`), inline chat artifacts
(`InlineArtifactFrameOwner`), the dedicated page (`/artifacts/<id>/`,
`ArtifactShellApp`) and the public shares (artifact share shell, inline
artifacts of a shared session).

## 2. Decisions (from the user)

- Keep the sandbox. No `allow-popups`.
- The shim reports a real user click on an http(s) link to the trusted host,
  over the existing penpal connection. The host opens the URL in a new tab.
- The first link to a host prompts. The answer is remembered like a fetch
  answer: "This session", "Forever" (bookmarked only), and a remembered "Deny".
- Link hosts and fetch hosts are two separate lists, with their own storage,
  API and UI section. A link grant never grants `fetch`, and the reverse.
- One consent machinery, made channel-aware (`fetch` | `link`). No copy.
- Public shares: never prompt. A viewer opens only the link hosts the owner
  allowed (persisted list).
- A link grant has no DNS `kind`: the browser opens the link, not the server.

## 3. Shim (`frontend/src/artifact-broker/shim.js`)

Only when the document is framed (not top-level) AND a host connection
already exists: a synchronous flag set when the handshake resolves. A nested
artifact page framed by the artifact itself (its `window.parent` is not a
host) never connects, so its links keep their default behavior. One `click` and one
`auxclick` listener on `window`, bubble phase, registered by the shim before
any artifact script runs. The decision is a pure function in
`frontend/src/artifact-broker/linkClicks.js` (`linkToForward(event, doc)` →
URL string or `null`), so it is unit-tested without a browser. It forwards
only when all of these hold:

- `event.isTrusted` (a real user click; a synthetic `.click()` is ignored);
- `event.button` is 0 (`click`) or 1 (`auxclick`);
- `event.defaultPrevented` is false (the artifact did not handle it);
- the first `a` or `area` element in `event.composedPath()` (so links inside
  shadow DOM count) has a link: `getAttribute('href')`, else the SVG
  `xlink:href`, and no `download` attribute;
- the resolved URL (`new URL(href, document.baseURI)`) has the `http:` or
  `https:` scheme;
- the URL origin differs from the document origin. Same-origin links
  (fragments, `#`, the artifact's own pages, TwiCC URLs) keep their normal
  behavior, whatever their target. This avoids opening TwiCC's own origin or
  a host-less raw artifact document top-level;
- the effective target (the `target` attribute, else `<base target>`) does not
  name an `<iframe>` of the document (a link aimed at an inner frame stays
  there).

Then the shim calls `event.preventDefault()` synchronously and calls
`host.openLink({ url })` (fire-and-forget; errors are swallowed). Other
schemes (`javascript:`, `mailto:`, `data:`…) are never forwarded.

Behavior change: a cross-origin link without a target (or with `_self` /
`_top`) navigated the artifact frame before. It now opens in a new tab after
consent. Most external sites refuse to be framed anyway.

Known limitation: an artifact handler that calls `stopPropagation()` hides the
click from the `window` listener. The link then behaves as today (nothing).

The `isTrusted` check is DX, not security: the artifact is same-origin with
its own frame and can call penpal directly (the accepted same-origin residual
risk of the network-broker design, `docs/archives/plans/2026-06-18-artifact-network-broker-design.md`
§13). The host-side guards of §4 limit what a forged call achieves.

## 4. Host (`frontend/src/artifact-broker/host.js`)

### 4.1 New RPC

`createBrokerHost` returns `{ proxyFetch, openLink }`. `mountBrokerHost`
exposes `openLink` on the penpal connection. `openLink({ url })`:

1. Rejects a non-string URL, a non-http(s) scheme, or a URL with credentials.
2. Rejects when `navigator.userActivation` exists and
   `navigator.userActivation.isActive` is false. A real click in the artifact
   frame activates the ancestor frames too (HTML "activation notification"),
   so a genuine click passes. A forged call without a gesture gets no prompt
   and no share POST.
3. Computes the host key with the existing `normalizeHostKey`
   (`scheme://host:port`, the same format as fetch keys).
4. Owner mode, mirroring `proxyFetch`:
   1. persisted link deny → reject `denied by owner`;
   2. covered (session grant or persisted link allow) → open at once (fast
      path: never waits behind another prompt in the gate chain);
   3. remembered session link deny → reject `denied by user`;
   4. otherwise the channel-aware gate (§4.2) for channel `link`; on grant,
      open; on refusal, reject;
   5. after the gate, check the persisted link deny again (a dialog "Deny"
      during the prompt wins), for every waiter, like `proxyFetch`.
5. Share mode: never prompts. `POST linkCheckUrl {url}` (§6), same-origin
   credentials. Only a `200 {allowed: true}` opens. A `200 {allowed: false}`
   calls `onLinkBlocked(hostKey)` and rejects. Any other answer (401 password
   required, 404 revoked, network error) rejects without `onLinkBlocked`. No
   `linkCheckUrl` → reject.

Opening: `openWindow(url)` option, default
`window.open(url, '_blank', 'noopener,noreferrer')`. Injectable for tests.
With `noopener`, `window.open` always returns `null`: a popup the browser
blocks cannot be detected. `openLink` resolves anyway and reports nothing.

Coalescing: several clicks to the same host behind one pending prompt each
open their own URL after the answer. Only the first `window.open` uses the
activation of the answer click; the browser may block the others. Accepted.

### 4.2 Channel-aware consent

The existing state becomes per channel, with the same lifetime and the same
scope rules:

| State | Today | After |
| --- | --- | --- |
| `sessionGrants` (module) | `Map<grantKey, {hostKey: {kind}}>` | `{ fetch: Map, link: Map }` |
| `sessionDenials` (module) | `Map<consentKey, Set>` | `{ fetch: Map, link: Map }` |
| `sharedDecisions` (module) | key `"<grantKey>\|<hostKey>"` | key `"<channel>\|<grantKey>\|<hostKey>"` |
| `pendingGate` (per instance) | keyed by host key | keyed by `"<channel>\|<hostKey>"` |

`isSessionDenied` and `rememberDenial` take the channel. Without this, a link
click on host X while a fetch prompt for X is pending would follow the fetch
answer.

`gate(...)` gains a `channel` argument and reads its per-channel inputs from a
small channel table built in `createBrokerHost`:

| Input | `fetch` | `link` |
| --- | --- | --- |
| allowed (live getter) | `getAllowedHosts` | `getLinkAllowedHosts` |
| denied (live getter) | `getDeniedHosts` | `getLinkDeniedHosts` |
| covered? | entry exists and `entry.kind === kind` | entry exists |
| persist "Forever" | `persistAllow(url, kind)` | `persistLinkAllow(url)` |
| on prompt "Deny" | `onDenied(url, kind)` (denial row) | nothing server-side |
| prompt payload | `{type:'network', host, ip, kind, canRemember}` | `{type:'link', host, url, canRemember}` |
| session grant value | `{ kind }` | `{}` |

The rest of `gate` is unchanged: per-instance serialized chain (one dialog at
a time, fetch and link prompts share it), per-host coalescing, shared
decisions across the hosts of one consent unit, persisted deny wins, a grant
wins over a remembered session "Deny".

A link prompt "Deny" is remembered for the consent unit until the page
reloads, exactly like a fetch "Deny". It is not written to the server: the
denial-row inbox (`ArtifactNetworkDenial`) stays fetch-only. A persisted link
deny is set from the bookmark dialog (§7).

Inline chat artifacts (`ownerAdapter.js`) pass no `consentKey` today. They
keep that: per-instance decisions, no remembered denial, like their fetch
consent. Adding a consent unit there would change fetch behavior, which is
out of scope.

`getSessionGrantsForBookmark(bookmarkId)` keeps returning fetch grants only
(it feeds the share dialog's fetch promotion). A new
`getSessionLinkDecisionsForBookmark(bookmarkId)` returns
`{ allowed: [hostKey…], denied: [hostKey…] }` for the bookmark dialog.

### 4.3 User activation

`window.open` runs right after the decision: at once on the fast path, or
after the user's click on the prompt button (a fresh activation in the host
document). A "Forever" answer first awaits the persist POST, and share mode
awaits the check POST. Both are well under the ~5 s activation window in
practice.

## 5. Storage and API (backend)

`ArtifactBookmark` gets two fields (one migration, `AddField`, default `{}`):

- `link_allowed_hosts = JSONField(default=dict, blank=True)` —
  `{host_key: {}}`.
- `link_denied_hosts = JSONField(default=dict, blank=True)` — `{host_key: {}}`.

Mutually exclusive, like the fetch pair. Human-only (no CLI, MCP or
drop-request surface). `allowed_hosts` / `denied_hosts` keep their meaning.

Services (`core/services/artifact_bookmark_mutation.py`), one helper for the
four operations, under `run_under_db_write_lock`, then
`broadcast_artifact_bookmark_updated`:

- `add_artifact_link_host(*, bookmark, url, state)` with `state` in
  `"allowed" | "denied"`: puts the key in that dict and removes it from the
  other one.
- `remove_artifact_link_host(*, bookmark, url, state)`: removes the key from
  that dict only. Returns whether it was there.
- Both normalize with `normalize_host_key` and write only when something
  changed. `normalize_host_key` raises `ValueError` (bad scheme) or
  `httpx.InvalidURL` (malformed URL): every new endpoint maps both to 400.

Endpoints (`views.py`, `urls.py`), symmetric to the fetch ones, body
`{"url": ...}`:

- `POST/DELETE /api/artifact-bookmarks/<id>/link-allowed-hosts/`
- `POST/DELETE /api/artifact-bookmarks/<id>/link-denied-hosts/`

DELETE removes the key from that dict only. A non-object JSON body, a missing
`url`, a non-http(s) or malformed URL answer 400. Both return the serialized
bookmark. `serialize_artifact_bookmark` adds `link_allowed_hosts` and
`link_denied_hosts`.

## 6. Public shares

Two thin POST endpoints, body `{"url": ...}`, answer `{"allowed": bool}`:

- `share/<token>/api/link-check/` — artifact share; reads
  `ctx.bookmark.link_allowed_hosts`.
- `share/<token>/api/inline-artifacts/<sid>/<aid>/link-check/` — inline
  artifact of a shared session; validates the selection like `inline_proxy`,
  then reads the bookmark for `(source session, record src)`; no bookmark →
  nothing allowed.

Both go through the existing share resolver (password, revocation) and
`apply_share_headers`. A bad body, a non-http(s) or malformed URL answers 400.
The routes go next to the existing share proxy routes, before the catch-all
`share/<str:token>/<path:asset>` route. The
lists are read live (same as the fetch share proxy). The share fetch proxy is
not touched.

The share artifact shell passes `linkCheckUrl` (`<tokenPath>/api/link-check/`).
Refused link hosts join the existing bottom banner: one fixed container shows
the fetch notice and the link notice stacked, one dismiss for both. The new
text is an `artifacts.shell.*` key in the five catalogs; the share shell shows
it in English (it forces the default locale, like the existing notice).

The shared-session inline adapter passes `linkCheckUrl` per artifact. It has
no `onBlocked` today; a refused link there shows nothing (same as a refused
fetch). No prompt in share mode.

## 7. Owner UI

- **Prompt** (`ArtifactBrokerPrompt.vue`): new `type: 'link'`. Title "Open a
  link". Body: the host key in bold, the full URL in small text, "It opens in
  a new browser tab." Footer: same three buttons and hints as a network prompt
  ("No, deny" / "Yes, forever" when bookmarked / "Yes, this session"), with a
  link-specific question. Closing a link prompt without an answer (Esc,
  close button) sends `'dismiss'`, not `'deny'`: nothing is remembered, the
  link is not opened, a later click asks again. Network and data-write prompts
  keep "hide = deny".
- **Bookmark dialog** (`ArtifactBookmarkDialog.vue`, HTML artifacts, edit
  mode): new "Links" section, below "Network access". Rows: persisted allowed
  (actions Deny, Remove), persisted denied (Allow, Remove), and this tab's
  session decisions not yet persisted (Allow, Deny). The session decisions
  are a snapshot taken when the dialog opens (module state is not reactive),
  filtered against the live persisted lists, so a row moves as soon as the
  store updates. Empty state text and a
  hint: "Hosts this artifact may open in a new tab — for you and for the
  viewers of every share. Opening a link never allows network access."
- **Share dialog** (`ShareDialog.vue`, HTML artifact): a read-only list of the
  link hosts viewers can open, read from the data store bookmark.

All new strings use i18n keys in the five catalogs.

### 7.1 Wiring

A small helper `frontend/src/artifact-broker/linkConsent.js`:
`bookmarkLinkConsent(getBookmark, post)` returns `getLinkAllowedHosts`,
`getLinkDeniedHosts`, `persistLinkAllow`. `post(path, body)` is injected: the
SPA passes an `apiFetch` wrapper, the artifact shell a plain same-origin
`fetch` (the shell bundle must not import the SPA). Call sites: `FilePane`,
`ArtifactWidgetModule`, `inline-artifacts/ownerAdapter.js`, `ArtifactShellApp`
(owner shell data gets `linkAllowedHosts` / `linkDeniedHosts` from
`artifact_shell_response`).

`useArtifactBroker` passes the new options through unchanged (it spreads
`config`). The penpal method list grows by `openLink`.

## 8. Agent docs

`twicc-artifact-authoring/html.md`: links open in a new tab through TwiCC.
Use `<a href="https://…" target="_blank">`. The first link to a host asks
the user. `window.open()` and non-http(s) links do not work. Bump the plugin
version (patch).

## 9. Efficiency

- No new work on any path except a link click: one listener check per click
  in the frame; one penpal message per accepted click; one prompt the first
  time per host; one small POST per click in share mode only.
- Two JSON columns on a small table. No index. Writes take the write lock for
  one `asave`.

## 10. Tests

- `host.test.js`: link channel granted/denied/persisted; separation (a fetch
  grant does not cover a link and the reverse; a link click while a fetch
  prompt for the same host is pending gets its own prompt); fast path; no
  activation → no prompt; share mode check (allowed, refused, 401); scheme
  rejection.
- `linkClicks.test.js`: trusted/untrusted, button, schemes, same-origin and
  fragment links ignored, inner-frame target ignored, `download`,
  `defaultPrevented`, shadow-DOM path, SVG `xlink:href`.
- Backend: service + endpoints (allow/deny exclusivity, fetch lists untouched,
  bad scheme 400), share link-check (allowed, refused, fetch-allowed host is
  not link-allowed), serializer fields.

After editing `artifact-broker/`, `artifact-shell/` or `share-session/`, run
`cd frontend && npm run build` (not HMR'd) before any check in a browser.

## 11. Known limitation (inherited)

The frontend `normalizeHostKey` and the backend `normalize_host_key` disagree
on IPv6 literals (double brackets in the frontend) and IDN hosts (punycode vs
Unicode). Fetch already has this defect. Link keys inherit it: a persisted
link decision for such a host does not match. Fixing the key function changes
fetch matching, so it is a separate change.

## 12. Not verified automatically

The feature relies on two browser behaviors: the frame's user activation
reaching the host document, and `window.open` succeeding after an async
penpal round trip inside the activation window. Manual checks, in desktop
Firefox, Chromium and Safari, for: a granted host, a click on a prompt answer,
a "Forever" answer, and share mode after the check POST.

The Android app: its WebView engine accepts `window.open` only with a user
gesture (`onCreateWindow(isUserGesture)`, `NavigationPolicy.kt`), then hands
the URL to the system. Manual check needed. Same for the Gecko engine.
