# Android share to a TwiCC session — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Android "Share → TwiCC" for any files (and text) opens TwiCC on a session picker, then attaches the files to the chosen session exactly like the composer Attach button.

**Architecture:** A new exported `ShareActivity` validates the share and forwards it to `BrowserActivity`, which keeps one pending share. The page opens a global share dialog (session picker extracted from the peer review dialog). Its hidden `<input type="file" accept=".twicc-share-<id>">` is answered natively by `NativeRequests.pickFiles` with the shared URIs, so the files reach the composer through the same `addAttachment` code as Attach. Pure rules live in the JVM `policy` module and in frontend utils, both unit-tested.

**Tech Stack:** Kotlin (Android app, minSdk 29, GeckoView 159 and WebView flavors, JVM `policy` module, JUnit 4), Vue 3 `<script setup>` + Pinia + Web Awesome 3, Node `node:test`.

**Spec:** `docs/plans/2026-11-21-android-share-to-session-design.md` (read it before any task; section numbers below refer to it).

## Global Constraints

- No new dependency (Gradle or npm). No package installation. No `npm install` / `npm ci` / `uv add`.
- Android `minSdk = 29`; both flavors (`webview`, `gecko`) must build. Bridge `protocol` stays `1`.
- Every user-visible native text uses `UiMessage` + `NativeMessages`. Every new native key goes in the five `frontend/src/i18n/locales/*.json` **and** in the `messages` object of `android/i18n/messages.json` (numeric parameters: `"numberFormats": { "count": "decimal" }`). No `nativeSources` entry (that map is for legacy literals only). Then `cd frontend && npm run i18n:android:generate && npm run i18n:android:check && npm run lint:i18n:android`; commit the generated outputs and `android/app/src/main/assets/i18n/sources.sha256`.
- Every new web key goes in all five catalogs, same position as in `en.json`; plural forms use the `one | other` catalog syntax, never English plural endings (`docs/internationalization.md`). Reuse existing first segments: web keys live under `session.picker.*` and `android.shareDialog.*`, native keys under `android.share.*`. Check with `cd frontend && npm run lint:i18n && node --test src/i18n/index.test.js`.
- The `::: shared text` label stays English (agent-facing content).
- Inline text threshold: **50 KiB = 51 200 UTF-8 bytes** of the combined text (subject line included, texts of a `SEND_MULTIPLE` joined with blank lines). Above it: a `.txt` file.
- Marker token: `.twicc-share-<shareId>`; `shareId` is a lowercase UUID string.
- Replay guard and page handled set: **last 20** ids.
- Never put `glass-listbox-direct` on a new `wa-select` (`frontend/src/styles/glass.test.js` counts them).
- Dialogs: Web Awesome rules of CLAUDE.md (scoped `wa-show`/`wa-hide` handlers, width `min(Xpx, calc(100vw - 2rem))`, errors in `wa-callout variant="danger"`). Every `wa-*` used is already imported in `frontend/src/main.js` (`dialog`, `radio-group`, `radio`, `select`, `option`, `callout`, `spinner`, `button`, `input`).
- Git: commit only when the owner asks; stage file by file (`git add <path>`), never `git add -A`. The "Commit point" steps prepare the message and wait for the owner's go.
- Android commands run from `android/` with `export JAVA_HOME=/home/twidi/.local/share/twicc-android/jdk/jdk-17.0.21+9 ANDROID_HOME=/home/twidi/.local/share/twicc-android/sdk GRADLE_USER_HOME=/home/twidi/.local/share/twicc-android/gradle ANDROID_USER_HOME="$PWD/.signing" PATH=/home/twidi/.local/share/twicc-android/jdk/jdk-17.0.21+9/bin:$PATH`. Instrumentation runs one flavor per Gradle invocation (both flavors share the app id) and need `-PttsBoundaryTests=true` when a test uses the HTTPS `MockWebServer`. Long Gradle runs go in the background.

### Bridge contract (shared by Tasks 5, 9 and 11)

| Direction | Shape |
|---|---|
| `getState` reply | adds `capabilities.share = 1`; adds `share: { id, files: [{ name, size }], hasText }` while a share is pending (`name`/`size` are JSON `null` when unknown). |
| `menuVisibility` request | the page always adds `share: 1` (heartbeat and unmount requests). |
| `menuVisibility` reply | adds `share: { id }` while a share is pending. |
| `share.text {shareId}` | ok → `state: { text }` (combined inline text, `""` when none); unknown id → `ui_message` `android.share.errors.unknownShare`. |
| `share.complete {shareId}` / `share.cancel {shareId}` | always ok; drops the pending share when the id matches. |
| Bridge built without a share handler | any `share.*` → `ui_message` `android.share.errors.updateApp` (a real old APK answers `common.android.errors.actionFailed`; the page never sees a share there). |

## Review Focus

1. **A share arrives while the page is on `/login` or still connecting** → the share waits; the dialog opens only after the app is ready (Task 11 test `opens only when the app is ready`).
2. **One shared URI is unreadable, `file://`, or TwiCC's own provider** → only that URI is dropped, the rest goes on, one toast (Task 1 test `forwards only accepted uris`).
3. **Text at the 50 KiB boundary with multi-byte characters** → 51 200 bytes stay inline, 51 201 bytes become a file (Task 1 test `inline threshold counts utf-8 bytes`).
4. **A second share while the dialog is open or an attempt runs** → a running attempt finishes with its frozen id; otherwise the dialog moves to the new share (Task 11 tests `new share during attempt` / `new share while idle`).
5. **Reload, browser rebuild or reconnection around an attempt** → never a second attach, never a silent cancel (Task 9 test `handled set survives`; Task 11 tests `pending handled id is completed, not reopened`, `connecting hides the dialog without cancelling` and `a close made by the flow is not a cancel`).

---

### Task 1: Share rules in the `policy` module

**Files:**
- Create: `android/policy/src/main/kotlin/com/twidi/twicc/share/SharePolicy.kt`, `android/policy/src/main/kotlin/com/twidi/twicc/share/EndedShareIds.kt`
- Test: `android/policy/src/test/kotlin/com/twidi/twicc/share/SharePolicyTest.kt`, `EndedShareIdsTest.kt`

