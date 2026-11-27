# Timeline turn triggers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record one `turn_trigger.received` timeline entry when a non-message cause opens a new timeline turn,
and show it in the timeline panel, the filters and (for some sources) the chat.

**Architecture:** A pure per-agent tracker keeps the pending causes (TwiCC deliveries and SDK stream
announcements) and decides at the next root activity, in `BaseAgent._completion_activity`. The chosen trigger is
written in the transaction that creates `turn.started`; a `cron` / `wakeup` trigger whose prompt line is not yet
indexed is written by the live slice, matched by exact line uuid through a process-wide registry. The frontend
adds one kind, one filter family, one wording case and the manual read / summary controls.

**Tech Stack:** Django 6 (SQLite), claude-agent-sdk raw stream, Vue 3, `node --test`, pytest.

**Spec:** `docs/plans/2026-11-27-timeline-turn-triggers-design.md` (read it first; this plan argues from it).

## Global Constraints

- No change to `SessionItem`, `SessionItemContent`, `compute_item_kind` or any compute version (spec §3).
- Live-only. No backfill, no recovery path, no periodic task (spec §3, §8).
- No extra SQL read on the live slice path; one insert per trigger; no dedupe read (spec §5, §8).
- Every timeline write goes through `record_event_sync` / `record_event_sync_outcome`
  (`src/twicc/core/services/session_timeline.py`), with an explicit `provider`, no `dedupe_key`.
- The automatic timeline reading (web `frontend/src/stores/timelineSpeech.js`, native
  `src/twicc/tts/native_timeline.py`) never reads a trigger entry (spec §7).
- The chat shows a trigger as a simple notice line, no details; never for `shell_notice` and
  `attachments_only` (spec §7).
- Kind name `turn_trigger.received`; filter family key `triggers`; data fields exactly as spec §5.
- Sources (exact values): `cron`, `wakeup`, `background_task`, `shell_notice`, `cron_restore`, `cron_renewal`,
  `error_resume`, `attachments_only`, `unknown`.
- All UI text through i18n, 5 locales (`frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`, flat dotted keys).
- Python: `orjson` only, `NamedTuple` for immutable data. Commands: `cd /home/twidi/dev/twicc-poc && uv run pytest …`;
  frontend: `cd /home/twidi/dev/twicc-poc/frontend && node --test <file>`.
- Commits: only when the owner asks. Each task lists its files; stage them one by one (`git add <file>`).
- Migrations: do not run `migrate` (the owner does). Use the next free number in `src/twicc/core/migrations/`
  at execution time (`0185` when this plan was written; another branch may take it first).

## Review Focus

1. A background shell ends while the agent is idle and the previous turn is in its 1 s completion delay (turn
   25125 case): the new turn gets "Background task ended" with the shell's summary. → Task 2 test
   `test_cause_during_completion_delay_triggers_next_opening`, Task 4 test
   `test_task_notification_after_closed_turn_writes_trigger`.
2. A main-owned background shell sends its terminal `task_updated` before its `task_notification`: still a
   trigger. → Task 5 test `test_owner_record_survives_terminal_task_updated`.
3. A cron fires while the user's message is queued: the user message wins, no trigger. → Task 2 test
   `test_ordinary_delivery_wins_over_announcement`.
4. A cron's prompt line reaches the slice after `turn.started` is committed: the entry is still written once.
   → Task 7 test `test_slice_writes_armed_cron_trigger_once`.
5. A rollback of the `turn.started` transaction: the retry still writes exactly one entry. → Task 4 test
   `test_rollback_keeps_trigger_for_retry`.

---

### Task 1: Kind, payload, migration, filter family

**Files:**
- Modify: `src/twicc/core/models.py` (`TimelineKind`, after `TURN_ENDED`)
- Modify: `src/twicc/core/timeline.py` (payload NamedTuple + `PAYLOAD_TYPES`)
- Create: `src/twicc/core/migrations/0185_timeline_turn_trigger_kind.py`
- Modify: `src/twicc/core/services/timeline_filters.py` (`FAMILIES`, `_MESSAGES_VIEW_KINDS`)
- Modify: `src/twicc/views.py` (timeline endpoint docstring, family list near line 3696)
- Test: `tests/test_timeline_filters.py`, `tests/test_timeline_turn_triggers_kind.py` (new)

**Interfaces:**
- Produces: `TimelineKind.TURN_TRIGGER_RECEIVED = "turn_trigger.received", "Turn trigger received"`;
  `TurnTriggerData(source: str, text: str | None = None, attachment_count: int | None = None,
  status: str | None = None, source_refs: list | None = None, storage_incarnation: str | None = None,
  history_epoch: int | None = None)` in `twicc.core.timeline`; family `"triggers"`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_timeline_filters.py`, update `test_the_keys_and_their_order`: the family tuple becomes
`("sessions", "processes", "turns", "messages", "triggers", "compactions", "waits", "settings", "organization",
"workflows", "peers", "twicc")`. New `tests/test_timeline_turn_triggers_kind.py`:

```python
def test_trigger_kind_is_in_the_triggers_family():
    assert FAMILIES["triggers"] == (TimelineKind.TURN_TRIGGER_RECEIVED,)

def test_messages_view_holds_triggers_and_activity_keeps_them():
    assert TimelineKind.TURN_TRIGGER_RECEIVED in view_kinds("messages")
    assert TimelineKind.TURN_TRIGGER_RECEIVED not in _WITHOUT_TURNS_EXCLUDED

def test_trigger_payload_type():
    assert PAYLOAD_TYPES[TimelineKind.TURN_TRIGGER_RECEIVED] is TurnTriggerData

def test_trigger_payload_drops_absent_fields():
    data = validate_data(TimelineKind.TURN_TRIGGER_RECEIVED, {"source": "cron", "text": "x"})
    assert data == {"source": "cron", "text": "x"}
