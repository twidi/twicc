# TTS "full download" device option — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One device-local option, "Wait for the whole audio before playing", that makes every speech reading on this device download the whole audio before it plays.

**Architecture:** The web path reuses the existing `buffered` mode (open-time `buffered: true` + `playBuffered`), switched on by a new local setting. The Android native path keeps a native preference, asks the audio read for unpaced delivery (`?buffered=1`, confirmed by the `X-TwiCC-TTS-Unpaced: 1` header), downloads the body into a temporary file, then plays it. The backend gains `AudioStream.unpace()`.

**Tech Stack:** Django 6 ASGI (pytest), Vue 3 + Pinia (`node --test`), Kotlin + Media3 ExoPlayer + OkHttp (JUnit, MockWebServer).

**Spec:** `docs/plans/2026-11-28-tts-full-download-option-design.md` (read it first; this plan does not repeat its reasons).

## Global Constraints

- Work in the main checkout `/home/twidi/dev/twicc-poc`, on the current branch. No branch, no worktree.
- **No commit.** The owner asks for commits. Stage nothing.
- Never run working-tree-wide git commands (`stash`, `restore`, `checkout --`, `reset --hard`, `clean`).
- Python: `cd /home/twidi/dev/twicc-poc && uv run pytest <path>`. Never a bare `pytest`. Python style: `orjson`, never stdlib `json`.
- Frontend tests: `cd /home/twidi/dev/twicc-poc/frontend && node --test <file>` (the full suite: `npm test`).
- Android unit tests (no APK build, no version change needed for tests):
  ```bash
  cd /home/twidi/dev/twicc-poc/android && T=/home/twidi/.local/share/twicc-android && J=$T/jdk/jdk-17.0.21+9 && JAVA_HOME=$J ANDROID_HOME=$T/sdk GRADLE_USER_HOME=$T/gradle ANDROID_USER_HOME=$PWD/.signing PATH=$J/bin:$PATH ./gradlew --no-daemon -PtargetProfile=64 :policy:test :app:testGeckoDebugUnitTest
  ```
- Never `npm install` / `npm ci` / `uv add`. Never touch `node_modules`.
- Every application-owned UI text goes through i18n, in the five catalogs `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json` (flat keys).
- The speech store (`frontend/src/stores/textToSpeech.js`) imports no other store.
- Exact values: setting key `speechFullDownload` (default `false`); query parameter `buffered=1`; response header `X-TwiCC-TTS-Unpaced: 1`; bridge commands `tts.preferences` and `tts.set_preferences`; answer `{ preferences: { fullDownload } }`; capability `nativeTtsPreferences: 1`; SharedPreferences file `tts_platform`, key `full_download`; native error key `android.speech.errors.audioStorage`.
- Heavy shell searches: `ulimit -v 4000000; timeout 60 …`; no regex with large bounded repetitions (`{0,N}`) over big trees.

## Review Focus

- A user turns the option on in the Android app, then opens an **older server instance**: speech must play progressively, never wait the whole audio duration (no header → progressive). Task 5 test `unheaderedResponseStaysProgressive`.
- A **stop during a long full download** (web or Android): the download stops, nothing plays later, the Android temporary file is deleted. Tasks 2 and 5 tests.
- The **pump sleeps in the lookahead wait** when the full-download read arrives: the next part must be requested at once, not after the sleep. Task 1 test `test_unpace_wakes_a_pump_waiting_for_the_lookahead`.
- **Automatic readings back to back** in the Android app with the option on: other media must not resume between two messages (focus kept through the download). Task 5 test `heldFocusIsKeptDuringTheDownload`.
- The **settings section before native negotiation ends** (Android app start): the control must be disabled, never bound to the browser value. Task 4 test.

---

### Task 1: Backend — unpaced reads

**Files:**
- Modify: `src/twicc/tts/streams.py` (`AudioStream.__init__`, `pace`, new `unpace`, `wait_for_lookahead`)
- Modify: `src/twicc/tts/views.py` (`tts_audio`, plain-read branch)
- Test: `tests/test_tts_streams.py`, `tests/test_tts_views.py`