**Interfaces:**
- Consumes: `com.twidi.twicc.FileNames.safe(value: String): String`, `com.twidi.twicc.i18n.UiMessage(key, params, count)`.
- Produces:
  - `const val SHARE_TOKEN_PREFIX = ".twicc-share-"`, `const val INLINE_TEXT_MAX_BYTES = 51_200`, `const val ENDED_SHARE_CAPACITY = 20`
  - `fun shareToken(shareId: String): String`
  - `fun shareIdFromAccept(accept: List<String>): String?` — the suffix of the first trimmed value starting with the prefix, only if it matches `[0-9a-f-]{1,64}`; else `null`.
  - `fun acceptsSharedUri(scheme: String?, providerPackage: String?, ownPackage: String, inGrantedClipData: Boolean): Boolean` — true only for `content` + `inGrantedClipData` + `providerPackage != ownPackage` (a `null` package is accepted; the metadata query decides readability).
  - `data class ShareFile(val name: String?, val size: Long?)`
  - `data class CollectedUris<U>(val accepted: List<Pair<U, ShareFile>>, val rejected: Int)`
  - `fun <U> collectShareUris(candidates: List<U>, accepts: (U) -> Boolean, describe: (U) -> ShareFile): CollectedUris<U>` — dedupes, rejects a URI when `accepts` is false or `describe` throws.
  - `data class SharedText(val content: String, val inline: Boolean, val fileName: String)`
  - `fun planSharedText(texts: List<String>, subject: String?): SharedText?` — `null` when all blank; non-blank texts joined with `"\n\n"`; `content` = `subject + "\n" + joined` when the subject is not blank and not contained in the joined text, else the non-blank one; `inline` = UTF-8 size ≤ `INLINE_TEXT_MAX_BYTES`; `fileName` = `FileNames.safe(subject)` + `.txt`, or `shared-text.txt` when the subject is blank or `safe` returns `download`.
  - `fun shareIntakeMessage(accepted: Int, rejected: Int, textKept: Boolean, textFileFailed: Boolean): UiMessage?` — priority (spec 6.2): nothing left → `android.share.nothingToShare`; `rejected > 0` → `UiMessage("android.share.filesRejected", mapOf("count" to rejected), rejected.toDouble())`; `textFileFailed` → `android.share.textFailed`; else `null`.
  - `class EndedShareIds(capacity: Int = ENDED_SHARE_CAPACITY, initial: List<String> = emptyList())`: `operator fun contains(id: String): Boolean`, `fun add(id: String)` (drops the oldest past capacity; re-adding moves it to newest), `fun toList(): List<String>`.

- [ ] **Step 1: Write the failing tests** — `SharePolicyTest`: `token round trip`, `token ignores other accept values` (`[""]`, `[]`, `["image/*",".pdf"]` → `null`), `token rejects a malformed id` (`.twicc-share-../x`), `rejects non content uris`, `rejects own provider`, `rejects uris outside granted clip data`, `accepts a foreign granted content uri`, `forwards only accepted uris` (three candidates: one accepted, one with `accepts` false, one whose `describe` throws → one accepted, `rejected == 2`; and `shareIntakeMessage(1, 2, false, false)` is `filesRejected` with `count = 2.0`), `duplicates are collected once`, `inline threshold counts utf-8 bytes` (`"é".repeat(25_600)` → inline; plus `"a"` → file), `subject becomes the first line unless already in the text`, `subject alone counts as text`, `multiple texts are joined with blank lines`, `file name falls back to shared-text`, `intake message priority` (one case per row). `EndedShareIdsTest`: `keeps the last 20`, `re-adding moves to newest`, `round trips through toList`.
- [ ] **Step 2: Run** `./gradlew --no-daemon :policy:test` → FAIL (unresolved references).
- [ ] **Step 3: Implement** the two files.
- [ ] **Step 4: Run** `./gradlew --no-daemon :policy:test` → PASS.
- [ ] **Step 5: Commit point** — `feat(android): add share intake rules to the policy module`.

### Task 2: Pending share state machine (`policy`)

**Files:**
- Create: `android/policy/src/main/kotlin/com/twidi/twicc/share/ShareSession.kt`
- Test: `android/policy/src/test/kotlin/com/twidi/twicc/share/ShareSessionTest.kt`

**Interfaces:**
- Consumes: Task 1 `EndedShareIds`, `ShareFile`.
- Produces (generic over the URI type `U`; JVM tests use `String`):
  - `data class PendingShare<U>(val id: String, val uris: List<U>, val files: List<ShareFile>, val text: String, val hasTextFile: Boolean)` (`text` = inline combined text or `""`).
  - `enum class ShareEnd { COMPLETED, CANCELLED, REPLACED, DROPPED, INTERRUPTED }`
  - `data class EndedShare<U>(val share: PendingShare<U>, val reason: ShareEnd, val deleteTextFileNow: Boolean)`
  - `class ShareSession<U>(private val ended: EndedShareIds)`:
    - `val pending: PendingShare<U>?`
    - `fun receive(share: PendingShare<U>): EndedShare<U>?` — an id in `ended` or equal to the pending id is ignored (`null`, nothing changes); otherwise it becomes pending and the old share is returned ended as `REPLACED`.
    - `fun end(id: String, reason: ShareEnd): EndedShare<U>?` — `null` when `id` is not pending.
    - `fun record(id: String)` — adds an id that never became pending (missing instance, interrupted in another activity).
    - `fun urisForToken(id: String): List<U>?` — the pending URIs when `id` matches; marks the share delivered.
    - `fun heartbeat(pageSupportsShare: Boolean): EndedShare<U>?` — when `false` and a share is pending, ends it as `DROPPED`.
    - `fun onBrowserSessionClosed(): List<String>` — ids whose text file must be deleted now: delivered **and** no longer pending; each id returned once.
    - `val endedIds: EndedShareIds` (read by the app to persist).
  - Every end records the id in `ended`. `deleteTextFileNow = hasTextFile && !delivered`; a delivered text file waits for `onBrowserSessionClosed()` once its share is no longer pending (spec 6.3).

- [ ] **Step 1: Write the failing tests** — `receive replaces and reports the old share`, `receive ignores an ended id`, `receive of the pending id is ignored`, `end records the id`, `end of an unknown id is null`, `record adds an id that was never pending`, `token lookup marks delivered`, `undelivered text file is deleted at end`, `delivered text file waits for session close`, `delivered text file of a pending share survives session close`, `heartbeat without support drops the pending share`, `heartbeat with support keeps it`.
- [ ] **Step 2: Run** `./gradlew --no-daemon :policy:test --tests '*ShareSessionTest'` → FAIL.
- [ ] **Step 3: Implement** `ShareSession.kt`.
- [ ] **Step 4: Run** `./gradlew --no-daemon :policy:test` → PASS.
- [ ] **Step 5: Commit point** — `feat(android): add the pending share state machine`.

### Task 3: `ShareActivity`, shared-text provider, manifest, native messages

**Files:**
- Create: `android/app/src/main/java/com/twidi/twicc/share/ShareIntents.kt`, `ShareActivity.kt`, `SharedTextProvider.kt`, `SharedTextFiles.kt`
- Modify: `android/app/src/main/AndroidManifest.xml`, `android/app/src/main/res/values/styles.xml`, `android/app/src/main/res/values-night/styles.xml`
- Modify: `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json`, `android/i18n/messages.json`, generated outputs
- Test: `android/app/src/test/java/com/twidi/twicc/ShareManifestTest.kt`; `android/app/src/androidTest/java/com/twidi/twicc/ShareIntakeTest.kt`