```

(`view_kinds(view: str) -> frozenset[str]` exists in `timeline_filters.py`.)

- [ ] **Step 2: Run them, expect FAIL** — `uv run pytest tests/test_timeline_filters.py tests/test_timeline_turn_triggers_kind.py -q` → FAIL (`AttributeError: TURN_TRIGGER_RECEIVED`).

- [ ] **Step 3: Implement**
  - `TimelineKind.TURN_TRIGGER_RECEIVED` as above.
  - `TurnTriggerData` NamedTuple and its `PAYLOAD_TYPES` entry. In `validate_data` (`core/timeline.py`, the
    per-type `None` drop rules near lines 287-330), drop every `None` field of a `TurnTriggerData` payload (spec §5:
    "or absent").
  - Bump `SCHEMA_VERSION` from 10 to 11, as every earlier new kind did, and update the pinned value in
    `tests/test_timeline_question_answers.py` (near line 406).
  - Migration: one `AlterField` of `timelineevent.kind` with the full new choices list (copy the shape of
    `0175_timeline_peer_events.py`), `max_length=40`, dependency on the latest migration. No other operation.
  - `FAMILIES["triggers"] = (TimelineKind.TURN_TRIGGER_RECEIVED,)`, inserted after `"messages"`.
  - `_MESSAGES_VIEW_KINDS` adds `FAMILIES["triggers"]`. `_WITHOUT_TURNS_EXCLUDED` unchanged.
  - Docstring of the timeline endpoint: add `triggers` to the family list.

- [ ] **Step 4: Run** `uv run pytest tests/test_timeline_filters.py tests/test_timeline_turn_triggers_kind.py tests/test_timeline_enums_sync.py tests/test_timeline_model.py tests/test_timeline_kind_page.py tests/test_timeline_question_answers.py -q` → PASS.
  `test_timeline_filters_sync.py` will fail until Task 9 adds the JS family; note it, do not change it here.

- [ ] **Step 5: Checkpoint** — files: the six above and `tests/test_timeline_question_answers.py`. Commit only on the
  owner's request
  (`feat(timeline): add the turn trigger kind and its filter family`).

---

### Task 2: Pure trigger tracker

**Files:**
- Create: `src/twicc/agent/turn_triggers.py`
- Test: `tests/test_turn_trigger_tracker.py`

**Interfaces:**
- Produces:
  - `class TriggerSource(StrEnum)` with the nine values of Global Constraints;
    `CLASS_A_SOURCES: frozenset[TriggerSource]` = shell_notice, cron_restore, cron_renewal, error_resume,
    attachments_only.
  - `class TriggerCause(NamedTuple)`: `source: TriggerSource | None` (None = ordinary delivery),
    `text: str | None = None`, `status: str | None = None`, `attachment_count: int | None = None`,
    `line_uuid: str | None = None` (class B `cron` / `wakeup`: the JSONL prompt line uuid),
    `source_ref: dict | None = None` (a `NativeMessageRef._asdict()` of the trigger line when known),
    `origin: dict | None = None`, `key: str = ""`. Keys: a delivery → its token; a `command_lifecycle` →
    `command_uuid`; a task notification → `"task:" + task_id`.
  - `classify_delivery(text: str, *, shell_notice: bool, attachment_count: int) -> TriggerSource | None`.
  - `class RootActivityOutcome(NamedTuple)`: `trigger: TriggerCause | None`, `dropped: tuple[TriggerCause, ...]`.
  - `class TurnTriggerTracker(*, track_lifecycle: bool)` — `track_lifecycle=True` only for the SDK Claude agent
    (the only provider with `command_lifecycle`); when `False`, `note_delivery` keeps no in-flight uuid, so the
    state stays bounded on Codex and hybrid (spec §8). Methods:
    - `note_delivery(uuid: str, cause: TriggerCause) -> None`
    - `note_lifecycle(command_uuid: str, state: str, wakeup_source: str | None) -> TriggerCause | None`
      (returns the new announcement when one becomes pending, so the caller can register a line expectation; it
      sets `line_uuid` and `source_ref` of `cron` / `wakeup` itself)
    - `note_task_started(task_id: str, *, main_owned: bool) -> None` (keeps an existing record: a repeated
      `task_started` comes after `_tool_use_parents` was popped and would read `False`)
    - `forget_task(task_id: str) -> None`
    - `note_task_notification(task_id: str, *, status: str | None, summary: str | None) -> None`
    - `on_root_activity(*, opened: bool) -> RootActivityOutcome`

- [ ] **Step 1: Write the failing tests** in `tests/test_turn_trigger_tracker.py` (pure, no DB):

```python
def test_classify_delivery():
    assert classify_delivery("x", shell_notice=True, attachment_count=0) is TriggerSource.SHELL_NOTICE
    assert classify_delivery("<twicc-cron-restart>\n…", shell_notice=False, attachment_count=0) is TriggerSource.CRON_RESTORE
    assert classify_delivery("<twicc:context>\nk: v\n</twicc:context>\n\n<twicc-cron-renewal>\n…", shell_notice=False, attachment_count=0) is TriggerSource.CRON_RENEWAL
    assert classify_delivery("<twicc-resume>You were…</twicc-resume>", shell_notice=False, attachment_count=0) is TriggerSource.ERROR_RESUME
    assert classify_delivery("   ", shell_notice=False, attachment_count=2) is TriggerSource.ATTACHMENTS_ONLY
    assert classify_delivery("hello", shell_notice=False, attachment_count=2) is None
    assert classify_delivery("/review", shell_notice=False, attachment_count=0) is None

