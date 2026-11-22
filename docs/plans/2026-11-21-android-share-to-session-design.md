# Android share to a TwiCC session — design

Status: draft for owner approval. Date: 2026-11-21.

## 1. Intent

On Android, the owner selects files (or text) in another app and taps
**Share → TwiCC**. TwiCC opens with a dialog. The owner picks a session, or a
project for a new session. The files then appear in that session's composer.

The result must be **identical** to the composer **Attach** button with the
same files selected. Only the way to get there changes.

Why: today, the owner must open TwiCC, open the session, tap Attach, and find
the same file again in the Android picker. Sharing from the source app is
shorter.

## 2. Goals

- G1. TwiCC is a target of the Android share sheet for **any MIME type**,
  one file or several (`ACTION_SEND`, `ACTION_SEND_MULTIPLE`).
- G2. With several saved instances, a native chooser asks which instance
  receives the share. The preselected instance is the one open now, else the
  last one opened. With one instance, it opens directly.
- G3. The web dialog offers two targets:
  - an **existing session**, with the session picker of the peer-message
    review dialog, unchanged: project scope select (all projects, active
    workspace, projects with their worktrees), text filter, the sidebar's
    rows, order, section separators and pagination;
  - a **new session** in a project or worktree, with the project select of
    the peer-message review dialog, unchanged.
- G4. Files reach the session through the **same code** as the Attach button:
  browser `File` objects, then `store.addAttachment(sessionId, file)` and
  `notifyUserDraftUpdated(sessionId)`.
- G5. Shared text is inserted into the composer text as a `:::` container
  block (section 6.8). A text above 50 KiB becomes a `.txt` file attached
  like the other files, with no size limit (section 6.8).
- G7. Both pickers list the owner's **drafts** too: the share dialog and the
  peer-message review dialog. The owner may want to fill a draft prepared in
  advance.
- G6. Both engine flavors (WebView and Gecko) work.

## 3. Non-goals

- No new upload path. No native upload to the server.
- No change to the peer-message behaviour, except G7 (drafts in its picker,
  section 6.7b). Only its picker components are reused (owner instruction:
  reuse the session-choice components, not the peer system's general
  behaviour).
- No share target in ordinary browsers (PWA Web Share Target). Android APK only.
- No folder share.
- No backend change.
- No change to the lifetime of Gecko upload copies (section 6.4).

## 4. Anti-goals

- A normal tap on the composer Attach button must never receive the shared
  files. Only the share dialog consumes them.
- A share must never be silently lost: an old server, a cancel, an interrupted
  share or an error tells the owner what happened.
- A share must never attach the same files twice.
- A share must never read a file that the sending app could not read itself.

## 5. Approaches

| Approach | How | Trade-off |
|---|---|---|
| **A. Answer the file prompt (picked)** | Native keeps the shared URIs. The share dialog has its own hidden `<input type="file" multiple>`. Native answers that one prompt with the shared URIs, without the system picker. | Reuses the existing file-prompt code of both engines and the Attach code path. Needs a token check in `pickFiles`. |
| B. Native upload | Native uploads to the staging store, the page adopts the refs. | Second upload path with its own cookie auth. Not "exactly the same". |
| C. Bytes over the bridge or an intercepted URL | Page fetches content from native. | Bridge request frames are capped at 16 KB. URL interception exists in WebView only. Memory cost for big files. |

The owner picked **A**.

## 6. Design

### 6.1 Current code this builds on

- Manifest: only `MainActivity` is exported (launcher). `BrowserActivity` is
  not exported and uses the standard launch mode. No share filter.
  `android/app/src/main/AndroidManifest.xml`.
- `MainActivity.open()` starts `BrowserActivity` without flags, in the
  launcher task (`MainActivity.kt`). Push and speech notifications start it
  with `CLEAR_TOP | SINGLE_TOP` and reach `onNewIntent`.
- `BrowserActivity.switchInstance()` starts a new `BrowserActivity` for the
  other instance and finishes the current one. It copies only the push
  notification string extras.
- Both engines route file prompts to `NativeRequests.pickFiles(spec, callback)`
  (`android/app/src/main/java/com/twidi/twicc/platform/NativeRequests.kt`).
  It is the only file-prompt path:
  - WebView: `onShowFileChooser` in
    `android/app/src/webview/java/com/twidi/twicc/engines/webview/WebViewBrowserSession.kt`
    passes the URIs (or `null`) to the WebView callback.
  - Gecko: `onFilePrompt` in
    `android/app/src/gecko/java/com/twidi/twicc/engines/gecko/GeckoPrompts.kt`
    copies each URI to `cacheDir/gecko-uploads/<uuid>/<uuid>/<name>` with the
    app's own identity, then confirms the prompt. `null` dismisses it.
  - A single-file prompt keeps only the first URI (`take(1)`).
  - `NativeRequests` is rebuilt on each `openBrowser()`.