**Interfaces:**
- Consumes: Task 1 (`acceptsSharedUri`, `collectShareUris`, `planSharedText`, `shareIntakeMessage`), Task 2 (`PendingShare`), `InstanceStore` (`all()`, `last()`, `find()`), `NativeMessages.text`.
- Produces:
  - `object ShareIntents` — `ACTION_SHARE = "com.twidi.twicc.action.SHARE"`, extras `EXTRA_SHARE_ID = "shareId"`, `EXTRA_INLINE_TEXT = "shareInlineText"` (never confuse with the platform `Intent.EXTRA_TEXT`), `EXTRA_HAS_TEXT_FILE = "shareHasTextFile"`, `EXTRA_FILE_NAMES = "shareFileNames"` (`ArrayList<String?>`), `EXTRA_FILE_SIZES = "shareFileSizes"` (`LongArray`, `-1` unknown); `fun putShare(intent: Intent, share: PendingShare<Uri>): Intent` (action, extras, URIs in `ClipData`, `FLAG_GRANT_READ_URI_PERMISSION`, no launch flags); `fun forward(context: Context, instanceId: String, share: PendingShare<Uri>): Intent` (`putShare` on a `BrowserActivity` intent + `NEW_TASK | CLEAR_TOP | SINGLE_TOP`; used **only** by `ShareActivity`); `fun read(intent: Intent): PendingShare<Uri>?`; `fun clear(intent: Intent)`.
  - `object SharedTextFiles` — directory `cacheDir/shared-text/<shareId>/`; `fun write(context, shareId, fileName, content): Uri`; `fun delete(context, shareId)`; `fun cleanOncePerProcess(context)` (process-wide flag in the object); `@VisibleForTesting fun resetCleanFlagForTests()`.
  - `class SharedTextProvider : ContentProvider` — authority `"${packageName}.shared-text"`; `query` (`DISPLAY_NAME`, `SIZE`), `getType` → `text/plain`, `openFile(uri, "r")` limited to `cacheDir/shared-text/`; `insert`/`update`/`delete` throw. Model: `push/NotificationSoundProvider.kt`.
  - Native keys (en text): `android.share.chooserTitle` (Share to which TwiCC?), `android.share.nothingToShare` (Nothing to share.), `android.share.addInstanceFirst` (Add a TwiCC instance first.), `android.share.cancelled` (Share cancelled.), `android.share.filesRejected` (`{count} file could not be shared. | {count} files could not be shared.`, `numberFormats.count = decimal`), `android.share.textFailed` (Text could not be shared.), `android.share.interrupted` (The share was interrupted. Share again.), `android.share.updateServer` (Update the TwiCC server to share files.), `android.share.shareAgain` (Share again.), `android.share.errors.updateApp` (Update the TwiCC app to share files.), `android.share.errors.unknownShare` (This share is no longer available.). All five catalogs now; Tasks 4–6 use them. Chooser buttons reuse `common.actions.ok` / `common.actions.cancel`.

Manifest (spec 6.2): `ShareActivity` exported, two filters (`SEND`, `SEND_MULTIPLE`; `DEFAULT`; `mimeType="*/*"`), `taskAffinity=""`, `excludeFromRecents="true"`, `noHistory="true"`, theme `@style/TwiccShare` (parent `TwiccSheet`, in `values` and `values-night`). `SharedTextProvider`: `exported="false"`, `grantUriPermissions="true"` (needed to put its own URI in a granted `ClipData`; confirmed by the spike).

Behaviour (spec 6.2): `SharedTextFiles.cleanOncePerProcess` first; candidates from `EXTRA_STREAM` and `ClipData` items that have a URI; `collectShareUris` with `accepts = acceptsSharedUri(scheme, packageManager.resolveContentProvider(authority, 0)?.packageName, packageName, uri in clipData && (intent.flags and FLAG_GRANT_READ_URI_PERMISSION) != 0)` and `describe` = the `OpenableColumns` query, run off the main thread; texts from `getCharSequenceArrayListExtra(Intent.EXTRA_TEXT)` or `getCharSequenceExtra(Intent.EXTRA_TEXT)`, subject from `Intent.EXTRA_SUBJECT`, then `planSharedText`; a non-inline text goes through `SharedTextFiles.write` and joins both `uris` and `files` (its file name and UTF-8 size; a write failure → `textFileFailed`); one toast from `shareIntakeMessage` (with `applicationContext`; a saved-state flag `intakeToastShown`, set when the toast is shown, keeps a rotation from repeating or losing it); instance choice (0 → `MainActivity` with `manage=true` + `NEW_TASK` + toast `addInstanceFirst`; 1 → direct; ≥ 2 → single-choice `AlertDialog` titled `android.share.chooserTitle`, one row per instance with its name and address, preselected `store.last()`, selection in saved state, Cancel/Back → toast `cancelled`); `startActivity(ShareIntents.forward(...))` in `try/catch` (failure → toast `cancelled`); every destroy without a hand-off deletes the text file it wrote, a configuration change included (the recreated activity runs the intake again); `onDestroy` toasts `cancelled` only when no exit already ended the share and `!isChangingConfigurations`.