def test_continue_drops_all_pending():  # opened=False → trigger None, dropped holds every cause
def test_ordinary_delivery_wins_over_announcement():  # cron announcement + ordinary delivery, opened → None
def test_ordinary_delivery_wins_over_class_a():  # shell notice delivery + ordinary delivery, opened → None
def test_class_a_wins_over_announcement():  # announcement then shell notice delivery, opened → shell_notice
def test_first_announcement_wins():  # two cron announcements → the first; the second in dropped
def test_cause_during_completion_delay_triggers_next_opening():
    # announcement pending, no root activity yet, then on_root_activity(opened=True) → that announcement
def test_no_cause_no_trigger():  # opened=True with nothing pending → None
def test_lifecycle_started_of_twicc_uuid_rearms_delivery_never_unknown():
    # note_delivery("u1", ordinary); on_root_activity(opened=False); note_lifecycle("u1","started",None)
    # → returns None (no announcement) and the delivery is pending again; on_root_activity(opened=True) → None
def test_lifecycle_completed_forgets_uuid():  # after "completed", a "started" of u1 gives UNKNOWN
def test_lifecycle_wakeup_sources():
    # "schedule_wakeup" → CRON with line_uuid=command_uuid and
    # source_ref={"kind": "claude_uuid", "native_id": command_uuid, "turn_id": None}; "loop_wakeup" → WAKEUP (same
    # line_uuid / source_ref); None and an unknown uuid → UNKNOWN (no line_uuid)
def test_repeated_task_started_keeps_the_first_owner_record():
    # note_task_started("t", main_owned=True) then note_task_started("t", main_owned=False) → notification is owned
def test_task_notification_needs_owner_record():
    # not started → ignored; started main_owned=False → ignored; main_owned=True → BACKGROUND_TASK with
    # text=summary, status=status; forget_task before notification → ignored; record removed after notification
def test_pending_cleared_after_each_root_activity():
def test_slash_command_turn_then_merged_notification_has_no_trigger():
    # ordinary delivery, opened → None; then a task notification, on_root_activity(opened=False) → dropped
def test_untracked_lifecycle_keeps_no_inflight_uuid():
    # TurnTriggerTracker(track_lifecycle=False): note_delivery("u1", …) then note_lifecycle("u1", "started", None)
    # → returns None, nothing becomes pending; after on_root_activity the tracker holds no state at all
```

Each test asserts `RootActivityOutcome.trigger` (source, text, line_uuid) and the `dropped` keys exactly.

- [ ] **Step 2: Run** `uv run pytest tests/test_turn_trigger_tracker.py -q` → FAIL (module missing).

- [ ] **Step 3: Implement `src/twicc/agent/turn_triggers.py`**
  - `classify_delivery`: strip `<twicc:context>` blocks with `twicc.context_injection.strip_context_blocks`, then
    test the prefixes `<twicc-cron-restart>`, `<twicc-cron-renewal>`, `<twicc-resume>`; `shell_notice` first;
    `attachments_only` when the stripped text is blank and `attachment_count > 0`.
  - Pending causes: an insertion-ordered dict keyed by `cause.key` (re-noting the same key keeps its first
    position).
  - In-flight delivery uuids (only when `track_lifecycle`): `dict[str, TriggerCause]`, added by `note_delivery`,
    removed on `completed` / `cancelled` (the object dies with its agent). When `track_lifecycle` is `False`, `note_lifecycle`
    returns `None` and does nothing.
  - Owner records: `dict[str, bool]` (task_id → main_owned); `note_task_notification` pops the record and adds a
    pending `BACKGROUND_TASK` cause only when it was `True`.
  - `on_root_activity(opened)`: if not opened → all pending dropped; if opened → any `source is None` → trigger None;
    else first class A; else first announcement. Always clear pending; `dropped` = pending minus the trigger.

- [ ] **Step 4: Run** the same command → PASS.

- [ ] **Step 5: Checkpoint** — files: `src/twicc/agent/turn_triggers.py`, `tests/test_turn_trigger_tracker.py`.
  Commit message on request: `feat(agent): track turn trigger causes until the next root activity`.

---

### Task 3: Line expectations and the trigger writer

**Files:**
- Create: `src/twicc/core/services/timeline_triggers.py`
- Test: `tests/test_timeline_triggers_writer.py`

**Interfaces:**
- Consumes: `TriggerCause`, `TriggerSource` (Task 2); `TurnTriggerData`, kind (Task 1).
- Produces:
  - `class TriggerWrite(NamedTuple)`: `session_id: str`, `project_id: str`, `provider: str`,
    `occurred_at: datetime`, `cause: TriggerCause`, `storage_incarnation: str | None`, `history_epoch: int | None`.
  - `record_turn_trigger(write: TriggerWrite, *, text: str | None) -> TimelineEvent | None` — one
    `record_event_sync` call: kind `TURN_TRIGGER_RECEIVED`, `provider=write.provider`, no `dedupe_key`,
    `origin=RequestOrigin(**cause.origin)` when set else `SYSTEM_ORIGIN`, data = `TurnTriggerData` fields
    (`source_refs=[cause.source_ref]` when set; for `cron` / `wakeup`, `TurnTriggerTracker.note_lifecycle` (Task 2)
    sets `source_ref={"kind": "claude_uuid", "native_id": line_uuid, "turn_id": None}`). Never raises (log and return
    `None`, like `record_event_sync`).
  - `LINE_EXPECTATIONS: LineExpectations` (process singleton, `threading.Lock` inside) with:
    `expect(session_id, line_uuid)`, `discard(session_id, line_uuid)`, `text_for(session_id, line_uuid) -> str | None`,
    `arm(session_id, line_uuid, write: TriggerWrite)`, `has(session_id) -> bool`,
    `discard_many(session_id, line_uuids: Iterable[str])`.
  - `capture_trigger_lines(session_id: str, records: Sequence[tuple]) -> None` — for the live slice.
  - `prompt_text(parsed: dict) -> str` — the prompt text of a JSONL user line, `<twicc:context>` stripped.

- [ ] **Step 1: Write the failing tests** (`@pytest.mark.django_db`):

```python
def test_record_turn_trigger_writes_one_event_with_payload():
    # write with cause BACKGROUND_TASK, text "Background command \"x\" completed (exit code 0)", status "completed"
    # → one TimelineEvent, kind turn_trigger.received, data == {source, text, status, storage_incarnation, history_epoch}
    # (absent fields omitted as the payload registry does), origin actor "system"