- Notification taps use a "pending item" pattern: `BrowserActivity` keeps
  `notificationNavigation.pending` and exposes it as `navigation` both in
  `appState()` and in the **`menuVisibility` reply**
  (`AndroidAppBridge.kt`, `MENU_VISIBILITY` branch, which returns only
  `navigation` and `push`). The page acknowledges it with
  `navigation.acknowledge`. `notifyAppStateChanged()` makes the page send a
  `menuVisibility` request at once.
- The page talks to native through `getAndroidAppClient()`
  (`frontend/src/utils/androidAppClient.js`, request timeout 1500 ms).
  `AndroidAppMenu.vue`, mounted in `frontend/src/App.vue`, calls `getState`
  on mount and when its dropdown opens. It sends a `menuVisibility`
  heartbeat every 2 s, also on `/login` and during the connecting overlay.
  App readiness in `App.vue`: `isAppReady` and `isConnecting`.
- Only bridge **requests** are size-capped (16 KB; 12 MB for speech). Replies
  have no cap in either transport.
- Themes: `AppTheme` and `TwiccSheet` (`res/values/styles.xml`).
  `TwiccSheet` is translucent with a transparent background; the instance
  manager uses it for its `Dialog` sheets (`InstanceManagerUi.kt`).
- `NativeRequests.pickFiles` receives the `accept` values of the input:
  WebView passes `FileChooserParams.acceptTypes` raw; Gecko passes
  `FilePrompt.mimeTypes`.
