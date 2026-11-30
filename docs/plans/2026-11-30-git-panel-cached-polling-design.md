# Git panel: same polling, same git work, conditional responses

Date: 2026-11-30. Status: design.

Line references point to commit `23ebc7163` ("fix(git): no optional locks on
reads, re-fetch the open diff only on change", called **block B** below).

## 1. Problem

The Git panel (`frontend/src/components/git/GitPanel.vue`) polls per mounted
panel, per tab, per device:

| # | Request | Cadence and gate | file:line |
|---|---|---|---|
| 1 | `git-index-files?diff_tokens=1` | 5 s after the previous tick ends, while `shouldPoll` (pane visible, index view, a session of the target project in `assistant_turn`) and the document is visible | loop `GitPanel.vue:1410-1413`, gates `:1339`, `:1353`, `:1356` |
| 2 | `git-index-file-diff` of the open file | after #1, only when its token moved (block B) | `GitPanel.vue:759-763` |
| 3 | `git-log?branch=<b>` | 30 s, same gate as #1 | `GitPanel.vue:1414-1417` |
| 4 | `git-index-files` for the tab label | 30 s, session displayed, pane not covering, agent working | `GitPanel.vue:1446-1450` |
| 5 | one-shots | activation, re-activation, document visible, turn end, session displayed, root change, user actions | `GitPanel.vue:1272-1301`, `:1366-1370`, `:1464-1488`, `:617` |

- **≥ 97 %** of the responses are unchanged (analysis report
  `GIT_PANEL_REFRESH_REPORT.md`, scratch directory of session
  `92e63f03-c1a1-4610-bf00-f67434fc01a2`: 203 requests, 1 commit, 75 min).
- Each unchanged response still costs a full body on the wire, a gzip pass on
  the server, and on the client a parse plus `JSON.stringify` compares that
  conclude "nothing changed" (`GitPanel.vue:726`, `:995-1007`).

## 2. Goals and non-goals

Goals:

- No body, no gzip and no client parse/compare when the body did not change
  (HTTP 304).
- **Exactly today's freshness and today's git work.** Every endpoint computes
  its body exactly as today, then decides 200 or 304.
- Any failure gives today's response.

The gain of this block is **bandwidth, server gzip and client work**. It does
**not** change the request count or the git work: both stay as today.

Non-goals:

- Less git work (the probe cache is deferred, §9).
- `git-index-file-diff` (block B already gates it), commit views, `fetchGitLog`
  (one-shot first load), the Files tab.

## 3. Decisions

1. **Client loops, cadences, gates and one-shots unchanged.**
2. **Server: today's body, then a digest.** `ETag` = digest of the exact 200
   body bytes. `If-None-Match` equal → 304 without body.
3. **Client: a 304 is a 200 that carries the body of the validator it sent**
   (§5). A fast path skips all work when the panel state is still the one that
   body produced.
4. **Isolation:** an exception in the conditional code returns today's response
   without `ETag`. Kill switch `TWICC_NO_GIT_ETAG=1` restores today exactly.

## 4. Server design

Endpoints: `git_index_files` (`src/twicc/views.py:3163-3189`, both the pane
variant with `diff_tokens=1` and the label variant, `views.py:3185`) and
`git_log` (`views.py:3047-3099`).

- **Body:** unchanged. The views build today's `JsonResponse` (`views.py:3189`,
  `:3099`), with today's git calls through `asyncio.to_thread`
  (`views.py:3093`, `:3187`).
- **Only 200 responses** get the conditional step. The 404 of the resolver
  (`views.py:3102-3160`) and the `GitError` 500 (`views.py:3094-3095`) are
  unchanged.
- **Digest:** `ETag: "g1-<blake2b(response.content, digest_size=16) hex>"`.
  `g1` is the scheme version. The digest covers the exact bytes a 200 sends, so
  a 304 means a byte-identical body. `JsonResponse` encodes with Django's
  `DjangoJSONEncoder`; the same inputs give the same bytes (dict insertion
  order, status output order).
- **Where it runs:** on the event loop, right after today's `JsonResponse`
  encoding, which already runs there (report §2). Measured cost
  (2026-11-30, `twicc-poc`): index body 3,456 B → 7 µs; label body 2,139 B →
  5 µs; `git-log` body 68,172 B → 134 µs. A thread hop would cost more than the
  hash.
