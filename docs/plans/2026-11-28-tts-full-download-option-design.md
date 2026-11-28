# TTS "full download" device option — design

## Intent

A long text is read in parts. On some devices, the user hears a pause between two parts.
The user wants one switch for this: the device downloads the whole audio, then plays it.
The sound starts later, but no part waits for its bytes.

The option belongs to the **device**, not to the TwiCC instance:

- In a browser, it applies to this browser only (local, not synced).
- In the Android app with native speech, it applies to the app (native preference, both browser
  engines, every saved instance).

## What the option removes, and what it does not

- **Removes:** a pause because the next bytes are late (a part generated slower than the audio
  ahead, pacing, network). With the whole audio in hand, the player never waits for data.
- **Does not remove:** a seam inside the audio itself (silence a model puts at the edges of a part,
  MP3 encoder delay or padding; `Mp3HeadFilter` drops each later part's info frame). The help page
  already says "The seams between parts can be audible".
- **Cause check:** a second reading of the same text comes from the cache (`stream_from_bytes`):
  the backend sends it whole, unpaced, at once. If the pauses stay on that second reading, they are
  seams, and this option does not remove them. Conditions: the first reading ends normally (only
  complete readings are cached), the replay comes within 10 minutes (`audio_cache.py` expiry), with
  the same config, and not from the config test (it never uses the cache). The backend log line
  shows `outcome=cached` for the replay.

## Behaviour today

- **Web.** `frontend/src/utils/speechOutcome.js` holds `BUFFERED_FORMATS = { ios: ['pcm', 'mp3'], safari: ['mp3'] }`.
  For a buffered format, `startPlayback` (`frontend/src/stores/textToSpeech.js`) sends
  `buffered: true` in the open step and plays in the `buffered` mode (`playBuffered`: a full
  `fetch`, then a blob; PCM becomes a WAV). Every web reading goes through `startPlayback`: manual,
  summary, selection, timeline (`frontend/src/stores/timelineSpeech.js`) and the config test.
- **Backend.** `buffered: true` makes the stream unpaced (`src/twicc/tts/service.py`, `paced = not buffered`).
  `paced` is read only through `AudioStream._playback_seconds`, which feeds `deliverable`,
  `wait_for_more` and `wait_for_lookahead` (`src/twicc/tts/streams.py`). Unpaced: every received
  byte is deliverable, and the pump asks for the next part without the lookahead wait.
- **Android app.** The native service plays with ExoPlayer, progressively
  (`android/app/src/main/java/com/twidi/twicc/tts/TtsPlayer.kt`, `TtsAudioDataSource`).
  Manual readings come from the page (`speech` dict); automatic readings are built by the backend
  (`src/twicc/tts/native_timeline.py`). No native path asks for unpaced audio today.

## Goals

- One boolean option, default **off**, in Settings → Text-to-speech.
- On: every reading on this device (manual, summary, selection, automatic timeline, config test)
  downloads the whole audio before it plays, for MP3 and PCM.
- Off: today's behaviour, unchanged, including the forced Safari and iOS cases.

## Non-goals

- No per-format or per-config option.
- No change to the chunking, the lookahead or the pacing values.
- No change to the forced `BUFFERED_FORMATS` table.
- No sync through the backend.

## Approaches

| Approach | What it does | Verdict |
|---|---|---|
| **A. Full download, then play** | Reuses the `buffered` mode. No wait for data during playback. | **Picked** by the owner. |
| B. Unpaced sending, streaming playback | The backend stops pacing; the player keeps streaming. | Rejected: the next part is already requested as soon as the previous one has arrived, so a slow part still leaves a gap. |

How the Android path gets unpaced audio:

| Way | Cost | Verdict |
|---|---|---|
| Open-time `buffered: true` | Manual readings could already send it in `speech` (the native protocol does not filter its keys, `native_protocol.py`; `_prepare` passes it to `open_speech`). Automatic readings need a new session field, sent at open/resume and on change. | Rejected: protocol work for automatic readings only. |
| **Read-time switch**: the audio GET asks for unpaced delivery | One query parameter, one `AudioStream` method, one response header. | **Picked**. The reader decides how it reads. |

The read-time switch is equivalent to the open-time flag. Pacing acts only on reads and on the wait
before a next part. Both pumps call `pace()` right after `set_headers()`, with no `await` between
(`openrouter.py`, `script.py`): the open step returns after `pace()`, so a read always comes after
it. A cached stream is never paced: the switch changes nothing there.

## Design

### Backend

- The audio read `tts_audio` (`src/twicc/tts/views.py`, also behind `native_audio`) accepts the
  query parameter `buffered=1`. It then calls `AudioStream.unpace()`, and its response carries the
  header `X-TwiCC-TTS-Unpaced: 1`.
- `AudioStream.unpace()`:
  - sets `paced = False` for good; a later `pace()` does nothing;
  - wakes the readers that wait for a paced step (`wait_for_more`);
  - wakes a pump that waits in `wait_for_lookahead`. Today this wait is a plain
    `asyncio.sleep`: it must become interruptible.
- The web path keeps the open-time `buffered: true`. It does not use the read-time switch.

### Web (every browser, and the Android app without native speech)

- `frontend/src/stores/settings.js`: a new **local** setting `speechFullDownload` (default `false`,
  boolean validator, setter). It is written by `collectAllSyncedSettings()` (the localStorage
  writer; `settingsPersistence.test.js` requires every schema key there). It is **not** in
  `SYNCED_SETTINGS_KEYS`.
- The speech store imports no store (`settings.js`: "One-way"). The settings store pushes the value
  into the speech store with a watcher (`immediate: true`).
- `speechOutcome.js`: `buffersSending(format, platform, fullDownload)` and
  `playbackMode(contentType, platform, fullDownload)`. With `fullDownload`, both give the buffered
  answer for every format. Without it, the current tables decide.
- `startPlayback` (web path) passes the speech store's value to both functions.

### Android app (native speech)

- **Native preference.** A `TtsPreferences` helper reads and writes `full_download` in the existing
  `tts_platform` SharedPreferences file (`TtsNotification.kt` uses it). `TtsService` runs in the
  activity's process (no `android:process`): both see the same value.
- **Bridge.** Two new TTS commands: `tts.preferences` (read) and `tts.set_preferences` (write
  `fullDownload`). Both answer `{ preferences: { fullDownload } }`, or the usual
  `{ accepted: false, error }`. They go through `NativeTtsBridge` (document token checks; a new
  constructor lambda gives it the preference helper) and are listed in both command sets:
  `AndroidAppBridge.TTS_COMMANDS` (Kotlin) and `TTS_COMMANDS` / `DOCUMENT_COMMANDS` in
  `frontend/src/utils/androidAppClient.js` (the page attaches the document token only to those).
  `nativeTtsClient.js` exposes `preferences()` and `setPreferences(values)`.
- **Capability.** `appState()` (`BrowserActivity.kt`) adds `capabilities.nativeTtsPreferences: 1`
  when native speech is supported. An older APK lacks it.
- **Player**, preference on, for each reading (`TtsPlayer.prepare` reads it):
  - the audio GET carries `?buffered=1` (GET only; the ending and DELETE requests stay as they are);
  - `TtsAudioStream` exposes a new field, `unpaced`, set in `TtsConnection.openAudio` from the
    response header `X-TwiCC-TTS-Unpaced: 1`;
  - if `unpaced`, `TtsAudioDataSource.open` downloads the whole body into a temporary file, then
    serves the reads from that file with a known length, and deletes it on close. The file lives
    in a dedicated subdirectory of the app cache directory, injected through `TtsPlayer` (the data
    source has no `Context`). Each download creates that subdirectory again first: Android can
    clear the cache at any time. The service sweeps that subdirectory when it starts (files left by
    a process death), on its worker thread: no disk I/O runs on the main looper. The sweep keeps the
    files of the current process (their name prefix), so it never removes a download that runs.
    The download stops on cancellation (`cancelAudio` cancels the call; the
    `cancelled` flag is checked between reads). A local write failure (full disk) is a
    `TtsUiException` with a new key, selected in `android/i18n/messages.json`; it must not read as
    "Could not reach TwiCC";
  - if not `unpaced` (a server that predates this change), the read stays progressive, as today: a
    paced body read whole would delay the sound by the whole audio duration. The focus rule below
    still applies; READY then comes after the first bytes, so the delay is negligible;
  - player start during a full download: `play()` starts the player only when it is ready (the
    download is complete). If the player is already ready, `play()` starts it at once. Media3 fails
    a reading that stays buffering with `playWhenReady` set for 10 minutes (`StuckPlayerException`),
    so `playWhenReady` is never set during the download;
  - audio focus during a full download: a focus already held (the `FOCUS_RELEASE_DELAY_MS` window
    after the previous reading) is kept through the download (`play()` cancels its delayed
    release), so other media does not resume between two messages. If no focus is held, it is
    taken when the player is ready, not at `play()`: other media keeps playing during the silent
    download.
- Preference off: today's progressive read, focus at `play()`.
- Errors keep today's mapping: an exception in `open()` reaches `onPlayerError`, then `settle`,
  then `speechEndResult`.

### Settings UI

- Place: `frontend/src/components/settings/TextToSpeechSettings.vue`, a new group just after
  "Adapt the text for speech".
- Label (EN): **"Wait for the whole audio before playing"**. Hint (EN): "Use it if you hear pauses
  between the parts of a long text. The sound starts once the whole text is generated."
  A scope line: "Applies to this browser only." or "Applies to this app only."
- New keys in every catalog of `frontend/src/i18n/locales/` (`en`, `de`, `es`, `fr`, `pt-BR` `.json`).
- Android i18n regeneration (`cd frontend && npm run i18n:android:generate`, then `check` and
  `lint:i18n:android`; commit `sources.sha256`) is needed for two reasons: `androidAppClient.js` and
  `nativeTtsClient.js` are bundled into `android/app/src/androidTest/generated/`, and the new native
  error key is selected in `android/i18n/messages.json`. Web-only keys alone would not need it.
- Mixed section: the section is no longer fully synced. It follows the General section: no
  `synced` flag on the `tts` entry (`SettingsPopover.vue`), no cloud icon on the section title, a
  cloud icon on each synced group label (adapt, test text, and a label above the config list),
  none on the new option.
- States, keyed on the speech store:

| Speech store state | Control | Hint |
|---|---|---|
| `nativeNegotiating` | disabled, unchecked | none |
| `nativeMode`, capability `nativeTtsPreferences` | bound to the native preference | "this app" |
| `nativeMode`, no capability (old APK) | disabled, unchecked | update the Android app (new key) |
| web path, iOS / iPadOS | checked, disabled | this device always downloads the whole audio |
| web path, desktop Safari | bound to `speechFullDownload` | "this browser"; MP3 is always downloaded whole here |
| web path, other | bound to `speechFullDownload` | "this browser" |

- In native mode, the value is read with `tts.preferences` when the section opens. The control stays
  disabled until the answer arrives. A failed read or write shows a `wa-callout variant="danger"` in
  the group; a failed write puts the control back.
- The "web path, other" row also covers the Android app without native speech: its localStorage
  belongs to the embedded browser, so "Applies to this browser only" stays correct. No third wording.

### Docs

- `frontend/public/help/text-to-speech.md` and its 4 translations: "Long messages" names the option
  and its trade-off; "Known limits" mentions it next to the forced iOS and Safari case.
- `android/README.md`: the native preference and its server requirement.

## Trade-offs (accepted)

- The first sound comes after the last part is generated.
- No lookahead: a stop after the sound starts saves nothing; the whole text is generated and paid.
- A failure in a later part plays nothing (as `playBuffered` does today on iOS and Safari), where
  the streaming players play the audio received before the failure.
- Web: the audio is held in memory (a blob). Android: in a temporary file.
- New APK with the option on, old server: no effect (progressive read). The preference belongs to
  the installation: an older instance shows no control and ignores it.

## Compatibility

| APK | Server | Result |
|---|---|---|
| old | new | No capability: the option is disabled with the update hint. Speech unchanged. |
| new | old | The old server ignores `buffered=1` and sends no header: progressive read. |
| new | new | The option works. |

## Left to the plan

- The interruptible `wait_for_lookahead` wait and the `unpace()` wake-ups.
- The control type (`wa-switch` or `wa-checkbox`), after the section's existing controls.
- The label key above the config list.
- Tests: `speechOutcome`, the speech store bodies and modes, settings persistence, the settings
  component states, the backend read switch and header, the Kotlin bridge commands, the GET URL,
  the data source (header present / absent, cancellation, file deletion), the deferred focus.
  `TtsPlatformBoundaryTest.kt` clears `tts_platform`: tests must not rely on its content.