- Existing message key `android.browser.errors.instanceRemoved` ("This
  instance is no longer saved.").
- Attach button: `addFile(file, sessionId)` in
  `frontend/src/components/message/MessageInput.vue` (around line 1503). It
  uses the component's `store` and `t` and the module-level `toast`, and
  shows a toast on error.
- Peer delivery rollback: `rollbackDelivery` in the peer dialog releases the
  added attachment records (`dataStore.releaseAttachments`) or drops a new
  draft (`dataStore.deleteDraftSession(id, { releaseAttachments: true })`).
- Session picker and new-session project select: inline in
  `frontend/src/components/peer/PeerMessageReviewDialog.vue`
  (`buildSessionRows`, `loadScopeSessions`, the scope `wa-select`, the
  filter `wa-input`, the `SessionListItem` list, the `pickedProjectId`
  `wa-select`). Eligibility: `isReplyTargetPickerEligible`
  (`frontend/src/utils/peerReplyTarget.js`): no sub-session, hidden, draft,
  archived session, or archived project.
- New session in the peer dialog: local `activeProviderForProject`, then
  `ensureProjectTrust` (`frontend/src/composables/useTrustGate.js`; it can
  make network requests and show a dialog), then
  `dataStore.createDraftSession(projectId, trustState, provider)`.
- Text append: `dataStore.appendDraftMessage(sessionId, text)`
  (`frontend/src/stores/data.js`). It works for drafts and existing sessions.
- Colon containers: `frontend/src/utils/markdownColonBlocks.js` renders any
  type word as a labelled box. Escaping: `makeContainerMarker` in
  `frontend/src/stores/codeComments.js` (module-private today).

### 6.2 Android: `ShareActivity`

Manifest:

- New exported activity `ShareActivity`, two intent filters: `ACTION_SEND`
  and `ACTION_SEND_MULTIPLE`, category `DEFAULT`, `mimeType="*/*"`.
- `taskAffinity=""`, `excludeFromRecents="true"`, `noHistory="true"`, and a
  translucent theme derived from `TwiccSheet`. It shows only the instance
  chooser, then finishes. No other component changes its `exported` value.

Input validation (the activity is exported, any app can call it):

- URIs come from `EXTRA_STREAM` (one `Uri` or a list) and from `ClipData`,
  without duplicates.
- A URI is accepted only if all of these hold:
  - it comes from the incoming `ClipData`, and the intent carries
    `FLAG_GRANT_READ_URI_PERMISSION` (senders get both through
    `Intent.migrateExtraStreamToClipData`, and the system checks at the
    sender's `startActivity` that the sender can read the URI; a TwiCC-wide
    `checkUriPermission` is not enough, it also accepts grants TwiCC got from
    an earlier Attach);
  - its scheme is **`content`**;
  - its authority does not belong to TwiCC's own package
    (`packageManager.resolveContentProvider(authority, 0)?.packageName`
    differs from `packageName`; this covers `notification-sounds`, the Gecko
    `clipboard` provider and `androidx-startup`);
  - the metadata query below does not throw.
- Any extra that TwiCC itself uses (instance id, share id) is ignored on the
  incoming intent.
- Text: `getCharSequenceExtra(EXTRA_TEXT)`; with `SEND_MULTIPLE` also an
  `ArrayList<CharSequence>`, joined with blank lines. Subject:
  `EXTRA_SUBJECT`. A subject alone counts as text.
- Text size: measured in UTF-8 bytes (subject line included, section 6.8).
  - Up to **50 KiB**: inline text. It travels in the forwarded intent (at most
    about 100 KB in a UTF-16 Parcel, far below the ~1 MB Binder limit).
  - Above 50 KiB: **text file**. `ShareActivity` writes it to
    `cacheDir/shared-text/<shareId>/<name>.txt` and forwards only its URI,
    never the text. `<name>` is the subject made safe (`FileNames.safe`),
    else `shared-text`. The file joins the shared files (name and size in the
    list); the share then has no inline text. The 50 KiB value is the native
    text threshold of the attachments design (D13 in
    `docs/plans/2026-10-03-composer-attachments-any-file-design.md`): above
    it, an attached text already becomes an artifact referenced in the
    message.
- For each URI: `OpenableColumns.DISPLAY_NAME` and `SIZE` (both optional),
  queried **off the main thread** (slow cloud providers). The chooser waits
  for the result.
- One toast at most, by priority:
  1. nothing left (no URI accepted, no text kept): "Nothing to share", then
     finish;
  2. some URIs rejected: "N files could not be shared".
  3. the text file cannot be written: "Text could not be shared".

Instance choice:

- 0 instances: open `MainActivity` with `manage=true` and
  `FLAG_ACTIVITY_NEW_TASK` (not in the source app's task), toast "Add an
  instance first". The share is dropped.
- 1 instance: use it.
- 2 or more: a native single-choice dialog (name + address, `NativeMessages`
  text). Preselected: `InstanceStore.last()`. `MainActivity.open()` and
  `BrowserActivity.onCreate` keep it current, so it is the open instance, else
  the last opened one. Cancel and Back: finish, toast "Share cancelled". The
  selection survives a configuration change (saved state).
- `onDestroy` when no exit has ended the share yet (for example `noHistory`
  finishes the activity when the owner presses Home): toast "Share
  cancelled". The hand-off and every exit above that already showed a toast
  mark the share as ended first. A configuration change
  (`isChangingConfigurations`) shows nothing.

Hand-off:

- Start `BrowserActivity` with
  `FLAG_ACTIVITY_NEW_TASK | FLAG_ACTIVITY_CLEAR_TOP | FLAG_ACTIVITY_SINGLE_TOP`,
  so it lands in TwiCC's own task, not in the source app's task. If a
  `BrowserActivity` is already on top there (above `MainActivity`), it gets
  `onNewIntent`. Notification `PendingIntent`s reach `BrowserActivity` the
  same way (`CLEAR_TOP | SINGLE_TOP`, with the new task implied by the
  `PendingIntent`).
- The intent carries: a new action `ACTION_SHARE`, the instance id, a new
  share id (UUID), the URIs in `ClipData` with
  `FLAG_GRANT_READ_URI_PERMISSION`, the text and subject, the file names and
  sizes.
- `startActivity` is wrapped in `try/catch`. A failure: toast "Share
  cancelled".
- Then `ShareActivity` finishes.
- Back after the share: unchanged `BrowserActivity` behaviour. It does not
  return to the source app (section 9).

### 6.3 Android: pending share in `BrowserActivity`

Intake:

- `onCreate` (only when `savedInstanceState == null`) and `onNewIntent` read
  an `ACTION_SHARE` intent. Then the share extras and `ClipData` are removed
  from the activity intent at once, like `clearNotificationIntent()` does.
- An `ACTION_SHARE` intent skips `queueNotification()`: that call would clear
  a pending notification tap.
- Replay guard: `BrowserActivity` keeps the last 20 **ended** share ids in its
  preferences and ignores an intent whose id is in that set (a task relaunch
  can deliver the root intent again). Every end adds the id: completed,
  cancelled, replaced, dropped, interrupted. A forward through
  `switchInstance` is not an end.
- A share for another instance goes through `switchInstance`. That path must
  forward the share: `ACTION_SHARE`, the same extras, the URIs in `ClipData`
  and `FLAG_GRANT_READ_URI_PERMISSION`, **before** `finish()`, while the
  current activity still holds the grant. Every other re-launch path that
  carries a share follows the same rule. A forwarded share gets no toast.
- If the target instance no longer exists: toast with the existing key
  `android.browser.errors.instanceRemoved`, share dropped. (Today `onCreate`
  and `onNewIntent` return silently in that case.)

State:

- At most **one pending share**, held in memory only:
  `{ id, uris, files: [{ name, size }], text, subject }`. A large text is
  one of the `uris` (its text file), and `text` / `subject` are empty.
- A new share replaces the old one.
- Text file lifetime: the same as the Gecko upload copies, because on
  WebView the page's `File` reads the URI lazily and the upload reads it
  long after `share.complete`.
  - A text file that a token prompt has delivered is deleted when that
    browser session closes (`disposeBrowser()`, `onDestroy`), unless its
    share is still pending (a retry after a rollback needs it); it then
    follows the share.
  - The "already cleaned" flag of the orphan cleanup below is process-wide
    (a companion object).
  - A text file never delivered is deleted at once when its share ends by a
    cancel, a drop, a replacement or an interruption.
  - Orphans (process death): once per process, at the first `ShareActivity`
    or `BrowserActivity` creation, everything under `cacheDir/shared-text/`
    is deleted, as `GeckoEngine.runtime()` does for `gecko-uploads`.
- Recreation and process death: the pending share is **not** restored (the
  URI grants and the text are not kept in a Bundle). `onSaveInstanceState`
  stores only the pending share id (no URI, no text). A destroyed activity
  that is not finishing ends its pending share as interrupted (replay guard,
  text file). After a recreation with a saved id: the id joins the replay
  guard, its text file is deleted, and a toast says "The share was
  interrupted. Share again."

Exposure to the page:

- `appState()` adds `capabilities.share = 1`, and `share` while one is
  pending: `{ id, files: [{ name, size }], hasText }`. File metadata only.
- The **`menuVisibility` reply** also carries `share: { id }` while one is
  pending, next to `navigation` and `push`. Without this, a page already
  loaded never sees a share that arrives through `onNewIntent`. The page
  reads the full value with `getState` when the id changes.
- `notifyAppStateChanged()` is called when a share arrives.

Bridge commands (all `protocol: 1`, all with `shareId`):

| Command | Effect |
|---|---|
| `share.text` | Reply `state: { text }`: the inline text, subject line already merged natively (section 6.8). Error `ui_message` when `shareId` is not the pending share. |
| `share.complete` | Drop the pending share if `shareId` matches. Always ok (an unknown id has nothing to drop). |
| `share.cancel` | Same as `share.complete`, for a cancel. |

### 6.4 Android: the share-only file prompt

The shared files must never reach another file input by accident (composer
Attach, an input in an artifact). So the dialog's input carries a **marker
token**, and the token is the only key to the shared files:

- The dialog's hidden input has `multiple` and
  `accept=".twicc-share-<shareId>"`.
- `NativeRequests.pickFiles` already receives the `accept` values: WebView
  passes `FileChooserParams.acceptTypes` raw; GeckoView 159 passes them raw
  in `FilePrompt.mimeTypes` (`FilePickerDelegate.appendRawFilter` in the
  GeckoView 159 `omni.ja`).
- In `NativeRequests.pickFiles`, through a lookup callback given at
  construction:
  - **Token prompt** whose id is the pending share: complete the callback at
    once with the share's URIs. Never start `ACTION_OPEN_DOCUMENT`.
  - **Token prompt** with any other id: complete with `null` and show a
    toast "Share again". Never start the system picker.
  - **Any other prompt**: unchanged system picker.
- The share stays pending after a token prompt. A retry (after a rollback or
  a backed-out trust gate) gets the same URIs again. Only `share.complete`
  or `share.cancel` ends it.
- The text file URI comes from a new **non-exported** provider
  (`${applicationId}.shared-text`, read-only, `openFile` limited to
  `cacheDir/shared-text/`, `OpenableColumns` for name and size, `getType`
  returning `text/plain` so the `File` type matches a `.txt` picked through
  Attach), written like
  the existing hand-made `NotificationSoundProvider` (no new dependency).
  Both engines read it with the app's own identity, as for any picked URI.
- Both engines then run their existing code: WebView passes the URIs, Gecko
  copies them. Gecko copies keep today's lifetime (deleted with the browser
  session), exactly as for the Attach button.
- No native "armed" state, no document token: the share id is the key. The
  token prevents **accidental** delivery to another input: no other input
  carries it. Cross-origin frames (the embedded browser pane, other
  instances) cannot read the id. Same-origin HTML artifacts can (they run
  with `allow-same-origin`, see the artifact broker design); they sit inside
  the app's trust boundary, as for every other app state (section 9).

### 6.5 Android: old server detection

- The page sends `share: 1` on **every** `menuVisibility` request, the
  unmount one included.
- When a `menuVisibility` request arrives **without** it while a share is
  pending, native drops the share and shows a toast: "Update the TwiCC
  server to share files".
- A page with no `menuVisibility` at all (loading error panel, a non-SPA page,
  a server older than the Android menu) keeps the share pending. When
  `BrowserActivity` finishes or switches to another instance without
  forwarding the share: toast "Share cancelled".

### 6.6 Web: the share dialog

Mounting and state:

- New component `AndroidShareDialog.vue`, mounted in `App.vue` under
  `v-if="isAppReady"`, as a sibling of `AndroidAppMenu`.
- **One state owner:** `AndroidAppMenu.vue` emits the `share` value it reads
  (`getState` at mount, and again when a `menuVisibility` reply shows a new
  share id). `App.vue` keeps it in a ref and passes it to the dialog. The
  dialog makes no state request of its own.
- The dialog opens only when `isAppReady && !isConnecting`, the project list
  is loaded, and the share id is not in the page's **handled set**. The
  handled set lives in `localStorage` (last 20 ids), so neither a reload nor
  a rebuilt browser re-opens a share the page already attached. Whenever the
  state shows a pending id that is in the handled set, the page sends
  `share.complete` again and does not open the dialog.
- On open, when `hasText`: `share.text`, kept in memory. "Attach" stays
  disabled until it is loaded.
- `isConnecting` turns true, or the dialog unmounts (logout): the share stays
  pending. The dialog opens again when the app is ready again.
- The dialog is global: a route change behind it does not close it. Android
  Back keeps its native behaviour (page history, then the instance manager,
  which ends the share with "Share cancelled").
- Other dialogs stack normally (Web Awesome). The trust dialog of a new
  session opens above it.

Content, top to bottom:

1. Title "Share to a session". The shared files as attachment tiles (name,
   image thumbnail or kind icon, no size; section 6.11). A line "Text will be
   added to the message" when `hasText`.
2. A mode switch: **Existing session** / **New session**.
3. Existing session: the extracted session picker (section 6.7), **drafts
   included** (G7). Default
   scope: **All projects**. Click selects. Sessions whose provider is not
   available are **not** blocked: the Attach button does not block them
   either.
4. New session: the extracted project picker (section 6.7). Default: the
   project of the current route when it is selectable, else empty.
5. Footer: Cancel, and a confirm button "Attach", disabled until a target is
   chosen, the text is loaded, and no attempt is running.
6. The hidden `<input type="file">` sits **inside** the `wa-dialog`.

Attempts. Each confirm starts one **attempt**, with its own id and the share
id **frozen** at its start. Events from an older attempt are ignored.

1. Confirm handler, synchronous part, before any `await`: mark the attempt
   running, set `input.value = ''` (Chromium fires `cancel`, not `change`,
   when the same files come back), set `accept` to the frozen id's token,
   then `input.click()` when the share has files. The file prompt needs a
   user activation; the synchronous call keeps it.
2. Wait for `change` or `cancel` on the input. No timeout: a Gecko copy of
   large files can take long. A busy line "Preparing files…" shows, and
   Cancel stays enabled. Cancel during the wait is the normal Cancel: it
   ends the attempt, sends `share.cancel` and closes the dialog; a later
   event is ignored. A dialog close (Escape, overlay) during the wait acts
   the same. From step 3 to step 6, Cancel and the dialog close are disabled
   (the trust dialog keeps its own Cancel).
   - `change` with files: go on.
   - `cancel` or an empty list: error callout, the attempt ends, the dialog
     stays open.
3. Resolve the target:
   - Existing: the selected session.
   - New: provider check (`activeProviderForProject`, extracted from the
     peer dialog), `ensureProjectTrust`, `createDraftSession`. A backed-out
     trust gate: the received `File` objects are dropped, the attempt ends,
     the dialog stays open.
4. Attach each file with the shared attach function (section 6.7).
   **All or nothing**: if one file fails locally, the attempt rolls back
   exactly like `rollbackDelivery` (release the added records of an existing
   session, or drop the new draft whole). Error callout, the attempt ends,
   the dialog stays open.
5. With inline text: `appendDraftMessage(targetId, block)` with the text
   loaded at open (local, cannot time out). A large text already went in
   step 4 as a file.
- The rollback of step 4 never drops a draft the owner picked: it releases
  the added records only. Only a draft created by this attempt (new session
  mode) is dropped whole.
6. Add the frozen share id to the handled set, then `share.complete`. A
   failed `complete` undoes nothing: the handled set prevents a second
   attach, and the page sends `complete` again later. Close the dialog,
   navigate to the session composer with `sessionRouteLocation`.

- Text only (no files): steps 1 and 2 are skipped.
- Cancel button or dialog close outside an attempt: `share.cancel`.
- A new share during a **running** attempt: the attempt ends with its frozen
  id. If it already had the files, it succeeds and completes the old id (a
  no-op natively). If not, its token prompt gets `null` and it ends with an
  error. Then the dialog shows the new share.
- A new share while **no** attempt runs: the dialog shows the new files,
  keeps the chosen target, and loads the new text.


### 6.7 Extractions (reuse without behaviour change, except 6.7b)

The picker state in `PeerMessageReviewDialog.vue` is mixed with peer logic.
The extraction has three pieces, and the peer dialog keeps its own logic.

- **`useSessionPickerRows`** (composable, explicit inputs):
  - inputs: scope id, filter text, active workspace id (derived from the
    route today), optional recovery target, an `enabled` flag (today `sessionRows` returns `[]` and loading waits until
    `existingPickerMounted`);
  - owns `buildSessionRows`, `loadScopeSessions`, `sessionBelongsToScope`,
    pagination and load-error state, and the scope-change watcher;
  - the recovery target uses `recoverReplyTargetPagination` from
    `peerReplyTarget.js` (it stays there, the share dialog passes no target).
- **Shared scope helpers** (one util or composable): `selectableProjects`,
  `isSelectableProject`, `activeWorkspace`. The peer dialog's
  `defaultDeliveryProjectId` uses them too.
- **`SessionPicker.vue`** (presentational): the scope select (with
  `useProjectMark` for its mark), the filter input, the list with separators,
  loading, error, "Load more", and `onPickerScroll`.
  - `v-model:scope`, `v-model:filter`, `v-model:selected`.
  - `recoveryTarget` and `enabled` props.
  - A header slot for the caller's action row (the peer dialog keeps its
    Deliver button and callouts there).
  - Exposed `scrollToSession(id)`, which replaces the DOM query of
    `scrollSeededTarget` (`.pr-picker .session-item`).