**Interfaces:**
- Produces: `AudioStream.unpace() -> None`; `GET /api/tts/audio/<id>/?buffered=1` and `GET /api/tts/native/<session>/audio/<id>/?buffered=1` answer with `X-TwiCC-TTS-Unpaced: 1`.

- [ ] **Step 1: Write the failing tests** in `tests/test_tts_streams.py` (reuse `fast_pacing`, `_paced_stream`, `_returns_at_once`, `_within`, `PCM_TYPE`):
  - `test_unpace_delivers_everything_received`: paced stream, append 4 s of audio; after `unpace()`, `deliverable() == len(stream.data)` and `stream.paced is False`.
  - `test_pace_after_unpace_does_nothing`: `unpace()` then `pace()` → `stream.paced is False`.
  - `test_unpace_wakes_a_paced_reader`: append enough audio that `stream.deliverable() + 100 < len(stream.data)`; a task in `wait_for_more(stream.deliverable() + 100)` (a received byte held by the pace); `unpace()` → the task returns within 0.02 s (`_returns_at_once`).
  - `test_unpace_wakes_a_pump_waiting_for_the_lookahead`: paced stream with 0.5 s of audio (the existing lookahead test setup); start `wait_for_lookahead()` as a task, sleep 0.01 s, `unpace()` → the task ends within 0.02 s.
  - Keep `test_wait_for_lookahead_sleeps_until_the_audio_ahead_drops_below_the_lookahead` passing unchanged.
- [ ] **Step 2: Write the failing tests** in `tests/test_tts_views.py` (reuse `_open_id`, `_audio_path`, `_body`, the existing paced-stream fixtures of that file):
  - `test_a_buffered_read_gets_the_whole_received_audio_at_once`: a paced live stream with more received audio than the paced limit; `GET _audio_path(id) + "?buffered=1"` → status 200, header `X-TwiCC-TTS-Unpaced == "1"`, the stream object is unpaced, and the body chunks read before the stream ends add up to every received byte (no wait for a pace step).
  - `test_a_plain_read_has_no_unpaced_header`: same without the parameter → no `X-TwiCC-TTS-Unpaced` header, stream still paced.
  - `test_a_native_buffered_read_is_unpaced` in `tests/test_native_tts_transport.py` (model: the native audio test around line 126, with its owner/secret setup) → header present.
- [ ] **Step 3: Run them to see them fail:** `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_streams.py tests/test_tts_views.py tests/test_native_tts_transport.py -k "unpace or buffered_read or unpaced_header" -v` → FAIL.
- [ ] **Step 4: Implement.**
  - `AudioStream.__init__`: `self._unpaced = False`.
  - `pace()`: return without change when `self._unpaced`.
  - `unpace()`: `self._unpaced = True`, `self.paced = False`, then `self._wake()`.
  - `wait_for_lookahead()`: loop: compute `elapsed = self._playback_seconds()`; return if `None`; compute `ahead`; return if `ahead <= LOOKAHEAD_SECONDS`; else wait on the current `self._more` event with `asyncio.timeout(ahead - LOOKAHEAD_SECONDS)` (a `TimeoutError` is normal), then loop. Keep the docstring meaning.
  - `tts_audio`, plain-read branch (`requested is None`): when `request.GET.get("buffered") == "1"`, call `stream.unpace()` before building the response, and set `response["X-TwiCC-TTS-Unpaced"] = "1"`. The range branch is unused (`RANGE_ANSWER == "full"`): leave it.
- [ ] **Step 5: Run the tests:** the Step 3 command, then `uv run pytest tests/test_tts_streams.py tests/test_tts_views.py tests/test_native_tts_transport.py tests/test_tts_service.py` → all PASS.
- [ ] **Step 6: Lint:** `cd /home/twidi/dev/twicc-poc && uvx ruff check src/twicc/tts tests/test_tts_streams.py tests/test_tts_views.py` → no new error.

### Task 2: Web — local setting and buffered playback

