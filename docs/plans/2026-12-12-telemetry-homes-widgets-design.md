# Telemetry: homes and artifact widgets — Design

**Status:** implemented
**Date:** 2026-12-12
**Size:** small change
**Companions:** `2026-11-11-telemetry-usage-design.md` (client usage channel), `2026-12-06-home-modules-design.md` (homes), `2026-12-09-artifact-widgets-design.md` (widgets).

## 1. Intent

The maintainer wants to know how people use the homes and the artifact widgets:

1. Which kind of **default home** each instance uses: the default official home, the complete official home, or a custom home. On the collector side, this gives three counters (instances per value). The maintainer does not need to tell custom homes apart.
2. How many **custom homes** each instance has, in a bucket that grows slowly (people have few homes).
3. How many **distinct artifact widgets** each instance has placed anywhere: on any home or on the Artifacts page board. A widget placed in several places counts once.
4. How many **distinct homes** were shown on one day.

## 2. Goals, non-goals, anti-goals

- **Goals:** the four measures above, in the existing telemetry payload, at a negligible cost.
- **Non-goals:** which custom home, its name, its modules, its layout; which widget or bookmark; how often a home is shown; a per-type split of the shown homes.
- **Anti-goals:** a home id, a home name or a slug of it leaves the instance (custom ids are `custom-<slug of the name>`); a home id is stored in clear in the telemetry state; a measurable cost on the home page or on the WebSocket.

## 3. Constraints

- The payload carries counters, booleans, enums and buckets only (`src/twicc/telemetry/snapshot.py` module docstring).
- Every payload field is listed on the transparency page `telemetry-collector/public/index.html`.
- Bucket edges are part of the public schema. The new fields are additive: `SCHEMA_VERSION` stays `1` (`snapshot.py`; the collector accepts `SUPPORTED_SCHEMAS = new Set([1])` in `telemetry-collector/src/worker.js`).
- The homes configuration is `homes.json`, read sanitized by `read_homes_config()` (`src/twicc/homes.py`). Official homes (`classic`, `complete`) live in `frontend/src/homes/officialHomes.js` and are never stored. The Artifacts page board is the reserved stored home `twicc-artifacts-board` (`ARTIFACTS_BOARD_HOME_ID`).
- The home shown on the home page (`currentHomeId`, `frontend/src/stores/homes.js`) exists only in the browser, per page load. The backend has no signal of it.

## 4. Approaches (for measure 4)

| Approach | Principle | Verdict |
|---|---|---|
| **A. Client event, backend deduplication** | The frontend reports each home it shows. The backend keeps a salted daily digest set and counts it. | **Chosen.** Same channel and same model as the browser-profile count (`record_client`). |
| B. Count kept by the browser | Each browser counts its homes in `localStorage` and sends a number. | Rejected: no deduplication across devices (one home on a phone and a desktop counts twice). |
| C. Deduction on the backend | — | Impossible: the backend never sees which home is shown. |

Measures 1 to 3 have one sensible way: a configuration snapshot read from `homes.json` at payload build time, like `default_layout` and `saved_layouts_bucket`.

## 5. Design

### 5.1 Instance block (configuration snapshot) — `build_instance_block()`

New fields, computed from one `read_homes_config()` call:

| Field | Values | Rule |
|---|---|---|
| `default_home` | `classic` / `complete` / `custom` | Kind of the **resolved** default home (see below). |
| `custom_homes_bucket` | `0`, `1`, `2`, `3`, `4-5`, `6-10`, `11+` | Number of stored homes, the artifacts board excluded. |
| `placed_widgets_bucket` | `0`, `1`, `2-3`, `4-5`, `6-10`, `11-20`, `21-50`, `51-100`, `101+` | Number of distinct widget targets `(bookmarkId, path)` over every stored home, board included, whose bookmark still exists. |

**Default home resolution.** The value mirrors what the frontend opens: `resolveDefaultHomeId()` over `listHomes()` (`frontend/src/homes/homeConfig.js`):

- the wanted id is `defaultHomeId`, else `classic`;
- it wins if it exists (official, or a stored home other than the board) and is not in `hiddenHomeIds`;
- else the first non-hidden home in switcher order: ids of `order` that exist, then the official homes, then the stored homes, in that order, minus those already listed;
- else `classic`.

The kind is `classic` or `complete` for those official ids, `custom` for any other id. The backend has no list of official ids today: the builder adds one (mirror of `OFFICIAL_HOMES`, in switcher order), with a comment that names the frontend source. A future official home then needs a backend update and a new enum value on the transparency page.

**Dangling widgets.** The frontend drops a widget whose bookmark is gone only at its next write to that home (`_updateCustom` / `withoutDanglingWidgets`, `frontend/src/stores/homes.js`). No backend code cleans `homes.json` when a bookmark is deleted. So `homes.json` can hold stale widgets. The count keeps a target only if its `bookmarkId` exists in `ArtifactBookmark`: one query, `id__in` the distinct bookmark ids. When no widget target exists, the query is skipped.