- **Headers on the 200:** the `ETag`, and `Cache-Control: no-store` (the
  browser never stores these bodies and never revalidates on its own; only the
  client code sends conditions).
- **Compare and 304:** `django.utils.cache.get_conditional_response(request,
  etag=etag, response=response)`, as `spa_index` already does
  (`views.py:4741-4745`). It compares `If-None-Match` weakly (RFC 9110
  §13.1.2, `_if_none_match_passes`, `django/utils/cache.py:247-263`) and
  builds the 304 with the response's `ETag` and `Cache-Control`
  (`_not_modified`, `django/utils/cache.py:141`). The weak compare is required:
  Django's `GZipMiddleware` turns a strong ETag into `W/"…"` when it
  compresses (`django/middleware/gzip.py:58-63`), and `TwiccGZipMiddleware`
  compresses JSON bodies of 1,024 B or more (`src/twicc/gzip_middleware.py:17`,
  `:36-40`). The client then sends back `W/"g1-…"`.
- **Failure:** any exception in the conditional step → `logger.exception` at
  most once per 10 min, and today's 200 response without `ETag` and without
  `Cache-Control`.
- **Kill switch:** `GIT_ETAG_ENABLED` in `src/twicc/settings.py`, same form as
  `THREAD_LANES_ENABLED` (`settings.py:453`), off with `TWICC_NO_GIT_ETAG=1`.
  Off → no conditional step: no `ETag`, no 304, no `Cache-Control`,
  `If-None-Match` ignored. Read at startup: a restart applies it.
- One helper, `conditional_git_response(request, response)`, in
  `src/twicc/views.py`, called at the two return points.

## 5. Client design

New pure module `frontend/src/utils/gitConditionalFetch.js` (testable with
`node --test`), used by `fetchIndexFiles` (`GitPanel.vue:715-729`, pane and
label) and `refreshGitLog` (`GitPanel.vue:981-1015`). `fetchGitLog`
(`:898-965`) stays unconditional.

**Validator**: one per kind (pane index, label index, `git-log`), held by each
`GitPanel` instance (never module-global: `applied` holds that instance's
objects), each with:

- `url` and `etag` (the header value, verbatim; it may be `W/"…"`);
- `text`: the raw 200 body (`res.text()`, then `JSON.parse`, instead of
  `res.json()`). A string is never shared with the panel state, so no in-place
  change of the state can alter it (the untracked-file delete splice in
  `frontend/src/components/files/FileTreePanel.vue:1304-1313` is the only
  candidate, and it is unreachable in git mode today, below);
- pane kind only: `tokens`, the `diff_tokens` of that body;
- `applied`: `null` when the apply step did not run (root guard,
  `GitPanel.vue:722`), else a record `{ state, epoch }`. `state` holds what the
  apply step left: `toRaw` of `indexFilesData` (which can itself be `null`
  on a clean tree: the record tells it apart from "not applied"); for
  `git-log` also `toRaw` of `entries`, `branches`, and the values of
  `currentBranch`, `headCommitHash`, `hasMore`. `epoch` is the panel's
  `inPlaceEpoch` at that moment.

**In-place epoch.** Each `GitPanel` instance keeps a counter `inPlaceEpoch`
(plain variable, starts at 0). Every in-place write of the state increments it
(below, in-place writer). A record from an older epoch never matches.

A 200 with an `ETag` replaces the validator of its kind. A 200 without `ETag`
(old backend, kill switch, failure path), an error, a 404 or a network failure
drops it.

**Request.** The validator object of the kind is captured **when the request
is sent** (`sent`) and kept with it. Same URL → `apiFetch(url, { headers: {
'If-None-Match': sent.etag }, cache: 'no-store' })`. Otherwise
`apiFetch(url)`, as today.

**304 = a 200 that carries `sent`'s body.** The 304 branch runs before today's
`if (!res.ok)` (`GitPanel.vue:719`, `:989`), since a 304 is not `ok`. It reads
and writes **only `sent`**, never the current validator of the kind: the
server answered against `sent`, and an overlapping 200 may have replaced the
current validator meanwhile.