- **`ProjectPicker.vue`**: the `wa-select` with `ProjectMark` and
  `ProjectSelectOptions` (`include-worktrees`, workspace priority, process
  indicator). The peer dialog uses it for its new-session select only. Its
  "attach to a project" select differs (empty option, no workspace priority,
  no process indicator) and stays as it is.
- The peer dialog keeps: the deferred mount, reply-target seeding, scope
  defaults (`autoScopeId`), the open-watcher reset, its actions and texts.
  It shows no visible change, except the drafts of 6.7b.
- CSS moves with the pieces. The picker uses keys in a neutral namespace,
  with the same texts in all five catalogs (section 9). A `peer.*` key that
  only the picker used moves; a key also used elsewhere
  (`peer.inbox.allProjects` in `PeerInboxDialog.vue`, `peer.review.tryAgain`)
  is copied, not moved.
- **Shared attach function**: `addFile` moves out of `MessageInput.vue` into
  a composable. It returns the added record or an error, and shows the same
  toast for both callers. `MessageInput.vue` and the share dialog call it.
- `activeProviderForProject` moves to a util shared by both dialogs.
- `makeContainerMarker` moves to a util and is exported. `codeComments.js`
  imports it.
- Source-contract tests that read these files must follow the moves, for
  example `utils/peerMessageContent.test.js`, `i18n/dialogErrors.test.js`,
  `utils/attachmentRecovery.test.js`, `styles/quote-card.test.js`,
  `composerAttachments.test.js` and the `asyncQuestion*` tests.