### 5.2 Daily block (usage) — measure 4

**Principle.** The backend is the **only authority** on deduplication: a reload or a restarted frontend loses any client history, and correctness never depends on it. The frontend sends on every change of the shown home. It only avoids re-sending the **same** report on the **same** WebSocket connection, because the re-evaluation points below fire often (every presence ping).

**Frontend: the shown home (one reactive source).**

- The homes store gets a flag (e.g. `configReceived`), set by `applyConfig()` (`frontend/src/stores/homes.js`) at the first backend configuration of the page load. Reason: at load, the store uses the `localStorage` cache, or the empty configuration on a new browser profile, which shows `classic`. On connect, the backend sends `synced_settings_updated` (which sets the telemetry epoch) before `homes_updated` (`src/twicc/asgi.py`). Without the flag, a placeholder home the user never chose counts as used.
- `frontend/src/views/HomeView.vue` has one `watch` on `[homesStore.configReceived, currentHome.id]` (`immediate`). It calls `setShownHome(configReceived ? id : null)` in `telemetryClient.js`, and `setShownHome(null)` on unmount.
- `applyConfig()` never notifies `telemetryClient.js` itself. Reason: Vue watchers are queued, so a synchronous notification from `applyConfig()` would run before the watch and send the stale cached home. Example: on a new profile, `classic` then `custom-x` would count 2 homes for 1 real home.

**Frontend: when to send.** `telemetryClient.js` has one function, e.g. `reportShownHome()`, that sends `{type: 'telemetry_activity', epoch, home: <home id>}` when all these conditions are true:

1. a shown home is set (non-null);
2. `captureTelemetry()` returns an epoch (collection active, notice acknowledged);
3. a human is present on this tab: `isLocallyPresent()` (`frontend/src/utils/presence.js`), the same gate as `reportClient`. A tab restored in the background, or an idle tab that reconnects at night, reports nothing. `telemetryClient.js` must not import `presence.js` (its Node tests cannot set presence: it changes only through `installPresenceHeartbeat`, which needs `window.matchMedia`). `configureTelemetry()` gets a `present` option, wired to `isLocallyPresent` in `useWebSocket.js`, so the tests inject it;
4. the tuple `(home id, epoch, UTC day)` differs from the last tuple sent **on this WebSocket connection**.

`reportShownHome()` runs at each re-evaluation point:

- in `setShownHome()`, when the shown home changes;
- at the same places as `reportClient` in `frontend/src/composables/useWebSocket.js`: the presence heartbeat callback, the `.then` after `applySyncedSettings` (where `telemetryEnabled` / `telemetryNoticeSeen` are applied, so `captureTelemetry()` sees them), and `telemetry_collection_updated`.

The presence heartbeat differs by device class (`presence.js`):

- **mobile:** a ping every 10 s while the tab is visible, and at once when it becomes visible;
- **desktop:** a ping only on user input, at most once per 10 s; `present` starts `false` after a page load.

So on desktop, the first report of a page load waits for the first input. This is the intended presence rule.

`telemetryClient.js` exports a reset function, e.g. `resetShownHomeReport()`, that clears the last-sent tuple. `useWebSocket.js` calls it at each WebSocket (re)connect, before the first re-evaluation on the new socket: in the `OPEN` branch of the `watch(status)`, or in `onConnected`. A report dropped while the socket was down is then sent again, and the backend ignores a duplicate.

The UTC day in the tuple makes a home kept open across midnight count for the new day at the next presence ping (the next input on desktop). Accepted limit: the client computes the day, the backend records with its own `utc_today()`. With a client clock ahead of the server, a report sent just before server midnight lands on the old day, and the home counts for the new day only at the next home change, reload or reconnect.

Re-evaluation does not cost messages: `setTelemetryEpoch()` runs on **every** `synced_settings_updated` broadcast (`asgi.py` adds `telemetry_epoch` to each one), and the presence ping runs every 10 s, but condition 4 drops every identical report.

The watch fires on every change of `currentHome.id`, whatever its cause. All causes are real displays:

- a page load or a return to `/` (no `KeepAlive`: `HomeView` remounts, the `immediate` watch fires);
- a switcher click (`showHome()`);
- a `homes_updated` push from another device that changes the resolved default home while `currentHomeId` is null (`currentHome` getter);
- the deletion of the shown custom home (`deleteHome()` resets `currentHomeId`);
- the shown home hidden or deleted, locally (`setHomeHidden()`) or from another device: `currentHome` falls back to the default home.

The artifacts board is never a shown home (`listHomes()` and `visibleHomes()` exclude it, so it never appears in `currentHome`): it is not reported.

**Backend.**