**Files:**
- Modify: `frontend/src/utils/speechOutcome.js` (`buffersSending`, `playbackMode`)
- Modify: `frontend/src/stores/textToSpeech.js` (state, actions, `startPlayback`, `playOpened`)
- Modify: `frontend/src/stores/settings.js` (`SETTINGS_SCHEMA`, `SETTINGS_VALIDATORS`, setter, `collectAllSyncedSettings`, a watcher in the store init)
- Test: `frontend/src/utils/speechOutcome.test.js`, `frontend/src/stores/textToSpeech.test.js`, `frontend/src/stores/settingsPersistence.test.js` (existing guard), new `frontend/src/stores/settingsSpeechFullDownload.test.js`

**Interfaces:**
- Produces:
  - `buffersSending(responseFormat, platform, fullDownload = false) -> boolean`
  - `playbackMode(contentType, platform, fullDownload = false) -> 'buffered' | 'pcm-stream' | 'media'`
  - speech store state `fullDownload: false`; action `setFullDownload(value: boolean)`
  - settings store state `speechFullDownload`; action `setSpeechFullDownload(value: boolean)`

- [ ] **Step 1: Write the failing tests.**
  - `speechOutcome.test.js`, `test('full download buffers every format on every platform')`: for `platform` in `['desktop', 'android', 'safari', 'ios']`: `buffersSending('mp3', platform, true)` and `buffersSending('pcm', platform, true)` are `true`; `playbackMode('audio/mpeg', platform, true)` and `playbackMode('audio/pcm;rate=24000;channels=1', platform, true)` are `'buffered'`. Without the third argument, the existing expectations stay (`playbackMode('audio/mpeg', 'desktop') === 'media'`).
  - `textToSpeech.test.js` (follow its existing desktop-Safari / iPhone body tests): with `store.setFullDownload(true)` on a desktop platform, a message read sends `buffered: true` in the open body, and the PCM audio plays through the buffered path (`playBlob`), not the PCM stream player. With `false`, the body has no `buffered` key (existing test unchanged).
  - `textToSpeech.test.js`: a stop during the buffered download (full download on, desktop) aborts the fetch and never calls `playBlob`.
  - `settingsSpeechFullDownload.test.js`, built on the `settingsModule(t)` harness of `settingsTimelineSpeech.test.js` (copy the harness; stub `'./textToSpeech'` with `{ useTextToSpeechStore: () => speech }`, where `speech` records `setFullDownload` calls): after `init()`, `speech` got `false` (immediate watcher); `SYNCED_SETTINGS_KEYS.has('speechFullDownload') === false`; `setSpeechFullDownload('yes')` keeps `false`; `setSpeechFullDownload(true)` → after `nextTick`, `speech` got `true`, `saved().speechFullDownload === true`, and no `sent` entry carries `speechFullDownload`.
  - `settingsTimelineSpeech.test.js`: change its stub to `'./textToSpeech': { useTextToSpeechStore: () => ({ setFullDownload() {} }) }` (the new immediate watcher calls it).