def test_record_turn_trigger_uses_captured_origin_for_attachments_only():
def test_record_turn_trigger_makes_no_read():
    # CaptureQueriesContext around the call; ignore SAVEPOINT / RELEASE SAVEPOINT statements (the call opens its own
    # atomic block, a savepoint inside a django_db test — see tests/test_live_sync_session_reads.py:565);
    # assert exactly one INSERT and no SELECT
def test_capture_stores_text_until_armed():
    # expect(s, "u1"); capture_trigger_lines(s, [(item, {"uuid": "u1", "type": "user", "message": {"content": "Scheduled check …"}})])
    # → no event; text_for(s, "u1") == "Scheduled check …"
def test_slice_writes_armed_cron_trigger_once(django_capture_on_commit_callbacks):
    # expect + arm(write) then capture inside django_capture_on_commit_callbacks(execute=True) → one event with the
    # prompt text; the expectation is discarded on commit; a second capture of the same line → still one event
def test_capture_without_expectation_makes_no_query():  # django_assert_num_queries(0)
def test_prompt_text_strips_context_and_joins_text_blocks():
```

- [ ] **Step 2: Run** `uv run pytest tests/test_timeline_triggers_writer.py -q` → FAIL.

- [ ] **Step 3: Implement** `timeline_triggers.py`. `capture_trigger_lines`: return at once when
  `not LINE_EXPECTATIONS.has(session_id)`; for each `(item, parsed)` whose `parsed.get("uuid")` is expected:
  armed → `record_turn_trigger(write, text=prompt_text(parsed))` then
  `transaction.on_commit(lambda: LINE_EXPECTATIONS.discard(...))`; not armed → store the text. The expectation
  ends only on commit (spec §6, "Written means committed").

- [ ] **Step 4: Run** → PASS.

- [ ] **Step 5: Checkpoint** — files: `src/twicc/core/services/timeline_triggers.py`,
  `tests/test_timeline_triggers_writer.py`. Commit message on request:
  `feat(timeline): write turn trigger entries and match cron prompt lines`.

---

### Task 4: Agent wiring — choose at the root activity, write with `turn.started`

**Files:**
- Modify: `src/twicc/agent/base_agent.py` (`__init__` state, `_completion_activity`, new
  `_turn_trigger_note_delivery`, `_turn_trigger_register`, process-end discard)
- Modify: `src/twicc/agent/timeline_hooks.py` (`record_logical_turn_boundary`)
- Test: `tests/test_turn_trigger_opening.py`

**Interfaces:**
- Consumes: Task 2 tracker, Task 3 writer and registry.
- Produces on `BaseAgent`:
  - `self._turn_triggers: TurnTriggerTracker`, `self._turn_trigger_chosen: dict[str, TriggerCause]`
  - `self._turn_triggers = TurnTriggerTracker(track_lifecycle=False)` in `BaseAgent.__init__`; the SDK
    `ClaudeCodeAgent.__init__` (Task 5) replaces it with `track_lifecycle=True`.
  - `_turn_trigger_note_delivery(token: str, text: str, *, shell_notice: bool = False, attachment_count: int = 0,
    source_ref: dict | None = None) -> None`
    (classifies; an ordinary delivery gives `TriggerCause(None, key=token)`; a class A delivery keeps
    `text=strip_context_blocks(text)` for every class A source except `attachments_only` (which keeps
    `attachment_count`), the caller's `source_ref`, and
    `origin=(self._timeline_input_origins.get(token) or capture_origin())._asdict()` for `attachments_only` /
    `error_resume`; then calls `note_delivery`). The caller passes `source_ref`: SDK Claude
    `{"kind": "claude_uuid", "native_id": token, "turn_id": None}` (the token is the line uuid); Codex
    `{"kind": "codex_client", "native_id": submission["client_message_id"] if submission else token, "turn_id": None}`
    (the same expression as its `_timeline_reserve_input` call); hybrid `None`.
  - `_turn_trigger_register(cause: TriggerCause | None) -> None` (calls `LINE_EXPECTATIONS.expect` for a cause with
    `line_uuid`, and adds the uuid to `self._turn_trigger_expected: set[str]`, the uuids this agent registered;
    every discard the agent performs also removes it from that set; a uuid the slice discarded stays there, and a
    later `discard_many` on it is a no-op)
  - `write_opening_trigger(agent, turn_id: str, occurred_at: datetime, scope: tuple[str | None, int | None]) -> None`
    in `timeline_hooks.py`

- [ ] **Step 1: Write the failing tests** (DB; build the agent and manager the way
  `tests/test_timeline_final_messages.py` and `tests/test_timeline_stop_errors.py` do, both exercise
  `record_logical_turn_boundary`):

```python
def test_shell_notice_opening_writes_trigger_after_turn_started():
    # note delivery (shell_notice=True), root activity opens a turn, store the snapshot
    # → events: turn.started then turn_trigger.received(source=shell_notice), same occurred_at, higher id
def test_ordinary_delivery_opening_writes_nothing():
def test_task_notification_after_closed_turn_writes_trigger():  # tracker owner record + notification, opening
def test_continue_root_activity_writes_nothing_and_discards_expectations():
def test_found_turn_started_writes_no_second_trigger():  # second publication of the same snapshot → one trigger
def test_rollback_keeps_trigger_for_retry():  # force the completion transaction to raise once, retry → one trigger
def test_cron_trigger_without_text_arms_expectation_on_commit():
    # chosen cron, no text in LINE_EXPECTATIONS → no trigger event; after commit LINE_EXPECTATIONS is armed