- [ ] **Step 1: Write the failing tests** — `ShareManifestTest` (pattern: `BrowserConfigurationManifestTest`): `share activity is exported with send filters`, `share activity has its own task and no history`, `shared text provider is private and grants`. `ShareIntakeTest` (instrumentation; capture the forwarded intent with an `Instrumentation.ActivityMonitor` subclass whose `onStartActivity(intent)` returns a stub result **only** when `intent.component?.className` is `BrowserActivity` or `MainActivity` (else `null`, so the test's own `ShareActivity` launch runs), and signals a `CountDownLatch`): `text share is forwarded with the combined text` (SEND `text/plain` with text + subject, one saved instance), `large text becomes a provider file` (60 000 ASCII characters → `EXTRA_HAS_TEXT_FILE`, one `content://<pkg>.shared-text/...` URI readable through `contentResolver`), `own provider uri is rejected`, `chooser preselects the last instance and cancel forwards nothing` (two saved instances; the checked row is `store.last()`; Cancel → no captured intent), `orphan text files are cleaned at the first intake of a process` (in the test: `resetCleanFlagForTests()`, create a stale `cacheDir/shared-text/x/`, run an intake, assert `x/` is gone after the forwarded-intent latch; valid in a full-suite run too). Restore the `instances` preferences in `finally` (pattern: `FilePickerInstanceTest`).
- [ ] **Step 2: Run** `./gradlew --no-daemon :app:testGeckoDebugUnitTest --tests '*ShareManifestTest'` → FAIL.
- [ ] **Step 3: Implement** the four Kotlin files, the manifest entries and the two styles.
- [ ] **Step 4: Add the native keys** (five catalogs + `messages`), then run the three i18n commands of Global Constraints → all pass.
- [ ] **Step 5: Run** `./gradlew --no-daemon -PtargetProfile=64 :policy:test :app:testGeckoDebugUnitTest :app:testWebviewDebugUnitTest :app:lintGeckoDebug :app:assembleGeckoDebug :app:assembleWebviewDebug` → PASS; then `./gradlew -PtargetProfile=emulator :app:connectedGeckoDebugAndroidTest -Pandroid.testInstrumentationRunnerArguments.class=com.twidi.twicc.ShareIntakeTest` → PASS.
- [ ] **Step 6: Commit point** — `feat(android): receive shares in a dedicated share activity`.

### Task 4: Pending share in `BrowserActivity`

**Files:**
- Modify: `android/app/src/main/java/com/twidi/twicc/BrowserActivity.kt`
- Create: `android/app/src/main/java/com/twidi/twicc/share/ShareStore.kt`
- Test: `android/app/src/androidTest/java/com/twidi/twicc/ShareForwardingTest.kt`

**Interfaces:**
- Consumes: Task 2 `ShareSession<Uri>`, `EndedShare`; Task 3 `ShareIntents`, `SharedTextFiles`.
- Produces:
  - `class ShareStore(context: Context)` — SharedPreferences `"share"`, key `"ended"`; `fun load(): EndedShareIds`; `fun record(ids: List<String>)` (load, add each, save in one call; two overlapping activities never lose an id).
  - In `BrowserActivity`: `private lateinit var shares: ShareSession<Uri>` (assigned right after `super.onCreate`, before the early returns at ~lines 102 and 107, since `onDestroy` and `disposeBrowser` read it after an early `finish()`; a property initializer would read SharedPreferences before `attach()`, and `by lazy` would rename the field the test reads); `private fun receiveShare(intent: Intent)`; `private fun onShareEnded(ended: EndedShare<Uri>, toast: UiMessage?)` — the single place that persists (`ShareStore.record`), deletes the text file when `deleteTextFileNow`, and shows `toast` when not `null`; `private fun endShare(id: String, reason: ShareEnd, toast: UiMessage?) = shares.end(id, reason)?.let { onShareEnded(it, toast) }`.

Behaviour (spec 6.3), each caller choosing its toast:
- `onCreate` (right after `super.onCreate`): `shares = ShareSession(ShareStore(this).load())`; `SharedTextFiles.cleanOncePerProcess(this)`; a saved `shareInterrupted` id → `shares.record(id)` + persist + `SharedTextFiles.delete(this, id)` + toast `android.share.interrupted`.
- Missing target instance: the existing early returns (`onCreate` ~line 107 `?: run { finish(); return }`, `onNewIntent` ~line 162 `?: return`) first call `dropShareForMissingInstance(intent)` for an `ACTION_SHARE` intent: unless its id is already ended, `shares.record(id)` + persist + delete its text file + toast `android.browser.errors.instanceRemoved`.
- Then (in `onCreate` only when `savedInstanceState == null`) `receiveShare(intent)`.
- `receiveShare` (also from `onNewIntent`) for `ACTION_SHARE`: read, then `ShareIntents.clear(intent)`; an already ended id is ignored; skip `queueNotification`; another instance → end this activity's own pending share as `REPLACED` (no toast), then `switchInstance(target, share)` which keeps its standard launch (no flags) and calls `ShareIntents.putShare(...)` **before** `finish()` (no end of the forwarded share, no toast); same instance → `shares.receive(share)?.let { onShareEnded(it, null) }`. On the `onNewIntent` path only, then keep today's `setIntent(intent)` and `if (browser == null || failed) openBrowser()` (~167-171) and call `browser?.notifyAppStateChanged()`; on the `onCreate` path the existing `openBrowser()` at the end of `onCreate` serves the share.
- `onSaveInstanceState` stores `shareInterrupted = shares.pending?.id`.
- `onDestroy`, first step, before `disposeBrowser()`: a share still pending → `isFinishing` ? `endShare(id, CANCELLED, UiMessage("android.share.cancelled"))` : (`!isChangingConfigurations` ? `endShare(id, INTERRUPTED, null)`: the recreated activity shows the toast). This also covers system finishes (task removed from Recents while `TtsService` keeps the process).
- `manageInstances()` and `switchInstance()` end a pending share the same way (`CANCELLED` + toast; `REPLACED` for a forwarded switch) **before** their `disposeBrowser()`, which makes the `onDestroy` step a no-op.
- `disposeBrowser()` deletes the text file of every id from `shares.onBrowserSessionClosed()`.

- [ ] **Step 1: Write the failing test** — `ShareForwardingTest` (instrumentation; read the private `shares` field by reflection, pattern: `FilePickerInstanceTest` reads `browser`): `share for another instance is forwarded` (two saved instances, current A, `ACTION_SHARE` for B → the new `BrowserActivity` for B has the share pending with the same id), `replayed share id is ignored`, `missing instance drops the share` (launches `BrowserActivity` directly with an unknown instance id, so the `onCreate` early return is covered), `recreation reports the share as interrupted` (`runOnMainSync { activity.recreate() }`; the new activity has no pending share and the id is in `ShareStore(context).load()`). (The grant chain itself is covered by the spike, spec 7b: a test with TwiCC's own provider cannot fail on it.)
- [ ] **Step 2: Run** `./gradlew -PtargetProfile=emulator :app:connectedGeckoDebugAndroidTest -Pandroid.testInstrumentationRunnerArguments.class=com.twidi.twicc.ShareForwardingTest` → FAIL.
- [ ] **Step 3: Implement** `ShareStore.kt` and the `BrowserActivity` changes.
- [ ] **Step 4: Run** the same command, then the `ShareIntakeTest` command of Task 3, then `./gradlew --no-daemon -PtargetProfile=64 :app:testGeckoDebugUnitTest :app:lintGeckoDebug :app:assembleGeckoDebug :app:assembleWebviewDebug` → PASS.
- [ ] **Step 5: Commit point** — `feat(android): keep one pending share in the browser activity`.

### Task 5: Bridge commands and heartbeat

**Files:**
- Modify: `android/app/src/main/java/com/twidi/twicc/AndroidAppBridge.kt`, `BrowserActivity.kt` (bridge construction ~lines 123-128, `appState()`)
- Create: `android/app/src/main/java/com/twidi/twicc/share/ShareBridge.kt`
- Test: `android/app/src/test/java/com/twidi/twicc/ShareBridgeTest.kt`

**Interfaces:**
- Consumes: Task 2; Task 4 (`shares`, `endShare`, `onShareEnded`).
- Produces:
  - `data class ShareReply(val state: JSONObject? = null, val error: UiMessage? = null)`
  - `class ShareBridge<U>(private val session: ShareSession<U>, private val end: (String, ShareEnd) -> Unit)`: `fun receive(command: String, request: JSONObject): ShareReply` (the three commands of the Bridge contract; `end` is called with `COMPLETED` or `CANCELLED`) and `fun state(): JSONObject?` (the `getState` share shape; unknown `name`/`size` written as `JSONObject.NULL`).
  - `AndroidAppBridge` new parameters `share: ((String, JSONObject) -> ShareReply)? = null`, `shareHeartbeat: ((Boolean) -> Unit)? = null`; `SHARE_COMMANDS = setOf("share.text", "share.complete", "share.cancel")` dispatched before `AppCommand.fromWire`, replying `state`/`ui_message`; in `MENU_VISIBILITY`, `shareHeartbeat?.invoke(request.opt("share") == 1)` runs **before** `val current = state()`, and the reply adds `share: { id }` from `current`.
  - `BrowserActivity`: `share = shareBridge::receive` with `end = { id, reason -> endShare(id, reason, null) }`; `shareHeartbeat = { supported -> shares.heartbeat(supported)?.let { onShareEnded(it, UiMessage("android.share.updateServer")) } }`; `appState()` adds `capabilities.share = 1` and `share = shareBridge.state()`.

- [ ] **Step 1: Write the failing tests** — `ShareBridgeTest` (pattern: `AndroidPushBridgeTest`, `ShareSession<String>`): `text returns the combined text`, `text of an unknown id is an error` (`android.share.errors.unknownShare`), `complete drops the matching share`, `complete of an unknown id is ok`, `cancel ends as cancelled`, `state lists files with null metadata`, `bridge without share answers update app`, `heartbeat reply carries only the share id`, `heartbeat without the share flag reports false before the reply is built` (the reply has no `share` after a drop).
- [ ] **Step 2: Run** `./gradlew --no-daemon :app:testGeckoDebugUnitTest --tests '*ShareBridgeTest'` → FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** `./gradlew --no-daemon -PtargetProfile=64 :app:testGeckoDebugUnitTest :app:testWebviewDebugUnitTest` → PASS.
- [ ] **Step 5: Commit point** — `feat(android): expose the pending share to the page`.

### Task 6: Token answer in `NativeRequests.pickFiles`

**Files:**
- Modify: `android/app/src/main/java/com/twidi/twicc/platform/NativeRequests.kt`, `BrowserActivity.kt` (`openBrowser`, `NativeRequests(this)` ~line 275)
- Test: `android/app/src/androidTest/java/com/twidi/twicc/ShareFilePromptTest.kt`

**Interfaces:**
- Consumes: Task 1 `shareIdFromAccept`, Task 2 `urisForToken`.
- Produces: `class NativeRequests(private val activity: Activity, private val sharedFiles: (String) -> List<Uri>? = { null })`. In `pickFiles`, after `file?.cancel()`, `val request = Completion(callback)` and the `closed` check, and before `file = request`: when `shareIdFromAccept(spec.mimeTypes)` returns an id, `request.finish(...)` with `sharedFiles(id)` (`take(1)` when `!spec.multiple`), or `request.finish(null)` + `message(UiMessage("android.share.shareAgain"))` when it is `null`; then `return request`. Non-token prompts are unchanged. `BrowserActivity.openBrowser` passes `{ id -> shares.urisForToken(id) }`.

- [ ] **Step 1: Write the failing test** — `ShareFilePromptTest` (instrumentation, HTTPS `MockWebServer` page, pattern: `FilePickerInstanceTest`; the page input is clicked by a real tap through `instrumentation.sendPointerSync`; a pending share is injected through `ShareIntents.putShare` on the launch intent): `token input receives the shared files without the system picker` (page reports `change` with the file name and full size), `token of another id gets cancel`, `normal input still opens the system picker` (DocumentsUI appears; back out).
- [ ] **Step 2: Run** `./gradlew -PtargetProfile=emulator -PttsBoundaryTests=true :app:connectedGeckoDebugAndroidTest -Pandroid.testInstrumentationRunnerArguments.class=com.twidi.twicc.ShareFilePromptTest` → FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** the Gecko command, then the same with `:app:connectedWebviewDebugAndroidTest` → PASS.
- [ ] **Step 5: Commit point** — `feat(android): answer the share token file prompt natively`.

### Task 7: Frontend text block and container marker

**Files:**
- Create: `frontend/src/utils/containerMarker.js`, `frontend/src/utils/sharedTextBlock.js`
- Modify: `frontend/src/stores/codeComments.js` (~329-340: remove `makeContainerMarker`, import it; fix the comment at ~359 to point to `utils/markdownColonBlocks.js`)
- Test: `frontend/src/utils/containerMarker.test.js`, `frontend/src/utils/sharedTextBlock.test.js`

**Interfaces:**
- Produces: `export function makeContainerMarker(...texts)` (same behaviour); `export function formatSharedTextBlock(text)` → `` `${marker} shared text\n${text}\n${marker}` `` with `marker = makeContainerMarker(text)`.

- [ ] **Step 1: Write the failing tests** — `marker is three colons for plain text`, `marker is one longer than the longest colon run`; `shared text renders as one md-container-shared box` (render with `installColonBlocks`), `text containing ::: stays inside`, `body is not a blockquote`.
- [ ] **Step 2: Run** `cd frontend && node --test src/utils/containerMarker.test.js src/utils/sharedTextBlock.test.js` → FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** the two files plus `node --test src/stores/codeComments.test.js` → PASS.
- [ ] **Step 5: Commit point** — `refactor(frontend): share the colon container marker`.

### Task 8: Shared attach function

**Files:**
- Create: `frontend/src/composables/useAttachFile.js`
- Modify: `frontend/src/components/message/MessageInput.vue` (`addFile`, ~1499-1514)
- Test: `frontend/src/composables/useAttachFile.test.js`, `frontend/src/utils/composerAttachments.test.js` (entry-points contract, ~1306)

**Interfaces:**
- Produces: `export function useAttachFile()` → `{ attachFile(sessionId, file): Promise<{ record } | { error }> }`. Success: `record = await useDataStore().addAttachment(sessionId, file)`, then `notifyUserDraftUpdated(sessionId)`. Failure: `toast.error(error.message || t('composer.errors.addFile'), { title: t('composer.errors.attachFileTitle') })`, returns `{ error }`. `t` from `useI18n()` (composables run in setup).
- `MessageInput.vue`: `addFile(file, sessionId)` calls `attachFile`.

- [ ] **Step 1: Write the failing tests** — `useAttachFile.test.js` (pattern: `useNewSessionCreation.test.js`): `returns the record and notifies the draft`, `returns the error and shows the attach toast`. `composerAttachments.test.js`: `MessageInput.vue` uses `attachFile(` and no longer calls `store.addAttachment(`.
- [ ] **Step 2: Run** `cd frontend && node --test src/composables/useAttachFile.test.js src/utils/composerAttachments.test.js` → FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** the same → PASS.
- [ ] **Step 5: Commit point** — `refactor(frontend): share the composer attach function`.

### Task 9: Android share client helpers and menu wiring

**Files:**
- Create: `frontend/src/utils/androidShare.js`
- Modify: `frontend/src/components/sidebar/AndroidAppMenu.vue`, `frontend/src/App.vue` (~line 865)
- Test: `frontend/src/utils/androidShare.test.js`, `frontend/src/components/sidebar/AndroidAppMenu.test.js`

**Interfaces:**
- Produces:
  - `export const SHARE_TOKEN_PREFIX = '.twicc-share-'`; `export function shareAcceptToken(shareId)`.
  - `export const HANDLED_SHARES_KEY = 'twicc.android.handledShares'`; `export function isShareHandled(storage, id)`, `export function markShareHandled(storage, id)` (last 20; malformed storage reads as empty).
  - `export function readShareText(client, shareId)` (resolves with the string `state.text`), `completeShare(client, shareId)`, `cancelShare(client, shareId)` over `client.request('share.text' | 'share.complete' | 'share.cancel', { shareId })`.
  - `AndroidAppMenu.vue`: `defineEmits(['share'])`; every `menuVisibility` request (heartbeat ~line 70 **and** unmount ~line 112) sends `share: 1`; after `readState()` it emits `share` with `value.share ?? null`; when a `menuVisibility` reply has a share id different from the last emitted one it calls `readState()` again; a reply without `share` emits `null` once.
  - `App.vue`: `const androidShare = ref(null)`; `<AndroidAppMenu … @share="androidShare = $event" />`.

- [ ] **Step 1: Write the failing tests** — `androidShare.test.js`: `token matches the native prefix`, `handled set keeps the last 20`, `handled set survives malformed storage`, `handled set survives` (write, re-read). `AndroidAppMenu.test.js`: first make the shared `load()` pass `emit` in the setup context (today `component.setup(props, { expose() {} })` at ~line 38; without `emit` the new call throws and every test fails); then `every menu visibility request declares share support`, `a new share id from the heartbeat re-reads the state and emits it`, `a heartbeat without share emits null`.
- [ ] **Step 2: Run** `cd frontend && node --test src/utils/androidShare.test.js src/components/sidebar/AndroidAppMenu.test.js` → FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** the same → PASS.
- [ ] **Step 5: Commit point** — `feat(frontend): read the pending Android share`.

### Task 10: Extract the session picker and the project select

**Files:**
- Create: `frontend/src/utils/sessionPickerRows.js`, `frontend/src/composables/useSessionPickerRows.js`, `frontend/src/composables/usePickerScope.js`, `frontend/src/utils/activeProvider.js`, `frontend/src/components/session/picker/SessionPicker.vue`, `frontend/src/components/project/ProjectTargetSelect.vue`
- Modify: `frontend/src/components/peer/PeerMessageReviewDialog.vue`, `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json`
- Test: `frontend/src/utils/sessionPickerRows.test.js`, `frontend/src/utils/activeProvider.test.js`, `frontend/src/components/peer/peerPickerExtraction.test.js`

**Interfaces:**
- Produces:
  - `sessionPickerRows.js`: `export function buildSessionPickerRows({ blocks, processStates, compareSessions, isRowEligible, archivedProjectIds, recoveryTarget, inScope, textFilter, labels, nowMs })` → `[{ session, sectionKey, separator }]` (today's `buildSessionRows` body, dialog ~450-501, with explicit inputs; `labels = { pinned, active }`); `export function selectedRowSession(rows, sessionId)` → the session of the visible row, else `null`.
  - `useSessionPickerRows.js`: `export function useSessionPickerRows({ scopeId, filter, recoveryTarget, enabled, activeWorkspaceId, isRowEligible })` (refs; `isRowEligible` defaults to `isReplyTargetPickerEligible`) → `{ rows, loading, loadError, hasMore, loadNextPage, buildRows(scopeId, filter, recoveryTarget) }`. It wraps `computeSidebarSessionBlocks`, `sessionBelongsToScope` and `buildSessionPickerRows`, owns `loadScopeSessions` and the `[scopeId, enabled]` watcher (dialog ~438-447, ~554-577). `buildRows` serves `initializeReplyTarget` (~767, ~785). `rows` is `[]` and nothing loads while `enabled` is false (as today with `existingPickerMounted`); the load starts when `enabled` turns true. The **caller** owns this composable.
  - `usePickerScope.js`: `export function usePickerScope()` → `{ selectableProjects, isSelectableProject, activeWorkspaceId, activeWorkspace }` (dialog ~368-390).
  - `activeProvider.js`: `export function activeProviderTargets(preferred, { providerOptions, isProviderAvailable })`, `export function activeProviderForProject(projectId, { projects, defaultProvider, providerOptions, isProviderAvailable })` (dialog ~599-623, dependencies injected so `node --test` imports the file directly).
  - `SessionPicker.vue`: props `scope`, `filter`, `selected`, `rows`, `loading`, `loadError`, `hasMore`, `projects` (selectable projects for the scope select), `activeWorkspace`; emits `update:scope`, `update:filter`, `update:selected`, `load-more`; named slot `header`; `defineExpose({ scrollToSession(id) })` replacing `scrollSeededTarget`'s DOM query; renders the scope `wa-select` (with `useProjectMark`), the filter `wa-input`, the `SessionListItem` list with `SidebarListSeparator`, loading/error/"Load more", the scroll-to-end load; CSS `.pr-picker*`, `.pr-scope-workspace`, `.pr-empty` move in as `.sp-*`.
  - `ProjectTargetSelect.vue`: props `modelValue`, `projects`, `activeWorkspace`; emits `update:modelValue`; single root element = the `wa-select` (the peer dialog's scoped `.pr-new-session wa-select { flex: 1 }` keeps applying); the new-session `wa-select` (dialog ~1550-1569) with `ProjectMark` and `ProjectSelectOptions` (`show-process-indicator`, `include-worktrees`, workspace priority).
  - Keys `session.picker.*`: move `peer.review.{pinned,active,filterSessions,loadingSessions,sessionsFailed,noMatchingSession,loadMoreSessions,workspaceProjects,pickProject}`; copy `peer.inbox.allProjects` → `session.picker.allProjects` and `peer.review.tryAgain` → `session.picker.tryAgain` (both stay used elsewhere). Same texts, five catalogs.
  - The peer dialog keeps: the `existingPanelRef` wrapper `<div>` (used by `revealActionPanel`), the deferred mount (`existingPickerMounted` → `enabled`), `initializeReplyTarget` (now on `buildRows`), `autoScopeId`, the open-watcher reset, the action row (in the `header` slot), `selectedSession = selectedRowSession(rows, selectedSessionId)`, and its "attach to a project" select (unchanged).

- [ ] **Step 1: Write the failing tests** — `sessionPickerRows.test.js`: `pinned then active then date buckets`, `separator on the first visible row of each section`, `filter uses matchQuery`, `recovery target inserted only when in scope and eligible`, `a selection hidden by the filter has no selected session`. `activeProvider.test.js`: `preferred provider first when available`, `null without an active provider`. `peerPickerExtraction.test.js` (source contract): the dialog uses `<SessionPicker` and `<ProjectTargetSelect`, defines no `buildSessionRows` / `loadScopeSessions`, and `initializeReplyTarget` calls `buildRows(`.
- [ ] **Step 2: Run** `cd frontend && node --test src/utils/sessionPickerRows.test.js src/utils/activeProvider.test.js src/components/peer/peerPickerExtraction.test.js` → FAIL.
- [ ] **Step 3: Implement** the six files, then rewire the peer dialog.
- [ ] **Step 4: Run** `cd frontend && npm test && npm run lint:i18n && node --test src/i18n/index.test.js` → PASS. The existing source-contract tests on the peer dialog (`dialogErrors`, `attachmentRecovery`, `peerMessageContent`, `quote-card`, `glass`) read code that stays in the dialog: they stay green unchanged.
- [ ] **Step 5: Manual check (owner)** — in the running dev frontend (Vite HMR; a server restart is the owner's call), open a pending peer message: picker, scope select, filter, load more, reply-target seeding, new-session select behave as before.
- [ ] **Step 6: Commit point** — `refactor(frontend): extract the session picker from the peer dialog`.

### Task 11: Android share dialog

**Files:**
- Create: `frontend/src/composables/useAndroidShareFlow.js`, `frontend/src/components/app/AndroidShareDialog.vue`
- Modify: `frontend/src/App.vue`, `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json`
- Test: `frontend/src/composables/useAndroidShareFlow.test.js`

**Interfaces:**
- Consumes: Task 7 `formatSharedTextBlock`; Task 8 `useAttachFile`; Task 9 `androidShare.js` and `androidShare` ref; Task 10 `SessionPicker`, `ProjectTargetSelect`, `useSessionPickerRows`, `usePickerScope`, `activeProviderForProject`; `ensureProjectTrust`, `dataStore.createDraftSession`, `dataStore.deleteDraftSession(id, { releaseAttachments: true })`, `dataStore.releaseAttachments(refs)`, `dataStore.appendDraftMessage`, `dataStore.projectsLoaded`, `sessionRouteLocation`.
- Produces:
  - `export function useAndroidShareFlow({ share, ready, client, storage, attachFile, store, ensureTrust, providerFor, navigate })` → `{ open, mode, target, text, textError, phase, error, bindInput(input), confirm(input), cancel(), onHide() }`:
    - `ready` = `computed(() => !connecting && dataStore.projectsLoaded)` (passed by the dialog).
    - `target` = `{ sessionId: null, projectId: null }`; `mode` = `'existing' | 'new'`.
    - `phase` = `'idle' | 'files' | 'attaching'`: `files` from the click to the `change`/`cancel` (spec 6.6 step 2: Cancel enabled); `attaching` for steps 3–6 (Cancel and close disabled).
    - `bindInput(input)` registers the `change`/`cancel` listeners once (call on mount).
    - `confirm(input)` runs synchronously up to `input.click()` (`phase = 'files'` or `'attaching'` for text only, `input.value = ''`, `input.accept = shareAcceptToken(frozenId)`, `input.click()`; the attempt captures `frozenId` **and** the current `text`), then follows spec 6.6 steps 2–6: all or nothing (existing session → `releaseAttachments` with the `{ bucket, id }` refs of the added records, same mapping as `rollbackDelivery`; new draft → `deleteDraftSession(id, { releaseAttachments: true })`; a picked draft is never deleted), the captured text through `appendDraftMessage(targetId, formatSharedTextBlock(capturedText))`, `markShareHandled` then `completeShare`, `navigate`.
    - `open` is a ref the flow sets (not a formula: `localStorage` is not reactive). It becomes true when `ready`, a share is present, and its id is neither handled (`isShareHandled`) nor in a local set of ids closed in this page; a pending handled id → `completeShare` again, no open. The flow watches `ready` itself: `ready` turning false only hides the dialog (`open = false`): no cancel, the share stays pending, and a running attempt goes on with its `phase` unchanged; `ready` coming back reopens it, still in that `phase` (so Attach stays disabled, and Cancel/close stay disabled during `attaching`). Only the end of an attempt (success, failure, cancel) and a user close set `phase = 'idle'`. A success while a newer unhandled share is pending does not close the dialog: it resets `phase`, navigates, and shows the new share with `open` kept true (spec 6.6).
    - `onHide()` → `{ prevent }`, called by the dialog's `@wa-hide` handler (Web Awesome fires `wa-hide` for Escape, the close button **and** a programmatic `open = false`; no `light-dismiss`, so an overlay click only pulses): when `open` is already false, the close is the flow's own → nothing, `{ prevent: false }`; during `attaching` → `{ prevent: true }`; otherwise (a user close during `idle` or `files`) → the same routine as `cancel()` (end the current attempt, `cancelShare`, `open = false`), `{ prevent: false }`.
    - Every attempt has an id; events of an older attempt (a late `change` after Cancel) are ignored.
    - `textError`: a failed `share.text` → its `uiMessage`, shown in the danger callout; Attach stays disabled, Cancel available. `text`, its loaded state and `textError` belong to one share id: a new share id resets them before its own `share.text`.
  - `AndroidShareDialog.vue`: props `share`, `connecting`; `wa-dialog` (`--width: min(640px, calc(100vw - 2rem))`); no `<form>` (Enter in the picker filter must not attach; Attach is a plain `@click`); file list (name or `android.shareDialog.unnamedFile`, size or `android.shareDialog.unknownSize`); text note; `wa-radio-group` (existing / new); `SessionPicker` (the dialog calls `useSessionPickerRows` with `enabled = computed(() => open && mode === 'existing')`; scope default `ALL_PROJECTS_ID`) or `ProjectTargetSelect` (default: the route project when `isSelectableProject`); hidden `<input type="file" multiple>` inside the `wa-dialog`, always rendered (`bindInput` runs on mount); busy line `android.shareDialog.preparing` during `files`; `wa-callout variant="danger"` for `error` / `textError`; footer Cancel + "Attach" (disabled until a target is chosen, the text is loaded and `phase === 'idle'`). `@wa-hide` handler: target guard (`event.target === event.currentTarget`), then `if (flow.onHide().prevent) event.preventDefault()`. `@wa-after-hide` handler (same guard): when `flow.open.value` is still true (a reopen that landed inside Web Awesome's hide animation, where setting `open = true` is a no-op), call `dialogRef.value.show()`.
  - `App.vue`: `<AndroidShareDialog v-if="isAppReady" :share="androidShare" :connecting="isConnecting" />`.
  - Web keys `android.shareDialog.{title,textNote,existingSession,newSession,attach,preparing,unnamedFile,unknownSize,errors.noFiles,errors.attachFailed,errors.noProvider}`; Cancel uses `common.actions.cancel`.

- [ ] **Step 1: Write the failing tests** — `useAndroidShareFlow.test.js` (stubs for every dependency; a fake input whose `click()` records the call; the test dispatches `change`/`cancel`): `opens only when the app is ready`, `pending handled id is completed, not reopened`, `click is synchronous` (call `confirm(input)` **without** `await`, then assert at once that `click` ran once, `value === ''` and `accept === shareAcceptToken(id)`), `existing session attaches every file then completes`, `cancel event ends the attempt and keeps the dialog`, `trust back out drops the files`, `one failed file rolls back the attempt` (the three rollback cases above), `text only skips the input`, `text is appended as a shared text block`, `text load failure shows its message`, `handled id is written before complete`, `new share during attempt` (the attempt completes its frozen id and appends its own captured text; the dialog then shows the new share), `new share while idle` (target kept; Attach disabled until the new text is loaded, then the new text is used), `cancel during the file wait closes and cancels`, `cancel while idle sends share.cancel and closes`, `cancel is ignored while attaching` (`onHide()` returns `{ prevent: true }`), `a late change after cancel is ignored` (both after `cancel()` and after a user `onHide()` during `files`), `success with a newer share keeps the dialog open on it`, `no active provider shows errors.noProvider`, `connecting hides the dialog without cancelling` (it reopens when ready again; during `attaching`, after `ready` false → true, `phase` is still `'attaching'` and a second `confirm` does not click the input), `a close made by the flow is not a cancel` (after a success, and after `ready` turned false, `onHide()` sends no `share.cancel` and does not prevent).
- [ ] **Step 2: Run** `cd frontend && node --test src/composables/useAndroidShareFlow.test.js` → FAIL.
- [ ] **Step 3: Implement** the composable, the dialog, the `App.vue` mount and the keys.
- [ ] **Step 4: Run** `cd frontend && npm test && npm run lint:i18n && node --test src/i18n/index.test.js` → PASS.
- [ ] **Step 5: Commit point** — `feat(frontend): add the Android share dialog`.

### Task 12: Drafts in both pickers and peer delivery to a draft

**Files:**
- Create: `frontend/src/utils/peerDraftLinks.js`
- Modify: `frontend/src/utils/peerReplyTarget.js`, `frontend/src/composables/useSessionPickerRows.js` (default rule), `frontend/src/stores/data.js` (`setDraftPeerMessage` ~2054, `_tryLinkPeerDelivery` ~2072, `hydrateDraftSessions` ~6827/6845, state comment ~895), `frontend/src/utils/ephemeralSessions.js` (`serializeDraftSession` ~19), `frontend/src/components/peer/PeerMessageReviewDialog.vue` (`deliverToSession` ~1074)
- Test: `frontend/src/utils/peerReplyTarget.test.js`, `frontend/src/utils/peerDraftLinks.test.js`, `frontend/src/utils/ephemeralSessions.test.js`, `frontend/src/stores/peerDraftLinks.test.js`, `frontend/src/components/peer/peerPickerExtraction.test.js`

**Interfaces:**
- Produces:
  - `export function isSessionPickerRowEligible(session, archivedProjectIds)` — `isReplyTargetPickerEligible` without the draft exclusion (`isReplyTargetPickerEligible` unchanged). `useSessionPickerRows` defaults to it, so both dialogs list drafts.
  - `export function addPeerMessageLink(ids, messageId)` → new array without duplicates; `export function restorePeerMessageIds(record)` → `record.peerMessageIds` if an array, else `[record.peerMessageId]` when not null, else `[]`.
  - Store: `session.peerMessageIds` and `localState.pendingPeerDeliveries[id]` are arrays; `setDraftPeerMessage` appends via `addPeerMessageLink`; `_tryLinkPeerDelivery` posts `/api/peer-messages/<id>/link-session/` once per id, then deletes the entry; hydrate uses `restorePeerMessageIds`; `serializeDraftSession` writes `peerMessageIds` (no IndexedDB version bump: draft records are schemaless).
  - Peer dialog: `deliverToSession(session)` with `session.draft` → `addPeerAttachments(session.id)`, `markDelivered(null)`, `setDraftPeerMessage(session.id, props.messageId)`, `appendDraftMessage`, `navigateToComposer`; no `ensureProjectTrust`; failures → `rollbackDelivery(session.id, added, { dropDraft: false })`.

- [ ] **Step 1: Write the failing tests** — `peerReplyTarget.test.js`: `picker rows include drafts`, `reply target still excludes drafts` (keep the assertion at ~line 64). `utils/peerDraftLinks.test.js`: `adds without duplicates`, `restores a legacy scalar`, `restores the new list`, `restores nothing`. `ephemeralSessions.test.js`: the writer field list includes `peerMessageIds`. `stores/peerDraftLinks.test.js` (pattern: `stores/sessionRestReconciliation.test.js`, actions called on a plain state object, `apiFetch` stubbed): `two messages on one draft are both linked once the session exists` (two POSTs, one per id), `the link moves with the bound draft`. `peerPickerExtraction.test.js`: the draft branch of `deliverToSession` calls `markDelivered(null)` and `setDraftPeerMessage(` and uses `dropDraft: false`; `useSessionPickerRows.js` imports and defaults to `isSessionPickerRowEligible`.
- [ ] **Step 2: Run** `cd frontend && node --test src/utils/peerReplyTarget.test.js src/utils/peerDraftLinks.test.js src/utils/ephemeralSessions.test.js src/stores/peerDraftLinks.test.js src/components/peer/peerPickerExtraction.test.js` → FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** `cd frontend && npm test` → PASS.
- [ ] **Step 5: Commit point** — `feat(peer): list drafts in the session pickers and deliver to a draft`.

### Task 13: Docs, version, full verification

**Files:**
- Modify: `android/README.md` (new `## Share to TwiCC` after `## Links, files, and audio`; a `Source structure` line for `share/`; a phone smoke-test step; version lines ~199-200, ~222, ~224), `android/app/build.gradle.kts` (`versionCode = 47`, `versionName = "0.5.36"`)

- [ ] **Step 1: Write** the README section (what is shared, instance choice, text threshold, old server / old APK behaviour from spec section 7, limitations from spec section 9) and bump the version in both places.
- [ ] **Step 2: Run** `cd frontend && npm test && npm run lint:i18n && npm run i18n:android:check && npm run lint:i18n:android && node --test src/i18n/index.test.js` → PASS.
- [ ] **Step 3: Run** `cd android && ./build.sh webview 64` (toolchain variables exported) and `/home/twidi/.local/share/twicc-android/build.sh` (Gecko, main checkout only; in a worktree use that checkout's `android/build.sh gecko 64`) → both `BUILD SUCCESSFUL`. Report the Gecko APK as a project-relative Markdown link with the SHA-256 from its `SHA256SUMS` (local build README).
- [ ] **Step 4: Phone check (owner)** — install the Gecko release APK: share 2 photos from Google Photos to an existing session, a link from Firefox to a draft, a > 50 KiB text to a new session; each lands in the composer like Attach.
- [ ] **Step 5: Commit point** — `docs(android): document sharing to TwiCC` (version bump included); remind the owner that only the frontend changed on the server side (no backend restart needed).