### 6.7b Drafts in both pickers (G7)

Today `isReplyTargetPickerEligible` (`peerReplyTarget.js`) does two jobs: it
filters the picker rows, and it judges the reply target (warnings, seeding,
pagination recovery). A reply target is always a real session, never a
draft.

- Split it: a new row rule for the pickers (the same rule **without** the
  draft exclusion), and the current rule, unchanged, for the reply target.
  `useSessionPickerRows` uses the row rule. Drafts take the place and the
  section that the sidebar order gives them.
- Share dialog: a picked draft is a normal target (section 6.6). The
  attachment and the text go to its composer, like the Attach button and
  `appendDraftMessage` already do for drafts.
- Peer dialog, delivery to a picked draft: the draft does not exist on the
  server, so the delivery follows today's **new-session path** without the
  creation step and without `ensureProjectTrust` (the draft already carries
  its trust state): `markDelivered(null)`, then `setDraftPeerMessage(draftId,
  messageId)`, then `appendDraftMessage`. The rollback releases the added
  records only; it never drops the owner's draft.
- A draft can then receive several peer messages. Today the link holds one
  id (`session.peerMessageId`, `localState.pendingPeerDeliveries[draftId]`,
  the hand-over when the real session appears, in `stores/data.js`; the
  IndexedDB record written by `serializeDraftSession` in
  `utils/ephemeralSessions.js`). The link becomes a **list** of message ids,
  each recorded when the real session appears. A stored scalar from an older
  draft record reads as a one-item list.