def test_cron_trigger_with_text_writes_in_opening_transaction():
def test_shell_notice_inside_held_turn_then_cron_turn():  # notice merged (continue), later cron opening → cron trigger
def test_two_crons_one_opening_keep_only_the_trigger_expectation():  # the second line uuid is no longer expected
def test_cron_line_never_seen_before_next_opening_loses_trigger():  # next opening discards the armed expectation
def test_trigger_write_failure_does_not_roll_back_turn_started():  # record_turn_trigger raising → turn.started kept
```

Run every test that checks an on-commit effect (`…on_commit`, `test_rollback_keeps_trigger_for_retry`, the
discard checks) inside `django_capture_on_commit_callbacks(execute=True)`: `django_db` tests do not run on-commit
callbacks by themselves.

- [ ] **Step 2: Run** `uv run pytest tests/test_turn_trigger_opening.py -q` → FAIL.

- [ ] **Step 3: Implement**
  - `_completion_activity` (`base_agent.py`): after `self.completion_controller.activity(...)`, compute
    `opened = snapshot.turn_id != previous.turn_id`, call `outcome = self._turn_triggers.on_root_activity(opened=opened)`,
    discard `outcome.dropped` expectations, and when `opened`: discard **every** uuid in
    `self._turn_trigger_expected` except the new trigger's `line_uuid` (this ends any expectation of an earlier turn,
    armed or not, spec §6 "at the next turn opening at the latest"), then store
    `self._turn_trigger_chosen[snapshot.turn_id] = outcome.trigger` when not None.
    Keep it synchronous, before any await (same rule as the existing code there).
  - `record_logical_turn_boundary` (`timeline_hooks.py`): when `kind == TURN_STARTED` and `event is not None`
    (created, not found), call `write_opening_trigger(agent, snapshot.turn_id, occurred_at, scope)` with the
    opening scope `(incarnation, epoch)` from `agent._completion_openings[snapshot.turn_id]`. When the row is
    found (`event is None`), pop `agent._turn_trigger_chosen[snapshot.turn_id]` in `transaction.on_commit` (the
    trigger was handled by the publication that created the row).
  - `write_opening_trigger`: no chosen cause → return. `cron` / `wakeup`: text from `LINE_EXPECTATIONS.text_for`;
    none → `transaction.on_commit(arm)`; else write. Other sources: `record_turn_trigger(write, text=cause.text)`.
    Pop the chosen cause (and, once written, discard its expectation) only in `transaction.on_commit`, so a
    rollback keeps everything for the retry. An armed `cron` / `wakeup` expectation stays in `LINE_EXPECTATIONS`
    until the slice writes it or the next opening discards it (rule above). `occurred_at` of the entry = the
    `turn.started` `occurred_at`.
  - `LINE_EXPECTATIONS.arm` is a no-op when the uuid is no longer expected (the event loop may have discarded it
    while this publication ran on the worker thread): it never re-creates an entry.
  - `_turn_trigger_chosen` is mutated from the worker thread (`on_commit`) and read on the event loop: the event
    loop only reads single keys or iterates a `tuple(...)` copy.
  - Process end: in `_transition_to_dead` (`base_agent.py:1011`), **after** the DEAD state notification has drained
    the completion tasks and **before** the DEAD callback done event is set (a successor agent of the same session
    can start from that callback), call `LINE_EXPECTATIONS.discard_many(self.session_id, self._turn_trigger_expected)`
    — only the uuids this agent registered, never the whole session. Do not clear
    `_turn_trigger_chosen` there (a turn opened just before DEAD is still published by that drain); each process gets a
    new agent object, so the tracker and the chosen map die with it.
  - `write_opening_trigger` never raises: it wraps its body in `try/except Exception` with `logger.exception`, so a
    trigger failure never rolls back the `turn.started` publication.
  - Ephemeral agents: `_enabled(agent)` already disables timeline writes; skip the tracker calls when
    `self.ephemeral` is true.

- [ ] **Step 4: Run** the test file plus `uv run pytest tests -q -k "completion or turn_journal or logical_turn"` → PASS.

- [ ] **Step 5: Checkpoint** — files: `base_agent.py`, `timeline_hooks.py`, the test file. Commit message on request:
  `feat(agent): write the turn trigger with its turn.started`.

---

### Task 5: Claude agent — deliveries, stream announcements, task owners

**Files:**
- Modify: `src/twicc/providers/claude_code/agent/sdk_logger.py` (`patch_client`: always patch `receive_messages`,
  log only when `SDK_LOGGING_ENABLED`)
- Create: `src/twicc/providers/claude_code/agent/raw_stream.py`
- Modify: `src/twicc/providers/claude_code/agent/agent.py` (`start`, `send`, receive loop, `_update_live_tasks`,
  `stop_subagent`)
- Modify: `src/twicc/providers/claude_code/agent/hybrid/agent.py` (`start`, `send`: deliveries only)
- Test: `tests/test_claude_turn_trigger_stream.py`

**Interfaces:**
- Consumes: `BaseAgent._turn_trigger_note_delivery`, `_turn_trigger_register`, tracker methods (Tasks 2, 4).
- Produces: `class CommandLifecycle(NamedTuple)`: `command_uuid: str`, `state: str`, `wakeup_source: str | None`;
  `parse_stream_message(data: dict) -> Message | CommandLifecycle | None` in `raw_stream.py`.

- [ ] **Step 1: Write the failing tests**

```python
def test_parse_stream_message_returns_command_lifecycle():
    data = {"type": "command_lifecycle", "command_uuid": "fcba7307", "state": "started", "wakeup_source": "schedule_wakeup", "uuid": "x", "session_id": "s"}
    assert parse_stream_message(data) == CommandLifecycle("fcba7307", "started", "schedule_wakeup")
