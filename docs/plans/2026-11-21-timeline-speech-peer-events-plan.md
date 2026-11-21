# Peer Events in Timeline Speech Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Timeline speech (web reader and native reader) reads nine peer-messaging row cases with fixed, translated sentences, announces rows without a session with "Peer messaging.", reads received messages of hidden or muted sessions, and keeps pending peer rows and manual compactions across a non-fresh native recovery.

**Architecture:** One pure description of "which peer row is read, with which template key and which slots, and which announcement parts" exists twice: `src/twicc/tts/peer_speech.py` (native reader) and `frontend/src/utils/timeline/peerSpeech.js` (web reader). A cross-language parity test runs both on one case table. The facts that need current state (the peer's current local name, a settled "needs you" row, the request a withdrawal closes, a hidden session) come from one backend function, `peer_speech_facts`, that the native reader calls directly and the web reader calls through `GET /api/tts/peer-speech/`. The speech-only source of §7 is a speech-only mode of each reader's existing feed read (`include_hidden_received`), so it has the same range, resets and catch-up point by construction.

**Tech Stack:** Django 6 (SQLite), pytest + pytest-asyncio, Vue 3 + Pinia, vue-i18n flat-key catalogs, frontend tests with `node --test` (`node:test` + `node:assert/strict`), Kotlin (JUnit 4) for the Android policy module and the app unit tests.

**Spec:** `docs/plans/2026-11-20-timeline-speech-peer-events-spec.md` (binding). Context: `docs/plans/2026-11-20-timeline-peer-events-spec.md` and its plan `docs/plans/2026-11-20-timeline-peer-events-plan.md`. Read the spec first: this plan argues from it.

## Global Constraints

- Read rows (spec §4): `peer_message.received` (always), `peer_request.received` (always), `peer_request.verified` (always), `peer.accepted` (authored by the peer: `actor = external`, `via = peer`), `peer_message.resolved` (always), `peer.broken` (reason `remote_credential_rejected`, any author), `peer_message.failed` (`actor != user`), `peer_message.sent` (`actor = agent`, or `actor = external` with `via = mcp_external`), `peer_request.cancelled` (`via = peer`, reason `withdrawn`, only when its `peer_request.received` row was read). No other peer row is read.
- A "needs you" row (`peer_request.received`, `peer_request.verified`, `peer_message.received`) settled when its sentence is built is dropped.
- Peer rows are read in both modes (all messages, final messages only). Summaries never apply to them.
- `{peer}` is the peer's current local name (`Peer.name`), read when the sentence is built. Never the claimed name (`remote_display_name`), never a stored label. No local name: the "a peer" variant.
- `{title}` is read only when it is our title: the outbound title of `sent`, `failed`, `resolved`, or `reply_to_title` of a received reply. A received row's own `title` is never read.
- Every read string (`{peer}`, `{title}`) is bounded at **80** code points with the display rule (`truncateText`, `TITLE_MAX = 80` in `frontend/src/utils/timeline/eventTime.js`).
- Introduction: **"Peer messaging."** (fr **"Messagerie entre pairs."**). The context is the pair (spoken project, session or introduction). A change of either part is a context change. The long silence that resets the context today (web `CONTEXT_SILENCE_MS = 3 * 60 * 1000`, native `silence_reset`) also resets it.
- Rows without a project are read in every scope. Both readers stop skipping them.
- English fallback on the native reader for every missing template: the activation holds no `peer_texts`, or lacks a key.
- The browser sends `peer_texts` only through `tts.listen`. The app sends `peer_texts` and `pending_event_ids` only when it has some.
- All UI text through i18n in the 5 catalogs `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`, following `docs/i18n-glossary.md` and the register: fr "vous", es "tú", de "du", pt-BR "você". Keep related keys together, in the same order in every catalog.
- `orjson`, never stdlib `json`. `NamedTuple` for immutable data. Write `TimelineEvent` rows only through `record_event` / `record_event_sync`.
- Python: `cd /home/twidi/dev/twicc-poc && uv run pytest <files> -q`. Lint: `cd /home/twidi/dev/twicc-poc && uvx ruff check <files>`. Frontend: `cd /home/twidi/dev/twicc-poc/frontend && node --test <files>`, then `npm test`. Never Vitest.
- Backend tests that call an async recording path run it through `tests/db_write_helpers.run_with_direct_writes(lambda: …)` (the peer suites already wrap their calls with `_run`).
- Never run `migrate`, `devctl.py`, `npm install`/`npm ci`, `uv add`. No migration is needed (payload keys only). Never an APK release build.
- Every `SKILL.md` change bumps `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json`: `0.119.1` → `0.119.2`.
- Do not write the CHANGELOG (explicit request only).
- Git: one commit per task. Stage each file by explicit path. Never `git add -A`, `git add .`, `git stash`, `git checkout -- <path>`, `git restore`, `git reset --hard`, `git clean`. The checkout holds unrelated uncommitted user changes (`README.md`, `src/twicc/cli/run.py`, untracked plans, `src/twicc/runtime_diagnostics.py`, `tests/test_runtime_diagnostics.py`): never stage them.
- Commit trailer, last line of every message: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A name or a title that looks like a template or holds catalog syntax** (`{title}` in a peer name, `@`, `|`, `{`, an emoji at the cut point, a 255-character local name): the reader speaks the text literally, fills each slot once, and cuts at 80 code points without a lone surrogate. Task 2 tests `test_fill_is_single_pass_and_blanks_unknown_slots` and parity cases `name-with-template`, `long-name`, `emoji-at-cut`.
2. **An older or malformed payload** (no `reply_to_ours`, `data` not an object, a non-string `title`, an unknown `status`, a `direction` other than `out` on a sent row): no exception; the older-row sentence, the untitled sentence, or no reading. Task 2 parity cases `malformed-*`, `resolved-unknown-status`, `sent-not-out`.
3. **The peer deleted, or its local name cleared, between the row write and the sentence**: the "a peer" variant, never the stored label. Task 3 test `test_a_deleted_peer_gives_no_name_and_settles_its_requests`, Task 6 test `test_the_current_local_name_is_read_when_the_sentence_is_built`.
4. **A project row in a worktree project**: the announcement names the main project, then the introduction, in both readers. Task 6 test `test_a_worktree_peer_row_announces_the_main_project`, Task 8 test `a peer row in a worktree announces the main project, then the introduction`.
5. **A restored pending row that the re-read range also delivers, or that the listener already read**: read once, or not again. Task 5 tests `test_a_restored_row_also_in_the_range_is_read_once` and `test_a_restored_row_already_read_is_not_restored`.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/twicc/core/timeline.py` | `PeerData.reconnect`, `PeerMessageData.reply_to_ours` / `reply_to_title`, `SCHEMA_VERSION = 8` |
| `src/twicc/core/services/timeline_peers.py` | write the new payload keys |
| `src/twicc/core/services/peer_messages.py` | reply marker and our title at receive time |
| `src/twicc/core/services/peer_mutation.py` | reconnection flag on every `peer.accepted` |
| `src/twicc/core/services/timeline_peer_redaction.py` | doc: the replied-to title is ours and stays |
| `src/twicc/agent/plugin/twicc/skills/twicc-timeline/SKILL.md`, `SKILLS-AND-CLI.md`, `src/twicc/mcp/descriptions.py`, `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json` | CLI/MCP documentation, plugin version |
| `src/twicc/tts/peer_speech.py` (new) | pure description, Python side: read rule, sentence key and slots, fill, truncation, announcement parts, English fallback texts |
| `frontend/src/utils/timeline/peerSpeech.js` (new) | pure description, JS side (same functions, no fill) |
| `src/twicc/tts/peer_speech_facts.py` (new) | current-state facts of peer rows, request parser |
| `src/twicc/tts/views.py`, `src/twicc/urls.py` | `GET /api/tts/peer-speech/` |
| `src/twicc/core/services/timeline_feed.py` | speech-only mode `include_hidden_received` |
| `src/twicc/tts/native_protocol.py` | listen fields `peer_texts`, `pending_event_ids` |
| `src/twicc/tts/native_timeline.py` | restore pending fixed-text rows; read peer rows |
| `android/policy/src/main/kotlin/com/twidi/twicc/tts/TtsProtocol.kt`, `TtsState.kt` | keep and replay `peerTexts`, `pendingEventIds` |
| `android/app/src/main/java/com/twidi/twicc/tts/NativeTtsBridge.kt` | read `peerTexts` from the page |
| `frontend/src/stores/timelineSpeech.js` | web reader reads peer rows; native coordinator sends `peerTexts` |
| `frontend/src/i18n/locales/*.json` | 41 speech keys, 4 backend error keys (Task 3: `backend.tts.eventIdsRange`, `backend.tts.eventIdsLimit`; Task 4: `backend.timeline.include_hidden_received`, `backend.timeline.include_hidden_received_muted`) |
| `frontend/public/help/{,fr/,de/,es/,pt-BR/}timeline-speech.md` | help paragraph |
| Tests | `tests/test_timeline_peer_message_events.py`, `tests/test_timeline_peer_relation.py`, `tests/test_timeline_peers.py`, `tests/test_timeline_peer_redaction.py`, `tests/test_timeline_question_answers.py`, `tests/test_tts_peer_speech.py` (new), `tests/test_timeline_peer_speech_sync.py` (new), `frontend/src/utils/timeline/peerSpeech.test.js` (new), `tests/test_tts_peer_speech_facts.py` (new), `tests/test_timeline_hidden_sessions.py`, `tests/test_native_tts_protocol.py`, `tests/test_native_tts_timeline.py`, `TtsRecoveryTest.kt`, `NativeTtsBridgeTest.kt`, `frontend/src/stores/timelineSpeech.test.js`, `frontend/src/stores/nativeTts.integration.test.js` |

### Decisions this plan locks

- **One speech-only mode, not a second fetch.** Spec §7 requires a source that only speech uses, with the same range, the same resets, one catch-up point and one reading per row. A query flag on the reader's own feed read gives all four by construction. The display feed never sends the flag, so it keeps its exclusion.
- **A request row is current** when its peer is still in the pending state of that request and no newer `peer_request.received` row of the same peer exists. First pairing: `state = pending_received`. Reconnection: `state in (broken, revoked)` and `reconnect_direction = received`.
- **"Its request was read"** means the request row id is in the reader's consumed set (web `activation.consumed`; native `self.consumed`, seeded from `excluded_event_ids`, so it survives a recovery). A settled row that is dropped is never added to the consumed set. A skipped reading counts as read.
- **Accepted divergence after a fresh recovery:** a fresh recovery (outage of 2 minutes or more) makes the native reader forget which requests were heard: `command()` pops `excluded_event_ids` (`native_timeline.py:175`) and `TtsState.recoverTimeline(fresh = true)` clears `consumedEvents`. The web reader keeps its consumed set (`timelineSpeech.js:657`). A withdrawal right after a long outage may therefore be read on the web and not on Android. Accepted: rare path.
- **Settled drop is permanent:** the native reader also drops settled rows during `refresh()` (it must build the candidate text). The web reader drops them only when it builds the sentence.
- **Template keys on the wire** are the catalog keys without the `session.timelineSpeech.peer.` prefix. The backend validates the shape of `peer_texts` and ignores unknown keys (forward and backward compatibility of templates the app stored).
- **`peer.accepted` and every `peer_message.*` row** store the new keys with defaults, like the existing optional keys (`status`, `redelivery`, `old_project_id`). `peer.revoked` and `peer.broken` store `reconnect: false`.
- **"External client"** uses the existing wording family of `session.timeline.author.external` ("client MCP externe"…) without "MCP". No glossary row: it is not a recurring term outside these 4 keys.

---

### Task 1: Reply marker, replied-to title and reconnection flag

**Files:**
- Modify: `src/twicc/core/timeline.py:14` (`SCHEMA_VERSION`), `:171-195` (`PeerData`, `PeerMessageData`)
- Modify: `src/twicc/core/services/timeline_peers.py` (`record_peer_event`, `record_peer_message_event`)
- Modify: `src/twicc/core/services/peer_messages.py:952-1045` (`receive_peer_message`)
- Modify: `src/twicc/core/services/peer_mutation.py:303-427` (`accept_peer`, `_record_accepted_by_peer`), `:430-512` (`submit_verification_code`), `:1064-1119` (`apply_handshake_accept`)
- Modify: `src/twicc/core/services/timeline_peer_redaction.py` (module doc only)
- Modify: `src/twicc/agent/plugin/twicc/skills/twicc-timeline/SKILL.md:73`, `SKILLS-AND-CLI.md:280`, `src/twicc/mcp/descriptions.py:31`, `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json`
- Test: `tests/test_timeline_peer_message_events.py`, `tests/test_timeline_peer_relation.py`, `tests/test_timeline_peers.py`, `tests/test_timeline_peer_redaction.py`, `tests/test_timeline_question_answers.py:406`

**Interfaces:**
- Produces:
  - `PeerData.reconnect: bool = False` (meaningful on `peer.accepted`: the acceptance ends a reconnection).
  - `PeerMessageData.reply_to_ours: bool = False`, `PeerMessageData.reply_to_title: str = ""` (meaningful on `peer_message.received`: it answers one of our outbound messages; that message's title).
  - `SCHEMA_VERSION = 8`.
  - `record_peer_event(kind, peer, *, label, reason="", origin=None, reconnect=False)`: writes `data["reconnect"]`.
  - `record_peer_message_event(..., reply_to_ours: bool = False, reply_to_title: str = "")`: writes both keys.
  - `peer_mutation._record_accepted_by_peer(peer, *, reconnect: bool) -> None`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_timeline_peer_message_events.py`:

```python
def test_a_reply_to_our_message_records_the_marker_and_our_title(client):
    peer = _active_peer()
    sent = _out_message(peer, title="Question")
    assert _post(client, "/peer/messages/", _wire_body(reply_to=sent.message_id), bearer=peer.token_ours).status_code == 202
    [row] = _rows(TimelineKind.PEER_MESSAGE_RECEIVED)
    assert row.data["reply_to_ours"] is True
    assert row.data["reply_to_title"] == "Question"
    assert row.data["title"] == "Recap of the day"


@pytest.mark.parametrize("parent", ["received", "unknown", "root"])
def test_other_received_messages_record_no_marker(client, parent):
    peer = _active_peer()
    body = _wire_body()
    if parent == "received":
        body["reply_to"] = _in_message(peer, title="Their subject").message_id
    elif parent == "unknown":
        body["reply_to"] = "pm_" + "z" * 16
    assert _post(client, "/peer/messages/", body, bearer=peer.token_ours).status_code == 202
    [row] = _rows(TimelineKind.PEER_MESSAGE_RECEIVED)
    assert (row.data["reply_to_ours"], row.data["reply_to_title"]) == (False, "")
```

Update every exact `row.data == {...}` of a `peer_message.*` row in this file (for example `test_received_message_row_is_placed_by_its_thread`, whose reply is to our message: add `"reply_to_ours": True, "reply_to_title": "Question"`; other rows add `"reply_to_ours": False, "reply_to_title": ""`).

In `tests/test_timeline_peer_relation.py`, extend `test_accept_by_us_and_by_them`: the three exact `row.data` dicts gain `"reconnect": False`. The `PeerData` default also reaches `peer.revoked` and `peer.broken`: add `"reconnect": False` to the exact dicts at `tests/test_timeline_peer_relation.py:448`, `:451`, `:519` and `tests/test_timeline_peer_message_events.py:316` (`peer.broken`). Add:

```python
@pytest.mark.parametrize("state", [PeerState.BROKEN, PeerState.REVOKED])
def test_an_accepted_reconnection_says_so(client, peer_host, broadcasts, monkeypatch, state):
    # By them, honest flow: a sent reconnection with our code already confirmed.
    peer = _make_pending_sent(state=state, reconnect_direction=PeerReconnectDirection.SENT,
                              code_confirmed_at=timezone.now())
    res = _post(client, "/peer/handshake/accept/", {"token": "their-token", "display_name": "bob-remote"},
                bearer=peer.token_ours)
    assert res.status_code == 200
    row = _rows()[-1]
    assert row.kind == TimelineKind.PEER_ACCEPTED and row.data["reconnect"] is True


def test_a_held_reconnection_accept_activated_by_our_code_says_so(client, peer_host, broadcasts, monkeypatch): ...
    # held accept (no code_confirmed_at) on a broken row with reconnect_direction SENT,
    # then submit_verification_code(...) succeeds: the peer.accepted row has data["reconnect"] is True.


def test_accepting_a_received_reconnection_says_so(peer_host, broadcasts, monkeypatch): ...
    # accept_peer on a broken row with reconnect_direction RECEIVED and verified_at set:
    # data["reconnect"] is True; a pending_received first pairing gives False.
```

Use the existing helpers `_make_pending_sent`, `_make_pending_received`, `_patch_accept_response`, `_patch_verify_response` of this file (pass `state=` / `reconnect_direction=` overrides; add the overrides to the helpers if they do not accept them).

In `tests/test_timeline_peers.py`, update the exact payload asserts of `record_peer_event` and `record_peer_message_event` calls with the new keys and defaults.

In `tests/test_timeline_peer_redaction.py`, update the exact `sent_item["data"]` dict of the outbound test (lines 172-176) with `"reply_to_ours": False, "reply_to_title": ""`. The redacted `peer.accepted` / `peer.broken` / `peer.revoked` rows gain `"reconnect": False` (a `{}` becomes `{"reconnect": False}`): update the exact dicts at lines 127, 135, 141, 150 and 161. Redaction needs no code change. Add:

```python
def test_an_undelivered_reply_keeps_the_title_of_our_message(session):
    # An inbound row with no delivery target: title and message_id go, reply_to_title and reply_to_ours stay.
    ...
    assert "title" not in redacted["data"] and "message_id" not in redacted["data"]
    assert redacted["data"]["reply_to_ours"] is True
    assert redacted["data"]["reply_to_title"] == "Question"
```

In `tests/test_timeline_question_answers.py:406`: `assert SCHEMA_VERSION == 8`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_peer_message_events.py tests/test_timeline_peer_relation.py tests/test_timeline_peers.py tests/test_timeline_peer_redaction.py tests/test_timeline_question_answers.py -q`
Expected: FAIL (`KeyError: 'reply_to_ours'`, `KeyError: 'reconnect'`, schema assertion).

- [ ] **Step 3: Implement**

- `timeline.py`: add the three fields with the defaults above and a comment naming the kind that uses each; `SCHEMA_VERSION = 8`.
- `timeline_peers.record_peer_event(..., reconnect=False)`: `data["reconnect"] = reconnect`.
- `timeline_peers.record_peer_message_event(..., reply_to_ours=False, reply_to_title="")`: add both to `data`.
- `peer_messages.receive_peer_message`: after `_store`, read `message.reply_to_message` (the object `_store` assigned: no lazy load). `reply_to_ours = parent is not None and parent.direction == PeerMessageDirection.OUT`; `reply_to_title = parent.title if reply_to_ours else ""`. Pass both to `record_peer_message_event`.
- `peer_mutation.accept_peer`: pass `reconnect=reconnect_received` (already computed at the top) to `record_peer_event`.
- `peer_mutation.submit_verification_code`: `_apply` returns `(fresh, activated, reconnect)`, with `reconnect = fresh.state in (PeerState.BROKEN, PeerState.REVOKED)` read before `fresh.state = PeerState.ACTIVE`. Pass it to `_record_accepted_by_peer(fresh, reconnect=reconnect)`.
- `peer_mutation.apply_handshake_accept`: `_apply` returns `reconnect_sent` as a fifth value; pass it.
- `timeline_peer_redaction.py`: in the module doc, add one bullet: "an inbound message's ``reply_to_title`` and ``reply_to_ours``: the title of OUR message it answers (copied at write time), kept like an outbound title". No code change: these keys are not in `_DROPPED_KEYS` or `_INBOUND_KEYS`.
- `SKILL.md:73` becomes: "- An inbound message's `title` and `message_id` only after its delivery to a session. A received reply to one of your messages keeps `reply_to_ours` and `reply_to_title` (the title of your message) at all times."
- `SKILLS-AND-CLI.md:280`: append the same sentence after "An inbound message's `title` and `message_id` appear only after its delivery to a session."
- `descriptions.py` (`"timeline"` entry, `MAX_DESCRIPTION_LENGTH = 1024` includes `EXTERNAL_DESCRIPTION_SUFFIX`; today 1014, after these three replacements 1018):
  - `Peer events are redacted: no address or claimed name, inbound title once delivered.` → `Peer events are redacted: no address or claimed name; inbound title once delivered, reply_to_title kept.`
  - `full=true gives every field and the full process block.` → `full=true gives every field and process block.`
  - `Pass next_cursor as before with the same filters.` → `Pass next_cursor as before, same filters.`
- `plugin.json`: `"version": "0.119.2"`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_peer_message_events.py tests/test_timeline_peer_relation.py tests/test_timeline_peers.py tests/test_timeline_peer_redaction.py tests/test_timeline_question_answers.py tests/test_peer_messages.py tests/test_peer_handshake.py tests/test_twicc_peer_message_skill.py tests/test_mcp_tools.py -q && uvx ruff check src/twicc/core src/twicc/mcp tests/test_timeline_peer_message_events.py tests/test_timeline_peer_relation.py tests/test_timeline_peers.py tests/test_timeline_peer_redaction.py`
Expected: PASS, no lint error.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc
git add src/twicc/core/timeline.py
git add src/twicc/core/services/timeline_peers.py
git add src/twicc/core/services/peer_messages.py
git add src/twicc/core/services/peer_mutation.py
git add src/twicc/core/services/timeline_peer_redaction.py
git add src/twicc/agent/plugin/twicc/skills/twicc-timeline/SKILL.md
git add SKILLS-AND-CLI.md
git add src/twicc/mcp/descriptions.py
git add src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json
git add tests/test_timeline_peer_message_events.py tests/test_timeline_peer_relation.py tests/test_timeline_peers.py tests/test_timeline_peer_redaction.py tests/test_timeline_question_answers.py
git commit -F - <<'EOF'
feat(timeline): record the reply marker and the reconnection flag on peer rows

A received peer message now records whether it answers one of our
outbound messages (reply_to_ours) and that message's title
(reply_to_title), copied at write time. It is never the title of a
received message. peer.accepted records whether it ends a reconnection
(reconnect) for every author. Timeline speech needs both to choose its
sentence. The payload schema version goes to 8.

The CLI/MCP projection keeps reply_to_title on an undelivered inbound
row: it is our title. The timeline skill, SKILLS-AND-CLI.md and the MCP
description say so. The plugin version goes to 0.119.2.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 2: The pure description, its catalogs and the parity test

**Files:**
- Create: `src/twicc/tts/peer_speech.py`
- Create: `frontend/src/utils/timeline/peerSpeech.js`
- Create: `frontend/src/utils/timeline/peerSpeech.test.js`
- Create: `tests/test_tts_peer_speech.py`
- Create: `tests/test_timeline_peer_speech_sync.py`
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json` (41 keys after `session.timelineSpeech.compactionCompleted`)

**Interfaces:**
- Consumes: Task 1 payload keys `reply_to_ours`, `reply_to_title`, `reconnect`.
- Produces (Python, `twicc.tts.peer_speech`, no Django import):
  - `PEER_SPEECH_KINDS: frozenset[str]`: the 9 kinds of spec §4.
  - `NEEDS_YOU_KINDS: frozenset[str]`: `peer_request.received`, `peer_request.verified`, `peer_message.received`.
  - `PEER_SPEECH_KEYS: tuple[str, ...]`: the 41 keys below, in catalog order.
  - `DEFAULT_PEER_TEXTS: dict[str, str]`: the English texts below (pinned to `en.json`).
  - `PEER_SPEECH_TEXT_MAX = 80`.
  - `PEER_SLOT_BASES: frozenset[str]`: the key bases that take the `peer` slot (see Sentence rules).
  - `INTRO_CONTEXT = "peer-messaging"`: the session part of the context of a row announced with the introduction.
  - `class PeerSentence(NamedTuple): key: str; slots: dict[str, str]`.
  - `is_peer_speech_row(event: Mapping) -> bool`: spec §4 kind and author rules, from the row alone.
  - `peer_speech_sentence(event: Mapping, facts: Mapping) -> PeerSentence | None`. `facts` keys: `peer_name: str`, `settled: bool`, `request_heard: bool`. `None`: not read (not a speech row, settled "needs you" row, unheard withdrawal, unknown resolution status).
  - `fill_peer_text(template: str, slots: Mapping[str, str]) -> str`: single pass over `{peer}` and `{title}`; a placeholder without a slot becomes `""`; any other brace stays.
  - `truncate_text(text: str, max_length: int) -> str`: mirror of `truncateText` (code points; cut keeps `max_length - 1` points, strips trailing JS whitespace, adds `…`).
  - `context_session(event: Mapping, *, session_hidden: bool) -> str`: `INTRO_CONTEXT` for a peer speech row without a session or with a hidden session; else `event["session_id"]`.
  - `announcement_parts(context: tuple[str | None, str] | None, project: str | None, session: str, *, silence_reset: bool = False) -> list[str]`: tokens `"project"`, `"session"`, `"intro"`, in order.
- Produces (JS, `frontend/src/utils/timeline/peerSpeech.js`, imports `TITLE_MAX`, `truncateText` from `./eventTime.js`): `PEER_SPEECH_KEYS`, `PEER_SLOT_BASES` (a `Set`), `INTRO_CONTEXT`, `isPeerSpeechRow(event)`, `peerSpeechSentence(event, facts) -> { key, slots } | null` (same `facts` keys, snake_case), `contextSession(event, { sessionHidden })`, `announcementParts(context, { project, session, silenceReset = false })` (`context`: `null` or `{ project, session }`).
- Catalog keys: `session.timelineSpeech.peer.<key>`.

**Sentence rules** (both sides):

| Row | Key base | Slots |
|---|---|---|
| `peer_message.received`, `data.reply_to_ours === true` | `reply` | peer, title = `data.reply_to_title` |
| `peer_message.received`, otherwise | `received` | peer |
| `peer_request.received` | `reconnectReceived` if `data.reconnect === true`, else `requestReceived` | none |
| `peer_request.verified` | `requestVerified` | none |
| `peer.accepted` | `reconnectAccepted` if `data.reconnect === true`, else `acceptedByPeer` | peer |
| `peer_message.resolved` | `resolvedDelivered` / `resolvedDone` / `resolvedRefused` by `data.status`; other status: `None` | peer, title |
| `peer.broken` | `broken` | peer |
| `peer_message.failed` | `failed` | peer, title |
| `peer_message.sent` | `sentByAgent` (`actor = agent`) / `sentByExternal` (`actor = external`, `via = mcp_external`) | peer, title |
| `peer_request.cancelled` | `reconnectWithdrawn` when `facts.request_heard`, else `None` | none |

- A `NEEDS_YOU_KINDS` row with `facts.settled` gives `None`.
- `PEER_SLOT_BASES = {received, reply, acceptedByPeer, reconnectAccepted, resolvedDelivered, resolvedDone, resolvedRefused, broken, failed, sentByAgent, sentByExternal}` (exported in Python; JS has the same constant, compared by the parity test). Only these bases take the slot `peer`.
- For a base of `PEER_SLOT_BASES`: slot `peer` = `truncate_text(facts.peer_name, 80)` when non-empty, else the key gets the suffix `NoPeer`. Every other base (`requestReceived`, `reconnectReceived`, `requestVerified`, `reconnectWithdrawn`) ignores `peer_name` and never takes a suffix: a new pairing request has an empty local name (`peer_mutation.py:941`).
- Slot `title`: `sent`/`failed`/`resolved` take `data.title` only when `data.direction == "out"`; a reply takes `data.reply_to_title`. A non-string or empty title: suffix `NoTitle` (after `NoPeer`). Truncate to 80.
- `data` that is not an object counts as `{}`.

**Announcement rule** (`announcement_parts`):

```
reset = silence_reset or context is None
project_changed = reset or context[0] != project
session_changed = reset or context[1] != session
parts = ["project"] if project is not None and project_changed else []
if session == INTRO_CONTEXT:
    if project_changed or session_changed: parts.append("intro")
elif session_changed:
    parts.append("session")
```

**Catalogs.** Add these keys, prefixed `session.timelineSpeech.peer.`, right after `session.timelineSpeech.compactionCompleted`, in this order, in each catalog. `DEFAULT_PEER_TEXTS` equals the `en` block.

`en.json` (spec §5.2 sentences verbatim; variants follow the spec pattern):

```
intro                          Peer messaging.
received                       {peer} sent you a message.
receivedNoPeer                 A peer sent you a message.
reply                          {peer} replied to your message: {title}.
replyNoPeer                    A peer replied to your message: {title}.
replyNoTitle                   {peer} replied to your message.
replyNoPeerNoTitle             A peer replied to your message.
requestReceived                A new pairing request has arrived.
reconnectReceived              A reconnection request has arrived.
requestVerified                The verification code was entered: you can accept the request.
acceptedByPeer                 {peer} accepted your pairing request.
acceptedByPeerNoPeer           A peer accepted your pairing request.
reconnectAccepted              {peer} accepted the reconnection.
reconnectAcceptedNoPeer        A peer accepted the reconnection.
resolvedDelivered              {peer} passed your message to an agent: {title}.
resolvedDeliveredNoPeer        A peer passed your message to an agent: {title}.
resolvedDeliveredNoTitle       {peer} passed your message to an agent.
resolvedDeliveredNoPeerNoTitle A peer passed your message to an agent.
resolvedDone                   {peer} handled your message: {title}.
resolvedDoneNoPeer             A peer handled your message: {title}.
resolvedDoneNoTitle            {peer} handled your message.
resolvedDoneNoPeerNoTitle      A peer handled your message.
resolvedRefused                {peer} refused your message: {title}.
resolvedRefusedNoPeer          A peer refused your message: {title}.
resolvedRefusedNoTitle         {peer} refused your message.
resolvedRefusedNoPeerNoTitle   A peer refused your message.
broken                         {peer} no longer accepts your messages: the relationship is broken.
brokenNoPeer                   A peer no longer accepts your messages: the relationship is broken.
failed                         A message to {peer} could not be sent: {title}.
failedNoPeer                   A message to a peer could not be sent: {title}.
failedNoTitle                  A message to {peer} could not be sent.
failedNoPeerNoTitle            A message to a peer could not be sent.
sentByAgent                    The agent sent a message to {peer}: {title}.
sentByAgentNoPeer              The agent sent a message to a peer: {title}.
sentByAgentNoTitle             The agent sent a message to {peer}.
sentByAgentNoPeerNoTitle       The agent sent a message to a peer.
sentByExternal                 An external client sent a message to {peer}: {title}.
sentByExternalNoPeer           An external client sent a message to a peer: {title}.
sentByExternalNoTitle          An external client sent a message to {peer}.
sentByExternalNoPeerNoTitle    An external client sent a message to a peer.
reconnectWithdrawn             The reconnection request was withdrawn.
```

`fr.json` (spec §5.2 verbatim; "vous"):

```
intro                          Messagerie entre pairs.
received                       {peer} vous a envoyé un message.
receivedNoPeer                 Un pair vous a envoyé un message.
reply                          {peer} a répondu à votre message : {title}.
replyNoPeer                    Un pair a répondu à votre message : {title}.
replyNoTitle                   {peer} a répondu à votre message.
replyNoPeerNoTitle             Un pair a répondu à votre message.
requestReceived                Une nouvelle demande d'appairage est arrivée.
reconnectReceived              Une demande de reconnexion est arrivée.
requestVerified                Le code de vérification a été saisi : vous pouvez accepter la demande.
acceptedByPeer                 {peer} a accepté votre demande d'appairage.
acceptedByPeerNoPeer           Un pair a accepté votre demande d'appairage.
reconnectAccepted              {peer} a accepté la reconnexion.
reconnectAcceptedNoPeer        Un pair a accepté la reconnexion.
resolvedDelivered              {peer} a transmis à un agent votre message : {title}.
resolvedDeliveredNoPeer        Un pair a transmis à un agent votre message : {title}.
resolvedDeliveredNoTitle       {peer} a transmis à un agent votre message.
resolvedDeliveredNoPeerNoTitle Un pair a transmis à un agent votre message.
resolvedDone                   {peer} a traité votre message : {title}.
resolvedDoneNoPeer             Un pair a traité votre message : {title}.
resolvedDoneNoTitle            {peer} a traité votre message.
resolvedDoneNoPeerNoTitle      Un pair a traité votre message.
resolvedRefused                {peer} a refusé votre message : {title}.
resolvedRefusedNoPeer          Un pair a refusé votre message : {title}.
resolvedRefusedNoTitle         {peer} a refusé votre message.
resolvedRefusedNoPeerNoTitle   Un pair a refusé votre message.
broken                         {peer} n'accepte plus vos messages : la relation est rompue.
brokenNoPeer                   Un pair n'accepte plus vos messages : la relation est rompue.
failed                         Un message pour {peer} n'a pas pu être envoyé : {title}.
failedNoPeer                   Un message pour un pair n'a pas pu être envoyé : {title}.
failedNoTitle                  Un message pour {peer} n'a pas pu être envoyé.
failedNoPeerNoTitle            Un message pour un pair n'a pas pu être envoyé.
sentByAgent                    L'agent a envoyé un message à {peer} : {title}.
sentByAgentNoPeer              L'agent a envoyé un message à un pair : {title}.
sentByAgentNoTitle             L'agent a envoyé un message à {peer}.
sentByAgentNoPeerNoTitle       L'agent a envoyé un message à un pair.
sentByExternal                 Un client externe a envoyé un message à {peer} : {title}.
sentByExternalNoPeer           Un client externe a envoyé un message à un pair : {title}.
sentByExternalNoTitle          Un client externe a envoyé un message à {peer}.
sentByExternalNoPeerNoTitle    Un client externe a envoyé un message à un pair.
reconnectWithdrawn             La demande de reconnexion a été retirée.
```

`de.json` ("du"; glossary: Peer, Kopplung, Anfrage, Beziehung … defekt, Verifizierungscode, Neuverbindung, ablehnen; capital after a colon when a full sentence follows):

```
intro                          Peer-Messaging.
received                       {peer} hat dir eine Nachricht gesendet.
receivedNoPeer                 Ein Peer hat dir eine Nachricht gesendet.
reply                          {peer} hat auf deine Nachricht geantwortet: {title}.
replyNoPeer                    Ein Peer hat auf deine Nachricht geantwortet: {title}.
replyNoTitle                   {peer} hat auf deine Nachricht geantwortet.
replyNoPeerNoTitle             Ein Peer hat auf deine Nachricht geantwortet.
requestReceived                Eine neue Kopplungsanfrage ist eingegangen.
reconnectReceived              Eine Anfrage zur Neuverbindung ist eingegangen.
requestVerified                Der Verifizierungscode wurde eingegeben: Du kannst die Anfrage annehmen.
acceptedByPeer                 {peer} hat deine Kopplungsanfrage angenommen.
acceptedByPeerNoPeer           Ein Peer hat deine Kopplungsanfrage angenommen.
reconnectAccepted              {peer} hat die Neuverbindung angenommen.
reconnectAcceptedNoPeer        Ein Peer hat die Neuverbindung angenommen.
resolvedDelivered              {peer} hat deine Nachricht an einen Agenten weitergegeben: {title}.
resolvedDeliveredNoPeer        Ein Peer hat deine Nachricht an einen Agenten weitergegeben: {title}.
resolvedDeliveredNoTitle       {peer} hat deine Nachricht an einen Agenten weitergegeben.
resolvedDeliveredNoPeerNoTitle Ein Peer hat deine Nachricht an einen Agenten weitergegeben.
resolvedDone                   {peer} hat deine Nachricht erledigt: {title}.
resolvedDoneNoPeer             Ein Peer hat deine Nachricht erledigt: {title}.
resolvedDoneNoTitle            {peer} hat deine Nachricht erledigt.
resolvedDoneNoPeerNoTitle      Ein Peer hat deine Nachricht erledigt.
resolvedRefused                {peer} hat deine Nachricht abgelehnt: {title}.
resolvedRefusedNoPeer          Ein Peer hat deine Nachricht abgelehnt: {title}.
resolvedRefusedNoTitle         {peer} hat deine Nachricht abgelehnt.
resolvedRefusedNoPeerNoTitle   Ein Peer hat deine Nachricht abgelehnt.
broken                         {peer} nimmt deine Nachrichten nicht mehr an: Die Beziehung ist defekt.
brokenNoPeer                   Ein Peer nimmt deine Nachrichten nicht mehr an: Die Beziehung ist defekt.
failed                         Eine Nachricht an {peer} konnte nicht gesendet werden: {title}.
failedNoPeer                   Eine Nachricht an einen Peer konnte nicht gesendet werden: {title}.
failedNoTitle                  Eine Nachricht an {peer} konnte nicht gesendet werden.
failedNoPeerNoTitle            Eine Nachricht an einen Peer konnte nicht gesendet werden.
sentByAgent                    Der Agent hat eine Nachricht an {peer} gesendet: {title}.
sentByAgentNoPeer              Der Agent hat eine Nachricht an einen Peer gesendet: {title}.
sentByAgentNoTitle             Der Agent hat eine Nachricht an {peer} gesendet.
sentByAgentNoPeerNoTitle       Der Agent hat eine Nachricht an einen Peer gesendet.
sentByExternal                 Ein externer Client hat eine Nachricht an {peer} gesendet: {title}.
sentByExternalNoPeer           Ein externer Client hat eine Nachricht an einen Peer gesendet: {title}.
sentByExternalNoTitle          Ein externer Client hat eine Nachricht an {peer} gesendet.
sentByExternalNoPeerNoTitle    Ein externer Client hat eine Nachricht an einen Peer gesendet.
reconnectWithdrawn             Die Anfrage zur Neuverbindung wurde zurückgezogen.
```

`es.json` ("tú"; glossary: par, emparejamiento, solicitud, rechazar, relación … rota, reconexión):

```
intro                          Mensajería entre pares.
received                       {peer} te envió un mensaje.
receivedNoPeer                 Un par te envió un mensaje.
reply                          {peer} respondió a tu mensaje: {title}.
replyNoPeer                    Un par respondió a tu mensaje: {title}.
replyNoTitle                   {peer} respondió a tu mensaje.
replyNoPeerNoTitle             Un par respondió a tu mensaje.
requestReceived                Llegó una nueva solicitud de emparejamiento.
reconnectReceived              Llegó una solicitud de reconexión.
requestVerified                Se introdujo el código de verificación: puedes aceptar la solicitud.
acceptedByPeer                 {peer} aceptó tu solicitud de emparejamiento.
acceptedByPeerNoPeer           Un par aceptó tu solicitud de emparejamiento.
reconnectAccepted              {peer} aceptó la reconexión.
reconnectAcceptedNoPeer        Un par aceptó la reconexión.
resolvedDelivered              {peer} pasó tu mensaje a un agente: {title}.
resolvedDeliveredNoPeer        Un par pasó tu mensaje a un agente: {title}.
resolvedDeliveredNoTitle       {peer} pasó tu mensaje a un agente.
resolvedDeliveredNoPeerNoTitle Un par pasó tu mensaje a un agente.
resolvedDone                   {peer} gestionó tu mensaje: {title}.
resolvedDoneNoPeer             Un par gestionó tu mensaje: {title}.
resolvedDoneNoTitle            {peer} gestionó tu mensaje.
resolvedDoneNoPeerNoTitle      Un par gestionó tu mensaje.
resolvedRefused                {peer} rechazó tu mensaje: {title}.
resolvedRefusedNoPeer          Un par rechazó tu mensaje: {title}.
resolvedRefusedNoTitle         {peer} rechazó tu mensaje.
resolvedRefusedNoPeerNoTitle   Un par rechazó tu mensaje.
broken                         {peer} ya no acepta tus mensajes: la relación está rota.
brokenNoPeer                   Un par ya no acepta tus mensajes: la relación está rota.
failed                         No se pudo enviar un mensaje a {peer}: {title}.
failedNoPeer                   No se pudo enviar un mensaje a un par: {title}.
failedNoTitle                  No se pudo enviar un mensaje a {peer}.
failedNoPeerNoTitle            No se pudo enviar un mensaje a un par.
sentByAgent                    El agente envió un mensaje a {peer}: {title}.
sentByAgentNoPeer              El agente envió un mensaje a un par: {title}.
sentByAgentNoTitle             El agente envió un mensaje a {peer}.
sentByAgentNoPeerNoTitle       El agente envió un mensaje a un par.
sentByExternal                 Un cliente externo envió un mensaje a {peer}: {title}.
sentByExternalNoPeer           Un cliente externo envió un mensaje a un par: {title}.
sentByExternalNoTitle          Un cliente externo envió un mensaje a {peer}.
sentByExternalNoPeerNoTitle    Un cliente externo envió un mensaje a un par.
reconnectWithdrawn             Se retiró la solicitud de reconexión.
```

`pt-BR.json` ("você"; glossary: instância parceira, pareamento, solicitação, recusar, conexão … com falha, reconexão):

```
intro                          Mensagens entre instâncias parceiras.
received                       {peer} enviou uma mensagem para você.
receivedNoPeer                 Uma instância parceira enviou uma mensagem para você.
reply                          {peer} respondeu à sua mensagem: {title}.
replyNoPeer                    Uma instância parceira respondeu à sua mensagem: {title}.
replyNoTitle                   {peer} respondeu à sua mensagem.
replyNoPeerNoTitle             Uma instância parceira respondeu à sua mensagem.
requestReceived                Chegou uma nova solicitação de pareamento.
reconnectReceived              Chegou uma solicitação de reconexão.
requestVerified                O código de verificação foi digitado: você pode aceitar a solicitação.
acceptedByPeer                 {peer} aceitou sua solicitação de pareamento.
acceptedByPeerNoPeer           Uma instância parceira aceitou sua solicitação de pareamento.
reconnectAccepted              {peer} aceitou a reconexão.
reconnectAcceptedNoPeer        Uma instância parceira aceitou a reconexão.
resolvedDelivered              {peer} passou sua mensagem para um agente: {title}.
resolvedDeliveredNoPeer        Uma instância parceira passou sua mensagem para um agente: {title}.
resolvedDeliveredNoTitle       {peer} passou sua mensagem para um agente.
resolvedDeliveredNoPeerNoTitle Uma instância parceira passou sua mensagem para um agente.
resolvedDone                   {peer} tratou sua mensagem: {title}.
resolvedDoneNoPeer             Uma instância parceira tratou sua mensagem: {title}.
resolvedDoneNoTitle            {peer} tratou sua mensagem.
resolvedDoneNoPeerNoTitle      Uma instância parceira tratou sua mensagem.
resolvedRefused                {peer} recusou sua mensagem: {title}.
resolvedRefusedNoPeer          Uma instância parceira recusou sua mensagem: {title}.
resolvedRefusedNoTitle         {peer} recusou sua mensagem.
resolvedRefusedNoPeerNoTitle   Uma instância parceira recusou sua mensagem.
broken                         {peer} não aceita mais suas mensagens: a conexão está com falha.
brokenNoPeer                   Uma instância parceira não aceita mais suas mensagens: a conexão está com falha.
failed                         Não foi possível enviar uma mensagem para {peer}: {title}.
failedNoPeer                   Não foi possível enviar uma mensagem para uma instância parceira: {title}.
failedNoTitle                  Não foi possível enviar uma mensagem para {peer}.
failedNoPeerNoTitle            Não foi possível enviar uma mensagem para uma instância parceira.
sentByAgent                    O agente enviou uma mensagem para {peer}: {title}.
sentByAgentNoPeer              O agente enviou uma mensagem para uma instância parceira: {title}.
sentByAgentNoTitle             O agente enviou uma mensagem para {peer}.
sentByAgentNoPeerNoTitle       O agente enviou uma mensagem para uma instância parceira.
sentByExternal                 Um cliente externo enviou uma mensagem para {peer}: {title}.
sentByExternalNoPeer           Um cliente externo enviou uma mensagem para uma instância parceira: {title}.
sentByExternalNoTitle          Um cliente externo enviou uma mensagem para {peer}.
sentByExternalNoPeerNoTitle    Um cliente externo enviou uma mensagem para uma instância parceira.
reconnectWithdrawn             A solicitação de reconexão foi retirada.
```

- [ ] **Step 1: Write the failing Python unit tests** (`tests/test_tts_peer_speech.py`)

Helper: `row(kind, *, actor="external", via="peer", reason="", session_id=None, project_id=None, **data)` returns the serialized-event mapping. `facts(name="Alice", settled=False, heard=False)`.

```python
@pytest.mark.parametrize("event, expected", [
    (row("peer_message.received"), True),
    (row("peer_request.received", actor="external", via="peer"), True),
    (row("peer_request.verified"), True),
    (row("peer.accepted"), True),
    (row("peer.accepted", actor="user", via="ui"), False),
    (row("peer_message.resolved", status="done", direction="out"), True),
    (row("peer.broken", actor="user", via="ui", reason="remote_credential_rejected"), True),
    (row("peer.broken", actor="user", via="ui", reason="local_address_changed"), False),
    (row("peer_message.failed", actor="agent", via="cli"), True),
    (row("peer_message.failed", actor="system", via=None), True),
    (row("peer_message.failed", actor="user", via="ui"), False),
    (row("peer_message.sent", actor="agent", via=None), True),
    (row("peer_message.sent", actor="external", via="mcp_external"), True),
    (row("peer_message.sent", actor="user", via="cli"), False),
    (row("peer_message.sent", actor="system", via=None), False),
    (row("peer_request.cancelled", reason="withdrawn", reconnect=True), True),
    (row("peer_request.cancelled", actor="user", via="ui", reason="reconnect_cancelled"), False),
    (row("peer_request.sent", actor="user", via="ui"), False),
    (row("peer_request.refused", actor="user", via="ui"), False),
    (row("peer.renamed", actor="user", via="ui"), False),
    (row("peer_message.delivered", actor="user", via="ui"), False),
    (row("assistant_message.sent", actor="agent", via=None), False),
])
def test_read_rows_follow_kind_and_author(event, expected):
    assert is_peer_speech_row(event) is expected


@pytest.mark.parametrize("event, fact, key, slots", [
    (row("peer_message.received", title="Their subject"), facts(), "received", {"peer": "Alice"}),
    (row("peer_message.received"), facts(name=""), "receivedNoPeer", {}),
    (row("peer_message.received", reply_to_ours=True, reply_to_title="Question"), facts(), "reply", {"peer": "Alice", "title": "Question"}),
    (row("peer_message.received", reply_to_ours=True, reply_to_title=""), facts(name=""), "replyNoPeerNoTitle", {}),
    (row("peer_request.received", reconnect=True), facts(), "reconnectReceived", {}),
    (row("peer_request.verified"), facts(), "requestVerified", {}),
    (row("peer.accepted", reconnect=True), facts(), "reconnectAccepted", {"peer": "Alice"}),
    (row("peer.accepted"), facts(), "acceptedByPeer", {"peer": "Alice"}),
    (row("peer_message.resolved", status="delivered", direction="out", title="Question"), facts(), "resolvedDelivered", {"peer": "Alice", "title": "Question"}),
    (row("peer.broken", reason="remote_credential_rejected"), facts(name=""), "brokenNoPeer", {}),
    (row("peer_message.failed", actor="agent", via="cli", direction="out", title="Q"), facts(), "failed", {"peer": "Alice", "title": "Q"}),
    (row("peer_message.sent", actor="external", via="mcp_external", direction="out", title="Q"), facts(name=""), "sentByExternalNoPeer", {"title": "Q"}),
    (row("peer_request.cancelled", reason="withdrawn", reconnect=True), facts(heard=True), "reconnectWithdrawn", {}),
    # Bases without a peer slot keep their key when the peer has no local name.
    (row("peer_request.received"), facts(name=""), "requestReceived", {}),
    (row("peer_request.received", reconnect=True), facts(name=""), "reconnectReceived", {}),
    (row("peer_request.verified"), facts(name=""), "requestVerified", {}),
    (row("peer_request.cancelled", reason="withdrawn", reconnect=True), facts(name="", heard=True), "reconnectWithdrawn", {}),
])
def test_sentence_key_and_slots(event, fact, key, slots):
    assert peer_speech_sentence(event, fact) == PeerSentence(key, slots)


@pytest.mark.parametrize("event, fact", [
    (row("peer_message.received"), facts(settled=True)),
    (row("peer_request.received"), facts(settled=True)),
    (row("peer_request.verified"), facts(settled=True)),
    (row("peer_request.cancelled", reason="withdrawn", reconnect=True), facts(heard=False)),
    (row("peer_message.resolved", status="pending", direction="out"), facts()),
    (row("peer.renamed", actor="user", via="ui"), facts()),
])
def test_rows_that_are_not_read(event, fact):
    assert peer_speech_sentence(event, fact) is None


def test_every_built_key_exists():
    # every read row of the parametrized tables × peer_name in ("", "Alice") × title in ("", "Q") ×
    # status in (delivered, done, refused) × reconnect in (False, True): result is None or result.key in PEER_SPEECH_KEYS
    ...


def test_fill_is_single_pass_and_blanks_unknown_slots():
    assert fill_peer_text("{peer} x {title}.", {"peer": "{title}", "title": "T"}) == "{title} x T."
    assert fill_peer_text("{peer}: {title}.", {"peer": "A"}) == "A: ."
    assert fill_peer_text("{other} {peer}", {"peer": "@|{"}) == "{other} @|{"


def test_truncation_matches_the_display_rule():
    assert truncate_text("a" * 80, 80) == "a" * 80
    assert truncate_text("a" * 78 + " " + "b" * 10, 80) == "a" * 78 + "…"
    assert truncate_text("é" * 81, 80) == "é" * 79 + "…"
    assert truncate_text("a" * 78 + "😀😀", 80) == "a" * 78 + "😀😀"
    assert truncate_text("a" * 78 + "-" + "b" * 10, 80) == "a" * 78 + "-…"
    assert truncate_text("a" * 78 + chr(0x2005) + "b" * 10, 80) == "a" * 78 + "…"


def test_default_texts_fill_to_the_spec_sentences():
    assert fill_peer_text(DEFAULT_PEER_TEXTS["reply"], {"peer": "Alice", "title": "Question"}) == "Alice replied to your message: Question."
    assert DEFAULT_PEER_TEXTS["intro"] == "Peer messaging."


@pytest.mark.parametrize("context, project, session, reset, parts", [
    (None, "p", "s", False, ["project", "session"]),
    (("p", "s"), "p", "s", False, []),
    (("p", "s"), "p", INTRO_CONTEXT, False, ["intro"]),
    (("p", INTRO_CONTEXT), None, INTRO_CONTEXT, False, ["intro"]),
    ((None, INTRO_CONTEXT), None, INTRO_CONTEXT, False, []),
    ((None, INTRO_CONTEXT), "p", INTRO_CONTEXT, False, ["project", "intro"]),
    (("p", INTRO_CONTEXT), "p", "s", False, ["session"]),
    ((None, INTRO_CONTEXT), None, INTRO_CONTEXT, True, ["intro"]),
    (("p", "s"), "p", "s", True, ["project", "session"]),
])
def test_announcement_parts(context, project, session, reset, parts):
    assert announcement_parts(context, project, session, silence_reset=reset) == parts


def test_context_session():
    assert context_session(row("peer_message.received", session_id="s"), session_hidden=False) == "s"
    assert context_session(row("peer_message.received", session_id="s"), session_hidden=True) == INTRO_CONTEXT
    assert context_session(row("peer.accepted"), session_hidden=False) == INTRO_CONTEXT
```

- [ ] **Step 2: Write the failing JS unit test** (`frontend/src/utils/timeline/peerSpeech.test.js`, `node:test` + `node:assert/strict`)

Three tests, mirroring the Python ones on a few cases: `'a user-authored send is not read; an agent send is'`, `'a received row never reads its own title'` (`slots` has no `title` for a non-reply with `data.title = 'Their subject'`), `'the introduction is said once per context (spec §6 example)'` (sequence: project row then instance row gives `['project','intro']` then `['intro']`).

- [ ] **Step 3: Write the failing parity test** (`tests/test_timeline_peer_speech_sync.py`, pattern of `tests/test_timeline_filters_sync.py`)

- `CASES`: a list of `{"id", "event", "facts"}` covering every row of the sentence table, each `NoPeer` / `NoTitle` variant, the four `peer_name=""` cases of bases without a peer slot (`request-no-name`, `reconnect-request-no-name`, `verified-no-name`, `withdrawal-heard-no-name`), every not-read row of `test_rows_that_are_not_read`, and every `False` row of `test_read_rows_follow_kind_and_author` (`peer.accepted` by the user, `peer.broken` `local_address_changed`, `failed` by the user, `sent` by the user and by the system, `cancelled` `reconnect_cancelled` by the user, `peer_request.sent`, `peer_request.refused`, `peer.renamed`, `peer_message.delivered`, `assistant_message.sent`) with `facts(name="Alice", settled=False, heard=True)`, so only the author/reason rule can exclude them. Each case also outputs `isPeerSpeechRow` / `is_peer_speech_row`; both sides must agree on it and give `null` / `None` for excluded rows. Plus `name-with-template` (`peer_name = "{title}"`), `long-name` (300 × `"x"`), `emoji-at-cut` (`"a" * 78 + "😀😀😀"`), `hyphen-at-cut` (`"a" * 78 + "-" + "b" * 10`), `space-at-cut` (`"a" * 78 + chr(0x2005) + "b" * 10`, U+2005 FOUR-PER-EM SPACE), `malformed-data` (`data = "oops"`), `malformed-title` (`title = 5`), `resolved-unknown-status`, `sent-not-out` (`direction = "in"`, `title = "Remote"`: no title slot), `claimed-only` (`peer_label = "Mallory"`, `peer_claimed = True`, `peer_name = ""`), `flag-not-true` (three cases: `peer_message.received` with `reply_to_ours: 1`, `peer_request.received` with `reconnect: "true"`, `peer.accepted` with `reconnect: "true"` → keys `received`, `requestReceived`, `acceptedByPeer`: both sides test `=== true` / `is True`), `long-title` (`peer_message.sent` by an agent, `direction = "out"`, 300-character `title` → slot cut to 80 code points), `long-reply-title` (reply with a 300-character `reply_to_title` → slot cut to 80), and `trim-<hex>` cases: one per character `ch` of `JS_TRIM_END` and of `chr(0x0085)`, `chr(0x001F)`, `chr(0x180E)`, `chr(0x200B)` (not trimmed by JS), each a `peer_message.received` with `peer_name = "a" * 78 + ch + "b" * 10`; both sides must give the same `peer` slot. Build them in Python with `chr(0x…)`; never write the characters literally in the test file.
- `ANNOUNCEMENTS`: the 9 cases of `test_announcement_parts`, context as `[project, session]` or `null`.
- `CONTEXTS`: `{event, session_hidden}` cases: a session row visible, the same row hidden, a project row, an instance row, a received row of a hidden session.
- JavaScript (run with `node --input-type=module --eval`, the cases on stdin via `readFileSync(0, 'utf8')`): imports the seven exports and prints `{keys, intro, peerSlotBases, rows: {id: isPeerSpeechRow}, sentences: {id: result}, announcements: [...], contexts: [...]}`. `announcements` converts `[project, session]` to `{project, session}`; `contexts` calls `contextSession(event, { sessionHidden })`.

```python
def test_both_readers_choose_the_same_sentence_for_every_case(): ...
    # js["sentences"][case["id"]] == (peer_speech_sentence(...)._asdict() if not None else None), for every case

def test_both_readers_announce_the_same_parts(): ...

def test_both_readers_choose_the_same_context_session(): ...
    # js["contexts"] == [context_session(c["event"], session_hidden=c["session_hidden"]) for c in CONTEXTS]

def test_the_keys_and_the_intro_context_match(): ...
    # js["keys"] == list(PEER_SPEECH_KEYS); js["intro"] == INTRO_CONTEXT;
    # sorted(js["peerSlotBases"]) == sorted(PEER_SLOT_BASES)

def test_the_english_catalog_holds_the_backend_fallback_texts():
    catalog = orjson.loads(Path(".../frontend/src/i18n/locales/en.json").read_bytes())
    prefix = "session.timelineSpeech.peer."
    assert {k[len(prefix):]: v for k, v in catalog.items() if k.startswith(prefix)} == DEFAULT_PEER_TEXTS

@pytest.mark.parametrize("locale", ["fr", "de", "es", "pt-BR"])
def test_every_catalog_holds_every_key_with_the_english_slots(locale): ...
    # same key set, same order as en; each value holds "{peer}" iff the en value does, same for "{title}"

def test_the_spoken_limit_is_the_display_limit(): ...
    # node prints TITLE_MAX from eventTime.js; equals PEER_SPEECH_TEXT_MAX
```

- [ ] **Step 4: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_peer_speech.py tests/test_timeline_peer_speech_sync.py -q` and `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/timeline/peerSpeech.test.js`
Expected: FAIL (`ModuleNotFoundError: twicc.tts.peer_speech`, `Cannot find module …/peerSpeech.js`).

- [ ] **Step 5: Implement both modules and the 5 catalogs**

Python `truncate_text` strips the characters JS `trimEnd()` strips, with exactly this set (a set of characters, never a pattern, so no range and no hyphen): `JS_TRIM_END = "\t\n\v\f\r " + "".join(chr(c) for c in (0x00A0, 0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF))`, applied as `cut.rstrip(JS_TRIM_END)`. Build keys as `base + ("NoPeer" if base in PEER_SLOT_BASES and not peer else "") + ("NoTitle" if titled and not title else "")`, where `titled` is true for `reply`, `resolved*`, `failed`, `sentBy*`. Every built key is in `PEER_SPEECH_KEYS` (a unit test builds every combination and checks membership). JS uses `truncateText(text, TITLE_MAX).text`.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_peer_speech.py tests/test_timeline_peer_speech_sync.py -q && uvx ruff check src/twicc/tts/peer_speech.py tests/test_tts_peer_speech.py tests/test_timeline_peer_speech_sync.py`
Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/timeline/peerSpeech.test.js src/i18n/index.test.js && npm run lint:i18n`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
cd /home/twidi/dev/twicc-poc
git add src/twicc/tts/peer_speech.py
git add frontend/src/utils/timeline/peerSpeech.js frontend/src/utils/timeline/peerSpeech.test.js
git add tests/test_tts_peer_speech.py tests/test_timeline_peer_speech_sync.py
git add frontend/src/i18n/locales/en.json frontend/src/i18n/locales/fr.json frontend/src/i18n/locales/de.json frontend/src/i18n/locales/es.json frontend/src/i18n/locales/pt-BR.json
git commit -F - <<'EOF'
feat(tts): describe which peer rows timeline speech reads and how

One pure description, in Python for the native reader and in JS for the
web reader, decides whether a peer row is read (kind and author rules),
which sentence it uses with which slots (the current local name, our
title only), and which context parts announce it ("Peer messaging." for
a row without a session, once per context). A parity test runs both on
one case table and pins the English fallback texts to en.json.

The 41 sentences and the introduction are in the 5 catalogs. Read
strings are cut at 80 characters, like on screen.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 3: Current-state facts and their endpoint

**Files:**
- Create: `src/twicc/tts/peer_speech_facts.py`
- Modify: `src/twicc/tts/views.py` (new view `tts_peer_speech`), `src/twicc/urls.py` (route after `api/tts/models/`)
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json` (2 keys after `backend.tts.adaptationStopped`, the last `backend.tts.*` key, en.json line 4321)
- Test: `tests/test_tts_peer_speech_facts.py` (new)

**Interfaces:**
- Consumes: `PEER_SPEECH_KINDS`, `NEEDS_YOU_KINDS` (Task 2); timeline_feed `_integer`, `_items`, `FeedError`, `MAX_EVENT_ID`.
- Produces:
  - `class PeerSpeechFacts(NamedTuple): event_id: int; peer_name: str; settled: bool; request_event_id: int | None; session_hidden: bool`.
  - `peer_speech_facts(event_ids: Sequence[int]) -> dict[int, PeerSpeechFacts]`: sync; only ids of `PEER_SPEECH_KINDS` rows appear. At most 5 queries whatever the count: events, peers, inbound messages, request rows, sessions.
  - `parse_request(params: Mapping[str, str]) -> tuple[int, ...]`: `event_ids` comma list, distinct, 1..`MAX_EVENT_ID`, at most 100. Errors: `backend.tts.eventIdsRange` ("event_ids must contain positive IDs up to 2**63 - 1."), `backend.tts.eventIdsLimit` ("event_ids must contain at most 100 distinct IDs."), camelCase like the other `backend.tts.*` keys.
  - `GET /api/tts/peer-speech/?event_ids=1,2` → `{"items": [PeerSpeechFacts._asdict(), …]}` in request order. 400 `{"error", "ui_message"}` on a bad request; 405 otherwise.

**Fact rules:**
- `peer_name`: current `Peer.name` of `data.peer_id`; `""` when the peer is gone or has no local name. Never `remote_display_name`.
- `settled` (only `NEEDS_YOU_KINDS`, else `False`): `peer_message.received`: `PeerMessage(pk=data.message_pk)` missing or `status != pending`. Request rows: not current (decision "A request row is current" above). The newer-row test reads the `peer_request.received` rows of the cited peers in one query (plain `kind=` on `idx_timeline_kind`, `data__peer_id__in`).
- `request_event_id` (only `peer_request.cancelled`): the largest id of a `peer_request.received` row of the same peer with `data.reconnect = true` and an id below the row's id; else `None`.
- `session_hidden`: `Session.hidden` now of the row's session; `False` without a session.

- [ ] **Step 1: Write the failing tests** (`tests/test_tts_peer_speech_facts.py`, `pytestmark = pytest.mark.django_db(transaction=True)`, rows written with `record_event_sync` and `RequestOrigin(ACTOR_EXTERNAL, VIA_PEER, peer.id, "x")`)

```python
def test_the_name_is_the_current_local_name_never_the_claimed_one(): ...
    # peer name "Alice" at write time, renamed to "Bob" → "Bob"; name "" + remote_display_name "Mallory" → ""

def test_a_received_message_is_settled_once_it_is_no_longer_pending(): ...
    # status pending → False; delivered / done / refused → True; message row deleted → True

def test_a_first_pairing_request_is_settled_once_accepted_refused_or_gone(): ...
    # pending_received → False (received and verified rows); active → True; peer deleted → True

def test_a_reconnection_request_is_settled_once_cleared(): ...
    # broken + reconnect_direction received → False; reconnect_direction "" → True

def test_a_newer_request_settles_the_older_rows(): ...
    # two peer_request.received rows for one pending peer: the older one and an older verified row are settled

def test_a_withdrawal_names_the_reconnection_request_it_closes(): ...
    # first-pairing received row, then reconnect received row R, then cancelled row → request_event_id == R.id

def test_a_deleted_peer_gives_no_name_and_settles_its_requests(): ...

def test_session_hidden_is_read_now(): ...

def test_rows_that_are_not_peer_speech_rows_are_absent(): ...

def test_the_facts_use_a_bounded_number_of_queries(django_assert_max_num_queries): ...
    # 30 mixed peer rows → at most 5 queries

def test_endpoint_returns_items_in_request_order(client): ...
@pytest.mark.parametrize("value", ["0", "x", ",".join(str(i) for i in range(1, 102))])
def test_endpoint_rejects_bad_ids(client, value): ...
    # 400; ui_message key backend.tts.eventIdsRange for "0" and "x", backend.tts.eventIdsLimit for 101 ids
```

Use `settings.TWICC_PASSWORD_HASH = ""` and `django.test.AsyncClient` as `tests/test_timeline_peer_message_events.py` does.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_peer_speech_facts.py -q`
Expected: FAIL (`ModuleNotFoundError: twicc.tts.peer_speech_facts`).

- [ ] **Step 3: Implement** `peer_speech_facts.py`, the view (`_method_not_allowed("GET")` for other methods; `sync_to_async` around parse+read), the route `path("api/tts/peer-speech/", tts_views.tts_peer_speech)`, the 2 catalog keys in the 5 catalogs (fr: "event_ids doit contenir des IDs positifs jusqu’à 2**63 - 1." / "event_ids doit contenir au maximum 100 IDs distincts."; de/es/pt-BR: copy the wording of `backend.timeline.ending_ids_range` / `_limit` in each catalog, with `event_ids`).

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_peer_speech_facts.py tests/test_tts_views.py -q && uvx ruff check src/twicc/tts tests/test_tts_peer_speech_facts.py && cd frontend && node --test src/i18n/index.test.js`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc
git add src/twicc/tts/peer_speech_facts.py src/twicc/tts/views.py src/twicc/urls.py
git add tests/test_tts_peer_speech_facts.py
git add frontend/src/i18n/locales/en.json frontend/src/i18n/locales/fr.json frontend/src/i18n/locales/de.json frontend/src/i18n/locales/es.json frontend/src/i18n/locales/pt-BR.json
git commit -F - <<'EOF'
feat(tts): read the current state behind a spoken peer row

peer_speech_facts reads, for a batch of peer rows, what a sentence needs
at the moment it is built: the peer's current local name (never the
claimed name), whether a request or a received message is settled,
which reconnection request a withdrawal closes, and whether the row's
session is hidden. The native reader calls it directly; the web reader
calls GET /api/tts/peer-speech/.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 4: Speech-only mode of the feed read

**Files:**
- Modify: `src/twicc/core/services/timeline_feed.py` (`FeedRequest`, `parse_request`, `visible_sessions_q`, `_page_querysets`, `_fetch_after`, module doc "Hidden sessions" paragraph)
- Modify: `src/twicc/views.py` (`timeline` docstring: the new parameter)
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json` (2 keys after `backend.timeline.include_muted`)
- Test: `tests/test_timeline_hidden_sessions.py`, `tests/test_timeline_api.py`

**Interfaces:**
- Produces:
  - `FeedRequest.include_hidden_received: bool = False` (last field).
  - Query parameter `include_hidden_received` (`"0"` default, `"1"`). Errors (`FeedError`, HTTP 400): a value other than `"0"`/`"1"` → `backend.timeline.include_hidden_received` ("include_hidden_received must be 0 or 1."); `"1"` without `include_muted=1` → `backend.timeline.include_hidden_received_muted` ("include_hidden_received=1 requires include_muted=1."). Both readers always send `include_muted=1`.
  - `visible_sessions_q(*, include_muted: bool = False, include_hidden_received: bool = False) -> Q`: the flag requires `include_muted` (`ValueError` otherwise: a programming error, the parser already refuses it). With the flag, the only term is `kind_in(PEER_MESSAGE_RECEIVED) | ~Q(session_id__in=<hidden>)`, still last.
  - `_fetch_after`: with the flag, the excluded set is the hidden set (`include_muted` is true), and a `peer_message.received` row of an excluded session stays. No extra query.

- [ ] **Step 1: Write the failing tests** (in `tests/test_timeline_hidden_sessions.py`, helpers `call`, `make_event`, `make_session`, `ids`)

```python
def test_the_speech_mode_keeps_the_received_messages_of_a_hidden_session(projects): ...
    # hidden session with a peer_message.received row and an assistant_message.sent row:
    # call(include_muted="1", include_hidden_received="1") returns the received row only;
    # call(include_muted="1") returns neither

def test_the_speech_mode_keeps_them_on_before_pages_and_after_id(projects): ...

def test_include_hidden_received_must_be_0_or_1(projects): ...  # "2" → 400, key backend.timeline.include_hidden_received

def test_include_hidden_received_requires_include_muted(projects): ...
    # include_hidden_received=1 alone → 400, key backend.timeline.include_hidden_received_muted;
    # visible_sessions_q(include_hidden_received=True) raises ValueError

@pytest.mark.parametrize(...)  # extend test_every_page_query_carries_the_exclusion_as_one_uncorrelated_subquery
    # with include_muted="1", include_hidden_received="1": the plan still shows one uncorrelated subquery, last term
```

In `tests/test_timeline_api.py:628-641`, add a sibling of `test_the_page_query_uses_an_index_with_the_row_value_keyset_and_no_or`, parametrized with the same four `(params, index_name)` rows plus `include_muted="1", include_hidden_received="1"`:

```python
def test_the_speech_mode_page_query_keeps_its_index(busy, params, index_name):
    request = parse_request({**params, "before": CURSOR, "include_muted": "1", "include_hidden_received": "1"})
    sql, plan = plan_of(timeline_feed._page_querysets(request)[0])
    assert index_name in plan and "MULTI-INDEX OR" not in plan
    assert "(occurred_at, id) < (" in sql  # no " OR " check: the flag's own OR is in the exclusion term
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_hidden_sessions.py -q`
Expected: FAIL (no 400 for a bad value; the received row missing).

- [ ] **Step 3: Implement** as in Interfaces. Pass the flag from `_page_querysets` to `visible_sessions_q`. Add the 2 catalog keys (fr "include_hidden_received doit valoir 0 ou 1." and "include_hidden_received=1 nécessite include_muted=1."; de/es/pt-BR: the first copies the wording of `backend.timeline.include_muted` in each catalog with the new name; the second: de "include_hidden_received=1 erfordert include_muted=1.", es "include_hidden_received=1 requiere include_muted=1.", pt-BR "include_hidden_received=1 exige include_muted=1.").

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_hidden_sessions.py tests/test_timeline_api.py tests/test_timeline_api_filters.py -q && uvx ruff check src/twicc/core/services/timeline_feed.py src/twicc/views.py tests/test_timeline_hidden_sessions.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc
git add src/twicc/core/services/timeline_feed.py src/twicc/views.py
git add tests/test_timeline_hidden_sessions.py tests/test_timeline_api.py
git add frontend/src/i18n/locales/en.json frontend/src/i18n/locales/fr.json frontend/src/i18n/locales/de.json frontend/src/i18n/locales/es.json frontend/src/i18n/locales/pt-BR.json
git commit -F - <<'EOF'
feat(timeline): let speech read the received peer messages of hidden sessions

GET /api/timeline/ accepts include_hidden_received=1, a mode only the
speech readers use: it keeps the peer_message.received rows of a hidden
session on every page and on the after_id fetch, and nothing else of
that session. The display feed never sends it and keeps its exclusion.
Being a mode of the reader's own source, it follows the same range, the
same resets and the same catch-up point, and delivers each row once.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 5: Pending fixed-text rows survive a non-fresh native recovery

**Files:**
- Modify: `src/twicc/tts/native_protocol.py:20` (`listen` fields), `:164-203` (validation)
- Modify: `src/twicc/tts/native_timeline.py` (`_read_range:94-122`, `command`, `_activate`, `_publish`, `_request`, `refresh`, `_consume`, new `_read_events`, new `_is_fixed_text`)
- Test: `tests/test_native_tts_protocol.py`, `tests/test_native_tts_timeline.py`

**Interfaces:**
- Consumes: `FeedRequest.include_hidden_received` (Task 4).
- Modifies: `_read_range` incremental branch (`after_id > 0`, line 110) builds `visible_sessions_q(include_muted=request.include_muted, include_hidden_received=request.include_hidden_received)`. This branch does not go through `_page_querysets`: final-only takes it once `ending_cursor > 0` (line 474), ordinary mode after a truncated page or a cursor reset (line 479). The bootstrap branch already gets the flag from `_page_querysets` (Task 4).
- Produces:
  - Listen field `pending_event_ids: list[int]` (each 1..`MAX_SEQUENCE`). A `fresh` listen drops it (add it to the popped keys in `command`).
  - `listening['pending_event_ids']`: sorted ids of the pending rows that are not final entries and satisfy `_is_fixed_text`, plus the ids still waiting for restoration.
  - `TimelineListener._is_fixed_text(event: dict) -> bool`: `_is_manual_compaction(event)` (Task 6 adds peer rows). `_kept_in_final_only`, the summary exclusions (`_prepare_summaries`, `_offer`) use it.
  - `_read_events(request: FeedRequest, event_ids: Sequence[int]) -> dict`: same body shape as `_read_range`; rows by id within `_after_scope(request)` and `visible_sessions_q(include_muted=request.include_muted, include_hidden_received=request.include_hidden_received)`.
  - `_consume(body: dict, *, restored: bool = False)`: a restored row skips the id-cursor test (`> ending_cursor` / `> ordinary_after_id`) and the watermark test, and compares `occurred_at` with `active['final_boundary']` (kept across a non-fresh recovery) instead of the per-project boundary. Every other admission rule stays (scope, visibility, consumed, pending dedupe).
  - `self._restore: set[int]`: set in `_activate` from `pending_event_ids`, read and cleared by the first `refresh()` whose epoch still holds.
  - `TimelineListener._request()` now builds `FeedRequest(..., include_muted=True, include_hidden_received=True)` (restored and ranged reads share it; until Task 6 no admission rule reads a received row, so nothing new is spoken).

- [ ] **Step 1: Write the failing tests**

`tests/test_native_tts_protocol.py`:

```python
def test_listen_accepts_pending_event_ids():
    command = frame('listen', activation_id=str(uuid4()), page_id='p', scope={'kind': 'project', 'id': 'p'},
                    include_muted=False, boundary='2026-11-05T12:00:00.000000Z', pending_event_ids=[3, 9])
    assert parse_native_command(command)['pending_event_ids'] == [3, 9]

@pytest.mark.parametrize('value', [5, [0], [True], ['3'], [2**53]])
def test_listen_rejects_bad_pending_event_ids(value): ...
```

`tests/test_native_tts_timeline.py` (helpers `activation`, `event`, `compaction`, `select`, `finish`, `replace_native`):

```python
async def test_a_pending_manual_compaction_survives_a_non_fresh_recovery_in_final_only_mode(harness):
    h = harness
    h.policy['final_only'] = True
    first, second = await compaction(1), await compaction(2)
    await h.listener.enable(activation())
    await select(h, first)          # second stays pending while first plays
    recovery = h.session.listening.copy()
    assert recovery['pending_event_ids'] == [second.id]
    await replace_native(h, recovery)
    assert [e['id'] for e in h.listener.pending] == [second.id]
    await h.registry.shutdown()

async def test_without_pending_event_ids_final_only_recovery_keeps_todays_behavior(harness): ...
    # same, recovery.pop('pending_event_ids') → pending == []

async def test_a_fresh_listen_drops_pending_event_ids(harness): ...
    # command({**recovery, 'type': 'listen', 'fresh': True}) → pending == [] and listening['pending_event_ids'] == []

async def test_a_restored_row_also_in_the_range_is_read_once(harness): ...
    # ordinary mode: recovery keeps ordinary_after_id below the row; pending == [row.id] once; select + finish; refresh → []

async def test_a_restored_row_already_read_is_not_restored(harness): ...
    # recovery with the id in both pending_event_ids and excluded_event_ids → pending == []

async def test_a_restored_row_of_a_project_left_out_of_the_scope_is_dropped(harness): ...

# tests/test_native_tts_timeline.py:1540: add a second parametrize, `include_hidden_received` in [False, True],
# to test_native_incremental_range_traverses_primary_key_with_real_scope_indexes; build the request with
# FeedRequest(projects, 100, None, 900000, TimelineFilter(...), True, include_hidden_received=include_hidden_received).
# Its existing plan assertions (primary-key traversal) must hold for both values.

async def test_the_incremental_range_keeps_a_received_message_of_a_hidden_session(harness): ...
    # await sync_to_async(native_timeline._read_range)(request with include_hidden_received=True, boundary, after_id=<id before>):
    # the received row of a hidden session is in body['events']; its assistant message is not;
    # with include_hidden_received=False neither is
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py -q -k "pending_event_ids or restored or survives_a_non_fresh or keeps_todays"`
Expected: FAIL (`ValueError: Invalid command type or fields`, `KeyError: 'pending_event_ids'`).

- [ ] **Step 3: Implement** as in Interfaces. In `refresh()`, read and consume the restored rows before the main range of the same pass, so the two share one `seen` set and one sort.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py tests/test_native_tts_sessions.py -q && uvx ruff check src/twicc/tts tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py`
Expected: PASS (whole files: the existing recovery tests must still pass).

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc
git add src/twicc/tts/native_protocol.py src/twicc/tts/native_timeline.py
git add tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py
git commit -F - <<'EOF'
fix(tts): keep pending manual compactions across a native recovery

In final-only mode a non-fresh recovery of the native reader kept only
the final-message obligations: a pending manual compaction was lost
because the cursor had already passed it. The listener now publishes the
ids of its pending fixed-text rows (pending_event_ids), the app replays
them with tts.listen, and the new activation reads them back by id. A
restored row keeps every other reading rule and is read once. A fresh
recovery drops them, and an app that sends none keeps today's behavior.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 6: The native reader reads peer rows

**Files:**
- Modify: `src/twicc/tts/native_protocol.py` (`listen` field `peer_texts`)
- Modify: `src/twicc/tts/native_timeline.py` (`_activate`, `_is_fixed_text`, `_consume`, `refresh`, `_spoken_text`, `_offer`, `_select`, `started`)
- Test: `tests/test_native_tts_protocol.py`, `tests/test_native_tts_timeline.py`

**Interfaces:**
- Consumes: Task 2 (`is_peer_speech_row`, `peer_speech_sentence`, `fill_peer_text`, `context_session`, `announcement_parts`, `DEFAULT_PEER_TEXTS`, `PEER_SPEECH_KEYS`, `INTRO_CONTEXT`), Task 3 (`peer_speech_facts`), Task 5 (`_is_fixed_text`, `_consume(restored=)`, `pending_event_ids`).
- Produces:
  - Listen field `peer_texts: dict[str, str]`: at most 64 entries; keys match `[A-Za-z]{1,64}`; values non-empty strings of at most 1024 characters. Else `ValueError`.
  - `self._peer_texts: dict[str, str]`: the known keys of `peer_texts`; `{}` without it. Text of key `k`: `self._peer_texts.get(k) or DEFAULT_PEER_TEXTS[k]`.
  - `_is_fixed_text(event)`: manual compaction or `is_peer_speech_row(event)`.
  - `self._peer_sentences: dict[int, str]`: candidate text of each pending peer row, rebuilt by `refresh()`.
  - `self.selected['context']: tuple[str | None, str]`; `started()` sets `self.context` from it.

**Reader rules:**
- Final-only range filter: `TimelineFilter(families=('turns', 'organization', 'compactions', 'peers'))`.
- Admission of a peer row in `_consume`: in scope when `project_id is None` or in `self.boundaries`; boundary `self.active['boundary']` when `project_id is None`; `peer_message.received` skips the hidden, muted and shown-cutoff tests; then the compaction admission rules (consumed, cursor, boundary, watermark, pending dedupe).
- `refresh()` drop loop (line 495-505) and `_select` visibility check (line 704-706): a row without a project is in scope; `peer_message.received` is exempt from hidden, from muted, and from the shown cutoff (`cutoff_id <= self.shown.get(...)`, line 499), as in `_consume` (spec §7: the exemption covers a session hidden then shown again).
- Every session-id set given to `build_sessions_table` or `_shown_boundaries` excludes `None` (`refresh()` line 492, `_select` line 697): `build_sessions_table` sorts its ids (`timeline_feed.py:501`), and a sessionless peer row next to a session row would raise `TypeError`. A sessionless row reads `{}` from the table.
- `refresh()`, after the drop loop: one `peer_speech_facts` call for the pending peer rows, skipped when no pending row satisfies `is_peer_speech_row`; a row whose sentence is `None`, or a pending peer row missing from the facts result, leaves `pending` without entering `consumed` (same as the web rule); others get `self._peer_sentences[id]`. `request_heard = facts.request_event_id in self.consumed`.
- `_select` of a peer row: read the facts of this row again and build the sentence; `None`: drop it as above and `_offer()`. Text: `fill_peer_text(template, slots)`. Announcement: `announcement_parts(self.context, spoken_id_or_None, context_session(event, session_hidden=facts.session_hidden), silence_reset=silence_reset)`; parts map to `f'{project name}.'`, `f'{session title}.'`, and the intro text as is, joined by spaces. Use `announcement_parts` for every row (a session row gives today's result).
- No summary preparation for peer rows (`_is_fixed_text`).

- [ ] **Step 1: Write the failing tests**

`tests/test_native_tts_protocol.py`:

```python
def test_listen_accepts_peer_texts(): ...  # {'received': '{peer} vous a envoyé un message.', 'future': 'x'} accepted as is
@pytest.mark.parametrize('value', [[], {'': 'x'}, {'bad-key': 'x'}, {'received': ''}, {'received': 5},
                                   {'received': 'x' * 1025}, {f'k{i}': 'x' for i in range(65)}])
def test_listen_rejects_bad_peer_texts(value): ...
```

`tests/test_native_tts_timeline.py`: helper `peer_row(kind, second, *, origin=PEER, project=None, session=None, reason='', **data)` writing through `record_event_sync`. The facts read current state, so each case needs its own fixture state, or a "needs you" row is settled:

| Case | Fixture |
|---|---|
| `peer_request.received` / `peer_request.verified`, first pairing | `Peer(state=PENDING_RECEIVED, name='', remote_display_name='Mallory')` |
| `peer_request.received` / `verified` reconnection, withdrawal | `Peer(state=BROKEN, reconnect_direction=RECEIVED, name='Alice')` (withdrawal: clear `reconnect_direction` before the cancelled row, as `cancel_incoming_reconnect` does) |
| `peer_message.received`, reply | `ACTIVE` peer `'Alice'` plus a `PeerMessage(direction=IN, status=PENDING)` whose pk is the row's `message_pk`; reply: plus our `PeerMessage(direction=OUT, title='Question')` |
| every other read row | fixture `peer`: `Peer(id='peer1', name='Alice', state=ACTIVE, base_url=…)` |

```python
@pytest.mark.parametrize('final_only', [False, True])
async def test_every_read_peer_row_is_read_with_its_sentence(harness, peer, final_only): ...
    # one row per read case (received, reply, request received/reconnect, verified, accepted by peer,
    # resolved ×3, broken rejected, failed by agent, sent by agent, sent by external client):
    # select+finish each; texts == the English sentences with "Alice" and "Question"

async def test_peer_rows_that_are_not_read_stay_silent(harness, peer): ...
    # sent/failed by the user, accepted by the user, broken local_address_changed, sent by system,
    # request sent/refused, renamed, delivered → pending == []

async def test_a_settled_request_or_message_is_dropped_and_not_consumed(harness, peer): ...

async def test_a_withdrawal_is_read_only_after_its_request(harness, peer): ...
    # A: reconnect request read, then withdrawn → "The reconnection request was withdrawn."
    # B: request withdrawn before it was read → neither row is read

async def test_a_heard_request_still_closes_after_a_non_fresh_recovery(harness, peer): ...
    # request read; recovery (excluded_event_ids carries it); withdrawal → read

async def test_page_templates_fill_the_sentences(harness, peer): ...
    # activation peer_texts fr: text == "Alice vous a envoyé un message.", intro "Messagerie entre pairs."

async def test_without_templates_the_english_sentences_are_read(harness, peer): ...

async def test_rows_without_a_session_start_with_the_introduction_once_per_context(harness, peer): ...
    # project scope 'p': instance row → "Peer messaging."; instance row → ""; project row of p →
    # "Project. Peer messaging."; instance row → "Peer messaging."; session row → "Project. Session."

async def test_a_silence_reset_says_the_introduction_again(harness, peer): ...

async def test_a_relation_row_is_read_in_a_workspace_scope(harness, peer): ...

@pytest.mark.parametrize('final_only', [False, True])
async def test_a_received_message_of_a_hidden_session_is_read_without_naming_it(harness, peer, final_only): ...
    # h.policy['final_only'] = final_only; enable; with final_only, write the rows AFTER the first refresh()
    # (so they come through the incremental _read_range branch), then refresh(); hidden session 's':
    # announcement "Project. Peer messaging."; a peer_message.sent of the same session is not read

@pytest.mark.parametrize('final_only', [False, True])
async def test_a_received_message_of_a_session_hidden_then_shown_is_read(harness, peer, final_only): ...
    # the row, then hidden.ended of its session with a larger id: the shown cutoff does not drop it
    # (drop loop and _select)

@pytest.mark.parametrize('final_only', [False, True])
async def test_a_received_message_of_a_muted_session_is_read_with_the_usual_announcement(harness, peer, final_only): ...
    # same row timing as above; include_muted False: "Project. Session."; an assistant message of that session is not read

async def test_a_refresh_without_pending_peer_rows_reads_no_facts(harness, monkeypatch): ...
    # monkeypatch peer_speech_facts to raise; a refresh with only an assistant message pending succeeds

async def test_a_pending_peer_row_missing_from_the_facts_is_dropped_not_consumed(harness, peer, monkeypatch): ...
    # peer_speech_facts returns {} → pending == [] and the id is not in listener.consumed

async def test_a_sessionless_peer_row_and_a_session_row_pending_together(harness, peer): ...
    # ordinary mode: an instance peer.accepted row and an assistant message of 's' both pending;
    # refresh() does not raise; both are read in time order
    # ("Peer messaging." then "Project. Session.")

async def test_the_current_local_name_is_read_when_the_sentence_is_built(harness, peer): ...
    # rename to "Bob" between refresh and select → "Bob sent you a message."; name "" + claimed "Mallory" → "A peer …"

async def test_a_worktree_peer_row_announces_the_main_project(harness, peer): ...
    # project row of 'wt' → "Project. Peer messaging."

async def test_peer_rows_never_get_summaries(harness, peer, fake_summaries): ...

async def test_a_pending_peer_row_survives_a_non_fresh_recovery(harness, peer): ...
    # final_only; two received rows, first selected; recovery pending_event_ids == [second]; replace_native → pending == [second]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py -q -k "peer"`
Expected: FAIL (peer rows not pending, `peer_texts` rejected).

- [ ] **Step 3: Implement** per Interfaces and Reader rules.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py tests/test_native_tts_sessions.py tests/test_timeline_peer_speech_sync.py -q && uvx ruff check src/twicc/tts tests/test_native_tts_timeline.py tests/test_native_tts_protocol.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc
git add src/twicc/tts/native_protocol.py src/twicc/tts/native_timeline.py
git add tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py
git commit -F - <<'EOF'
feat(tts): read peer events in native timeline speech

The native reader now reads the peer rows of the speech description in
both modes: the final-only range includes the Peers family, rows
without a project are read in every scope, and a received message is
read even when its session is hidden or muted. A row without a session
(or of a hidden session) starts with the introduction when the context
changes. Settled requests and messages are dropped; a withdrawal is read
only after its request was read.

The sentences come from the templates the page sends with tts.listen
(peer_texts), filled with the current local name and our title; an
activation without templates reads the English sentences. Pending peer
rows survive a non-fresh recovery like manual compactions.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 7: The Android app keeps the templates and the pending rows

**Files:**
- Modify: `android/policy/src/main/kotlin/com/twidi/twicc/tts/TtsProtocol.kt:14-17` (`NativeListening`), `:45-46` (`TtsCommand.Listen`)
- Modify: `android/policy/src/main/kotlin/com/twidi/twicc/tts/TtsState.kt` (`listenFields`, `recoverTimeline`, `Listen`, `ResumeTimeline`, `retainListeningSnapshot`)
- Modify: `android/app/src/main/java/com/twidi/twicc/tts/NativeTtsBridge.kt:31-46` (`tts.listen`)
- Test: `android/policy/src/test/kotlin/com/twidi/twicc/tts/TtsRecoveryTest.kt`, `android/app/src/test/java/com/twidi/twicc/tts/NativeTtsBridgeTest.kt`

**Interfaces:**
- Consumes: wire fields `peer_texts`, `pending_event_ids` (Tasks 5, 6).
- Produces:
  - `NativeListening(…, compactionText: String? = null, peerTexts: Map<String, String>? = null, pendingEventIds: List<Long> = emptyList())`.
  - `TtsCommand.Listen(…, compactionText: String? = null, peerTexts: Map<String, String>? = null)`.
  - `listenFields(current)` adds `"peer_texts" to current.peerTexts` when non-null and `"pending_event_ids" to current.pendingEventIds` when non-empty.
  - `retainListeningSnapshot` copies `state["pending_event_ids"]` like `pending_final_ending_ids`.
  - Fresh `recoverTimeline`, `ResumeTimeline` and a new `Listen` reset `pendingEventIds` to empty; they keep `peerTexts` (except a new `Listen`, which takes the command's).
  - Bridge: `args.opt("peerTexts") as? JSONObject` → entries whose key matches `[A-Za-z]{1,64}` and whose value is a non-empty `String` of at most 1024 characters, at most 64 entries; an empty result is `null`. An invalid entry never blocks listening.

- [ ] **Step 1: Write the failing tests**

`TtsRecoveryTest.kt`:

```kotlin
@Test fun peerTextsFromThePageAreReplayedWithoutThePage() { ... }
    // Listen(peerTexts = mapOf("received" to "{peer} vous a envoyé un message.")): explicit, resumed and
    // long-outage recovery listen frames all carry the same "peer_texts" map
@Test fun listenWithoutPeerTextsSendsNoField() { ... }
@Test fun pendingEventIdsSurviveANonFreshRecovery() { ... }
    // state frame listening with "pending_event_ids" to listOf(5L, 8L); lost; now = 60000; reconnect;
    // session_lost; TransportOpened("new") → every listen frame has pending_event_ids == listOf(5L, 8L)
@Test fun freshRecoveryAndResumeDropPendingEventIds() { ... }
    // now = 120000 recovery and PauseTimeline/ResumeTimeline → no "pending_event_ids" key
@Test fun noPendingEventIdsSendsNoField() { ... }
```

`NativeTtsBridgeTest.kt`:

```kotlin
@Test fun listeningKeepsThePeerTextsAndDropsInvalidEntries() { ... }
    // {"received": "Texte", "bad-key": "x", "reply": "", "intro": 5} → mapOf("received" to "Texte");
    // only invalid entries → null; no peerTexts → null
```

- [ ] **Step 2: Run the tests to verify they fail**

Run:
```bash
cd /home/twidi/dev/twicc-poc/android && T=/home/twidi/.local/share/twicc-android && JAVA_HOME="$T/jdk/jdk-17.0.21+9" ANDROID_HOME="$T/sdk" GRADLE_USER_HOME="$T/gradle" PATH="$T/jdk/jdk-17.0.21+9/bin:$PATH" ANDROID_USER_HOME="$PWD/.signing" ./gradlew --no-daemon -PtargetProfile=64 :policy:test --tests 'com.twidi.twicc.tts.TtsRecoveryTest' :app:testGeckoReleaseUnitTest --tests 'com.twidi.twicc.tts.NativeTtsBridgeTest'
```
Expected: FAIL (compilation: no parameter `peerTexts`).

- [ ] **Step 3: Implement** per Interfaces.

- [ ] **Step 4: Run the tests to verify they pass**

Run:
```bash
cd /home/twidi/dev/twicc-poc/android && T=/home/twidi/.local/share/twicc-android && JAVA_HOME="$T/jdk/jdk-17.0.21+9" ANDROID_HOME="$T/sdk" GRADLE_USER_HOME="$T/gradle" PATH="$T/jdk/jdk-17.0.21+9/bin:$PATH" ANDROID_USER_HOME="$PWD/.signing" ./gradlew --no-daemon -PtargetProfile=64 :policy:test :app:testGeckoReleaseUnitTest
```
Expected: BUILD SUCCESSFUL. Do not run `assemble*`, `build.sh` or any release task.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc
git add android/policy/src/main/kotlin/com/twidi/twicc/tts/TtsProtocol.kt
git add android/policy/src/main/kotlin/com/twidi/twicc/tts/TtsState.kt
git add android/app/src/main/java/com/twidi/twicc/tts/NativeTtsBridge.kt
git add android/policy/src/test/kotlin/com/twidi/twicc/tts/TtsRecoveryTest.kt
git add android/app/src/test/java/com/twidi/twicc/tts/NativeTtsBridgeTest.kt
git commit -F - <<'EOF'
feat(android): keep the peer speech texts and pending rows across recovery

The app keeps the localized peer speech templates the page sends with
tts.listen (peerTexts) in its listening state and replays them on
recovery and resume, without the WebView, like the compaction text. It
also keeps the ids of the pending fixed-text rows the backend publishes
(pending_event_ids) and replays them on a non-fresh recovery; a fresh
recovery or a resume drops them. Both fields are sent only when present,
so an older backend never receives them from a new activation. Invalid
template entries are dropped and never block listening.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 8: The web reader reads peer rows; the page sends the templates

**Files:**
- Modify: `frontend/src/stores/timelineSpeech.js` (native coordinator `enable`; web coordinator `consume`, `purge`, `hidden` callers, `prepare`, `drain`, `announcement`, `rememberStart`, `replaceScope` feed query; store action `_fetchPeerSpeech`)
- Modify: `frontend/public/help/timeline-speech.md`, `frontend/public/help/{fr,de,es,pt-BR}/timeline-speech.md`
- Test: `frontend/src/stores/timelineSpeech.test.js`, `frontend/src/stores/nativeTts.integration.test.js`, `frontend/src/stores/timelineSpeech.integration.test.js:172`

**Interfaces:**
- Consumes: `isPeerSpeechRow`, `peerSpeechSentence`, `contextSession`, `announcementParts`, `PEER_SPEECH_KEYS`, `INTRO_CONTEXT` (Task 2); `GET /api/tts/peer-speech/` (Task 3); `include_hidden_received` (Task 4).
- Produces:
  - `peerSpeechTexts(): Record<string, string>` (module function): `Object.fromEntries(PEER_SPEECH_KEYS.map(key => [key, i18n.global.t(`session.timelineSpeech.peer.${key}`, { peer: '{peer}', title: '{title}' })]))`.
  - Native `client.listen({..., compactionText, peerTexts: peerSpeechTexts(), telemetryEpoch})`.
  - Store action `_fetchPeerSpeech({ eventIds }) -> Promise<{ items }>`: `apiFetch('/api/tts/peer-speech/?event_ids=…')`, throws on a non-OK status.
  - Pending entry of a peer row: `{ message, speechTime, peer: true }`; at drain it gains `text` and `context`. Every played entry gets `context: { project, session }`; `rememberStart` sets `activation.context = { ...entry.context, endedAt: null }`.
  - Feed query `{ include_muted: '1', include_hidden_received: '1' }`.

**Reader rules:**
- Boundary of a row: `activation.boundary` when `project_id == null`, else `activation.boundaries.get(project_id)`. In scope: `project_id == null` or in `activation.boundaries` (`consume`, `purge`).
- `peer_message.received` skips `hidden(...)` (incl. the shown cutoff) and the muted test in `consume` and `purge`.
- `isPeerSpeechRow(event)` rows enter `pending` in both modes with the compaction rules (consumed, pending dedupe, watermark). The final-only prune keeps `entry.peer`. `prepare` and `drain` never summarize `entry.peer`.
- `drain` of a peer entry: `processing` guard and epoch checks like the final-message validation; fetch facts for its id; build `peerSpeechSentence(event, { ...facts, request_heard: activation.consumed.has(facts.request_event_id) })`; `null` or missing facts: remove the entry (not consumed), `purge`, return. Else `entry.text = i18n.global.t(`session.timelineSpeech.peer.${key}`, slots)` and `entry.context.session = contextSession(event, { sessionHidden: facts.session_hidden })`. A fetch failure shows `session.timelineSpeech.loadFailed` and keeps the entry.
- `announcement(activation, entry)`: `announcementParts(contextAfterSilence, { project: spokenProjectId(event.project_id) ?? null, session: entry.context.session })`; `project` → `${getProjectDisplayName(id)}.`, `session` → `${sessionMention(...).title}.`, `intro` → `t('session.timelineSpeech.peer.intro')` as is; joined by spaces. `spokenProjectId(null)` returns `null`.

- [ ] **Step 1: Write the failing tests**

`timelineSpeech.test.js`: extend `setup()` with `h.peerFacts` (a `Map` id → facts) and `store._fetchPeerSpeech = async ({ eventIds }) => ({ items: eventIds.map(id => ({ event_id: id, peer_name: 'Alice', settled: false, request_event_id: null, session_hidden: false, ...h.peerFacts.get(id) })) })`, recording calls in `h.peerRequests`. Helper `peer(id, kind, { second = id, actor = 'external', via = 'peer', reason = '', project = null, session = null, ...data } = {})`. Update the existing query assertion at line 233 to `{ include_muted: '1', include_hidden_received: '1' }`. In `frontend/src/stores/timelineSpeech.integration.test.js:172`, the assertion `Object.keys(request.query).length === 1` becomes `request.query.include_hidden_received === '1' && Object.keys(request.query).length === 2`.

```js
test('peer rows are read with their sentences in the ordinary mode', ...)       // texts and order
test('peer rows are read in the final-message mode, in time order with final messages', ...)
test('peer rows the user authored are not read', ...)
test('a settled pairing request is dropped when its sentence is built', ...)    // settled: true → no open, pendingCount 0
test('a withdrawal is read only after its request', ...)                        // heard / never heard
test('rows without a session start with the introduction once per context', ...) // §6 sequence, announcements
test('a received message of a hidden session is read and the session is not named', ...)
test('a received message of a muted session is read with the usual announcement', ...)
test('a received message of a session hidden then shown is read', ...)
    // the received row, then a hidden.ended row of its session with a larger id: once in the same body,
    // once in a later live body; the shown cutoff (timelineSpeech.js:171 via consume :504 and purge :247) does not drop it
test('peer rows never request a summary', ...)
test('a peer row in a worktree announces the main project, then the introduction', ...)
test('the current local name and our title are read; a received title never is', ...)
test('a name that looks like catalog syntax is spoken literally', ...)
    // peer_name '{title}' then '@:x | {peer}': opens[].text === '{title} sent you a message.' and
    // '@:x | {peer} sent you a message.' (vue-i18n t() never parses a parameter value)
```

`nativeTts.integration.test.js:230`: the expected listen arguments gain `peerTexts`; assert `peerTexts.received === '{peer} sent you a message.'`, `peerTexts.intro === 'Peer messaging.'`, `Object.keys(peerTexts).length === 41`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/stores/timelineSpeech.test.js src/stores/nativeTts.integration.test.js`
Expected: FAIL.

- [ ] **Step 3: Implement** per Interfaces and Reader rules.

- [ ] **Step 4: Update the help pages.** Add after the manual-compaction paragraph of `frontend/public/help/timeline-speech.md`:

```markdown
**Peer messaging** is read in both modes: a message, a pairing request or a reconnection that waits for you,
the answers of a peer to your messages and requests, a relationship the peer broke, and the messages an agent
or an external client sends, or fails to send, on your behalf. Your own actions are not read. A row without a
session starts with **Peer messaging.** A received message is read even when its session is hidden or muted;
a hidden session is not named. Only your peers' local names and the titles of your own messages are read.
```

Translate it in the four localized pages with the catalog vocabulary of Task 2 and the glossary (fr "messagerie entre pairs", de "Peer-Messaging", es "mensajería entre pares", pt-BR "mensagens entre instâncias parceiras"; the bold introduction is that language's `intro` text).

- [ ] **Step 5: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/stores/timelineSpeech.test.js src/stores/nativeTts.integration.test.js src/stores/timelineSpeech.integration.test.js src/utils/timeline/peerSpeech.test.js && npm test && npm run lint:i18n`
Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_peer_speech_sync.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
cd /home/twidi/dev/twicc-poc
git add frontend/src/stores/timelineSpeech.js
git add frontend/src/stores/timelineSpeech.test.js frontend/src/stores/nativeTts.integration.test.js frontend/src/stores/timelineSpeech.integration.test.js
git add frontend/public/help/timeline-speech.md frontend/public/help/fr/timeline-speech.md frontend/public/help/de/timeline-speech.md frontend/public/help/es/timeline-speech.md frontend/public/help/pt-BR/timeline-speech.md
git commit -F - <<'EOF'
feat(tts): read peer events in web timeline speech

The web reader now reads the same peer rows as the native reader, with
the same sentences: it admits them in both modes, reads rows without a
project in every scope, reads received messages of hidden or muted
sessions (through the speech-only mode of its feed), and announces a
row without a session with the introduction when the context changes.
It reads the current local name, the settled state and the withdrawn
request from GET /api/tts/peer-speech/ when it builds the sentence.

In native mode, the page sends the localized peer templates and the
introduction with tts.listen. The help pages describe the new readings.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

## Final verification

- [ ] Run: `cd /home/twidi/dev/twicc-poc && uv run pytest -q` — Expected: PASS.
- [ ] Run: `cd /home/twidi/dev/twicc-poc && uvx ruff check .` — Expected: no new error.
- [ ] Run: `cd /home/twidi/dev/twicc-poc/frontend && npm test && npm run lint:i18n` — Expected: PASS.
- [ ] Run the Gradle command of Task 7, Step 4 — Expected: BUILD SUCCESSFUL.
- [ ] Remind the user: restart the dev backend (`devctl.py`) to load the backend changes; a new APK (version bump in `android/app/build.gradle.kts` and `android/README.md`) is needed for the app part; both are reserved to the user.

## Spec coverage

| Spec | Task |
|---|---|
| §4 rows, authors, settled drop, withdrawal | 2 (rules), 3 (facts), 6, 8 |
| §4 both modes, final-only source | 6 (`peers` family), 8 (prune) |
| §5 sentences, variants, 5 languages, bounds | 2 |
| §6 introduction, context pair, silence, every scope | 2 (`announcement_parts`), 6, 8 |
| §7 hidden / muted received messages, speech-only source, not named | 4, 6, 8 |
| §8 reply marker and title, reconnection flag, CLI projection, docs, plugin | 1 |
| §9 identical readers, templates, English fallback, app storage and replay | 2 (parity), 6, 7, 8 |
| §9 pending rows and manual compactions across a non-fresh recovery | 5, 6, 7 |
| §10 claimed name, our titles only, bounded strings | 2, 3 |
| §12 acceptance | tests of 2, 5, 6, 7, 8 |