### 6.8 Shared text format

The text becomes a `:::` container block. The label is `shared text` (English,
like the other generated labels: `comment on selected text`). The body is the
text itself, as plain markdown, **not** a blockquote (owner decision: a
`comment on selected text` block quotes because it has two parts, the
selection and the comment; a shared text block has one part only). The marker
uses `makeContainerMarker`, so content with `:::` stays inside.

```
::: shared text
Page title
https://example.com/article
:::
```

- `EXTRA_SUBJECT` (often the page title) is the first line when it is present
  and not already in the text. The same text (subject line included) is the
  content of the `.txt` file above 50 KiB; the file has no `:::` wrapper.
- The renderer needs no change: the type word gives `md-container-shared`.

### 6.9 Internationalization

- New web keys in all five catalogs (`frontend/src/i18n/locales/*.json`).
- New native texts (chooser title, toasts) also go in the five web catalogs,
  then are selected in `android/i18n/messages.json`. Then run the generation
  and check commands of `android/README.md` and commit the regenerated
  outputs with `sources.sha256`.
- The `shared text` label stays English (agent-facing content).

### 6.10 Versions and docs

- Bump `versionName` / `versionCode` in `android/app/build.gradle.kts`, sync
  `android/README.md`, add a README section "Share to TwiCC".