def test_parse_stream_message_delegates_other_types():  # a "result" dict → the SDK parse_message result
def test_patch_client_yields_lifecycle_without_debug_logging(monkeypatch):  # SDK_LOGGING_ENABLED False
def test_patch_client_yields_lifecycle_with_debug_logging(monkeypatch, tmp_path):  # True: logged and yielded
def test_send_notes_delivery_with_its_class():  # shell_notice send → pending SHELL_NOTICE; "<twicc-resume>" → ERROR_RESUME
def test_start_notes_delivery():  # start("<twicc-cron-restart>…") → CRON_RESTORE pending, text kept
def test_restart_after_kill_start_notes_delivery():  # the deferred path (_restart_after_kill → start) notes it too
def test_main_monitor_end_inside_held_turn_is_merged():
    # root Monitor task_started (hold) … terminal task_updated, task_notification, then the next root activity
    # continues the still-open turn → no trigger (the owner record exists, but the cause is merged)
def test_lifecycle_started_cron_registers_line_expectation():
def test_owner_record_survives_terminal_task_updated():
    # task_started(local_bash, tool_use_id of a root Bash) → task_updated(status completed) → task_notification
    # → pending BACKGROUND_TASK with summary
def test_subagent_shell_notification_is_ignored():  # tool_use_id whose parent is a subagent tool_use
def test_stopped_subagent_notification_is_ignored():  # stop_subagent then task_notification
def test_resume_orphan_notification_is_ignored():  # task_notification with no task_started in this process
```

Drive `_update_live_tasks` with `SystemMessage(subtype=…, data=…)` the way `tests/test_shell_notice_claude.py` and
`tests/test_background_work.py` do.

- [ ] **Step 2: Run** `uv run pytest tests/test_claude_turn_trigger_stream.py -q` → FAIL.

- [ ] **Step 3: Implement**
  - `raw_stream.py`: `parse_stream_message` returns `CommandLifecycle` for `type == "command_lifecycle"` with a
    string `command_uuid` and `state`, else `claude_agent_sdk._internal.message_parser.parse_message(data)`.
  - `sdk_logger.patch_client`: install the patched `receive_messages` in all cases; it reads raw dicts in order from
    `client._query.receive_messages()`, writes the log line only when enabled, and yields
    `parse_stream_message(data)` when not `None`. In-order with the parsed messages (spec §6).
  - Receive loop (`agent.py`, before `if msg is None`): `if isinstance(msg, CommandLifecycle):` call
    `self._turn_trigger_register(self._turn_triggers.note_lifecycle(msg.command_uuid, msg.state, msg.wakeup_source))`
    and `continue` (never activity).
  - `send` / `start`: call `self._turn_trigger_note_delivery(token, content.user_text if content else text,
    shell_notice=…, attachment_count=len(content.manifest.entries) if content else len(images or ()) + len(documents or ()),
    source_ref={"kind": "claude_uuid", "native_id": token, "turn_id": None})` right after the token is set, before
    any await.
  - `ClaudeCodeAgent.__init__`: `self._turn_triggers = TurnTriggerTracker(track_lifecycle=True)`; pass
    `source_ref` as Task 4 defines. The hybrid agent keeps the base tracker (`track_lifecycle=False`) and passes
    no `source_ref`.
  - `_update_live_tasks`, `task_started` branch, for every task type (agents, workflows, shells and Monitors: one
    rule for all; Monitors, agents and workflows hold the turn, so their end merges into it and gives no trigger in
    practice, spec §4; only background shells open a turn this way): before
    `_new_shell_task` pops `_tool_use_parents`, compute
    `main_owned = tool_use_id in self._tool_use_parents and self._tool_use_parents[tool_use_id][0] is None`
    and call `self._turn_triggers.note_task_started(task_id, main_owned=main_owned)`. `task_notification` branch:
    `self._turn_triggers.note_task_notification(task_id, status=data.get("status"), summary=data.get("summary"))`.
  - `stop_subagent`: call `self._turn_triggers.forget_task(subagent_id)` **before** `await self._client.stop_task(...)`
    (`agent.py:1588`): the `stopped` notification can arrive during that await.
  - Hybrid `send` / `start`: `_turn_trigger_note_delivery` only (no stream, spec §6 Hybrid).

- [ ] **Step 4: Run** the test file and `uv run pytest tests -q -k "shell_notice or live_tasks or sdk_logger or claude_agent"` → PASS.

- [ ] **Step 5: Checkpoint** — files: `raw_stream.py`, `sdk_logger.py`, `agent.py`, `hybrid/agent.py`, the test.
  Commit message on request: `feat(claude): feed turn trigger causes from deliveries and the raw stream`.

---

### Task 6: Codex agent deliveries

**Files:**
- Modify: `src/twicc/providers/codex/agent/agent.py` (`start` near line 816, `send` near line 915)
- Test: `tests/test_codex_turn_triggers.py`

**Interfaces:**
- Consumes: `BaseAgent._turn_trigger_note_delivery` (Task 4).

- [ ] **Step 1: Write the failing tests**

```python
def test_codex_shell_notice_opening_writes_trigger():  # send(shell_notice=True) on an idle agent → one trigger
def test_codex_shell_notice_inside_held_turn_writes_nothing():
def test_codex_error_resume_writes_trigger():
def test_codex_attachments_only_writes_trigger():
def test_codex_hardcoded_command_is_ordinary():  # "/goal x" → no trigger
```

Reuse the Codex agent fixtures of the nearest existing Codex completion test (`grep -ln "note_shell_delivery\|_schedule_turn" tests/`).

- [ ] **Step 2: Run** `uv run pytest tests/test_codex_turn_triggers.py -q` → FAIL.

- [ ] **Step 3: Implement** — in `send` and `start`, call `self._turn_trigger_note_delivery(token, …)` right after
  the token is set and before `_completion_activity()` runs. Attachment count: in `start`, from `captured_content`
  (a new session's first message carries its attachments in `self._initial_content`, `codex/agent/agent.py:856`),
  else `images`; in `send`, from `content.manifest.entries`, else `images`. Pass
  `source_ref={"kind": "codex_client", "native_id": submission["client_message_id"] if submission else token,
  "turn_id": None}`, the same native id as the existing `_timeline_reserve_input` call (in `send`, read
  `submission = kwargs.get("submission")` first: the existing variable is bound only in the non-notice branch).

- [ ] **Step 4: Run** the file and `uv run pytest tests -q -k codex_agent` → PASS.

- [ ] **Step 5: Checkpoint** — files: `codex/agent/agent.py`, the test. Commit message on request:
  `feat(codex): feed turn trigger causes from deliveries`.

---

### Task 7: Live slice hook

**Files:**
- Modify: `src/twicc/providers/compute_base.py` (after the `record_indexed_messages(...)` call near line 4517)
- Test: `tests/test_timeline_triggers_slice.py`

**Interfaces:**
- Consumes: `capture_trigger_lines` (Task 3).

- [ ] **Step 1: Write the failing tests** in `tests/test_timeline_triggers_slice.py`.
  - The two write tests write a Claude root JSONL file whose user line carries a known `uuid` (the cron prompt
    line shape of spec §2: `isMeta`, `turnOrigin: "scheduled"`, string content), register (and, for the first test,
    arm) the expectation for that uuid, then slice the file with `drain_live_sync(compute, session, path)`
    (`tests/live_sync_helpers.py:8`) inside `django_capture_on_commit_callbacks(execute=True)`.
  - The no-statement test uses `slice_query_count` (`tests/test_live_sync_session_reads.py:472`) as it is (its corpus
    has no uuid, so the session expects nothing) and compares its count with the pinned budget.

```python
def test_slice_writes_armed_cron_trigger_once():  # armed expectation, slice with the cron line → one entry
def test_slice_keeps_text_for_unarmed_expectation():
def test_slice_without_expectation_adds_no_statement():
    # slice_query_count("claude_code", "root", tmp_path)[0] == BUDGETS[("claude_code", "root")]