1. Root guard first (index kinds, as today at `GitPanel.vue:722`): the root
   changed while the request was in flight → stop, no effect (as today's 200).
2. Fast path: `sent.applied` is a record, `sent.applied.epoch ===
   inPlaceEpoch`, and the panel state is still exactly `sent.applied.state`
   (same objects, same values) → no parse, no compare, no state change; go to
   step 4.
3. Else: run today's apply code with `JSON.parse(sent.text)` as the body
   (`JSON.stringify` compares, assignments, tree and diff effects), exactly as
   an identical 200 would. Then set `sent.applied = { state: <resulting
   state>, epoch: inPlaceEpoch }`.
4. Pane kind, after step 2 or 3: `lastDiffTokens` (cleared at
   `GitPanel.vue:717`) is set from `sent.tokens`, so the open-diff decision
   (`shouldRefetchIndexDiff`, `utils/gitIndexDiffRefresh.js:65`) is the one of
   an identical 200.

Why `applied` is never written to another validator: R1 and R2 leave with
`V0`; R2 gets a 200 (`V1`, state `A1`); R1 gets a 304 and step 3 applies the
`V0` body (state `S0`, as today's late 200 would). Writing `S0` into `V1`
would let the next 304 against `V1` hit the fast path while the panel shows
`V0`. With the rule, `V1.applied` stays `A1`, the fast path fails, and step 3
applies `V1`'s body.

A 304 that arrives without a sent condition is handled as an error. `toRaw` is
injected into the pure module, so the panel test harness can pass plain
`{ value }` refs.

**Why this is exact.** The server sends 304 only for a body identical to the
sent validator's body, and step 3 applies that body through today's code. The
fast path only skips work whose result is known. Its three conditions
together say: the state is still the one that body produced, through
assignments (identity check) and through in-place writes (epoch check). The
epoch also covers validators that are no longer current: a request in flight
keeps its `sent`, and an epoch held in `sent.applied` goes stale like any
other. Overlapping requests are covered: when an earlier response changed the
state, the fast path fails and step 3 applies the validated body, as today's
200 would.

Writers of the state by assignment:

| State | Writers (`GitPanel.vue`) |
|---|---|
| `indexFilesData` | `fetchIndexFiles` `:727`, `fetchGitLog` load `:939`, `refreshGitLog` `:1006`; resets to `null`: `fetchGitLog` 404 `:923`, route watcher `:1046` (root unavailable), `:1071` (root gone), root changes `:1244`, `:1255` |
| `entries`, `branches`, `currentBranch`, `headCommitHash`, `hasMore` | `fetchGitLog` `:917-922`, `:936-941`; `refreshGitLog` `:995-1009`; route-watcher resets `:1040-1045`, `:1065-1070`; root change `:1249-1259` |

An assignment of a new object or a new value makes the identity check fail.
A reset to `null` can keep `indexFilesData === sent.applied.state` when that
state was already `null` (clean tree). The fast path then keeps `null`, and
today's code gives the same: the validated body is `null`, its
`JSON.stringify` compare equals the state's, and nothing is assigned
(`GitPanel.vue:726`). For `git-log`, the resets also assign new `entries` and
`branches` arrays, so its identity check fails.

**In-place writer: the untracked-file delete (defensive guard).**
`onDeleted` can splice the tree in place
(`frontend/src/components/files/FileTreePanel.vue:1304-1313`). **In git mode
this splice branch is unreachable today:**

- `handleDelete` passes `computeFullPath(...)` (`FileTreePanel.vue:1210`,
  `:1153-1157`) with `:git-directory="effectiveGitDirectory"`
  (`GitPanel.vue:1715`): an absolute path. `FileDeleteDialog` emits it back
  (`FileDeleteDialog.vue:67`).
- `findNodeInTree` needs the `props.rootPath + '/'` prefix
  (`FileTreePanel.vue:1045-1046`), and in the Git panel `rootPath` is
  `displayTree?.name` (`GitPanel.vue:1702`) = `"Uncommitted files"`
  (`src/twicc/git.py:955`).
- No match → `emit('refresh')` (`FileTreePanel.vue:1311-1312`) → a normal
  request.

The guard stays anyway, for a future fix of that path matching. A splice keeps
the identity, so the fast path would still match, and the body can come back
byte-identical (the file is recreated: label and `git-log` bodies carry no
tokens, and a pane body has no token for a file inside the 3 s margin,
`src/twicc/git.py:881-882`). A fast-path 304 would then hide a file that
today's 200 shows. Clearing `applied` in the current validators would not be
enough: a request in flight can hold a validator that is no longer current
(dropped by an error, or, pane kind, superseded by a tokens-only 200 that kept
the state identity). Guard: in git mode `FileTreePanel` emits `deleted` inside
the splice branch, after the splice (new entry in its `defineEmits`,
`FileTreePanel.vue:222-228`), and `GitPanel` increments `inPlaceEpoch`. Every
record taken before, current or not, fails the fast path; the next 304 of any
kind runs step 3, equal to today's identical 200. The implementer must **not**
change `FileTreePanel`'s path matching: out of scope.

It is the only in-place writer: the delete is offered only for untracked files
in `git-index` mode (`FileTreeContextMenu.vue:70-74`); rename lives in the
files-mode menu only (`FileTreeContextMenu.vue:165`); lazy-load is off in git
mode, both for clicks (`FileTree.vue:242`, `props.mode !== 'git'`) and for
`scrollToPath` (`GitPanel.vue:1705` passes `:lazy-load-fn="null"`,
`FileTreePanel.vue:965`); `GitLog` sorts a copy of the commits
(`GitLog/GitLog.vue:92`). A future in-place writer must increment the epoch
too.

## 6. Freshness

Identical to today by construction: same requests, same moments, same git
work, same body; a 304 is applied as the identical 200 it stands for. A
restarted backend gives the same digest for the same body, so an old `ETag`
can still get a 304.

## 7. Costs

Bodies measured 2026-11-30 on `twicc-poc` (today's `JsonResponse` encoding,
gzip level of `django.utils.text.compress_string`): index 3,456 B (gzip 880 B,
53 µs), label 2,139 B (480 B, 47 µs), `git-log` 68,172 B (11,031 B, 1.51 ms).
The sizes grow with the number of changed files.

Per minute while an agent works, every response unchanged (the ≥ 97 % case):

| Scenario | Git ms/min (today = new) | Today body KB/min (wire, gzip) | New KB/min | Server hash added | Server gzip saved |
|---|---|---|---|---|---|
| A. 1 tab, pane | 301.6 | 177.8 (32.6) | 0 (headers only) | 0.35 ms | 3.7 ms |
| B. 3 tabs, panes, same repo | 904.8 | 533.4 (97.9) | 0 | 1.06 ms | 11.0 ms |
| C. desktop pane + phone label | 338.2 | 182.1 (33.6) | 0 | 0.36 ms | 3.8 ms |
| D. label only | 36.6 | 4.3 (1.0) | 0 | 0.01 ms | 0.09 ms |
| E. no agent working | 0 | 0 | 0 | 0 | 0 |
| F. worst case: every body changes | 301.6 | 177.8 (32.6) | 177.8 (32.6) | 0.35 ms | 0 |

- Git ms/min: report figures (`git-index-files` 18.3 ms, `git-log` 41 ms),
  unchanged by this design. Request count unchanged.
- A: 12 × 3,456 + 2 × 68,172 B; hash 12 × 7 + 2 × 134 µs; gzip 12 × 53 µs +
  2 × 1.51 ms.
- **Where the costs move:** the added hash runs **on the event loop** (a small
  increase there: 0.35 ms/min per pane tab, 134 µs per `git-log` response at
  most). The saved gzip ran **off the loop**, on the request's own thread
  (`src/twicc/gzip_middleware.py:10-11`). So the loop does slightly more work;
  the process as a whole does less.
- F: the hash is the only added cost (0.35 ms/min, on the loop); the 304 path
  never runs.

**Client work saved per 304** (fast path). Measured with Node v22.22.1 (V8)
and Vue `ref`s holding the same bodies; Firefox and phones are not measured
and are likely slower:

| Response | Today's apply of an identical body | Fast-path 304 |
|---|---|---|
| index (pane or label) | ≈ 0.2 ms: `res.json()` 0.02 ms + two `JSON.stringify` through the reactive proxy | ≈ 0 |
| `git-log` | ≈ 4.6 ms: `res.json()` 0.35 ms + three `JSON.stringify` pairs (`entries`, `branches`, `index_files`), dominated by the reactive side | ≈ 0 |

- Scenario A: about 12 × 0.2 + 2 × 4.6 ≈ **11.6 ms/min of main-thread work**
  saved per tab (V8 desktop figures).
- A step-3 304 (state changed by another writer, or after a delete) costs
  today's apply: the same parse of the stored text and the same compares.

## 8. Tests

Every new test gets a mutant proof during implementation. Every `uv run` and
`node` command runs in a memory-capped scope (night rules). Frontend tests
compare short strings and identities, never DOM nodes or stores.

### 8.1 Backend (`tests/test_git_conditional_responses.py`)

Views called with `AsyncRequestFactory`, git functions patched as in
`tests/test_git_index_diff_tokens.py:203-222`, plus one real temporary
repository (fixture as `tests/test_git_index_diff_tokens.py:34-49`).

- **304 for each endpoint and kind:** pane index (`diff_tokens=1`), label
  index, `git-log` with and without `branch`: a second request with the
  returned `ETag` gets 304, no body, the same `ETag`, `Cache-Control:
  no-store`.
- **Same git work:** the 304 path calls the same patched git functions as the
  200 path (call counts).
- **Body change → 200:** patched result changes (index, tokens only, `git-log`
  entries, `current_branch`) → 200 with a new `ETag`. Real repository: edit,
  stage, commit → 200.
- **Clean tree:** body `null` → `ETag` and 304 work.
- **Weak `ETag`:** a body ≥ 1,024 B through `TwiccGZipMiddleware` gets
  `W/"g1-…"`; sending it back gets 304. A strong form of the same value also
  matches. A different value, or a list without it → 200.
- **Errors unchanged:** resolver 404 and `GitError` 500
  (`tests/test_views_ui_messages.py:91-102` shape) have no `ETag`.
- **Kill switch:** `GIT_ETAG_ENABLED=False` → no `ETag`, no `Cache-Control`,
  `If-None-Match` ignored, response identical to today's.
- **Exception path:** the digest helper raises → today's 200 without `ETag`,
  one log line.
- **Determinism:** two computations of the same result give the same `ETag`.

### 8.2 Frontend (`node --test`)

`frontend/src/utils/gitConditionalFetch.test.js`, and the fake backend of
`frontend/src/utils/gitIndexDiffRefresh.panel.test.js` extended (it extracts
the panel functions from `GitPanel.vue`). Its fakes return only `{ ok, json }`
(`gitIndexDiffRefresh.panel.test.js:38-46`); they need `status`, `text()` and
`headers.get('ETag')` once the panel reads the body as text and the header.

- No validator → `apiFetch(url)` with no options.
- Validator for the same URL → `If-None-Match` equals the stored value
  verbatim (`W/` kept), `cache: 'no-store'`; another URL → no condition.
- 304, fast path, each kind → `fetchIndexFiles` returns `false`,
  `indexFilesData` keeps its identity, no parse (the fake's body readers
  throw); pane kind: the diff decision equals the one of an identical 200 (no
  fetch when the token is unchanged, fetch when the file has no token).
- `refreshGitLog` 304, fast path → `entries`, `branches`, `indexFilesData`
  keep their identity; `refreshing` and `gitLogInFlight` reset.
- 304 after another writer changed the state → the validated body is applied
  (state equals it as JSON).
- Overlap: two requests sent with the same validator; one gets a 200 with a
  new body, the other a 304 → the state ends on the body of the last response,
  in both arrival orders. Then one more request with the current validator,
  answered 304 → the state ends on the current validator's body (catches an
  `applied` written to the wrong validator).
- Root guard: the root changes while a conditional request is in flight → the
  304 has no effect (no fast path, no tokens restore). A 200 whose root guard
  tripped leaves no `applied`; switching back to that root and getting a 304
  applies the validated body.
- In-place delete guard. These tests splice the tree in place themselves and
  call `GitPanel`'s `@deleted` handler directly, not through the real
  `FileTreePanel` (whose splice branch is unreachable in git mode today,
  §5). The implementer does not change `FileTreePanel`'s path matching.
  - `sent` still current: splice X, call the handler (epoch incremented), X
    recreated, then a 304 → step 3 runs and X shows again, as today's 200, for
    each kind.
  - `sent` detached: R1 and R2 leave with `V0`; R2 gets a tokens-only 200
    (pane kind: state identity kept) or an error (label kind: `V0` dropped);
    then splice X and call the handler, X recreated, R1 → 304 against `V0` →
    step 3 runs and X shows.
- Clean tree: a validated `null` body gives a record with `state: null`; a 304
  then takes the fast path (record present, not "not applied").
- 200 without `ETag` (old backend) → validator dropped; next request
  unconditional; behaviour equals today's.
- Error, 404, network failure → validator dropped.

### 8.3 Manual checks after rollout

- In Firefox, and in both Android app engines (the WebView flavor,
  `android/app/src/webview/`, and the GeckoView flavor,
  `android/app/src/gecko/`), the 304 reaches the client code with
  `cache: 'no-store'` (network panel: 304, no body, no change in the panel).
- The share of 304 answers on `git-index-files` and `git-log` while an agent
  works (expected ≥ 90 %), also through the dev tunnel (a proxy that strips
  the `ETag` only removes the gain).

## 9. Deferred: a server-side probe cache

**Idea.** Cache per git root a probe (`git status` output, file identities of
the listed paths, refs and config fingerprints). On an equal probe, reuse the
built body without `git diff HEAD`, the untracked reads, the tree build, and
the `git-log` commands.

**What it would save** (report figures, every response unchanged): per pane
tab 301.6 → about 186 ms/min of git subprocess time, which runs off the event
loop and off the shared asgiref thread.

**Why it is deferred.** The rule is "never less fresh than today". A probe
misses changes that today's next request shows:

- a loose ref rewritten in place by a non-git tool;
- an included config file (`include.path`, `includeIf`), a custom
  `core.attributesFile`, a system config or attributes file outside `/etc`, an
  ignored `.gitattributes`, an alternate object store;
- a network file system whose attribute cache delays a directory's mtime;
- `core.worktree` set in a `.git` directory;
- a file system whose ctime is not a change time (FAT/exFAT on Linux, some
  FUSE).

A probe shared between requests (single flight, reuse window) also breaks
read-after-event for one-shots: the turn-end catch-up could get a result read
before the agent's final commit, and no tick follows.

## 10. Rejected alternative: the git watch hub

`docs/plans/2026-11-30-git-watch-hub-design.md` (untracked) pushed changes
over `/ws/` from one server watcher per root. Two independent reviews rejected
it: too complex for the gain, and each push design without polling kept a case
where a panel stays stale with no signal (resubscribe without state, lost
frames, a dead task, hot-set mismatch with hidden sessions).

## 11. Files and rollout

| File | Change |
|---|---|
| `src/twicc/views.py` | `conditional_git_response`, called by `git_index_files` and `git_log` |
| `src/twicc/settings.py` | `GIT_ETAG_ENABLED` |
| new `tests/test_git_conditional_responses.py` | §8.1 |
| new `frontend/src/utils/gitConditionalFetch.js` (+ test) | validators, 304 handling |
| `frontend/src/components/git/GitPanel.vue` | `fetchIndexFiles`, `refreshGitLog`, `inPlaceEpoch`, `@deleted` handler that increments it |
| `frontend/src/components/files/FileTreePanel.vue` | emit `deleted` after the splice in git mode |
| `frontend/src/utils/gitIndexDiffRefresh.panel.test.js` | 304 cases |

- **Restart:** one backend restart (owner). No migration, no package, no
  `npm run build` (`GitPanel.vue` is HMR'd), no i18n key, no plugin bump.
- **Compatibility:** old tab + new backend → no condition sent, 200 with
  ignored headers, today's behaviour. New tab + old backend → no `ETag`, no
  condition, today's behaviour.
- **Rollback:** `TWICC_NO_GIT_ETAG=1` and a restart.