- [ ] **Step 2: Run them to see them fail:** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/speechOutcome.test.js src/stores/textToSpeech.test.js src/stores/settingsSpeechFullDownload.test.js` → FAIL.
- [ ] **Step 3: Implement.**
  - `speechOutcome.js`: with `fullDownload`, `buffersSending` returns `true` and `playbackMode` returns `'buffered'`; otherwise the current table logic.
  - Speech store: `fullDownload: false` in state; `setFullDownload(value)` stores `value === true`. `startPlayback` (web path) reads `store.fullDownload` **once**, passes it to `buffersSending`, and passes the same value to `playOpened` (new field in its options), which gives it to `playbackMode`. A toggle during the open step must not pair a paced stream with the buffered player.
  - Settings store: `speechFullDownload: false` in the local part of `SETTINGS_SCHEMA` (next to `disabledShortcuts`, with a one-line comment "local to this device"); validator `(v) => typeof v === 'boolean'`; setter `setSpeechFullDownload(value)` (validator-guarded, like `setTimelineSpeechFinalOnly`); add the key to `collectAllSyncedSettings()`; in the store init (where `watch(() => store.reduceEffects, …)` lives) add `watch(() => store.speechFullDownload, value => useTextToSpeechStore().setFullDownload(value), { immediate: true })`.
- [ ] **Step 4: Run the tests:** the Step 2 command plus `node --test src/stores/settingsPersistence.test.js src/stores/settingsTimelineSpeech.test.js` → PASS.

### Task 3: Native preference client (page side)

**Files:**
- Modify: `frontend/src/utils/androidAppClient.js` (`TTS_COMMANDS`)
- Modify: `frontend/src/utils/nativeTtsClient.js` (returned client)
- Modify: `frontend/src/stores/textToSpeech.js` (native preference state and actions)
- Test: `frontend/src/utils/androidAppClient.test.js`, `frontend/src/utils/nativeTtsClient.test.js`, `frontend/src/stores/textToSpeech.test.js`

**Interfaces:**
- Consumes: Task 2 speech store.
- Produces:
  - client `supportsPreferences() -> boolean` (`appClient.supports('nativeTtsPreferences')`), `preferences() -> Promise<response>`, `setPreferences({ fullDownload }) -> Promise<response>`; a response is `{ preferences: { fullDownload: boolean } }` or `{ accepted: false, error }`.
  - speech store state `nativePreferences: null | { fullDownload: boolean }`, `nativePreferencesStatus: 'idle' | 'loading' | 'ready' | 'failed' | 'unsupported'`, `nativePreferencesError: null | string`; actions `loadNativePreferences() -> Promise<void>`, `setNativeFullDownload(value: boolean) -> Promise<boolean>` (true when saved).

- [ ] **Step 1: Write the failing tests.**
  - `androidAppClient.test.js`: `tts.preferences` and `tts.set_preferences` requests carry the document token (model: "WebView waits for committed injection then freezes its document token across later state replies", around line 109).
  - `nativeTtsClient.test.js`: `preferences()` sends `tts.preferences` with no args; `setPreferences({ fullDownload: true })` sends `tts.set_preferences` with `{ fullDownload: true }`; a thrown bridge error resolves `{ accepted: false, error }` (existing `command()` behaviour); `supportsPreferences()` mirrors `appClient.supports('nativeTtsPreferences')`.
  - `textToSpeech.test.js`: in native mode with a fake client whose `supportsPreferences()` is `false`, `loadNativePreferences()` sets status `'unsupported'`. With `true` and a `{ preferences: { fullDownload: true } }` answer → status `'ready'`, `nativePreferences.fullDownload === true`. With `{ accepted: false, error: { message: 'x' } }` → status `'failed'`, `nativePreferencesError === 'x'`. `setNativeFullDownload(false)` with a failed answer keeps the previous value and returns `false`.
- [ ] **Step 2: Run them to see them fail:** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/androidAppClient.test.js src/utils/nativeTtsClient.test.js src/stores/textToSpeech.test.js` → FAIL.
- [ ] **Step 3: Implement.** Add both commands to `TTS_COMMANDS` (so `DOCUMENT_COMMANDS` gets them). In `nativeTtsClient`, add the three methods through the existing `command(name, args)`. In the speech store, the actions use `nativeClients.get(this)?.client`; `'loading'` while a read runs; the error text comes from `response.error.message` (already localized by `browserFailure`).
- [ ] **Step 4: Run the tests:** the Step 2 command → PASS.
- [ ] **Step 5: Regenerate the Android bundles** (`generate-android-i18n.mjs` bundles and fingerprints `androidAppClient.js` and `nativeTtsClient.js`; `scripts/generate-android-i18n.test.mjs` checks them under `npm test`): `cd /home/twidi/dev/twicc-poc/frontend && npm run i18n:android:generate && npm run i18n:android:check` → no diff reported by `check`.

### Task 4: Settings UI

**Files:**
- Modify: `frontend/src/components/settings/TextToSpeechSettings.vue`
- Modify: `frontend/src/components/app/SettingsPopover.vue` (`sections`: drop `synced: true` from `tts`)
- Modify: `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json`
- Test: `frontend/src/components/settings/textToSpeechSettings.test.js`, new `frontend/src/utils/ttsFullDownloadState.test.js`
- Create: `frontend/src/utils/ttsFullDownloadState.js`