```

- [ ] **Step 2: Run** → FAIL.

- [ ] **Step 3: Implement** — right after `record_indexed_messages(...)`, inside the same transaction:
  `capture_trigger_lines(session.id, updates.message_records)` (before `message_records` is cleared).

- [ ] **Step 4: Run** the file and `uv run pytest tests/test_live_sync_session_reads.py tests/test_prepared_slice_queries.py tests/test_watcher_post_slice_reads.py -q` → PASS
  (`test_live_sync_session_reads.py` pins the slice statement budgets: they must not change).

- [ ] **Step 5: Checkpoint** — files: `compute_base.py`, the test. Commit message on request:
  `feat(watcher): capture expected cron prompt lines in the live slice`.

---

### Task 8: Summaries accept trigger entries

**Files:**
- Modify: `src/twicc/summaries/sources.py` (`_snapshot_data`)
- Test: `tests/test_summaries_turn_triggers.py`

- [ ] **Step 1: Write the failing tests**

```python
def test_trigger_event_with_text_is_a_summary_snapshot():
    # event kind turn_trigger.received, data.text "…" → TimelineSummarySnapshot(key startswith "snapshot:", text)
def test_trigger_event_without_text_is_refused():  # UiMessageError('…', 'backend.summaries.snapshotMessage')
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** — `_snapshot_data` accepts `TURN_TRIGGER_RECEIVED` with a string `data.text` and returns
  `TimelineSummarySnapshot('snapshot:' + _hash([event.id, event.provider, event.session_id]), text,
  event.session_id, (), event.provider)` (no native message key: a trigger has no message identity).
- [ ] **Step 4: Run** the file and `uv run pytest tests -q -k summar` → PASS.
- [ ] **Step 5: Checkpoint** — files: `sources.py`, the test. Commit message on request:
  `feat(summaries): summarize turn trigger entries`.

---

### Task 9: Frontend — wording, chevron, read and summary, filter, chat