- Bridge `protocol` stays 1. The new features ride on capabilities and on
  the `share: 1` heartbeat field.

### 6.11 Image previews

Added after the first release (Android 0.5.37, version code 48). The dialog
shows the shared files with the read-only `AttachmentStrip`: an image
thumbnail, else the icon of the kind. A click on a thumbnail opens the global
media preview (zoom).

Why native makes the image: the page cannot read the shared `content://` URIs
(only the native side holds the read grant). The token file prompt needs a
user gesture, so it cannot feed a preview at open. The bridge caps requests
at 16 KB, not replies, so a reply can carry a `data:` URL.

Android:

- `ShareFile` has `mimeType: String?`: `ContentResolver.getType` at intake
  (`null` when unknown or when `getType` fails). The large-text file has
  `text/plain`. `ShareIntents` carries it (`shareFileMimeTypes`); a missing
  or inconsistent list reads as all `null` (the share is kept). `getState`
  lists it as `files[i].mimeType` (JSON `null` when unknown).
- Only a file whose MIME type starts with `image/` gets a preview.
- Size: at most **2048 px** on the long edge, aspect kept, never upscaled
  (`previewTargetSize`, policy module). `ImageDecoder` (minSdk 29) applies
  the EXIF orientation.
- Format: PNG only when the decoded bitmap has a pixel that is not fully
  opaque (`hasTransparentPixel`; `Bitmap.hasAlpha()` alone is true for any
  RGBA image, opaque screenshots included). Else JPEG quality 85.
- Budget: at most **2 MiB** encoded (`PREVIEW_MAX_BYTES`). Above it, the
  bitmap is halved (`halvedPreviewSize`) and encoded again until it fits.
- Generation runs off the activity thread: `AndroidAppBridge.receive` runs on
  it. When `BrowserActivity` makes a share pending, `SharePreviews.start`
  starts **one thread per share**, so a provider that blocks never delays the
  next share. The job opens each image with
  `openAssetFileDescriptor(uri, "r", cancellationSignal)`, decodes,
  encodes, and writes the whole data URL
  (`cacheDir/share-previews/<shareId>/<index>.dataurl`). `share.preview` only
  reads that string. A failure gives no preview for that file only.
- Lifetime: `SharePreviews.end` cancels the job (and its pending provider
  open, through the cancellation signal) and deletes the share directory at
  every end (`onShareEnded`) and for ids recorded without being pending
  (missing instance, interruption after a recreation). The job checks the
  cancel and writes under the same lock, so a share that ended meanwhile
  gets no file. Once per process, a cleanup thread deletes all of
  `share-previews/`; every job waits for it before its first write.
- Command `share.preview { shareId, index }` (share family):
  - ok, `state: { status: 'ready', dataUrl: 'data:image/jpeg;base64,…' }`
    (or `image/png`) when the file exists;
  - ok, `{ status: 'pending' }` while the job has not reached the image;
  - ok, `{ status: 'none' }` for a non-image, an index that is not an
    integer in range, a failed decode, or no job;
  - an id that is not the pending share: `ui_message`
    `android.share.errors.unknownShare` (as `share.text`).

Web:

- `readSharePreview(client, shareId, index)` (`utils/androidShare.js`)
  returns `{ status, dataUrl }`. A `ready` answer whose URL is not
  `data:image/jpeg` or `data:image/png` reads as `none`.
- `useAndroidShareFlow` loads the previews of the **first 20** image files of
  the **displayed** share while the dialog is open: one request at a time, in
  file order. A `pending` answer is asked again after 300 ms. 20 s without
  progress (no `ready` or `none` answer) ends the loop. A bridge timeout
  (`common.android.errors.unreachable`) skips that image. These answers end
  the loop, silently (no callout, the dialog works as before):
  `common.android.errors.actionFailed` (what a 0.5.36 APK answers to the
  unknown command; such an APK sends no `mimeType`, so the page asks nothing
  in practice), `android.share.errors.updateApp` (a bridge without the share
  family), `android.share.errors.unknownShare` (an ended share), and
  `common.android.errors.closed`.
- Each ready data URL becomes a `Blob` behind an object URL, once. The
  previews belong to one share id: a share change revokes and empties them,
  the dialog unmount revokes them, and an answer for another id is dropped.
  A close stops the requests; the next opening asks only the images not
  loaded yet.
- `shareFileStripItems` (`utils/androidShareStrip.js`) maps the files to
  strip items `{ id: 'share-file-<index>', name, kind, mode: null,
  canOpenArtifact: false, src? }`. `kind` comes from `getDisplayKind`;
  `src` is the preview object URL (the global media preview uses it too). An
  unnamed file shows `android.shareDialog.unnamedFile`. The strip shows no
  size, so the key `android.shareDialog.unknownSize` is removed.