**Interfaces:**
- Consumes: Tasks 2 and 3 store fields; `currentPlatform()` from `speechOutcome.js`.
- Produces: `fullDownloadControl({ nativeNegotiating, nativeMode, nativePreferencesStatus, nativeFullDownload, webFullDownload, platform }) -> { checked: boolean, disabled: boolean, source: 'native' | 'web' | null, hints: string[] }` where `hints` are i18n keys.

- [ ] **Step 1: Write the failing tests** in `frontend/src/utils/ttsFullDownloadState.test.js`, one per row of the spec's state table:
  - negotiating → `{ checked: false, disabled: true, source: null, hints: [] }`;
  - native + status `'unsupported'` → disabled, unchecked, hints `['settings.textToSpeech.fullDownloadUpdateApp']`;
  - native + `'loading'` (or `'idle'`) → disabled, unchecked, `source: 'native'`, hints `['settings.textToSpeech.fullDownloadApp']`;
  - native + `'ready'` → `checked === nativeFullDownload`, enabled, hints `['settings.textToSpeech.fullDownloadApp']`;
  - native + `'failed'` → enabled, `checked === nativeFullDownload ?? false`, hints `['settings.textToSpeech.fullDownloadApp']`;
  - web + `ios` → `{ checked: true, disabled: true, source: null, hints: ['settings.textToSpeech.fullDownloadIos'] }`;
  - web + `safari` → bound, hints `['settings.textToSpeech.fullDownloadBrowser', 'settings.textToSpeech.fullDownloadSafari']`;
  - web + `desktop` / `android` → bound, hints `['settings.textToSpeech.fullDownloadBrowser']`.
  - Every key returned exists in each of the five catalogs (read them with `readFileSync`, like the existing i18n tests).