**Files:**
- Modify: `frontend/src/utils/timeline/describeEvent.js` (switch near line 321)
- Modify: `frontend/src/utils/timeline/messageSnapshot.js` (`TEXT_ROLES`)
- Modify: `frontend/src/components/timeline/TimelineEventRow.vue` (summary source, speech button `v-if`)
- Modify: `frontend/src/utils/timeline/filters.js` (`FAMILIES`, after `messages`)
- Modify: `frontend/src/utils/chatEvents/history.js` (`selected`)
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`
- Test: `frontend/src/utils/timeline/describeEvent.test.js`, `messageSnapshot.test.js`, `filters.test.js`,
  `rows.test.js`, `frontend/src/utils/chatEvents/history.test.js`, `frontend/src/stores/timelineSpeech.test.js`,
  `frontend/src/components/timeline/TimelineEventRow.test.js`

**Interfaces:**
- Consumes: kind `turn_trigger.received`, `data.source`, `data.text`, `data.status`, `data.attachment_count`.
- i18n keys (flat) with their English and French text (de, es, pt-BR: translate from the English):

| Key | en | fr |
|---|---|---|
| `session.timeline.turnTrigger.cron` | Cron started | Cron démarré |
| `session.timeline.turnTrigger.wakeup` | Scheduled wake-up | Réveil programmé |
| `session.timeline.turnTrigger.backgroundTask` | Background task ended | Tâche de fond terminée |
| `session.timeline.turnTrigger.shellNotice` | TwiCC notice | Notice TwiCC |
| `session.timeline.turnTrigger.cronRestore` | Crons restored | Crons restaurés |
| `session.timeline.turnTrigger.cronRenewal` | Crons renewed | Crons renouvelés |
| `session.timeline.turnTrigger.errorResume` | Resume after error | Reprise après erreur |
| `session.timeline.turnTrigger.attachmentsOnly` | Message with attachments only ({count}) | Message avec pièces jointes seulement ({count}) |
| `session.timeline.turnTrigger.unknown` | Turn started automatically | Tour démarré automatiquement |
| `session.timeline.filters.triggers` | Turn triggers | Déclencheurs de tour |
| `session.timeline.filters.triggersHint` | Cron, wake-up, background task, notice | Cron, réveil, tâche de fond, notice |

- [ ] **Step 1: Write the failing tests**

```js
// describeEvent.test.js
test('turn trigger wording per source', () => {
  for (const [source, key] of [['cron','cron'],['wakeup','wakeup'],['background_task','backgroundTask'],['shell_notice','shellNotice'],['cron_restore','cronRestore'],['cron_renewal','cronRenewal'],['error_resume','errorResume'],['unknown','unknown']]) {
    const vm = describe('turn_trigger.received', { actor: 'system', data: { source } })
    assert.ok(words(vm).includes(i18n.global.t(`session.timeline.turnTrigger.${key}`)))
  }
})
// messageSnapshot.test.js
test('turn triggers show their text like a message', () => assert.ok(showsMessageText('turn_trigger.received')))
// filters.test.js: the existing deepEqual of FAMILIES (lines 20-32) gains
//   { value: 'triggers', label: 'Turn triggers', hint: 'Cron, wake-up, background task, notice' } right after 'messages'
// TimelineEventRow.test.js (per-kind harness near lines 867 and 925): a trigger row with data.text shows the speech
//   button and the summary button (text ≥ SUMMARY_MIN_CHARS); a trigger row without text shows neither
// rows.test.js: a turn whose only inside events are a trigger and nothing else stays visible
// history.test.js: shell_notice and attachments_only triggers are not selected; cron and background_task are
// timelineSpeech.test.js: consume() of a turn_trigger.received row speaks nothing (both final-only modes)
```

- [ ] **Step 2: Run** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/timeline/describeEvent.test.js src/utils/timeline/messageSnapshot.test.js src/utils/timeline/filters.test.js src/utils/timeline/rows.test.js src/utils/chatEvents/history.test.js src/stores/timelineSpeech.test.js src/components/timeline/TimelineEventRow.test.js` → the
  describeEvent, messageSnapshot, filters, history and TimelineEventRow additions FAIL. The `rows.test.js` and `timelineSpeech.test.js`
  additions already PASS: they pin behaviour that needs no change (`withoutEmptyTurns`, the speech allowlist).

- [ ] **Step 3: Implement**
  - `describeEvent.js`: `case 'turn_trigger.received'` → icon per source (`clock` cron, `stopwatch` wakeup,
    `terminal` background_task, `bell` shell_notice, `rotate` cron_restore and cron_renewal, `rotate-right`
    error_resume, `paperclip` attachments_only, `bolt` unknown; all in the free Font Awesome set), label from the keys
    above (`attachmentsOnly` with `{ count: data.attachment_count }`).
  - `TEXT_ROLES['turn_trigger.received'] = 'user'`.
  - `TimelineEventRow.vue`: summary source and `TextToSpeechButton` `v-if` accept
    `row.event.kind === 'turn_trigger.received' && hasMessageText`, in addition to `assistant_message.sent`.
  - `filters.js` `FAMILIES`: `{ value: 'triggers', label: filters.triggers, hint: filters.triggersHint }` after
    `messages`.
  - `history.js` `selected`: also exclude `event.kind === 'turn_trigger.received' && ['shell_notice',
    'attachments_only'].includes(event.data?.source)`.
  - i18n: the keys above in the 5 locales.
  - `timelineSpeech.js` and `native_timeline.py`: no code change (allowlists); the test pins it.

- [ ] **Step 4: Run** the Step 2 command, then `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_filters_sync.py -q` and `cd frontend && node --test src/i18n/index.test.js` → PASS.

- [ ] **Step 5: Checkpoint** — files: listed above. Commit message on request:
  `feat(timeline): show turn triggers in the panel, filters and chat`.

---

### Task 10: Native TTS pin and full verification

**Files:**
- Test: `tests/test_native_tts_timeline.py` (add one test)

- [ ] **Step 1: Write the test** `test_native_reader_ignores_turn_triggers`: a `turn_trigger.received` row with a
  text goes through the native consume path and yields no spoken text. The file's `event()` helper (line 50) sends
  `data={}` for every kind but `assistant_message.sent`: give it an optional `data` parameter and pass
  `{"source": "cron", "text": "Say hello"}` (a trigger payload requires `source`).
- [ ] **Step 2: Run** `uv run pytest tests/test_native_tts_timeline.py -q` → PASS (allowlist), else fix the reader to
  ignore the kind.
- [ ] **Step 3: Full suites** — `cd /home/twidi/dev/twicc-poc && uv run pytest -q` (background, ~11 min) and
  `cd frontend && npm test` → all pass. Then `cd frontend && npm run build` is not needed (no non-HMR bundle touched).
- [ ] **Step 4: Live check (after the owner applies the migration and restarts)** — in a Claude session, ask the
  agent to `CronCreate` a one-shot cron 2 minutes ahead with a prompt "Say hello"; when it fires, the timeline
  panel shows "Cron started" as the first row of the new turn, its first line "Say hello", a chevron, the read and
  summary buttons, and the chat shows the "Cron started" notice line.
- [ ] **Step 5: Checkpoint** — file: the test. Remind the owner: run `migrate`, restart the backend.