- `record_report()` (`src/twicc/telemetry/activity.py`) accepts an optional `home` key. A new `record_home(home, token=token)` validates it: a string of 1 to 100 characters, not the board id.
- It stores `sha256(f'{salt}:{home_id}')` in `days[today]['homes']` (a list used as a set), salted with the day's `client_salt` (created if absent, as `record_client` does). The home id is never stored in clear. Limit: the salt sits in the same `telemetry.json`, and custom ids are low-entropy slugs, so a local reader can reverse a digest with a dictionary. The guarantee is "no clear id at rest", not secrecy against a local reader (who can read `homes.json` anyway). The residue is the hashed ids of deleted homes, kept at most 31 days by `_prune()`.
- It writes the state file **only** when the digest is new. It stops adding at 11 digests (the top of the bucket): the set never grows past what the bucket can show.
- Same collection guards as `record_client`: the epoch check in `record_report()`, `_collection_txn(token)`, `_prune()`, and every exception swallowed.

**Start date of the new metric.** `include_usage` (`build_day_block()`) does not protect this metric: `usage_started_date` is set once (`state_txn()`, `src/twicc/telemetry/state.py`), and upgraded instances already have it. So the upgrade day (partial) and any older unsent day would report a false `homes_viewed_bucket`, often `0`. This breaks the public promise "New metrics start with the next complete UTC day; older blocks omit them instead of reporting false zeros" (transparency page) and `2026-11-11-telemetry-usage-design.md`. So:

- `state_txn()` sets a dedicated marker, `homes_usage_started_date`, with the same `if key not in txn.data` pattern as `usage_started_date`;
- `build_payload()` / `build_day_block()` emits `homes_viewed_bucket` only for days strictly after that marker.

Accepted gap: a tab that still runs the old frontend after the upgrade sends no `home`, so a later day can report a false low count. The `client` metrics have the same gap. The reload prompt on a backend version change limits it.

**Payload.** `homes_viewed_bucket`, in the daily block, with the edges `0`, `1`, `2`, `3`, `4-5`, `6-10`, `11+`. Only the count leaves the instance, never a digest or the salt.

### 5.3 Transparency page

`telemetry-collector/public/index.html`:

- **New table rows:** `default_home`, `custom_homes_bucket` and `placed_widgets_bucket` in the instance block, `homes_viewed_bucket` in the daily block. Each row states what is never sent: home names, ids, modules; widget or bookmark identity.
- **Prose after the table:** the paragraph that lists the instrumented metrics ("The four summary/TTS counters and active client descriptions use limited instrumentation") adds the shown-home reports.
- **Prose on digests:** the paragraph on daily salted digests says that shown home ids are also hashed with the daily salt, that only their count per UTC day leaves the instance, and that a home counts only while a human is present on the tab.

### 5.4 Cost

- **Payload build (once a day):** one read of `homes.json`, at most one `ArtifactBookmark` query. Negligible.
- **Home page:** one WebSocket message per new `(home id, epoch, UTC day)` tuple on a connection (§5.2, condition 4). In practice: one per real home change, one per reconnect, one per UTC day change. The 10 s presence re-evaluation is a tuple comparison in memory, with no message.
- **Backend, per message:** the same pattern as `record_client`, which already runs on each presence ping:
  - `record_report()` calls `collection_token()`: one locked read of `telemetry.json`;
  - `record_home()` opens `_collection_txn(token)`: a second locked read;
  - each `_collection_txn` calls `is_telemetry_active()` twice: 4 reads of the synced settings per message, from the in-memory cache under `_settings_lock`, no file read;
  - a file write only for a new home of the day (at most 11 per day);
  - it all runs through `sync_to_async(record_report)` (`src/twicc/asgi.py`), so on the asgiref shared thread.

  This cost is acceptable at this message rate (a few messages per day and per user). The second read stays: it is the opt-out atomicity guard of `_collection_txn`.

## 6. Left to the builder

- Exact helper names and where the official-id mirror lives (`src/twicc/homes.py` or the telemetry code).
- **Tests** (smallest data only):
  - `tests/test_telemetry_snapshot.py`: default-home resolution cases (unset, official, custom, hidden wanted id, `order`, all hidden), dangling widget, distinct widget count across homes and board, no query without widget, bucket edges, the `homes_usage_started_date` gate, and a privacy test that the serialized instance and day blocks contain no home id or name (like `test_instance_block_contains_no_forbidden_fields`).
  - A drift test: the Python official-id mirror equals the ids of `OFFICIAL_HOMES` in `frontend/src/homes/officialHomes.js`, in order. `OFFICIAL_HOMES` uses the constants `DEFAULT_HOME_ID` and `COMPLETE_HOME_ID`, not literals: the Python test reads their values from the `export const … = '…'` lines of that file, and checks the order of the `id:` entries of `OFFICIAL_HOMES`.
  - `tests/test_telemetry_activity.py`: `record_home` dedup, cap, guards, no clear id stored, no write for a known digest.
  - `frontend/src/utils/telemetryClient.test.js` and the homes store tests: the four send conditions and the re-evaluation points of §5.2: no send before the backend config; a stale cache then a different backend config gives exactly one send, with the new id; send when the epoch arrives and after `applySyncedSettings`; no send without presence; no second send for an identical tuple on one connection; re-send after `resetShownHomeReport()`; re-send on a UTC day change.
- Deployment of the transparency page is a separate maintainer step (collector `wrangler` deploy).