- [ ] **Step 2: Write the failing source tests** in `textToSpeechSettings.test.js`: the template has a group with `settings.textToSpeech.fullDownload` right after the `tts-adapt-group` group; the section title `h3` has no `synced-icon`; the labels `settings.textToSpeech.adapt`, `settings.textToSpeech.testText` and `settings.textToSpeech.configs` carry `name="cloud" class="synced-icon"`; the full-download group does not. `SettingsPopover.vue` declares `{ id: 'tts', label: t('settings.sections.textToSpeech') }` without `synced`.
- [ ] **Step 3: Run them to see them fail:** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/ttsFullDownloadState.test.js src/components/settings/textToSpeechSettings.test.js` → FAIL.
- [ ] **Step 4: Implement.**
  - `ttsFullDownloadState.js`: the pure function above.
  - Component: a `setting-group` after the adapt group, with a `wa-switch` (same markup as `SummarySettings.vue`) bound to `fullDownloadControl(...)`. On change: `source === 'native'` → `await store.setNativeFullDownload(checked)`; on `false`, set `event.target.checked` back to the store value by hand (the computed value did not change, so Vue does not re-render it); `source === 'web'` → `settings.setSpeechFullDownload(checked)`. Under it: `<small class="setting-group-hint">` for `fullDownloadHint`, then one per returned hint key. A `wa-callout variant="danger" size="small"` shows `store.nativePreferencesError` when set. `onMounted`: if `store.nativeMode`, call `store.loadNativePreferences()`; also watch `store.nativeMode` becoming `true` while mounted.
  - Mixed section: remove the cloud icon from the `h3`; add `<wa-icon name="cloud" class="synced-icon"></wa-icon>` to the adapt label and the test-text label; add a `<span class="setting-group-label">{{ $t('settings.textToSpeech.configs') }} <wa-icon name="cloud" class="synced-icon"></wa-icon></span>` just above `.tts-configs`, shown when `store.configs.length`.
  - `SettingsPopover.vue`: `{ id: 'tts', label: t('settings.sections.textToSpeech') }`.
  - Catalog keys (EN copy, translate in the four others):
    - `settings.textToSpeech.fullDownload`: "Wait for the whole audio before playing"
    - `settings.textToSpeech.fullDownloadHint`: "Use it if you hear pauses between the parts of a long text. The sound starts once the whole text is generated."
    - `settings.textToSpeech.fullDownloadBrowser`: "Applies to this browser only."
    - `settings.textToSpeech.fullDownloadApp`: "Applies to this app only."
    - `settings.textToSpeech.fullDownloadIos`: "This device always downloads the whole audio before playing."
    - `settings.textToSpeech.fullDownloadSafari`: "Safari always downloads MP3 audio whole."
    - `settings.textToSpeech.fullDownloadUpdateApp`: "Update the Android app to use this option."
    - `settings.textToSpeech.configs`: "Configurations"
- [ ] **Step 5: Run the tests:** Step 3 command, then `cd /home/twidi/dev/twicc-poc/frontend && npm test && npm run lint:i18n` → PASS.

### Task 5: Android — native preference, bridge, unpaced full download

**Files:**
- Create: `android/app/src/main/java/com/twidi/twicc/tts/TtsPreferences.kt`
- Modify: `android/app/src/main/java/com/twidi/twicc/tts/NativeTtsBridge.kt`, `android/app/src/main/java/com/twidi/twicc/AndroidAppBridge.kt` (`TTS_COMMANDS`), `android/app/src/main/java/com/twidi/twicc/BrowserActivity.kt` (bridge construction, `appState()` capability)
- Modify: `android/app/src/main/java/com/twidi/twicc/tts/TtsConnection.kt` (`TtsAudioStream.unpaced`, `openAudio(resource, buffered, isCancelled)`)
- Modify: `android/app/src/main/java/com/twidi/twicc/tts/TtsPlayer.kt` (`TtsAudioDataSource`, `prepare`, `play`, focus), `android/app/src/main/java/com/twidi/twicc/tts/TtsService.kt` (sweep the downloads directory in `onCreate`)
- Modify: `android/i18n/messages.json`, `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json` (key `android.speech.errors.audioStorage`)
- Test: `android/app/src/test/java/com/twidi/twicc/tts/NativeTtsBridgeTest.kt`, `TtsConnectionTest.kt`, new `TtsFullDownloadTest.kt`

**Interfaces:**
- Consumes: Task 1 header and parameter; Task 3 command names and answer shape.
- Produces:
  - `class TtsPreferences(private val preferences: SharedPreferences) { var fullDownload: Boolean }` plus `companion fun of(context: Context) = TtsPreferences(context.getSharedPreferences("tts_platform", Context.MODE_PRIVATE))`.
  - `NativeTtsBridge(enabled, owner, snapshot, documentToken, fullDownload: () -> Boolean = { false }, setFullDownload: (Boolean) -> Unit = {}, dispatch)`: the two new parameters go **before** `dispatch`, so the existing calls that pass `dispatch` as a trailing lambda (`NativeTtsBridgeTest.kt:17,31,139,167,178`, `TtsPlatformBoundaryTest.kt:541`) still compile. `BrowserActivity` passes them by name.
  - `TtsAudioStream.unpaced: Boolean`; `TtsConnection.openAudio(resource: AudioResource, buffered: Boolean = false, isCancelled: () -> Boolean = { false }): TtsAudioStream` (`isCancelled` stays last: `TtsConnectionTest.kt:248,263` pass it as a trailing lambda).
  - `TtsAudioDataSource(connection, resource, opened, cancelled, buffered: Boolean, downloads: java.io.File)` with `internal fun openBody(): Long` (all of `open()` after the position check and `transferInitializing`; JVM tests call it, since a `DataSpec` needs an `android.net.Uri`, unavailable in unit tests).
  - `TtsPlayer(context, renderersFactory, fullDownload: () -> Boolean = { TtsPreferences.of(context).fullDownload })`; `TtsPlayer.downloadsDir(context: Context): File` (companion; `File(context.cacheDir, "speech-downloads")`, the only place that names it) and `TtsPlayer.sweepDownloads(dir: File)` (companion).
  - `internal fun focusAt(fullDownload: Boolean, held: Boolean): FocusMoment` with `enum class FocusMoment { IMMEDIATE, READY }`.

- [ ] **Step 1: Write the failing tests.**
  - `NativeTtsBridgeTest`: `preferencesReadAndWriteTheNativeValue`: `tts.preferences` → `preferences.fullDownload == false`; `tts.set_preferences` with `fullDownload: true` → the setter got `true` and the answer has `preferences.fullDownload == true`; `tts.set_preferences` without a boolean `fullDownload` → `accepted == false`; a wrong document token → `stale_document` (existing rule). No `TtsCommand` is dispatched by these two commands.
  - `NativeTtsBridgeTest`: both names are in `AndroidAppBridge.TTS_COMMANDS`.
  - `TtsConnectionTest`: `bufferedAudioReadAsksForUnpacedDelivery`: `openAudio(resource, buffered = true)` → the recorded request path ends with `/audio/<id>/?buffered=1`; a response with `X-TwiCC-TTS-Unpaced: 1` gives `unpaced == true`; without the header `unpaced == false`; `openAudio(resource)` sends no query; `readEnding` and `release` send no query.
  - `TtsFullDownloadTest` (JUnit, `MockWebServer` + TLS like `TtsConnectionTest`, a `TemporaryFolder` as `downloads`; it drives `openBody()`, `read()` and `close()`, never `open(DataSpec)`):
    - `headeredResponseIsDownloadedWholeBeforeOpenReturns`: the server sends the header and a throttled body (`throttleBody`); `openBody()` returns the total length; `read()` then returns all bytes in order and `C.RESULT_END_OF_INPUT` at the end; `close()` deletes the file in `downloads`.
    - `unheaderedResponseStaysProgressive`: no header → `openBody()` returns `C.LENGTH_UNSET`, creates no file, and `read()` returns the network bytes.
    - `cancelledDownloadStopsAndLeavesNoFile`: during the throttled body, set `cancelled` and call `connection.cancelAudio(resource)` → `openBody()` throws an `IOException` that is not a `TtsUiException` with key `android.speech.errors.audioStorage`; `downloads` is empty.
    - `storageFailureIsALocalError`: `downloads` is a regular file (so `File.createTempFile` always fails, even as root) → `openBody()` throws `TtsUiException` whose `uiMessage["key"] == "android.speech.errors.audioStorage"`.
    - `sweepRemovesLeftoverDownloads`: files in a directory are deleted by `TtsPlayer.sweepDownloads(dir)`.
    - `heldFocusIsKeptDuringTheDownload` / `focusWaitsForReadyWhenNoneIsHeld`: `focusAt(false, any) == IMMEDIATE`; `focusAt(true, true) == IMMEDIATE`; `focusAt(true, false) == READY`.
- [ ] **Step 2: Run them to see them fail** with the Global Constraints Gradle command → FAIL (compilation errors count).
- [ ] **Step 3: Implement.**
  - `TtsPreferences`: `fullDownload` getter/setter on key `full_download` (`apply()` on write).
  - `NativeTtsBridge.receive`: handle `tts.preferences` / `tts.set_preferences` after the token check and before the `when` that builds a `TtsCommand`; answer `JSONObject().put("preferences", JSONObject().put("fullDownload", value))`. A missing or non-boolean `fullDownload` goes to the existing `invalid_request` catch.
  - `AndroidAppBridge.TTS_COMMANDS`: add both names.
  - `BrowserActivity`: `NativeTtsBridge(enabled, ::nativeTtsDocumentOwner, ::nativeTtsSnapshot, documentToken, fullDownload = { TtsPreferences.of(this).fullDownload }, setFullDownload = { TtsPreferences.of(this).fullDownload = it }, dispatch = ::dispatchNativeTts)` (`dispatch` named: position 5 is now `fullDownload`); in `appState()` capabilities, `if (browser?.nativeTtsSupported == true) put("nativeTtsPreferences", 1)`.
  - `TtsConnection`: `resourceRequest` gets a `buffered: Boolean = false` parameter that adds the query parameter `buffered=1`; only `openAudio` passes it; `TtsAudioStream` gets `val unpaced = response.header("X-TwiCC-TTS-Unpaced") == "1"`.
  - `TtsAudioDataSource.open(dataSpec)`: position check, `transferInitializing(dataSpec)`, then `openBody()`, then `transferStarted(dataSpec)` (both paths; `openBody()` never calls it, it has no `DataSpec`). `openBody()`: `connection.openAudio(resource, buffered) { cancelled.get() }`; when `buffered && stream.unpaced`: copy `stream.input` into `File.createTempFile("speech", ".audio", downloads)` in 64 KiB reads, checking `cancelled` between reads; close the network stream; open the file for reading; return the file length (progressive path: the Content-Type check and headers as today, then `C.LENGTH_UNSET`). Only `IOException`s from the file side (create, write, open) become `TtsUiException("Could not store the speech audio on this device", ttsUiMessage("android.speech.errors.audioStorage"))`; an exception from `stream.input` stays as is. The file is deleted in `close()` and on any failure. `read()` reads from the file when it is open (`C.RESULT_END_OF_INPUT` at its end, `bytesTransferred` per read), else from the network stream (today's path). `close()` keeps `transferEnded()`.
  - `TtsPlayer`: `downloads = downloadsDir(context).apply { mkdirs() }`; `prepare` reads `fullDownload()` once per reading and stores it in `Reading` (`fullDownload`, `playOnReady`). `play()`: if `focusAt(reading.fullDownload, focus != null) == READY` and `player.playbackState != STATE_READY` → `reading.playOnReady = true`, no `holdFocus()` yet; otherwise today's code (`holdFocus()` already cancels a pending `releaseFocus`). In the listener's `STATE_READY` branch: if `playOnReady`, clear it, then `holdFocus()` → `player.play()`, else `settle(reading, drained = false, refused = true)`. With the option on, focus waits for READY even when the server answers progressively (old server): READY then comes after the first bytes, which is harmless (the spec states this).
  - `TtsService.onCreate`: `TtsPlayer.sweepDownloads(TtsPlayer.downloadsDir(this))`.
  - i18n: add `"android.speech.errors.audioStorage": {}` under `messages`, and `"Could not store the speech audio on this device": "android.speech.errors.audioStorage"` in the existing `nativeSources` entry for `android/app/src/main/java/com/twidi/twicc/tts/TtsPlayer.kt` in `android/i18n/messages.json`; add the key to the five catalogs (EN: "Could not store the speech audio on this device").
  - Regenerate: `cd /home/twidi/dev/twicc-poc/frontend && npm run i18n:android:generate && npm run i18n:android:check && npm run lint:i18n:android`.
- [ ] **Step 4: Run the tests** with the Gradle command → PASS (policy tests, all app unit tests).

### Task 6: Docs

**Files:**
- Modify: `frontend/public/help/text-to-speech.md` and `frontend/public/help/{de,es,fr,pt-BR}/text-to-speech.md`
- Modify: `android/README.md`

- [ ] **Step 1:** In "Long messages", add one paragraph: the option **Wait for the whole audio before playing** (Settings → Text-to-speech) downloads the whole audio first, on this browser or in this app; no pause for late audio, the sound starts after the whole text is generated, a stop no longer saves the rest; it does not remove seams inside the audio. In "Known limits", next to the iPhone/Safari line, say that the option applies the same behaviour everywhere. Same content in the four translations.
- [ ] **Step 2:** `android/README.md`, in the speech part: the app keeps the option as a native preference (`tts_platform` / `full_download`), shared by both engines and all instances; it needs a server that sends `X-TwiCC-TTS-Unpaced` (older servers: progressive playback).
- [ ] **Step 3:** Check: `cd /home/twidi/dev/twicc-poc/frontend && npm test` → PASS (help pages have catalog tests).

## Owner steps (not run by the agent)

- Restart the dev backend after Task 1 (`uv run ./devctl.py restart back`).
- An APK release needs a `versionName` / `versionCode` bump in `android/app/build.gradle.kts` and `android/README.md`, then the build wrapper (`/home/twidi/.local/share/twicc-android/build.sh`) — on the owner's request.
- Commits, on the owner's word.