- Compatibility: an old APK has no `mimeType` and no `share.preview`, so the
  dialog shows kind icons from the file names only.

## 7. Compatibility

| APK | Server | Result |
|---|---|---|
| new | new | Works. |
| new | old, with the Android menu | Toast "Update the TwiCC server", share dropped (6.5). |
| new | older than the Android menu | Share pending until TwiCC is left, then "Share cancelled" (6.5). |
| old | any | No share target in the share sheet. |

## 7b. Device spike results (2026-11-21)

Throwaway spike apps (`com.twidi.twicc.spike.gecko`, `.spike.webview`) on a
Samsung SM-F966B, Android 16 (SDK 36), GeckoView 159.0.20261102144711 and
Android System WebView 157.0.8103.50. They used the real
`onShowFileChooser` / `GeckoPrompts.onFilePrompt` and `NativeRequests.pickFiles`.
Result: 79 of 80 steps PASS; the one FAIL was the spike harness itself (it
reloaded its page on `onNewIntent` during the first step).

| Check | Gecko | WebView |
|---|---|---|
| `input.click()` without a gesture | blocked, `pickFiles` not reached | same |
| `input.click()` in a tap handler (also 1 s later) | prompt reached | same |
| Token `accept` value in `pickFiles` | `[".twicc-share-spike"]`, exact | same |
| Normal input / `accept="image/*,.pdf"` | `[]` / `["image/*",".pdf"]` | `[""]` / `["image/*",".pdf"]` |
| Single input with the token | `multiple=false` | same |
| Native `null` answer | `cancel` event | same |
| Same files twice, with / without `input.value=''` | `change` / `change` | `change` / `change` |
| 2 MiB file, read at once and first read 15 s later | full, SHA-256 equal to native | same |
| URI grants after two re-launch hops | readable natively and through the prompt | same |
| Google Photos, 2 photos (`SEND_MULTIPLE`) | `ClipData` with `FLAG_GRANT_READ_URI_PERMISSION`, readable | same |
| Firefox link (`SEND text/plain`) | text + subject, `ClipData` text item, no grant flag | same |
| Task | `ShareActivity` in its own task; the target activity stays root of the app task | same |

Consequences for the design:

- The token scoping (6.4), the `cancel` handling and the input reset (6.6),
  and the URI grant chain (6.2, 6.3) hold on both engines.
- URI collection skips `ClipData` items without a URI (a text share has a
  text item).
- One unreadable URI must not lose the whole share: `ShareActivity` forwards
  only the URIs that pass validation (6.2 already rejects a URI whose query
  throws; the spike showed that forwarding an unreadable URI makes
  `startActivity` throw).

## 8. Left to the builder

- The device spike is done (section 7b).
- Exact component, composable and file names.
- Exact i18n key names and texts.
- Tests: Kotlin unit tests for intent parsing and URI validation, instance
  choice and preselection, the replay guard, the large-text file and its
  provider and cleanup, the token `pickFiles` branches,
  and the `share.*` commands; frontend tests for the extracted pickers (no
  peer regression, drafts listed, reply-target rule unchanged), peer
  delivery to a draft (several messages on one draft), the text block format
  and the 50 KiB switch to a file, and the dialog attempts with a
  stubbed client (cancel, late events, rollback, new share id, handled set
  after reload).

## 9. Calls made without the owner

- After a share, TwiCC opens in its own task. Back follows the normal
  TwiCC behaviour; it does not return to the source app.
- A recreation or process death drops the pending share with a toast; it does
  not restore it.
- Text above 50 KiB becomes a `.txt` file (the native text threshold of the
  attachments design); below, an inline `::: shared text` block.
- A second share replaces the first one. A running attempt finishes with its
  own share; otherwise the dialog moves to the new share and keeps the
  chosen target.
- A local attach failure rolls the whole attempt back (all or nothing), so a
  retry never duplicates files.
- Android Back keeps its native behaviour while the dialog is open; the
  global dialog survives the route change, and leaving TwiCC ends the share
  with "Share cancelled". No new Back mechanism.
- A draft in ephemeral mode that receives a peer message never gets its
  inbox link (`bindEphemeralSession` does not move the pending link). This
  already happens today for a peer delivery to a new ephemeral session.
  Accepted limitation.
- A hostile same-origin HTML artifact running while a share is pending can
  read the share id, so it can take or drop the share. Artifacts are inside
  the app's trust boundary by design (repo `CLAUDE.md`, artifact broker).
  Accepted limitation.
- The page cannot detect a refused user activation (no prompt at all). This
  cannot happen with the synchronous call; if it does, the busy line stays
  and Cancel ends the attempt. Accepted limitation.
- Sessions whose provider is unavailable stay selectable, like the Attach
  button.
- The picker i18n keys move to a neutral namespace, with the same texts.
