# Codex question state: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the event-log blob of `AsyncQuestionState` with a result-only state (schema 2), so that a Codex session without a question does no question read and no question write on the watcher, live agent, send and timeline paths.

**Architecture:** The rollout source (`SessionItem`) is the log. The row stores ready batches, tombstones, the rare structured sends and a migration-only `legacy_origins`. A TwiCC send carries its origin and admission time in its Codex client id (`tw1-…`). An in-memory live set in the main process decides, without DB access, whether a group must read and write the row. Part A (step 1) is the core: it ships alone and already writes every fact Part B needs. Part B (step 2) removes structured sends on certain facts and adds the readers of the tombstone proofs.

**Tech Stack:** Python 3.13, Django 6 (SQLite WAL, `transaction.on_commit`), asyncio, `orjson`, pytest + pytest-django + pytest-asyncio, Vue 3; frontend tests run with `node --test` (`node:test` + `node:assert/strict`).

**Status:** independent review loop PASS (one reviewer: 3 rounds; a fresh reviewer: 4 rounds, then a dedicated sweep of unbounded repeated work: 2 rounds, PASS), 2026-11-25. Waiting for the owner's go.

**Spec:** [docs/plans/2026-11-24-codex-question-state-design.md](2026-11-24-codex-question-state-design.md) (design v40). Read §5 and §11 before any task. Section numbers below (§5.x, Dx, Fx, "design test N") refer to it.

## Global Constraints

- Owner rules (verbatim intent): only strictly necessary work; no read, write, re-check or retention "forever" because an expected fact never comes; bounded scans; hold the DB writer lock as little as possible; nothing written that is never read.
- Never reintroduce an approach of design §11 (full ledger, journal, retention cleanup, pending entries, caps, E-dead, F9 order, claims, `thread_read`, time horizons, removal before outcome, proof of absence, `live`/`has_batches` columns, widget-off set, `linked` flag, stored `text`, route fields, per-slice or per-load reads, reconcile reading `Project` or taking the writer lock, `sentAt` bound, text-only origin for client-id lines).
- Client id format: `tw1-<origin>-<admission ms, base 36>-<request_id>`, origin code `h` (human), `a` (agent), `i` (internal). Parse with `value.split("-", 3)`.
- Schema: `"schema": 2`. A new row starts its `revision` at `int(time.time())` (Unix seconds), then increments.
- A row exists only for a question session. The migration deletes the rows without batches.
- `revision` moves only when the snapshot content changes (ready batches, a new resolution, a new `also_sent` entry, the widget flag).
- Fact `at` values are ISO 8601 strings everywhere (`_compare` parses strings). Test helpers take a `datetime` and store `.isoformat()`.
- The live set is memory only. Its readers never touch the DB and are plain functions: call them directly from the event loop, never through `sync_to_async`.
- `orjson`, never stdlib `json`. `NamedTuple` for immutable data. No `as` import alias without a real collision.
- Migrations embed their own code: no application import. No index and no rebuild on `SessionItem` / `SessionItemContent`.
- **Async scenarios follow the repo pattern** (`tests/test_codex_async_question_send.py:378-440`): every test this plan writes as `async def test_…` is implemented as a **sync** test (`def test_…`) whose body is `asyncio.run(scenario())`; the setup lines before the first `await` run in the sync body, before `asyncio.run`; inside the coroutine every DB access (setup helpers, `committed_state` is memory and stays direct) goes through `sync_to_async`; the DB writer has **one owner per scenario**: the scenario coroutine wraps its whole body in `async with writer_scope():` (Task A0). `writer_scope()` starts the writer only when `db_writer.is_db_writer_started()` (`db_writer.py:1064`) is false, and stops only a writer it started; `in_flight` and the rewritten `harness.send` use the same `writer_scope()`, so a nested use never starts a second writer (`start_db_writer` raises, `db_writer.py:716-717`) and never stops the scenario's writer. No `@pytest.mark.asyncio`.
- **Query checks see every thread:** `query_log` (Task A0) patches `django.db.backends.utils.CursorWrapper.execute` and `executemany` at class level, so it records the queries of the asgiref executor threads too. Every "no question query" assertion uses `query_log`, never `CaptureQueriesContext(connection)` or `django_assert_num_queries` (those see one thread's connection only), except in purely sync, single-thread service tests (A5, A7).
- Tests that rely on the live set following a write run the commit callbacks: `pytest.mark.django_db(transaction=True)`, or `django_capture_on_commit_callbacks(execute=True)` around each write. View tests are sync tests with `authenticated_client` (`tests/test_async_question_api.py:84-96`).
- Commands: `cd /home/twidi/dev/twicc-poc && uv run pytest …`; lint `cd /home/twidi/dev/twicc-poc && uvx ruff check .`; frontend `cd /home/twidi/dev/twicc-poc/frontend && npm test -- src/utils/<file>.test.js` (one file) or `npm test` (all).
- **No commit.** Each task ends with a checkpoint that lists its files. The owner commits only with the phrase "Commit toutes les modifications qui nous concernent (possiblement tout, à vérifier), et uniquement celles là.", file by file, our hunks only. `src/twicc/cli/run.py` holds an uncommitted diagnostic hunk: never commit it; stage our hunk alone with a patch (`git diff src/twicc/cli/run.py > /tmp/p.diff`, keep our hunk, `git apply --cached /tmp/p.diff`), never `git add -p` (interactive flags are not available).
- Never commit `src/twicc/runtime_diagnostics.py`, `tests/test_runtime_diagnostics.py`, the diagnostic hunk of `src/twicc/cli/run.py`, the README line.
- No `migrate`, no server restart, no package install: the owner runs them. Remind the owner at the end.
- Mutation testing: each run as `ulimit -v 8000000; timeout -k 5 600 <command>`; prove that each mutant landed.

## Review Focus

1. **A page open across the upgrade** keeps a revision up to 8,690 from schema 1. It must still receive the first question of any session. Pinned in Task A7 (`test_new_row_revision_starts_above_old_pages`).
2. **Foreign or malformed `tw1-` client ids** (an outside Codex client, a bad or huge base 36 part, a missing part, a `request_id` with `-`) must read as a bare id (R3 step 3), never crash a slice. Pinned in Task A1 (`test_parse_rejects_malformed_tw1_ids`, `test_parse_keeps_dashes_in_request_id`).
3. **A backend restart with a `prepared` structured send:** its line arrives after the restart and must link it. The live set is built before the watcher starts. Pinned in Task A5 (`test_live_set_loaded_before_orchestrators`) and Task A8 (`test_prepared_send_links_in_live_slice_after_restart`).
4. **A session deleted, then re-synced with the same id,** must not keep a stale live entry. Pinned in Task A5 (`test_deleted_session_leaves_live_set_at_commit`).
5. **TwiCC-built user lines** (`/goal <objective>`, `/goal clear`, `/compact`, `/plan` rebuilt by `transform_inline` with `twiccOriginalContent`) carry no client id and must never answer a question once the extraction reads the stored form. Pinned in Task A2 (`test_twicc_built_user_lines_are_internal`).

## Decisions taken in this plan (inside the design's frame)

| Point | Decision | Reason |
|---|---|---|
| Dismissed tombstone | `request_id` holds the dismissal id; no separate `dismiss_request_id` | Same value, one field. R2 duplicate check reads `status == "dismissed" and request_id == id`. The UI already reads `resolution.request_id` (`asyncQuestions.js:90-91`). Proof rule (Part B): a tombstone's `request_id` proves an accepted send only when `status == "sent"`; an `also_sent` entry proves it whatever the status (design §5.2). |
| Stored structured send | no `origin`, no `origin_source` | A structured send is human by validation (`core/services/async_questions.py:224-225`): written, never read. |
| `also_sent`, `published` | written only when non-empty / true; both written from Part A on | Absent means `[]` / `false`. Part A writes them at runtime, so Part B needs no migration. |
| `legacy_origins` end | every write that leaves no ready batch (`apply_group`, `apply_submission`, `apply_dismissal`) also drops `legacy_origins` | Design §5.2: "it ends with those batches". A linked legacy line is before every later question, so it cannot resolve one. Accepted remainder (same class as D17): an unlinked legacy non-human send whose line arrives only after a new question, once `legacy_origins` is gone, reads by R0. It needs a send in flight across the upgrade, a ready batch at migration resolved before the line, and a new question before the line; the real DB has no ready batch. |
| `rejected` structured send | removed at its first `rejected` write, from Part A on | Its input never left (§5.9); keeping it would keep it forever. The rank guard stays: `rejected` never overrides `uncertain` or `accepted`. |
| User-line extraction | after `transform_inline`, in the same function as the question facts | One call site per path; questions are not changed by the transform. |
| Send outcome | one service pair `send_outcome_needs_write` (memory) + `record_send_outcome` (write) for agent and manager | Today two callers write the same outcome (`agent.py:1203`, `manager.py:459`, `:472`); one decision point removes the double write. |
| Live set loading | loaded at start only; no lazy DB load; `reset_live_set()` gives an empty loaded set | Memory readers stay DB-free and callable from the event loop. |

---

## File map

| File | Role |
|---|---|
| `src/twicc/providers/codex/client_ids.py` (new) | Build and parse the TwiCC client id. Pure. |
| `src/twicc/providers/codex/question_rules.py` (new) | Schema-2 state and rules R0-R7, relevance gate, snapshot shape. Pure, no Django. |
| `src/twicc/providers/codex/async_questions.py` | Keeps question normalization, validation, formatting, answer records, `build_question_boundary`, `_compare`, `_ordered`. Source extraction returns `question` and `user_submission` facts from the stored form. The log reducer goes. |
| `src/twicc/core/services/question_live_set.py` (new) | In-memory live set: load, commit updates, gates, fences, compute hint; Part B: in-flight marks, deferred removal. |
| `src/twicc/core/services/async_questions.py` | Services on the small row: source groups, slice scope, structured prepare and outcome, plain-send outcome, publication, dismiss, widget, reconcile, timeline answers. |
| `src/twicc/core/migrations/0183_async_question_state_schema2.py` (new) | Data migration with embedded legacy fold. |
| `src/twicc/core/services/session_timeline.py` | `record_event_sync_outcome`. |
| `src/twicc/core/services/timeline_messages.py` | Timeline answers gate, publication facts. |
| `src/twicc/providers/compute_base.py` | Extraction after transform; live-slice scope and calls; batch extraction hook; compute-apply call. |
| `src/twicc/providers/codex/compute.py` | Batch extraction with the compute hint. |
| `src/twicc/providers/background_compute_task.py`, `src/twicc/providers/codex/background_compute.py` | Put the compute hint in the command. |
| `src/twicc/providers/codex/agent/manager.py`, `src/twicc/providers/codex/agent/agent.py` | Send path, client id, removed owner lifecycle and recoveries. |
| `src/twicc/providers/db_writer.py` | Drop deleted sessions from the live set at commit. |
| `src/twicc/views.py` | Load and reconcile from memory. |
| `src/twicc/cli/run.py` | Load the live set at start (Part B: bind the loop). |
| `frontend/src/utils/asyncQuestionState.js`, `frontend/src/utils/asyncQuestions.js` | Field-wise snapshot merge, load ids, `also_sent`. |
| `tests/conftest.py` | Reset the live set in `fresh_process_state`. |

---

# Part A — Step 1: the core

After Part A, structured sends are stored, linked, published and removed when rejected; an accepted one stays until Part B removes it at its end (startup check of Task B2 removes every send that Part A left done).

### Task A0: Shared test helpers

**Files:**
- Create: `tests/async_question_rollout.py` — the rollout record builders `record`, `question`, `user`, moved unchanged from `tests/test_codex_async_question_lifecycle.py:21-55`.
- Create: `tests/async_question_helpers.py` — the helpers every later task uses (below).
- Modify: the importers of the lifecycle builders: `tests/test_codex_recompute_persistence.py:231`, `:252`, `tests/test_async_question_integration.py:21`, `tests/test_async_question_mcp_integration.py:105` → `from tests.async_question_rollout import …`.

`tests/async_question_helpers.py` contents (names fixed here; bodies are the implementer's):
- Constants: `AT`, `Q_AT`, `T0` (aware `datetime`s), `SEC = timedelta(seconds=1)`, `FIXED_AT` (the admission time of every helper-made structured send).
- Fact and state builders (ISO `at` strings): `question(item_id, *, line=None, at=Q_AT)`, `user(item_id, *, line, at=AT, origin="human", client_id=None)`, `ready(item_id, *, line, at=Q_AT)`, `tombstone(item_id, status, request_id, *, also_sent=())`, `send(request_id, *, status, batch_ids=(), excluded=(), at=FIXED_AT, published=False)` (`client_message_id = cid(request_id)`), `boundary(at, *, line=None, batch_ids=(), excluded=())`, `state_with(*items, legacy=None, revision=1)`.
- `cid(request_id) -> str` = `build_client_id("human", FIXED_AT, request_id)`. Every helper-made structured send uses it. Legacy client ids in the migration tests and `legacy_origins` keys stay bare strings (`"cid-a"`, `"cid-r2"`), as old lines carry bare UUIDs.
- Service builders (writer-free, inside `django_capture_on_commit_callbacks(execute=True)`): `open_question(sid, item_id, *, line, at=Q_AT)`, `resolve(sid, item_id, *, request_id=None)` (an outside human line after it), `dismiss(sid, item_id)`, `prepare_structured(sid, request_id, *, batch_ids, answers=None, attachments_only=False)` (calls `prepare_question_send` with `client_id=cid(request_id)`, `at=FIXED_AT.isoformat()`), `accept(sid, request_id)`, `structured_submission(request_id)`, `plain_submission(request_id, *, origin, admitted=AT)`, `put_state(sid, state)` (live set only), `store_row(sid, state)` (row only), `store_rows(sid, rows)`, `user_row(line, text, *, client_id=None, timestamp=None)`.
- Spies and fixtures: `query_log` (patches `CursorWrapper.execute`/`executemany` at class level for the test, every thread; `.count(substring)`, `.clear()`, `.sql` list), `table_count(ctx, verb, table)` (single-thread `CaptureQueriesContext` checks only), `broadcasts` (patches `publish_question_snapshot_on_commit` to append its payload), `spy(monkeypatch, module, name)` (records each call's keyword arguments, then calls through), `writer_scope()` (async context manager, see Global Constraints; it also replaces the `start_db_writer`/`stop_db_writer` pair of `harness.send`, `tests/test_codex_async_question_send.py:76-93`), `raises_code(code)` (a context manager: `pytest.raises(SendDeliveryError)` then `assert error.value.code == code`; `SendDeliveryError`'s message is free text, `agent/exceptions.py:22`), `outcome_writes` (`spy` on `async_questions.record_send_outcome`), `drain_scheduled_removals()` (awaits until no `removal_pending` remains and the scheduled tasks finished).

- Rollout lines and timeline (built on the `live_session` fixture and `f.message(...)`/`f.append(...)`/`f.events()` of `tests/test_timeline_messages.py`, and on `tests/test_codex_recompute_persistence.py`): `question_line(item_id, *, at=Q_AT)`, `user_line(text, *, client_id=None, at=AT, timestamp=None)`, `assistant_line(text)`, `turn_end_line()`, `goal_line()`, `timeline_event_answers(sid)` (the `answers` of the session's `user_message.sent` events), `user_dedupe_key(session, records)` (the `msg:` key `_capture` computes from `_canonical`, `timeline_messages.py:303`, `:314-322`), `precreate_user_message_event(sid, line)` (`record_event_sync` with that key), `saved_turn_end_with_ref(sid, ref)` (a `turn.ended` event with `data={"message_refs": [ref._asdict()]}`, as `tests/test_timeline_messages.py:244-256` does).
- Session state: `tombstone_session(sid, item_ids)` (opens then resolves each), `resolve_by_outside_line(sid, item_id)`, `set_widget(sid, enabled)`, `make_rows(ids)`, `record_calls(monkeypatch, [(module, name), …])` (an ordered list of the calls), constants `ANSWER_Q1`, `AT2`, `BEFORE_TIMELINE_SINCE`, `CLAUDE_URL`; `extract_spy` (records the facts the Codex extraction hooks return: `.user_facts`).

- [ ] **Step 1:** create both modules and move the builders; run `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_recompute_persistence.py tests/test_async_question_integration.py tests/test_async_question_mcp_integration.py -q` → same results as before the move.
- [ ] **Step 2: Checkpoint** — files: the two new modules, the four importers.

### Task A1: TwiCC client id

**Files:**
- Create: `src/twicc/providers/codex/client_ids.py`
- Test: `tests/test_codex_client_ids.py`

**Interfaces:**
- Produces:
  - `ORIGIN_CODES: dict[str, str] = {"human": "h", "agent": "a", "internal": "i"}`
  - `class ParsedClientId(NamedTuple): origin: str; admitted_at: datetime; request_id: str` (`origin` is `"human"`, `"agent"` or `"internal"`)
  - `def admission_instant() -> datetime` — `datetime.now(UTC)` truncated to the millisecond.
  - `def build_client_id(origin: str, admitted_at: datetime, request_id: str) -> str` — raises `ValueError` for an unknown origin or an empty `request_id`.
  - `def parse_client_id(value: object) -> ParsedClientId | None`
  - `def client_boundary(parsed: ParsedClientId) -> dict` — `{"at": parsed.admitted_at.isoformat(), "line": None, "batch_ids": [], "excluded_batch_ids": []}`.
- Milliseconds use integer arithmetic only: `ms = (admitted_at - EPOCH) // timedelta(milliseconds=1)`, `admitted_at = EPOCH + timedelta(milliseconds=ms)`, `EPOCH = datetime(1970, 1, 1, tzinfo=UTC)`. Base 36 uses `0-9a-z`, lower case. `parse_client_id` returns `None` on `ValueError`, `OverflowError` or `OSError`.

- [ ] **Step 1: Write the failing tests**

```python
AT = datetime(2026, 11, 25, 10, 0, 0, 123000, tzinfo=UTC)

def test_build_and_parse_round_trip():
    value = build_client_id("agent", AT, "req-1")
    assert value == f"tw1-a-{to_base36((AT - EPOCH) // timedelta(milliseconds=1))}-req-1"
    assert parse_client_id(value) == ParsedClientId("agent", AT, "req-1")

def test_parse_keeps_dashes_in_request_id():
    assert parse_client_id(build_client_id("human", AT, "4f1c-77-aa")).request_id == "4f1c-77-aa"

@pytest.mark.parametrize("value", [None, 12, "", "tw1", "tw1-h", "tw1-h-zz", "tw1-x-1abc-req",
    "tw1-h-!!-req", "tw1-h-1abc-", "tw2-h-1abc-req", "tw1-h-zzzzzzzzzzzzzz-r",
    "8f9e3c2a-1111-2222-3333-444455556666"])
def test_parse_rejects_malformed_tw1_ids(value):
    assert parse_client_id(value) is None

def test_admission_instant_is_millisecond_precision():
    assert admission_instant().microsecond % 1000 == 0

def test_client_boundary_has_no_selection():
    parsed = parse_client_id(build_client_id("human", AT, "r"))
    assert client_boundary(parsed) == {"at": AT.isoformat(), "line": None, "batch_ids": [], "excluded_batch_ids": []}
```

`to_base36` is a test-local helper.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_client_ids.py -q`
Expected: FAIL with `ModuleNotFoundError: twicc.providers.codex.client_ids`.

- [ ] **Step 3: Implement `client_ids.py`.**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_client_ids.py -q`
Expected: PASS.

- [ ] **Step 5: Checkpoint** — files: `src/twicc/providers/codex/client_ids.py`, `tests/test_codex_client_ids.py`. No commit.

### Task A2: Source extraction from the stored form (R0)

**Files:**
- Modify: `src/twicc/providers/codex/async_questions.py:66-212` (`question_fact`, `extract_async_question_facts`)
- Test: `tests/test_codex_question_extraction.py` (new)

**Interfaces:**
- Consumes: `has_sender_header`, `SHELL_NOTICE_HEADER` (`src/twicc/cli/_drop_request/sender_header.py:44`, `:115`); `user_message_text` (`codex/canonical.py:66`).
- Produces:
  - `def classify_user_text(record: dict) -> str` — `"human"`, `"agent"` or `"internal"` for a stored (already transformed) user record.
  - `def user_client_id(record: dict) -> str | None` — the `client_id`/`clientId` of a `UserMessage` item (same read as `core/services/message_sources.py:15`).
  - `def is_question_record(record: dict) -> bool` — an `AgentMessage` item with `delivery == "async"`.
  - `def extract_async_question_facts(record: dict, *, line: int, user_lines: bool = True) -> list[QuestionFact]` — at most one fact: a `question` fact (`key="question:<item_id>"`, `data={"source": "jsonl", "questions": [...]}`), or, when `user_lines` is true, a `user_submission` fact (`key="user:<item_id>"`, `data={"origin", "source_item_id", "client_message_id"?}`). No `turn_end`, no `history_context`, no `status`, no `internal_successor`.

R0 order for `classify_user_text` (text = `user_message_text(record)`, stripped):
1. `isinstance(record.get("twiccOriginalContent"), dict)` → `"internal"` (TwiCC-built lines: `codex/compute.py:4058-4067`, `codex/canonical.py:208`, `:216`; today's rule `codex/async_questions.py:166-171`).
2. `record.get("twiccPlanCommand")` is true: remove a leading `"/plan"` and one following space before the next checks (`codex/compute.py:4224-4242`).
3. Text starts with `SHELL_NOTICE_HEADER` → `"internal"`.
4. `has_sender_header(text)` → `"agent"`.
5. Today's internal markers (`<twicc-resume>`, `<codex_internal_context source="goal">`, `/compact`, `/plan`, `/goal clear`, `Retry the exact action I just approved.`) → `"internal"`.
6. Legacy `Message Type:` + `\nSender:` → `"agent"`.
7. Else `"human"`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("text,origin", [
    (":: message from session `x`\n\nhi", "agent"),
    (":: message via `x`\n\nhi", "agent"),
    (":: notice from TwiCC\n\nshell ended", "internal"),
    ("<twicc-resume>retry</twicc-resume>", "internal"),
    ("Message Type: x\nSender: y", "agent"),
    ("plain reply", "human"),
])
def test_classify_user_text(text, origin):
    assert classify_user_text(stored_user(text)) == origin

def test_plan_prefix_on_prompt_stays_human():
    assert classify_user_text(stored_user("/plan", plan=True)) == "human"
    assert classify_user_text(stored_user("/plan fix it", plan=True)) == "human"

@pytest.mark.parametrize("raw", [goal_set_record("fix it"), goal_clear_record(), compact_record()])
def test_twicc_built_user_lines_are_internal(codex_compute, raw):        # Review Focus 5
    codex_compute.transform_inline(raw, session_id="s", line_num=7)
    assert extract_async_question_facts(raw, line=7)[0].data["origin"] == "internal"

def test_header_after_context_block_and_manifest_is_agent(codex_compute):  # design test 6
    record = raw_user_with_context_and_manifest(":: message from session `x`\n\nhi")
    codex_compute.transform_inline(record, session_id="s", line_num=5)
    assert extract_async_question_facts(record, line=5)[0].data["origin"] == "agent"

def test_no_journal_facts():
    for record in (task_started(), task_complete(), turn_aborted(), goal_updated()):
        assert extract_async_question_facts(record, line=3) == []

def test_user_lines_flag_skips_user_records():
    assert extract_async_question_facts(stored_user("hi"), line=4, user_lines=False) == []
    assert extract_async_question_facts(question_record("q1"), line=4, user_lines=False)[0].kind == "question"
```

Helpers: `stored_user(text, *, client_id=None, plan=False)` builds the canonical `event_msg`/`item_completed` `UserMessage` shape; the `*_record()` helpers build the raw shapes that `codex/compute.py:4040-4070` rewrites (copy them from `tests/test_codex_goal_context.py`); `codex_compute` = `CodexSessionCompute()`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_question_extraction.py -q`
Expected: FAIL (`classify_user_text` missing; journal facts still returned).

- [ ] **Step 3: Implement.** Remove the `turn/completed` and `task_complete` branches of `question_fact`, the `history_context` and `turn_aborted` blocks of `extract_async_question_facts`, and the `_goal_*` imports. `question_fact` keeps the `question` branch only.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_question_extraction.py -q`
Expected: PASS.

- [ ] **Step 5: Checkpoint** — files: `src/twicc/providers/codex/async_questions.py`, `tests/test_codex_question_extraction.py`.

### Task A3: Schema-2 rules engine

**Files:**
- Create: `src/twicc/providers/codex/question_rules.py`
- Modify: `src/twicc/providers/codex/async_questions.py:309-317` (`_compare`: drop the `rollout_id` branch; no producer sets it, design §5.2)
- Test: `tests/test_codex_question_rules.py`

**Interfaces:**
- Consumes: `QuestionFact`, `_compare`, `_ordered` (`codex/async_questions.py`); `parse_client_id`, `client_boundary` (Task A1).
- Produces:
  - `SCHEMA = 2`
  - `def new_state(revision: int) -> dict` — `{"schema": 2, "revision": revision, "batches": {}, "sends": {}, "legacy_origins": {}}`.
  - `class Submission(NamedTuple): request_id: str | None; boundary: dict; structured: bool = False` (`boundary` keys: `at`, `line`, `batch_ids`, `excluded_batch_ids`).
  - `class GroupResult(NamedTuple): state: dict; changed: bool; snapshot_changed: bool; resolutions: dict[str, dict]` — `resolutions`: the tombstones this group created or changed, as `{item_id: {"status", "request_id", "also_sent"?}}`.
  - `SourceScan = Callable[[int, Callable[[int, datetime | None], bool]], Iterator[QuestionFact]]` — args: the question line, and a `stop(line_num, timestamp)` predicate; yields stored user facts outside the current group in line order.
  - `def ready_batches(state: dict) -> list[dict]` — ready batches in `_ordered` order.
  - `def send_by_client_id(state: dict, client_id: str | None) -> dict | None`
  - `def submission_of_line(state: dict, fact: QuestionFact) -> tuple[Submission | None, bool]` — R3; the bool tells that a structured send was linked (its status set to `accepted` in `state`, which the caller owns).
  - `def eligible(batch: dict, submission: Submission) -> bool` — today's `_eligible` (`codex/async_questions.py:446-458`) on the boundary.
  - `def apply_group(state: dict, facts: list[QuestionFact], *, scan: SourceScan | None = None) -> GroupResult`
  - `def apply_submission(state: dict, submission: Submission) -> GroupResult` — R5 as a one-submission group.
  - `def apply_dismissal(state: dict, item_id: str, request_id: str) -> GroupResult` — R2, then the legacy end (no ready batch left → drop `legacy_origins`); raises `UiMessageError("async_questions_stale", "backend.questions.stale")` for an unknown batch, `UiMessageError("async_questions_invalid", "backend.questions.invalid")` when `request_id` already dismissed another batch; a tombstone of the same batch returns the state unchanged.
  - `def relevant_facts(state: dict | None, facts: list[QuestionFact]) -> list[QuestionFact]` — the memory gate of §5.7 (rows 1-2).
  - `def snapshot_of(state: dict | None, *, widget_enabled: bool | None, item_ids: Iterable[str] | None = None, resolutions: dict | None = None) -> dict` — `{"revision", "batches", "resolutions"}` plus `"widget_enabled"` when not `None`. `item_ids` selects tombstones; `resolutions` passes a group's new ones; neither gives none.

Shapes (exact):
- Ready batch: `{"item_id", "turn_id", "at", "line", "status": "ready", "questions"}`.
- Tombstone: `{"item_id", "status": "sent" | "dismissed", "request_id"}` (+ `"also_sent": [...]` only when non-empty).
- Structured send (key `request_id`): `{"request_id", "client_message_id", "boundary", "status", "answer_records"?, "typed_text"?, "published"?}` (`published` only when true).

`apply_group` algorithm (the order matters; the rest follows the signatures):

```python
def apply_group(state, facts, *, scan=None):
    work = _Work(state)                      # copy-on-write: copies the top dicts AND each batch/send dict before changing it
    ordered = _ordered([fact._asdict() for fact in facts])
    moved = _pre_pass(work, ordered)         # ready batch matched by item_id: update line, at, turn_id; first questions win
    best: dict[str, Submission] = {}         # group-local earliest candidate per item_id (R7)
    late: list[Submission] = []              # structured submissions that lost a selected batch (R5 also_sent)
    opened = linked = False
    for fact in ordered:
        if fact["kind"] == "question":
            item_id = fact["item_id"]
            if item_id in work.batches:      # R1: ready or tombstone, never reopens
                continue
            work.open(fact); opened = True
            for send in work.sends.values():               # R1 (a): accepted structured sends
                if send["status"] == "accepted":
                    _consider(best, late, work.batches[item_id], Submission(send["request_id"], send["boundary"], True))
            if scan is not None and fact["line"] is not None:   # R1 (b): stored lines outside the group
                for row in scan(fact["line"], _stop_after(best, item_id)):
                    submission, did_link = submission_of_line(work, row)
                    linked |= did_link
                    if submission is not None:
                        _consider(best, late, work.batches[item_id], submission)
        elif fact["kind"] == "user_submission":
            submission, did_link = submission_of_line(work, QuestionFact(**fact))
            linked |= did_link
            if submission is not None:
                _apply_to_ready(work, best, late, submission)
    resolutions = work.resolve(best)         # tombstones; then R5 also_sent for `late`
    work.end_legacy_origins_if_no_ready()    # Decision: no ready batch left -> drop legacy_origins
    return work.result(moved=moved, opened=opened, linked=linked, resolutions=resolutions)
```

- `_consider(best, late, batch, submission)`: when `eligible(batch, submission)`, keep the submission whose boundary is earliest by `_compare`. A structured submission that names the batch in its `batch_ids` and is not (or no longer) the best for it goes to `late` for that batch: the loser, or the previous best when an earlier submission displaces it.
- `_apply_to_ready(work, best, late, submission)`: `_consider` on every ready batch; a structured submission whose `batch_ids` name a tombstone goes to `late` for that tombstone.
- `work.resolve(best)`: each candidate becomes a tombstone `{"item_id", "status": "sent", "request_id": submission.request_id}`; each `late` entry appends its `request_id` to the tombstone's `also_sent` (no duplicates).
- `_stop_after(best, item_id)` returns `stop(line_num, timestamp)`: true when a candidate exists and the row is after it (`line_num > candidate.boundary["line"]` when the candidate has a line; else `timestamp > _time(candidate.boundary["at"])`, both aware `datetime`s; a `None` timestamp never stops).
- `submission_of_line` (R3): (1) `send_by_client_id` is `prepared`/`uncertain` → copy it, set `status = "accepted"`, return `(Submission(request_id, boundary, True), True)`; `accepted` → `(None, False)`. (1b) client id in `legacy_origins` → `(None, False)`. (2) `parse_client_id` → `h` gives `Submission(request_id, client_boundary(parsed))`, `a`/`i` give `(None, False)`. (3) `data["origin"] == "human"` → `Submission(None, {"at": fact.at, "line": fact.line, "batch_ids": [], "excluded_batch_ids": []})`.
- `work.result`: `snapshot_changed = moved or opened or bool(resolutions)`; `changed = snapshot_changed or linked or <legacy_origins dropped>`; when `snapshot_changed`, `revision += 1`. An unchanged group returns the input `state` object itself. The input `state` and its nested dicts are never mutated.
- `apply_submission` runs `_apply_to_ready` + `resolve` + the legacy end on one submission.

`relevant_facts(state, facts)` (memory gate; `state` is the committed state from the live set, `None` when the session has no row):
1. Positions: start from the committed ready batches; every `question` fact of the group that names a ready batch overrides its `line`/`at` (pre-pass in memory).
2. A `question` fact is relevant when its `item_id` is unknown, or when it moves a ready batch.
A `user_submission` fact is relevant when point 3 **or** point 4 holds (they are not exclusive):
3. At least one new question is relevant, and the fact's `line` ≥ the smallest new question line.
4. Its client id is a `prepared`/`uncertain` structured send; or when (it is not a structured send, not in `legacy_origins`, its R3 origin is human) and a ready batch (with the positions of point 1) is not after its boundary (`_compare(batch, boundary) <= 0`).

- [ ] **Step 1: Write the failing tests** (design test numbers in comments)

```python
def test_question_opens_ready_batch_and_bumps_revision():
    result = apply_group(new_state(100), [question("q1", line=10)])
    assert result.state["batches"]["q1"]["status"] == "ready" and result.state["revision"] == 101
    assert result.changed and result.snapshot_changed

def test_known_item_never_reopens():                                     # 12
    state = state_with(tombstone("q1", "sent", "r1"))
    result = apply_group(state, [question("q1", line=10)])
    assert result.state is state and not result.changed

def test_human_line_resolves_with_its_position():
    result = apply_group(state_with(ready("q1", line=10)), [user("u1", line=12, origin="human")])
    assert result.resolutions == {"q1": {"status": "sent", "request_id": None}}

@pytest.mark.parametrize("origin", ["agent", "internal"])
def test_non_human_lines_resolve_nothing(origin):                         # 6
    assert apply_group(state_with(ready("q1", line=10)), [user("u1", line=12, origin=origin)]).resolutions == {}

def test_tw1_line_uses_admission_time_steer_race():                      # 4 (F7)
    state = state_with(ready("q1", line=10, at=AT + SEC))
    line = user("u1", line=12, origin="human", client_id=build_client_id("human", AT, "r1"))
    assert apply_group(state, [line]).resolutions == {}

def test_tw1_agent_line_without_header_resolves_nothing():               # 5
    line = user("u1", line=12, origin="human", client_id=build_client_id("agent", AT, "r1"))
    assert apply_group(state_with(ready("q1", line=10, at=AT - SEC)), [line]).resolutions == {}

def test_earliest_submission_wins_inside_a_group():                       # R7
    late_line = user("u1", line=12, at=Q_AT + 5 * SEC, origin="human")
    early_tw1 = user("u2", line=13, at=Q_AT + 6 * SEC, origin="human",
                     client_id=build_client_id("human", Q_AT + SEC, "r2"))
    result = apply_group(state_with(ready("q1", line=10, at=Q_AT)), [late_line, early_tw1])
    assert result.resolutions["q1"]["request_id"] == "r2"   # no common line: `at` decides, Q_AT+1s < Q_AT+5s

def test_tombstone_is_final():                                            # D13
    state = state_with(tombstone("q1", "dismissed", "d1"))
    assert apply_group(state, [user("u1", line=12, origin="human")]).state is state

def test_prepared_structured_send_links_at_its_line():                    # 8
    state = state_with(ready("q1", line=10), send("r1", status="prepared", batch_ids=["q1"]))
    result = apply_group(state, [user("u1", line=12, origin="human", client_id=cid("r1"))])
    assert result.state["sends"]["r1"]["status"] == "accepted" and state["sends"]["r1"]["status"] == "prepared"
    assert result.resolutions["q1"]["request_id"] == "r1"

def test_excluded_batch_is_not_resolved_by_its_send():                    # 17
    state = state_with(ready("q1", line=10), send("r1", status="prepared", batch_ids=[], excluded=["q1"]))
    assert apply_group(state, [user("u1", line=12, client_id=cid("r1"))]).resolutions == {}

def test_pre_pass_keeps_batch_ready_after_renumbering():                  # 14
    state = state_with(ready("q1", line=40))
    result = apply_group(state, [question("q1", line=30), user("u0", line=20, origin="human")])
    assert result.state["batches"]["q1"] == {**state["batches"]["q1"], "line": 30}
    assert state["batches"]["q1"]["line"] == 40                           # input not mutated

def test_new_question_scans_stored_lines_and_stops_at_first_reply():      # 9
    seen = []
    def scan(after_line, stop):
        for row in [user("u1", line=12, origin="agent"), user("u2", line=13, origin="human"),
                    user("u3", line=14, origin="human")]:
            if stop(row.line, None): return
            seen.append(row.line); yield row
    result = apply_group(new_state(1), [question("q1", line=10)], scan=scan)
    assert result.resolutions["q1"]["request_id"] is None and seen == [12, 13]

def test_accepted_structured_send_resolves_new_older_question():         # R1 (a); protocol :709
    state = state_with(send("r1", status="accepted", batch_ids=[], at=Q_AT + SEC))
    assert apply_group(state, [question("q1", at=Q_AT)]).resolutions["q1"]["request_id"] == "r1"
    assert apply_group(state, [question("q2", at=Q_AT + 2 * SEC)]).resolutions == {}

def test_displaced_structured_best_goes_to_also_sent():                    # R5, R7
    state = state_with(ready("q1", line=10, at=Q_AT), send("r1", status="prepared", batch_ids=["q1"], at=Q_AT + 5 * SEC))
    early = user("u2", line=13, origin="human", client_id=build_client_id("human", Q_AT + SEC, "r2"))
    result = apply_group(state, [user("u1", line=12, client_id=cid("r1")), early])
    assert result.resolutions["q1"] == {"status": "sent", "request_id": "r2", "also_sent": ["r1"]}

def test_send_on_resolved_batch_is_listed_in_also_sent():                 # 24, 31
    state = state_with(tombstone("q1", "sent", "r0"))
    result = apply_submission(state, Submission("r1", boundary(AT, batch_ids=["q1"]), True))
    assert result.state["batches"]["q1"]["also_sent"] == ["r1"] and result.snapshot_changed

def test_legacy_origins_end_when_no_ready_batch_remains():                # 20
    state = state_with(ready("q1", line=10), legacy={"cid-a": "agent"})
    result = apply_group(state, [user("u1", line=12, origin="human")])
    assert result.state["legacy_origins"] == {}
    assert apply_group(state, [user("u2", line=13, origin="human", client_id="cid-a")]).resolutions == {}
    assert apply_dismissal(state, "q1", "d1").state["legacy_origins"] == {}

def test_dismissal_rules():                                               # R2
    state = state_with(ready("q1", line=10))
    result = apply_dismissal(state, "q1", "d1")
    assert result.resolutions == {"q1": {"status": "dismissed", "request_id": "d1"}}
    assert apply_dismissal(result.state, "q1", "d1").state is result.state
    with pytest.raises(UiMessageError, match="async_questions_invalid"):
        apply_dismissal(state_with(ready("q2", line=11), tombstone("q1", "dismissed", "d1")), "q2", "d1")
    with pytest.raises(UiMessageError, match="async_questions_stale"):
        apply_dismissal(new_state(1), "q9", "d2")

def test_relevant_facts_gate():                                            # 1, 2, 19
    assert relevant_facts(None, [user("u1", line=5, origin="human")]) == []
    ready_state = state_with(ready("q1", line=10))
    assert relevant_facts(ready_state, [user("u1", line=5, origin="human")]) == []
    assert relevant_facts(ready_state, [user("u1", line=12, origin="agent")]) == []
    assert len(relevant_facts(ready_state, [user("u1", line=12, origin="human")])) == 1
    assert relevant_facts(state_with(tombstone("q1", "sent", "r")), [question("q1", line=10)]) == []
    new_group = [user("u0", line=8, origin="human"), question("q2", line=9), user("u2", line=11, origin="human")]
    assert [f.key for f in relevant_facts(None, new_group)] == ["question:q2", "user:u2"]
    moved = [question("q1", line=4), user("u1", line=6, origin="human")]  # batch moved from 10 to 4
    assert [f.key for f in relevant_facts(ready_state, moved)] == ["question:q1", "user:u1"]
    ready_at_5 = state_with(ready("q1", line=5), send("r1", status="prepared", batch_ids=["q1"]))
    mixed = [user("u1", line=20, origin="human"), user("u2", line=21, client_id=cid("r1")), question("q2", line=22)]
    assert [f.key for f in relevant_facts(ready_at_5, mixed)] == ["user:u1", "user:u2", "question:q2"]   # point 3 OR 4

def test_snapshot_of_selects_asked_resolutions():                          # 10
    state = state_with(ready("q2", line=20), tombstone("q1", "sent", "r1"), tombstone("q0", "sent", "r0"))
    snap = snapshot_of(state, widget_enabled=True, item_ids=["q1", "zz"])
    assert snap["resolutions"] == {"q1": {"status": "sent", "request_id": "r1"}}
    assert [b["item_id"] for b in snap["batches"]] == ["q2"]
    assert snapshot_of(None, widget_enabled=False) == {"revision": 0, "batches": [], "resolutions": {}, "widget_enabled": False}
```

Helpers: `tests/async_question_helpers.py` (Task A0).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_question_rules.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `question_rules.py`** and the `_compare` change.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_question_rules.py -q`
Expected: PASS.

- [ ] **Step 5: Checkpoint** — files: `src/twicc/providers/codex/question_rules.py`, `src/twicc/providers/codex/async_questions.py`, `tests/test_codex_question_rules.py`.

### Task A4: Data migration to schema 2

**Files:**
- Create: `src/twicc/core/migrations/0183_async_question_state_schema2.py` (depends on `("core", "0182_session_daily_created_index")`)
- Test: `tests/test_async_question_schema2_migration.py`

**Interfaces:**
- Produces (module level, importable with `importlib.import_module("twicc.core.migrations.0183_async_question_state_schema2")`):
  - `def convert_legacy_state(legacy: dict) -> dict | None` — `None` when the legacy state has no batch (row deleted). A state already at `schema: 2` is returned unchanged.
  - `def forwards(apps, schema_editor) -> None` — reads the row ids first (`values_list("id", flat=True)`), then loads, converts and saves one row at a time (no write while a queryset iterator is open); deletes the rows whose conversion is `None`. Reverse: `migrations.RunPython.noop` with a comment: the journal cannot be restored.

`convert_legacy_state` embeds copies of today's `_time`, `_compare`, `_ordered`, `_merge_fact`-free `_submissions`, `_eligible` and the batch loop of `reduce_question_state` (`codex/async_questions.py:305-550`), without `_reconstruct_question_history` (F1: same batches):
1. Replay: batches as today (`status`, `resolved_request_id`).
2. Ready (or legacy `collecting`) batch → schema-2 ready shape. `sent`/`dismissed` → tombstone with `request_id = resolved_request_id`.
3. Kept sends — a `send:*` fact with origin `human` (non-human sends go to `legacy_origins` only, step 5; today `_submissions` skips them, `codex/async_questions.py:434`), with `boundary.batch_ids` non-empty or `answer_records`, whose status is neither `rejected` nor `not_admitted`, and whose end has not come: (`prepared`/`uncertain` and no `source_item_id`), or (`answer_records` non-empty and no `source_item_id`), or (an `excluded_batch_ids` entry still ready). Copy `request_id`, `client_message_id`, `boundary` (without `settled_turn_ids`/`group_ids`), `status`, `answer_records`, `typed_text`; set `"published": True` when `source_item_id` is set or `answer_records` is empty. Drop `text`, `origin`, `origin_source`, `target_turn_id`, `delivery_route`, `source_item_id`.
4. `also_sent`: an `accepted` human `send:*` with `batch_ids` whose selected batch is a `sent` tombstone with another `request_id` → append its `request_id` to that tombstone's `also_sent`.
5. `legacy_origins`: when a ready batch exists, every `send:*` with origin `agent`/`internal` that is not linked (no `source_item_id`), or whose linked `user:` fact line is after the earliest ready batch line → `client_message_id → origin`.
6. Keep `revision`. Drop `facts`, fences.

- [ ] **Step 1: Write the failing tests**

```python
def test_rows_without_batches_are_deleted():                              # 50
    assert MIGRATION.convert_legacy_state({"schema": 1, "revision": 9, "facts": {"user:u": USER_FACT}, "batches": {}}) is None

def test_resolved_batches_become_tombstones_with_same_request_id():       # 11
    legacy = legacy_state(question("q1", line=10), send("r1", status="accepted", batch_ids=["q1"], linked_line=12))
    assert MIGRATION.convert_legacy_state(legacy)["batches"]["q1"] == {"item_id": "q1", "status": "sent", "request_id": "r1"}

@pytest.mark.parametrize("legacy,expected", REAL_SHAPE_CASES)
def test_snapshot_parity_with_schema_1(legacy, expected):                 # 11
    # `expected` is hard-coded in the fixture: today's projection, i.e. the row's stored "batches"
    # mapped to the snapshot shape (`core/services/async_questions.py:63-75`), `resolved_request_id`
    # stripped from ready batches. It is checked against `legacy["batches"]` in the same test.
    assert legacy_projection(legacy["batches"]) == expected
    new = snapshot_of(MIGRATION.convert_legacy_state(legacy), widget_enabled=True, item_ids=expected["resolutions"])
    assert (new["batches"], new["resolutions"]) == (expected["batches"], expected["resolutions"])

def test_linked_legacy_send_with_batch_ids_and_no_records_is_dropped():   # 50
    legacy = legacy_state(question("q1", line=10), send("r1", status="accepted", batch_ids=["q1"], linked_line=12))
    assert MIGRATION.convert_legacy_state(legacy)["sends"] == {}

def test_unlinked_prepared_send_is_kept_without_text_and_routes():
    legacy = legacy_state(question("q1", line=10), send("r1", status="prepared", batch_ids=["q1"], text="x",
                          target_turn_id="t", delivery_route="steer"))
    assert set(MIGRATION.convert_legacy_state(legacy)["sends"]["r1"]) == {"request_id", "client_message_id", "boundary", "status", "published"}

@pytest.mark.parametrize("status", ["rejected", "not_admitted"])
def test_rejected_and_fenced_sends_are_dropped_and_not_also_sent(status):
    legacy = legacy_state(question("q1", line=10), human_line(12), send("r1", status=status, batch_ids=["q1"], records=True))
    converted = MIGRATION.convert_legacy_state(legacy)
    assert converted["sends"] == {} and "also_sent" not in converted["batches"]["q1"]

def test_unlinked_agent_send_is_not_kept_as_structured():
    legacy = legacy_state(question("q1", line=10), agent_send("r4", status="prepared", batch_ids=["q1"], linked_line=None))
    converted = MIGRATION.convert_legacy_state(legacy)
    assert converted["sends"] == {} and converted["legacy_origins"] == {"cid-r4": "agent"}

def test_legacy_origins_after_a_ready_batch_and_unlinked():               # 20
    legacy = legacy_state(question("q1", line=10), agent_send("r2", linked_line=12),
                          agent_send("r1", linked_line=8), agent_send("r3", linked_line=None))
    assert MIGRATION.convert_legacy_state(legacy)["legacy_origins"] == {"cid-r2": "agent", "cid-r3": "agent"}

def test_schema_2_is_left_unchanged():
    assert MIGRATION.convert_legacy_state(SCHEMA2) is SCHEMA2

def test_migration_does_not_import_twicc():
    source = Path(MIGRATION.__file__).read_text()
    assert "from twicc" not in source and "import twicc" not in source
```

`REAL_SHAPE_CASES`: 4 hand-built legacy states with real shapes (journal facts of every kind, a `send:` with retired boundary keys, a dismissal, a `collecting` batch), each with its stored `batches` projection as today's code wrote it and the hard-coded expected snapshot. `legacy_projection` is a test-local copy of today's `_snapshot` mapping (status ready → batch without `resolved_request_id`; sent/dismissed → `{"status", "request_id": resolved_request_id}`). No real data in the repo.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_async_question_schema2_migration.py -q`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement the migration** (no `twicc` import).

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_async_question_schema2_migration.py -q`
Expected: PASS.

- [ ] **Step 5: Real-data dry run (read-only)** — a scratch script in the session scratch dir opens `~/.twicc/db/` through a sqlite3 URI with `mode=ro`, applies `convert_legacy_state` to every row and prints: rows kept (expected 14), batches (50, all tombstones), kept sends (0), `legacy_origins` (0), elapsed (< 1 s).

- [ ] **Step 6: Checkpoint** — files: the migration, its test.

### Task A5: In-memory live set

**Files:**
- Create: `src/twicc/core/services/question_live_set.py`
- Modify: `src/twicc/cli/run.py` (after the project directory sweep, ~`:364`, before `start_title_auto_task`), `src/twicc/providers/db_writer.py:3260-3274` (`_apply_delete_sessions_payload`), `tests/conftest.py:273-277` (`clear_caches`)
- Test: `tests/test_question_live_set.py`

**Interfaces:**
- Consumes: `snapshot_of`, `relevant_facts`, `ready_batches`, `send_by_client_id`, `_compare` (Tasks A3).
- Produces (one `threading.Lock`; the stored states are replaced, never mutated; no function reads the DB except `load_live_set`):
  - `def load_live_set() -> None` — one query: `AsyncQuestionState.objects.values_list("session_id", "state")`; replaces the whole map; also builds the per-session index `client_message_id → request_id`.
  - `def reset_live_set() -> None` — an empty, loaded set (tests).
  - `def committed_state(session_id: str) -> dict | None`
  - `def replace_on_commit(session_id: str, state: dict) -> None` — `transaction.on_commit(..., robust=True)`.
  - `def drop_sessions_on_commit(session_ids: Iterable[str]) -> None`
  - `def wants_user_lines(session_id: str) -> bool` — a ready batch or a `legacy_origins` entry (not a pending send: Task A8 checks those by client id).
  - `def is_pending_client_id(session_id: str, client_id: str | None) -> bool` — the client id of a `prepared`/`uncertain` structured send.
  - `def has_ready_batch_not_after(session_id: str, at: str) -> bool` — for the plain-send outcome (§5.5 last bullet).
  - `def fence(session_id: str, request_ids: Iterable[str]) -> None`, `def is_fenced(session_id: str, request_id: str) -> bool`
  - `def send_status(session_id: str, request_id: str) -> str | None`
  - `def unpublished_send_for_client(session_id: str, client_id: str) -> str | None` — the `request_id` of a structured send with that client id and no `published`.
  - `def compute_hint(session_id: str) -> dict | None` — `None` when no row; else `{"known_ids": [every batch item id], "live": wants_user_lines(...), "client_ids": [client ids of prepared/uncertain sends]}`.
  - `def memory_snapshot(session_id: str, *, item_ids: Iterable[str] = ()) -> dict` — `snapshot_of(committed_state(...), widget_enabled=None, item_ids=item_ids)`.

Startup (`src/twicc/cli/run.py`): `from twicc.core.services import question_live_set`, then `await asyncio.to_thread(question_live_set.load_live_set)`. It runs before `start_timeline_signal` (`:385`), the timeline decision task (`:387`) and `orchestrators.start_all` (`:405`: watcher, initial sync). A load failure propagates (no silent empty set).

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.django_db(transaction=True)
def test_load_reads_the_whole_table_once(django_assert_num_queries):      # 15
    make_rows(["s1", "s2", "s3"])
    with django_assert_num_queries(1):
        load_live_set()
    assert all(committed_state(sid) is not None for sid in ["s1", "s2", "s3"])

@pytest.mark.django_db(transaction=True)
def test_replace_applies_at_commit_only():                                 # 15
    with pytest.raises(RuntimeError), transaction.atomic():
        replace_on_commit("s1", STATE); raise RuntimeError
    assert committed_state("s1") is None
    with transaction.atomic():
        replace_on_commit("s1", STATE)
    assert committed_state("s1") == STATE

@pytest.mark.django_db(transaction=True)
def test_deleted_session_leaves_live_set_at_commit():                      # Review Focus 4
    make_rows(["s1"]); load_live_set()
    _apply_delete_sessions_payload(DeleteSessionsPayload(session_ids=["s1"], ...))
    assert committed_state("s1") is None

async def test_live_set_loaded_before_orchestrators(monkeypatch):          # Review Focus 3 (async scenario rule)
    order = record_startup_calls(monkeypatch)   # patches load_live_set, start_timeline_signal, orchestrators.start_all, uvicorn
    await run_until_uvicorn(order)
    assert order.index("load_live_set") < order.index("start_timeline_signal") < order.index("start_all")

def test_gates_and_hint():
    put_state("s1", state_with(tombstone("q1", "sent", "r"), ready("q2", line=5), send("r7", status="prepared")))
    assert compute_hint("s1") == {"known_ids": ["q1", "q2"], "live": True, "client_ids": [cid("r7")]}
    put_state("s2", state_with(tombstone("q1", "sent", "r"), send("r8", status="uncertain")))
    assert not wants_user_lines("s2") and is_pending_client_id("s2", cid("r8"))
    assert compute_hint("unknown") is None

def test_fences_are_memory_only():                                          # D14
    fence("s1", ["r9"])
    assert is_fenced("s1", "r9") and not is_fenced("s1", "r8")
```

`record_startup_calls` monkeypatches the named callables of `twicc.cli.run` to append their name and return quickly; `run_until_uvicorn` runs `getattr(run, "_run_server", run.run_server)` and cancels it when uvicorn would start. (At `HEAD` the body is `run_server`; the working tree wraps it as `_run_server` inside the uncommitted diagnostic hunk, which is never committed. The test must pass on both.)

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_question_live_set.py -q`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement** the module, the startup call, `drop_sessions_on_commit(ids)` inside the `transaction.atomic()` of `_apply_delete_sessions_payload`, and `question_live_set.reset_live_set()` in `clear_caches()` of `tests/conftest.py`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_question_live_set.py -q`
Expected: PASS.

- [ ] **Step 5: Checkpoint** — files: the module, `src/twicc/cli/run.py` (our hunk only), `src/twicc/providers/db_writer.py`, `tests/conftest.py`, the test.

### Task A6: Timeline write outcome

**Files:**
- Modify: `src/twicc/core/services/session_timeline.py:120-197`
- Test: `tests/test_timeline_record_outcome.py` (new)

**Interfaces:**
- Produces:
  - `class EventWrite(NamedTuple): event: TimelineEvent | None; outcome: str` (`"created"`, `"found"`, `"failed"`).
  - `def record_event_sync_outcome(kind: str, **kwargs) -> EventWrite` — the body of today's `record_event_sync`: `created` after the insert; `found` on the dedupe `exists()` hit (`:169-173`) and on the dedupe `IntegrityError` (`:189-191`, `dedupe_key` set); `failed` on any other error (`:192-197`). The `final_message_resolution` branch returns `found` when it returns an event, else `failed`.
  - `record_event_sync(...)` returns `record_event_sync_outcome(...).event` (callers unchanged).

- [ ] **Step 1: Write the failing test** (design test 18)

```python
@pytest.mark.django_db(transaction=True)
def test_record_event_sync_outcome_reports_created_found_failed(monkeypatch):
    assert record_event_sync_outcome(KIND, **ARGS).outcome == "created"
    assert record_event_sync_outcome(KIND, **ARGS).outcome == "found"
    monkeypatch.setattr(session_timeline, "validate_data", boom)
    assert record_event_sync_outcome(KIND, **{**ARGS, "dedupe_key": "x2"}).outcome == "failed"
```

- [ ] **Step 2: Run it to verify it fails** — `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_record_outcome.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run it to verify it passes** — same command, plus `uv run pytest tests/test_timeline_bulk_record.py tests/test_timeline_process_hooks.py -q` → PASS.
- [ ] **Step 5: Checkpoint** — files: `session_timeline.py`, the test.

### Task A7: Services on the small row

**Files:**
- Modify: `src/twicc/core/services/async_questions.py` (whole module)
- Test: `tests/test_async_question_state.py` (rewrite), `tests/test_async_question_integration.py` (adapt)

**Interfaces:**
- Consumes: Tasks A1, A3, A5, A6.
- Every mutation is `@transaction.atomic`, runs under `run_under_db_write_lock` or inside a compute apply / live slice that already holds the writer, reads the row only after the memory gate says a write can follow, and on change calls `replace_on_commit` and `publish_question_snapshot_on_commit(session_id, snapshot_of(state, widget_enabled=…, resolutions=…))`. A missing row is created with `new_state(int(time.time()))` (Global Constraints).
- Produces:
  - `@contextmanager def question_slice(session_id: str) -> Iterator[None]` — sets a `ContextVar` scope for one live slice. Inside it, `apply_source_facts` and `record_publication` load the row at most once, change the scoped state, and write nothing; on a normal exit the scope writes once when changed, then registers the commit callbacks with the merged new resolutions. An exception discards it.
  - `def apply_source_facts(session_id: str, facts: list[QuestionFact], *, group_lines: tuple[int, int], last_line: int) -> None` — replaces `merge_question_facts`. `relevant_facts(committed_state(session_id), facts)` first; an empty result returns at once (no query). R1 scan (`SourceScan`): two ranges, each skipped without a query when empty: `(q_line, group_lines[0])` when `q_line + 1 < group_lines[0]`, and `(group_lines[1], last_line]` when `group_lines[1] < last_line`. One helper per range, `_source_rows(session_id, *, gt: int, lt: int | None = None, lte: int | None = None, stop: Callable[[int, datetime | None], bool]) -> Iterator[QuestionFact]`: `SessionItem.objects.filter(session_id=…, kind=ItemKind.USER_MESSAGE, line_num__gt=gt, line_num__lt=lt / line_num__lte=lte).order_by("line_num")` through `iter_current_items` (`content_storage/readers.py:189`); `stop(line_num, timestamp)` runs before `effective_current` decodes the row; each row goes through `extract_async_question_facts(parsed, line=row.line_num)`.
  - `def prepare_question_send(session_id: str, text: str, response: dict, *, request_id: str, client_id: str, at: str) -> PreparedQuestionSend` — structured sends only (the manager decides, Task A9). Validates against `memory_snapshot`, formats the text, stores the send (shape of A3) with `boundary = build_question_boundary(state, at=at, line=None, batch_ids=response["batch_ids"])`, `answer_records`/`typed_text` when the records list is non-empty, `"published": True` when it is empty.
  - `def send_outcome_needs_write(session_id: str, submission: dict, status: str) -> bool` — memory only. Structured (`submission["recorded"]`): `True` (Part B refines it). Plain: `status == "accepted"`, origin `human`, not `submission.get("outcome_applied")`, and `has_ready_batch_not_after(session_id, submission["boundary"]["at"])`.
  - Both outcome functions take the caller's **original** `submission` dict, never a copy: the agent passes `submission` itself (today's filtered `durable` copy, `agent.py:1199-1203`, goes; `record_send_outcome` ignores the private keys), and the manager passes `submission` plus the `status` argument (today's `{**submission, "status": …}` copies, `manager.py:459-461`, `:472-474`, go). So `outcome_applied` set by one caller is seen by the other.
  - `def record_send_outcome(session_id: str, submission: dict, status: str) -> None` — structured: absent stored send → no-op; stored `accepted` → no-op (final); `rejected` over `prepared` → remove the send; `rejected` over `uncertain` → no-op; `uncertain` over `prepared` → write `uncertain`; `accepted` (or `prepared` passed) → status `accepted` + `apply_submission(state, Submission(request_id, boundary, True))`. Plain: `apply_submission(state, Submission(request_id, boundary))` when the row exists; then `submission["outcome_applied"] = True`.
  - `def record_publication(session_id: str, client_id: str) -> None` — called by the timeline after `created`/`found` and after a definitive early return (Task A8). A `prepared`/`uncertain` send is linked first (status `accepted` + `apply_submission`, same write); then `published = True`, `answer_records` and `typed_text` dropped. Returns at once (no query) when `unpublished_send_for_client` is `None`.
  - `def dismiss_question_batch(session_id: str, item_id: str, *, request_id: str) -> dict` — R2 via `apply_dismissal`; returns `snapshot_of(state, widget_enabled=…, item_ids=[item_id])`, so a repeated dismissal or an already resolved batch still carries that batch's resolution in the ack (the UI applies the ack, then drops the pending dismissal, `asyncQuestionState.js:403-407`).
  - Every mutation keeps today's session check `_session(session_id, mutation=True)` (Codex, `SessionType.SESSION`, no parent; `core/services/async_questions.py:33-53`), **after** the memory gate: the gate runs first, and `_session` runs only when a write follows. A gated-out group, publication or outcome makes no query at all (the `django_assert_num_queries(0)` tests below).
  - `def refresh_question_widget_snapshot(session_id: str, *, previous_enabled: bool) -> None` — a question session: `revision += 1`, write, broadcast. Else: no row access, broadcast `snapshot_of(None, widget_enabled=…)` (`revision` 0).
  - `def reconcile_from_memory(session_id: str, request_ids: list[str]) -> dict` — `{"requests": {id: status}, "snapshot": {"resolutions": {...}}}`. Structured send → `accepted`/`rejected`; `prepared`/`uncertain` → `uncertain`; fenced → `not_admitted`; absent → `fence(...)`, `not_admitted`. Resolutions: tombstones named by the found sends' `batch_ids`. Memory only.
  - `def submission_answers(session_id: str, client_id: str) -> tuple[list[dict], str] | None` — `None` at once when `unpublished_send_for_client` is `None`; else from the slice scope when active, else one row read.
  - Removed: `merge_question_facts`, `read_question_snapshot`, `read_question_send_statuses`, `retire_unadmitted_question_sends`, `accept_question_send`, `_state`, `_merge`.

- [ ] **Step 1: Write the failing tests** (`django_db(transaction=True)`)

```python
def test_session_without_question_makes_no_query(django_assert_num_queries):   # 1
    with django_assert_num_queries(0):
        apply_source_facts(SID, [user("u1", line=5, origin="human")], group_lines=(5, 5), last_line=5)
        assert submission_answers(SID, "tw1-h-abc-r1") is None
        record_publication(SID, "tw1-h-abc-r1")

def test_agent_lines_make_no_query_with_open_question(django_assert_num_queries):  # 2
    open_question(SID, "q1", line=10)
    with django_assert_num_queries(0):
        apply_source_facts(SID, [user("u1", line=12, origin="agent")], group_lines=(12, 12), last_line=12)

def test_human_line_reads_once_and_writes_once():                                   # 2
    open_question(SID, "q1", line=10)
    with CaptureQueriesContext(connection) as ctx:
        apply_source_facts(SID, [user("u1", line=12, origin="human")], group_lines=(12, 12), last_line=12)
    assert table_count(ctx, "SELECT", "core_asyncquestionstate") == 1
    assert table_count(ctx, "UPDATE", "core_asyncquestionstate") == 1

def test_question_replayed_after_its_reply_resolves_from_source_rows():           # 9; protocol :675
    store_rows(SID, [user_row(5, "answer")])
    apply_source_facts(SID, [question("q1", line=1)], group_lines=(1, 1), last_line=5)
    assert committed_state(SID)["batches"]["q1"]["status"] == "sent"

def test_group_lines_are_not_read_again_by_the_scan(monkeypatch):                 # 9, second half
    store_rows(SID, [user_row(3, "in group"), user_row(5, "after group")])
    ranges = spy(monkeypatch, service, "_source_rows")                       # records its keyword bounds
    apply_source_facts(SID, [question("q1", line=1), user("u3", line=3, origin="human")],
                       group_lines=(1, 3), last_line=5)
    assert [{k: v for k, v in call.items() if k != "stop"} for call in ranges] == [{"gt": 3, "lte": 5}]   # range 1 empty
    assert committed_state(SID)["batches"]["q1"] == {"item_id": "q1", "status": "sent", "request_id": None}

def test_new_row_revision_starts_above_old_pages(monkeypatch):                    # 51, Review Focus 1
    monkeypatch.setattr(service.time, "time", lambda: 1_790_000_000.4)
    open_question(SID, "q1", line=10)
    assert committed_state(SID)["revision"] == 1_790_000_001   # created at Unix seconds, then opened

def test_plain_human_outcome_resolves_ready_batch():                                # 7
    open_question(SID, "q1", line=10, at=AT)
    submission = plain_submission("r1", origin="human", admitted=AT + SEC)
    assert send_outcome_needs_write(SID, submission, "accepted")
    record_send_outcome(SID, submission, "accepted")
    assert committed_state(SID)["batches"]["q1"] == {"item_id": "q1", "status": "sent", "request_id": "r1"}
    open_question(SID, "q2", line=11, at=AT)                              # a ready batch again, before the admission
    assert not send_outcome_needs_write(SID, submission, "accepted")      # only `outcome_applied` says no
    assert not send_outcome_needs_write(SID, plain_submission("r2", origin="human", admitted=AT + SEC), "rejected")
    assert not send_outcome_needs_write(SID, plain_submission("r3", origin="agent", admitted=AT + SEC), "accepted")

def test_rejected_structured_send_is_removed_at_first_rejected_write():           # 8, 22
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"])
    record_send_outcome(SID, structured_submission("r1"), "rejected")
    assert "r1" not in committed_state(SID)["sends"]
    record_send_outcome(SID, structured_submission("r1"), "rejected")      # second write: no-op, no error

def test_widget_toggle_without_question_touches_no_question_row(broadcasts):       # 48
    set_widget(SID, False)
    with CaptureQueriesContext(connection) as ctx:
        refresh_question_widget_snapshot(SID, previous_enabled=True)
    assert table_count(ctx, "ANY", "core_asyncquestionstate") == 0
    assert broadcasts[-1]["snapshot"] == {"revision": 0, "batches": [], "resolutions": {}, "widget_enabled": False}

def test_reconcile_from_memory(django_assert_num_queries):                          # 10, 35, 38
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"])
    with django_assert_num_queries(0):
        result = reconcile_from_memory(SID, ["r1", "absent"])
    assert result["requests"] == {"r1": "uncertain", "absent": "not_admitted"} and is_fenced(SID, "absent")

def test_broadcast_carries_only_new_resolutions(broadcasts):                        # 10
    open_question(SID, "q1", line=10)
    apply_source_facts(SID, [user("u1", line=12, origin="human")], group_lines=(12, 12), last_line=12)
    assert broadcasts[-1]["snapshot"]["resolutions"] == {"q1": {"status": "sent", "request_id": None}}
    apply_source_facts(SID, [question("q3", line=13)], group_lines=(13, 13), last_line=13)
    assert broadcasts[-1]["snapshot"]["resolutions"] == {}

def test_structured_prepare_stores_no_text_and_publishes_recordless():            # §5.2, 36
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"]); prepare_structured(SID, "r2", batch_ids=[])
    sends = committed_state(SID)["sends"]
    assert "text" not in sends["r1"] and "published" not in sends["r1"] and sends["r2"]["published"] is True

def test_publication_links_prepared_send_then_drops_records():                    # 47
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"])
    record_publication(SID, cid("r1"))
    send = committed_state(SID)["sends"]["r1"]
    assert send["status"] == "accepted" and send["published"] is True and "answer_records" not in send
    assert committed_state(SID)["batches"]["q1"]["request_id"] == "r1"
```

Rewrite the rest of `tests/test_async_question_state.py` to the new API: keep every batch-result assertion (design §7).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_async_question_state.py -q`
Expected: FAIL (new functions missing).

- [ ] **Step 3: Implement the services.**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_async_question_state.py tests/test_async_question_integration.py -q`
Expected: PASS.

- [ ] **Step 5: Checkpoint** — files: `src/twicc/core/services/async_questions.py`, the two tests.

### Task A8: Compute, watcher and timeline paths

**Files:**
- Modify: `src/twicc/providers/compute_base.py:1251-1253` (hooks), `:3306-3311` (batch extraction), `:4218-4222` (batch apply), `:4457-4497` (slice scope), `:4651-4658` (live extraction), `:4856-4859` (live merge); `src/twicc/providers/codex/compute.py:4962-4965` (+ `begin_session_compute` reset); `src/twicc/providers/background_compute_task.py:437`, `:965`; `src/twicc/providers/codex/background_compute.py:1542-1544`; `src/twicc/core/services/timeline_messages.py:264-364` (`_capture`)
- Test: `tests/test_codex_question_compute_paths.py` (new), `tests/test_codex_recompute_persistence.py`, `tests/test_timeline_messages.py`, `tests/test_timeline_question_answers.py` (adapt)

**Interfaces:**
- Consumes: A2, A5, A6, A7.
- Produces:
  - Base hooks (return `[]`): `extract_live_question_facts(self, parsed, *, line, session_id, scope: dict)` (live path; `scope` is a fresh `{}` per slice that only the provider reads) and `extract_batch_question_facts(self, parsed, *, line)` (batch path). The generic `compute_base` code only creates `scope` and calls the hooks; every Codex decision (`is_question_record`, `user_client_id`, `wants_user_lines`, `is_pending_client_id`) lives in the Codex overrides, so a Claude slice runs none of it.
  - Command field `"async_question_hint": compute_hint(session_id)` at both enqueue sites (main process). The worker sets `compute._async_question_hint = command.get("async_question_hint")` next to `_tree_completion` (`background_compute_task.py:437`).
  - Codex `extract_batch_question_facts`: per-session state reset in `begin_session_compute` from the hint (`None` → `known_ids = ∅`, `live = False`, `client_ids = ∅`). `user_lines` is true when `live`, or after the first question record whose `item_id` is not in `known_ids` (that question's own line included), or when `user_client_id(parsed)` is in `client_ids`. Then it calls `extract_async_question_facts(parsed, line=line, user_lines=user_lines)`.
  - Codex `extract_live_question_facts`: on its first call of a slice, `scope["user_lines"] = wants_user_lines(session_id)`; it turns true at the first `is_question_record`; a single user record is also extracted when `is_pending_client_id(session_id, user_client_id(parsed))`. Then `extract_async_question_facts(parsed, line=line, user_lines=…)`. The live slice (`_sync_session_slice`) sends the facts to `apply_source_facts(session.id, facts, group_lines=(first slice line, last slice line), last_line=max(last slice line, session.last_line read at slice start))` at today's merge point (`:4856`). `session.last_line` is the ingestion high-water mark, so a slice that replays stored rows (`compute_base.py:4840-4845`) still bounds range 2 correctly.
  - Batch apply: `apply_source_facts(session_id, facts, group_lines=(1, msg["observed_upper_line"]), last_line=msg["observed_upper_line"])` (the apply is superseded when `last_line` is higher, `compute_base.py:3881-3883`).
  - Note: with these two callers both R1 ranges are always empty (a live slice is the tail; a compute group starts at line 1 and covers `last_line`), so production never runs the scan query. The scan stays for the design's correctness rule and runs in the service tests (A7) with narrow groups.
  - In both paths the extraction runs after `transform_inline` (R0 reads the stored form).
  - `sync_session_slice` enters `question_slice(session_id)` right inside `with self.live_state_transaction(session_id), slice_readiness():` (`:4457`), around `_sync_session_slice` and `record_indexed_messages`.
  - `_capture` computes the `codex_client` ref of a user group from `records` at the top of the user branch, before the early returns at `:297`/`:301` (today `aliases` is built only at `:306`).
  - `_capture` (user, Codex, `codex_client` ref present): `submission_answers` as today (now gated); `record_event_sync_outcome(...)` instead of `record_event_sync`; on `created`/`found` → `record_publication(session.id, client.native_id)`. The definitive early returns for a user group with a `codex_client` ref (`:297` no text, `:301-302` shell notice, `:304-305` no identity, `:307-312` compaction request) also call `record_publication`. The `timeline_since` return (`:278`) does not.

- [ ] **Step 1: Write the failing tests** (`django_db(transaction=True)`)

```python
def test_slice_without_question_session_makes_no_question_query(codex_slice, query_log):  # 1
    codex_slice.ingest([user_line("hi"), turn_end_line(), goal_line()])
    assert query_log.count("core_asyncquestionstate") == 0

def test_full_compute_of_tombstoned_session_makes_no_query_and_no_user_facts(codex_compute):  # 33
    tombstone_session(SID, ["q1"])
    msg = codex_compute.run(SID, lines=[question_line("q1"), user_line("hi")])
    assert [f["kind"] for f in msg["async_question_facts"]] == ["question"]
    assert codex_compute.apply_queries(msg, "core_asyncquestionstate") == 0

def test_new_question_in_tombstoned_session_still_opens(codex_compute):              # 33
    tombstone_session(SID, ["q1"])
    codex_compute.apply(codex_compute.run(SID, lines=[question_line("q1"), question_line("q2")]))
    assert committed_state(SID)["batches"]["q2"]["status"] == "ready"

def test_full_compute_without_question_extracts_no_user_line(codex_compute):           # 32
    assert codex_compute.run(SID, lines=[user_line("hi"), user_line("again")])["async_question_facts"] == []

def test_fresh_db_full_compute_resolves_question_and_reply(codex_compute):             # 25
    codex_compute.apply(codex_compute.run(SID, lines=[question_line("q1"), user_line("answer")]))
    assert committed_state(SID)["batches"]["q1"]["status"] == "sent"

def test_steer_race_survives_recompute_renumbering_and_fresh_db(codex_compute):     # 4
    steer = user_line("now", client_id=build_client_id("human", T0, "r1"), at=T0 + 3 * SEC)
    lines = [question_line("q1", at=T0 + SEC), steer]
    for run in (fresh_db, recompute, recompute_after_renumbering):
        assert run(codex_compute, SID, lines)["q1"]["status"] == "ready"

def test_origin_from_client_id_in_recompute(codex_compute):                         # 5
    lines = [question_line("q1"), user_line("self note", client_id=build_client_id("agent", AT, "r1")),
             user_line("<twicc-resume>go", client_id=build_client_id("human", AT2, "r2"))]
    state = recompute(codex_compute, SID, lines)
    assert state["q1"] == {"item_id": "q1", "status": "sent", "request_id": "r2"}   # D12: a `h` resume still counts

def test_prepared_send_links_in_live_slice_after_restart(codex_slice):              # Review Focus 3, 8
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"])
    reset_live_set(); load_live_set()                                         # restart
    codex_slice.ingest([user_line("**Question:**…", client_id=cid("r1"))])
    assert committed_state(SID)["sends"]["r1"]["status"] == "accepted"

def test_pending_send_alone_extracts_no_other_user_line(codex_slice, extract_spy):   # no forever work
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"])
    dismiss(SID, "q1")                                                       # no ready batch; r1 stays prepared
    codex_slice.ingest([user_line("unrelated"), user_line("…", client_id=cid("r1"))])
    assert [fact.data.get("client_message_id") for fact in extract_spy.user_facts] == [cid("r1")]

def test_batch_compute_links_carried_client_id(codex_compute):                       # 8
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"]); dismiss(SID, "q1")
    codex_compute.apply(codex_compute.run(SID, lines=[user_line("x"), user_line("…", client_id=cid("r1"))]))
    assert committed_state(SID)["sends"]["r1"]["status"] == "accepted"

def test_sender_header_behind_context_block_does_not_answer_live(codex_slice):        # 6, D1
    open_question(SID, "q1", line=1)
    codex_slice.ingest([user_line("<twicc:context>…</twicc:context>:: message from session `x`\n\nhi")])
    assert committed_state(SID)["batches"]["q1"]["status"] == "ready"

def test_timeline_publication_of_plain_tw1_line_makes_no_question_query(codex_slice, query_log):  # 1
    codex_slice.ingest([user_line("hi", client_id=build_client_id("human", AT, "r1"))])
    assert query_log.count("core_asyncquestionstate") == 0

def test_structured_line_and_publication_in_one_slice_write_once(codex_slice, query_log):  # 16
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"])
    codex_slice.ingest([user_line("**Question:**…", client_id=cid("r1"))])
    assert timeline_event_answers(SID) and query_log.count("UPDATE core_asyncquestionstate") == 1
    assert committed_state(SID)["sends"]["r1"]["published"] is True

def test_failed_timeline_write_does_not_publish(codex_slice, monkeypatch):            # 8, 18
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"])
    monkeypatch.setattr(timeline_messages, "record_event_sync_outcome", lambda *a, **k: EventWrite(None, "failed"))
    codex_slice.ingest([user_line("…", client_id=cid("r1"))])
    assert "published" not in committed_state(SID)["sends"]["r1"]

def test_dedupe_hit_publishes(codex_slice):                                          # 8 (dedupe)
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"])
    precreate_user_message_event(SID, client_id=cid("r1"))                   # same dedupe key: `found`
    codex_slice.ingest([user_line("…", client_id=cid("r1"))])
    assert committed_state(SID)["sends"]["r1"]["published"] is True

def test_accepted_and_published_line_makes_no_question_query(codex_slice, codex_compute, query_log):   # 41
    open_question(SID, "q1", line=1); open_question(SID, "q2", line=2)       # q2 stays ready: the session stays live,
    prepare_structured(SID, "r1", batch_ids=["q1"])                          # so the send's line IS extracted again
    codex_slice.ingest([user_line("…", client_id=cid("r1"))]); query_log.clear()
    codex_compute.apply(codex_compute.run(SID, lines=codex_slice.lines))     # the same rollout again, full compute
    assert query_log.count("core_asyncquestionstate") == 0

def test_private_agent_origin_survives_full_recompute(codex_compute):              # adapts test_codex_recompute_persistence.py:278-340
    lines = [question_line("q1"), user_line("headerless self-send", client_id=build_client_id("agent", AT, "r1"))]
    assert recompute(codex_compute, SID, lines)["q1"]["status"] == "ready"

def test_rejected_capture_counts_as_published(codex_slice):                          # 36
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"], attachments_only=True)
    codex_slice.ingest([user_line("", client_id=cid("r1"))])                 # no text: `_capture` returns for good
    assert committed_state(SID)["sends"]["r1"]["published"] is True
```

`tests/test_codex_recompute_persistence.py:278-340` (`test_full_recompute_preserves_private_agent_origin_without_sender_header`) used a bare-UUID agent send kept by the journal: rewrite it as `test_private_agent_origin_survives_full_recompute` above (a `tw1-a` client id carries the origin now).

Fixtures `codex_slice`, `codex_compute`, `query_log`, `extract_spy`: build on the helpers of `tests/test_codex_recompute_persistence.py` (rollout file in `tmp_path`, `sync_session_slice`, `compute_session_metadata` with an in-process queue and an explicit hint, `apply_session_complete`). `fresh_db`, `recompute`, `recompute_after_renumbering` return the batches after the run.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_question_compute_paths.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_question_compute_paths.py tests/test_codex_recompute_persistence.py tests/test_timeline_messages.py tests/test_timeline_question_answers.py -q`
Expected: PASS.

- [ ] **Step 5: Checkpoint** — files: the source files above, the tests.

### Task A9: Send path in the manager

**Files:**
- Modify: `src/twicc/providers/codex/agent/manager.py:351-364` (`reconcile_question_sends`), `:379-481` (`_send_to_session_under_gate`), remove `:483-508` (`_reconcile_question_send_under_gate`)
- Test: `tests/test_codex_async_question_send.py` (adapt), `tests/test_codex_send_fallback.py`, `tests/test_codex_attachment_delivery.py`, `tests/test_codex_auto_deny.py`, `tests/test_codex_attachments_with_async_questions.py` (adapt client-id assertions)

**Interfaces:**
- Consumes: A1, A5, A7.
- Produces:
  - `async def reconcile_question_sends(self, session_id: str, request_ids: list[str]) -> dict` — under `gate_for(session_id)`; calls `reconcile_from_memory` directly (memory, no thread hop); no writer lock, no `Project`, no settings.
  - Empty-input branch (`:415-428`): validates against `memory_snapshot(session_id)` instead of `read_question_snapshot`.
  - `_send_to_session_under_gate`, after the command and empty-input branches:
    1. `request_id = request_id or str(uuid4())`; `admitted = admission_instant()`; `client_id = build_client_id(send_origin, admitted, request_id)`.
    2. `is_fenced` → `SendDeliveryError("async_questions_not_admitted", code="async_questions_not_admitted", ui_message=ui_message("backend.questions.not_admitted"))` (the message is positional, `agent/exceptions.py:22`; same `str(exc)` pattern as `manager.py:441`).
    3. Repeated `request_id` (`send_status`): `accepted` → `return True`; `prepared`/`uncertain` → `SendDeliveryError("Delivery remains unresolved", code="send_uncertain", ui_message=ui_message("backend.codex.deliveryUnresolved"))` (today's `manager.py:449-450`).
    4. `async_questions` given and `send_origin != "human"` → `async_questions_invalid`. Given: validate against `memory_snapshot`; structured when `batch_ids` is non-empty or the snapshot has ready batches → `prepare_question_send(…, client_id=client_id, at=admitted.isoformat())` under `run_under_db_write_lock`; `submission = {**prepared.submission, "recorded": True, "origin": "human"}`. Else plain.
    5. Plain: `submission = {"request_id", "client_message_id": client_id, "origin": send_origin, "boundary": client_boundary(parse_client_id(client_id)), "status": "prepared", "recorded": False}`. No DB access.
    6. Outcome writes (`:458-461`, `:469-477`): `if send_outcome_needs_write(…): await run_under_db_write_lock(lambda: sync_to_async(record_send_outcome)(…))`. The scheduled route still writes from the agent only (`:458`).
  - The `previous` blob read (`:429-434`) goes.

- [ ] **Step 1: Write the failing tests** (async scenario rule of Global Constraints, `django_db(transaction=True)`; every scenario body runs inside `writer_scope()`, which the plain human send needs for its R5 write)

```python
async def test_every_delivered_send_carries_tw1_client_id(fake_agent):           # 3
    await manager.send_to_session(SID, PID, CWD, "hi", SETTINGS, request_id="r1", send_origin="agent")
    parsed = parse_client_id(fake_agent.last_client_id)
    assert parsed.origin == "agent" and parsed.request_id == "r1"

async def test_tw1_client_id_is_the_one_delivered_and_reserved(harness):        # 3
    agent, sdk, thread, turn = runtime_agent(harness)                    # tests/test_codex_async_question_send.py:349
    await harness.manager.send_to_session(SID, PID, "/tmp", "hi", AgentSettings(), request_id="r1", send_origin="human")
    delivered = thread.turn_with_policy.await_args.kwargs["client_user_message_id"]
    assert parse_client_id(delivered).request_id == "r1"
    assert NativeMessageRef("codex_client", delivered) in agent._timeline_input_refs.values()   # timeline/completion match

async def test_non_human_structured_send_is_refused(harness):                   # 44
    open_question(SID, "q1", line=1)
    with raises_code("async_questions_invalid"):
        await send_with_payload({"revision": 1, "batch_ids": ["q1"], "answers": []}, request_id="r1", origin="agent")

async def test_plain_send_makes_no_question_query(fake_agent, query_log):        # 1
    await manager.send_to_session(SID, PID, CWD, "hi", SETTINGS, request_id="r1", send_origin="human")
    assert query_log.count("core_asyncquestionstate") == 0

async def test_repeated_accepted_structured_request_returns_true_without_read(query_log):  # F5
    await send_structured("r1"); query_log.clear()
    assert await send_structured("r1") is True and query_log.count("core_asyncquestionstate") == 0

async def test_fenced_request_is_not_admitted():                                  # 38
    fence(SID, ["r7"])
    with raises_code("async_questions_not_admitted"):
        await manager.send_to_session(SID, PID, CWD, "hi", SETTINGS, request_id="r7", send_origin="human")

async def test_empty_batch_ids_with_ready_batch_is_structured_and_excludes_all():  # 44
    open_question(SID, "q1", line=1)
    await send_with_payload({"revision": 1, "batch_ids": [], "answers": []}, request_id="r1")
    assert committed_state(SID)["sends"]["r1"]["boundary"]["excluded_batch_ids"] == ["q1"]

async def test_empty_batch_ids_without_ready_batch_is_plain():                    # 44
    await send_with_payload({"revision": 1, "batch_ids": [], "answers": []}, request_id="r1")
    assert committed_state(SID) is None

async def test_reconcile_reads_neither_project_nor_settings(query_log):          # 53
    await manager.reconcile_question_sends(SID, ["r1"])
    assert query_log.count("core_project") == 0 and query_log.count("core_asyncquestionstate") == 0
```

`harness` (fixture) and `runtime_agent(harness)` (real `CodexAgent` over a fake SDK, `thread.turn_with_policy` an `AsyncMock`) come from `tests/test_codex_async_question_send.py:45-95`, `:349-376`; `fake_agent` is `harness.agent` (its `send` `AsyncMock`; `last_client_id` reads `send.await_args.kwargs["submission"]["client_message_id"]`); `send_with_payload` and `send_structured` wrap `harness.send`. The tests that used `cold_reconciliation_client` (`tests/test_codex_async_question_send.py:1148`, `tests/test_async_question_integration.py:541`) test the removed `thread_read` recovery: delete them (D21).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_async_question_send.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_async_question_send.py tests/test_codex_send_fallback.py tests/test_codex_attachment_delivery.py tests/test_codex_auto_deny.py tests/test_codex_attachments_with_async_questions.py -q`
Expected: PASS.

- [ ] **Step 5: Checkpoint** — files: `manager.py`, the tests.

### Task A10: Agent cleanup

**Files:**
- Modify: `src/twicc/providers/codex/agent/agent.py` — `:111-112` (`if TYPE_CHECKING:` / `QuestionFact` import), `:888-891`, `:1182-1203` (`_finish_question_submission`), remove `:1219-1251` (`_reconcile_question_submissions`), `:1315-1339` (`_ensure_async_question_session`, kept), remove `:1341-1533` (owner lifecycle), `:1564`, `:1584`, `:1722-1723`, `:1789`, `:1792`, `:1805`, `:1812`, `:1818`, `:2733`, `:2738-2739`, `:2786-2787`, `:2815`, `:2822-2823`, `:3357-3365`, `:3750-3772`
- Remove: `tests/test_codex_async_question_lifecycle.py`
- Test: `tests/test_codex_goal_context.py`, `tests/test_codex_completion.py`, `tests/test_codex_goal_steering.py` (adapt), `tests/test_codex_agent_question_paths.py` (new)

**Interfaces:**
- Produces:
  - `self._turn_outcome: str` (renamed from `_async_question_outcome`): reset to `"completed"` at `:1723`; set from `payload.turn.status` on every `turn/completed` of `_handle_stream_event` (`:3753-3754`, without the group condition); read at `:1792`.
  - `_finish_question_submission(submission, status, *, turn_id=None)`: keeps `provider_delivered` and the `uncertain` coercion (`:1193-1198`); then `if send_outcome_needs_write(…)` → `run_under_db_write_lock(lambda: sync_to_async(record_send_outcome)(…))`. No `target_turn_id`, no `delivery_route` assignment (`:1191-1192`, `:995`, `:1214-1215`, `:1566` go).
  - `start()`: `_ensure_async_question_session()` only when `resume` is false; no reconcile call.
  - Removed: `_admit_async_question_owner`, `_link_async_question_turn`, `_continue_async_questions`, `_settle_async_questions`, `_async_question_recovery_groups`, `_reconcile_async_question_owners`, `_record_async_question_facts`, `_record_async_question_fact`, the attributes `_async_question_group`, `_async_question_turns`, `_async_question_pending_owners`, `_async_question_recovery_turns`, and the SDK fact recording block `:3750-3772`.

- [ ] **Step 1: Write the failing tests** (async scenario rule of Global Constraints)

```python
async def test_agent_resume_makes_no_question_query(codex_agent, query_log):     # 1, 25, 27
    await codex_agent.start("hi", on_state_change, resume=True)
    assert query_log.count("core_asyncquestionstate") == 0 and codex_agent.client.thread_read_calls == 0

async def test_sdk_events_record_no_question_fact(codex_agent, query_log):        # 29
    await codex_agent._handle_stream_event(sdk_question_event("q1"))
    await codex_agent._handle_stream_event(sdk_turn_completed("t1", "completed"))
    assert query_log.count("core_asyncquestionstate") == 0

@pytest.mark.parametrize("status,retries", [("completed", 1), ("inProgress", 0)])
async def test_turn_outcome_gates_auto_review_retry(codex_agent, status, retries):   # 13
    # `interrupted`/`failed` return earlier (`agent.py:1783-1790`); `_turn_outcome` gates the other statuses
    codex_agent._auto_review_retry_after_turn = True
    await run_turn_with_status(codex_agent, status)
    assert codex_agent.client.turns_started_with(_AUTO_REVIEW_RETRY_PROMPT) == retries

def test_owner_lifecycle_is_gone():
    for name in ("_admit_async_question_owner", "_settle_async_questions", "_reconcile_async_question_owners",
                 "_reconcile_question_submissions", "_record_async_question_facts"):
        assert not hasattr(CodexAgent, name)
```

Harness (all from `runtime_agent(harness)`, `tests/test_codex_async_question_send.py:349-376`): `codex_agent` is its agent, with `agent._work_dirs = []` so `start()` makes no filesystem work (`agent.py:885-886`); `codex_agent.client.thread_read_calls` is `sdk._client.thread_read.await_count` with `sdk._client.thread_read = AsyncMock()` set by the fixture; `sdk_question_event` / `sdk_turn_completed(turn_id, status)` build the notification objects `_handle_stream_event` reads (`method`, `payload.turn.id`, `payload.turn.status`, `payload.item`); `run_turn_with_status(agent, status)` makes `turn.stream()` yield one `sdk_turn_completed("physical-turn", status)` and awaits `agent._run_turn("go", None)`; `client.turns_started_with(text)` counts the `agent._build_turn_input` calls (an `AsyncMock`) whose first argument is `text`. If `TYPE_CHECKING` guards only the removed import, the whole block goes.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_agent_question_paths.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement**; delete `tests/test_codex_async_question_lifecycle.py` (its builders already live in `tests/async_question_rollout.py`, Task A0; check with `rg -n "test_codex_async_question_lifecycle" tests` → no match); remove the owner-lifecycle assertions from the adapted files.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_agent_question_paths.py tests/test_codex_goal_context.py tests/test_codex_completion.py tests/test_codex_goal_steering.py -q`
Expected: PASS.

- [ ] **Step 5: Checkpoint** — files: `agent.py`, the removed test file, the tests.

### Task A11: Views from memory

**Files:**
- Modify: `src/twicc/views.py:1210-1245`; check `src/twicc/providers/codex/ws.py:116-150` (the dismiss ack forwards the service snapshot unchanged)
- Test: `tests/test_async_question_api.py`, `tests/test_async_question_mcp_integration.py` (adapt)

**Interfaces:**
- Produces:
  - `views.py` imports the module (`from twicc.core.services import question_live_set`) and calls `question_live_set.memory_snapshot(...)`, so tests patch it on that module.
  - `_resolve_session_or_404` keeps today's 404 for a child, hidden or subagent session (`views.py:1145-1154`; `tests/test_async_question_api.py:129-136`).
  - `GET …/async-questions/?item_ids=<id>&item_ids=<id>` — each value kept when it is a non-empty string of at most 128 characters; invalid values are dropped; at most the first 100 are kept; never a 400. Order: `memory = memory_snapshot(session_id, item_ids=ids)` **before** `_resolve_session_or_404`; then `{**memory, "widget_enabled": session.question_widget is not False}`. A non-Codex session (`provider != Provider.CODEX`) answers today's empty snapshot `{"revision": 0, "batches": [], "resolutions": {}, "widget_enabled": False}` (today `read_question_snapshot` filters it out, `core/services/async_questions.py:101-115`).
  - `POST …/async-questions/reconcile/` → `manager.reconcile_question_sends(session_id, request_ids)`; the `Project` read and the settings resolution (`:1222-1228`) go.

- [ ] **Step 1: Write the failing tests** (sync tests, `authenticated_client`, `django_db(transaction=True)`)

```python
def test_snapshot_load_makes_no_question_query(authenticated_client, query_log):     # 39, 42
    open_question(SID, "q1", line=1); query_log.clear()
    body = authenticated_client.get(URL + "?item_ids=q1").json()
    assert [b["item_id"] for b in body["batches"]] == ["q1"] and query_log.count("core_asyncquestionstate") == 0

def test_load_returns_a_resolution_resolved_long_ago(authenticated_client):           # 10
    open_question(SID, "q1", line=1); resolve(SID, "q1", request_id="r1")
    for n in range(2, 30): open_question(SID, f"q{n}", line=n); resolve(SID, f"q{n}")
    body = authenticated_client.get(URL + "?item_ids=q1").json()
    assert body["resolutions"] == {"q1": {"status": "sent", "request_id": "r1"}}

def test_load_drops_invalid_item_ids(authenticated_client):
    assert authenticated_client.get(URL + "?item_ids=&item_ids=" + "x" * 200).status_code == 200

def test_load_of_widget_off_session_answers_false(authenticated_client):              # 46
    set_widget(SID, False)
    assert authenticated_client.get(URL).json()["widget_enabled"] is False

def test_load_of_claude_session_answers_empty_snapshot(authenticated_client):
    body = authenticated_client.get(CLAUDE_URL).json()
    assert body == {"revision": 0, "batches": [], "resolutions": {}, "widget_enabled": False}

@pytest.mark.parametrize("kind", ["child", "hidden", "subagent"])
def test_load_of_child_hidden_or_subagent_session_is_404(authenticated_client, kind):   # today's behaviour
    assert authenticated_client.get(url_for(kind)).status_code == 404

def test_load_revision_taken_before_session_row(authenticated_client, monkeypatch):   # 42, 46
    order = record_calls(monkeypatch, [(question_live_set, "memory_snapshot"), (views, "_resolve_session_or_404")])
    authenticated_client.get(URL)
    assert order == ["memory_snapshot", "_resolve_session_or_404"]

def test_reconcile_view_reads_no_project(authenticated_client, query_log):            # 53
    authenticated_client.post(URL + "reconcile/", {"request_ids": ["r1"]}, content_type="application/json")
    assert query_log.count("core_project") == 0 and query_log.count("core_asyncquestionstate") == 0
```

`url_for(kind)` builds the URL of a child, hidden or subagent session (the fixtures of `tests/test_async_question_api.py:121-136`).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_async_question_api.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_async_question_api.py tests/test_async_question_mcp_integration.py -q`
Expected: PASS.

- [ ] **Step 5: Checkpoint** — files: `views.py`, the tests.

### Task A12: Frontend snapshot merge

**Files:**
- Modify: `frontend/src/utils/asyncQuestionState.js:191-288`, `frontend/src/utils/asyncQuestions.js:87-113`, `:146-158` (the `also_sent` readers, moved here from B3 so Part A alone acknowledges a send listed in `also_sent` and never copies its answers back), `frontend/src/utils/inflightStorage.js`, `frontend/src/stores/data.js` (`_applySendFailure`, new `markReconciledUncertain`)
- Test: `frontend/src/utils/asyncQuestionSnapshotMerge.test.js` (new, `node:test` + `node:assert/strict`, style of `asyncQuestionSendRecovery.test.js:1-30`), `frontend/src/utils/asyncQuestionSendRecovery.test.js`, `frontend/src/utils/asyncQuestions.test.js` (adapt)

**Interfaces:**
- Produces:
  - `applyAsyncQuestionSnapshot(sessionId, snapshot)`: base = stored snapshot or `{ batches: [], resolutions: {}, revision: 0, widget_enabled: true }`. Always `resolutions = { ...base.resolutions, ...snapshot.resolutions }`. When `typeof snapshot.revision === 'number' && snapshot.revision >= base.revision`: take `batches` and `widget_enabled` when present, and `revision`. A lower revision, or a snapshot without `revision` (reconcile answer), merges only the resolutions. The draft and send reconciliation that follow (`:276-287`) read the merged snapshot.
  - `also_sent` readers (`asyncQuestions.js`): in `recoverResolvedAnswers`, `ownId` = `resolution.request_id` when `resolution.status === 'sent'` and it is an own send, else the first id of `resolution.also_sent` (any status) that is an own send (`acceptedSendIds` or a non-rejected pending send). For a `dismissed` resolution, `ownDismiss` (`:90-91`) keeps its meaning, and an own id in `also_sent` also makes `ownSend` true. `ownSend = !!ownId`; `captured` reads `acceptedSendAnswers[ownId]` or that send's `answers`. `reconcileSend.acceptedRequestIds` also includes the pending ids listed in any `also_sent`.
  - `loadAsyncQuestions`: GET with repeated `item_ids` = the draft `choices` keys ∪ the `batch_ids` of the session's pending sends (`getSends`), first 100.
  - `reconcileAsyncQuestionSends`: a send answered `uncertain` is marked `reconciledUncertain: true` and is never sent to the reconcile again, in this page or any later one. The mark goes on the **stored snapshot**, never on the copy that `pendingSends` returns (`stores/data.js:1630-1636` copies `failedSends` entries):
    - New `updateInflightSend(requestId, patch)` in `frontend/src/utils/inflightStorage.js`: reads the stored record, merges `patch` and writes it back **in one readwrite transaction** (same store as `saveInflightSend`, `:26`; copy `markAsyncQuestionSendDispatched`, `draftStorage.js:680-689`); a missing record is a no-op, so a concurrent acknowledgement that deleted it is never undone.
    - The reconcile action calls a new store action `markReconciledUncertain(sessionId, requestId)`: it sets the flag on the `inflightSends` entry when there is one, and on the `localState.failedSends[sessionId][requestId]` object when there is one, then `updateInflightSend(requestId, { reconciledUncertain: true })`.
    - `_applySendFailure` (`stores/data.js:4258-4276`) copies `reconciledUncertain: !!entry.reconciledUncertain` into the `failedSend` object; its `saveInflightSend(requestId, { ...entry, failed })` (`:4282`) keeps the flag because `entry` is the stored snapshot. So the flag survives the hydration paths that rebuild failed bubbles (`:4396-4410`).
    - The reconcile filter (`asyncQuestionState.js:196-199`) skips every entry with `reconciledUncertain`. Reason: after the first `uncertain` answer only its line can change it, and the load and broadcast resolutions (`request_id` / `also_sent` for the ids of the pending sends, A11) already show that (design §5.8). Without the flag, a send whose line never comes would cost one reconcile request at every page load, forever.

- [ ] **Step 1: Write the failing tests** — build the actions with `createAsyncQuestionActions({...})` and stub `fetch`/`pendingSends` as plain functions that record calls (no mock library):

```js
it('a reconcile answer as first snapshot leaves batches as an empty list', async () => {     // 43
    await actions.applyAsyncQuestionSnapshot('s', { resolutions: { q1: R1 } })
    assert.deepEqual(owner.localState.asyncQuestionSnapshots.s.batches, [])
})
it('a resolution with a lower revision is still merged', async () => {                      // 28
    await actions.applyAsyncQuestionSnapshot('s', { revision: 9, batches: [B2], resolutions: {}, widget_enabled: true })
    await actions.applyAsyncQuestionSnapshot('s', { revision: 3, batches: [], resolutions: { q1: R1 }, widget_enabled: false })
    assert.deepEqual(owner.localState.asyncQuestionSnapshots.s, { revision: 9, batches: [B2], widget_enabled: true, resolutions: { q1: R1 } })
})
it('a reconcile answer keeps stored batches, revision and widget flag', async () => {      // 40
    await actions.applyAsyncQuestionSnapshot('s', { revision: 9, batches: [B2], resolutions: {}, widget_enabled: false })
    await actions.applyAsyncQuestionSnapshot('s', { resolutions: { q1: R1 } })
    assert.deepEqual(owner.localState.asyncQuestionSnapshots.s, { revision: 9, batches: [B2], widget_enabled: false, resolutions: { q1: R1 } })
})
it('load sends the ids of drafts and pending sends', async () => {                          // §5.8, 10
    await actions.loadAsyncQuestions('p', 's')
    assert.equal(fetchCalls[0], '/api/projects/p/sessions/s/async-questions/?item_ids=q1&item_ids=q2')
})
it('an uncertain send is reconciled once, across page loads', async () => {               // 35
    await actions.reconcileAsyncQuestionSends('p', 's'); await actions.reconcileAsyncQuestionSends('p', 's')
    assert.equal(fetchCalls.filter(url => url.endsWith('/reconcile/')).length, 1)
    assert.equal(savedInflight.get('r1').reconciledUncertain, true)          // persisted
    const reloaded = createActionsFrom(savedInflight)                        // a new page with the stored entries
    await reloaded.reconcileAsyncQuestionSends('p', 's')
    assert.equal(fetchCalls.filter(url => url.endsWith('/reconcile/')).length, 1)
})
it('a failed-bubble uncertain send keeps its mark through hydration', async () => {        // M1 sweep
    // built on `storeActions(deps, names)` (`asyncQuestionStorage.test.js:413-478`, `asyncQuestionSendRecovery.test.js:285-312`)
    const store = storeWithFailedBubble('r1', { code: 'send_uncertain' })   // the data.js store over a fake IndexedDB
    await store.reconcileAsyncQuestionSends('p', 's')
    assert.equal((await storedInflight('r1')).reconciledUncertain, true)
    assert.ok((await storedInflight('r1')).failed)                           // the stored snapshot kept its shape
    const reloaded = await rehydratedStore()                                 // hydrateInflightSends rebuilds the bubble
    assert.equal(reloaded.localState.failedSends.s.r1.reconciledUncertain, true)
    await reloaded.reconcileAsyncQuestionSends('p', 's')
    assert.equal(fetchCalls.filter(url => url.endsWith('/reconcile/')).length, 1)
})
it('a stuck uncertain send is acknowledged by a later also_sent resolution', async () => {  // m1 sweep, 28
    await actions.applyAsyncQuestionSnapshot('s', { revision: 6, batches: [], resolutions: { q1: { status: 'sent', request_id: 'r0', also_sent: ['r1'] } }, widget_enabled: true })
    assert.ok(acknowledged.includes('r1'))
})
it('a send listed in also_sent is the own send and keeps its answers', () => {           // 28
    const result = questions.reconcileSend({ choices: draftQ1(), snapshot: { resolutions: { q1: { status: 'sent', request_id: 'r0', also_sent: ['r1'] } } },
        pendingSends: new Map([['r1', { status: 'dispatched', asyncQuestions: { batch_ids: ['q1'], answers: A1 } }]]) })
    assert.ok(result.acceptedRequestIds.includes('r1'))
    assert.equal(result.recoveredText, '')
})
it('a stuck uncertain send is still acknowledged by a later resolution', async () => {    // §5.8
    await actions.applyAsyncQuestionSnapshot('s', { revision: 5, batches: [], resolutions: { q1: { status: 'sent', request_id: 'r1' } }, widget_enabled: true })
    assert.ok(acknowledged.includes('r1'))
})
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc/frontend && npm test -- src/utils/asyncQuestionSnapshotMerge.test.js`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc/frontend && npm test`
Expected: PASS.

- [ ] **Step 5: Checkpoint** — files: `frontend/src/utils/asyncQuestionState.js`, `frontend/src/utils/asyncQuestions.js`, `frontend/src/utils/inflightStorage.js`, `frontend/src/stores/data.js`, the tests.

### Task A13: Convert the protocol tests and remove dead code

**Files:**
- Modify: `tests/test_codex_async_question_protocol.py`, `src/twicc/providers/codex/async_questions.py`
- Remove from `async_questions.py`: `_reconstruct_question_history`, `_merge_fact`, `_submissions`, `_eligible` (moved to `eligible`), `reduce_question_state`, `RETIRED_BOUNDARY_KEYS`, `without_retired_boundary_keys`.

Classification of `tests/test_codex_async_question_protocol.py` (function names at the listed lines):

Rule: every test that asserts a batch status or a `request_id` keeps its assertion. Its journal facts (`owner`, `end`, `decision`, `control_return`, `history_context`) leave its inputs (F1: they never change a batch). Its `user:`/`send:` facts become source lines (`user_submission` facts) or schema-2 structured sends. An assertion on a journal fact itself goes.

| Action | Tests |
|---|---|
| Keep unchanged | `:21`, `:31` (boundary), `:165` (normalization), `:234`, `:238` (ignored items), `:460`, `:488`, `:494`, `:500`, `:507`, `:515` (validation), `:521`, `:562`, `:567`, `:579` (formatter), `:622` (malformed responses) |
| Keep, canonical part only (the SDK branch goes, F10) | `:188` |
| Convert to `apply_group` / `apply_submission` | `:268` (lines win over timestamps), `:276`, `:282`, `:287`, `:305` (ready without submissions), `:314` (the internal continuation line is R0 `internal`: stays ready), `:330`, `:339` (non-human), `:345` (unaccepted: a `rejected` structured send resolves nothing), `:350` (prepared then accepted keeps its boundary), `:361` (drop the settled-turn part), `:369` (R3 link by client id), `:391` (uncertain send linked by its line), `:415` (repeated text, dismissal kept), `:427` (no input mutation), `:589`, `:598` (status assertion only), `:606` (accepted `batch_ids` membership), `:627`, `:654` (ready), `:636` (R1 (a): a late question resolved by an earlier accepted structured send), `:667` (rollout order only; the SDK facts go), `:702` (ready before any submission), `:709` (R1 (a)) |
| Convert to a service test with stored rows (R1 scan, every arrival order) | `:250`, `:259`, `:675` (the human line is a stored row; the questions arrive as later groups through `apply_source_facts`) |
| Delete (function removed) | `:42` (retired keys) |
| Delete and replace by the inverse (D5, no shadowing) | `:407` → `test_unlinked_outside_line_answers_during_uncertain_delivery` |

- [ ] **Step 1: Convert and delete as listed;** add the D5 inverse test:

```python
def test_unlinked_outside_line_answers_during_uncertain_delivery():          # D5
    state = state_with(ready("q1", line=10), send("r1", status="uncertain", batch_ids=["q1"]))
    assert apply_group(state, [user("u9", line=12, origin="human")]).resolutions["q1"]["request_id"] is None
```

- [ ] **Step 2: Remove the dead code and search for leftovers**

Run: `cd /home/twidi/dev/twicc-poc && rg -n "\b(reduce_question_state|merge_question_facts|read_question_snapshot|accept_question_send|retire_unadmitted_question_sends|read_question_send_statuses|_async_question_outcome|_reconcile_question_send_under_gate|live_owner|control_return|settlement_decision|history_context|without_retired_boundary_keys)\b" src frontend/src tests`
Expected: matches only in `src/twicc/core/migrations/0183_async_question_state_schema2.py` (embedded legacy fold) and its test.

- [ ] **Step 3: Run the tests**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_async_question_protocol.py -q`
Expected: PASS.

- [ ] **Step 4: Checkpoint** — files: the test file, `async_questions.py`.

### Task A14: Part A verification

- [ ] **Step 1: Lint** — `cd /home/twidi/dev/twicc-poc && uvx ruff check .` — no new error in the touched files.
- [ ] **Step 2: Full suites** (background) — `cd /home/twidi/dev/twicc-poc && uv run pytest -q` and `cd /home/twidi/dev/twicc-poc/frontend && npm test` — PASS; report any unrelated failure with its output (for example the flaky title test).
- [ ] **Step 3: Mutation testing** on `question_rules.py`, `client_ids.py`, `question_live_set.py` and the slice scope. These mutants must die: `<=` → `<` in `eligible`; drop the `legacy_origins` branch of R3; skip the pre-pass; `snapshot_changed` always true; `wants_user_lines` always true; drop the `twiccOriginalContent` rule; `question_slice` writing on each call. Each run `ulimit -v 8000000; timeout -k 5 600 uv run pytest <targets> -q -x`; prove each mutant landed (grep the mutated line before the run).
- [ ] **Step 4: Real-data replay (read-only)** — a scratch script, for each of the 14 question sessions of `~/.twicc/db/` (`mode=ro`):
  - (a) `convert_legacy_state(row)` batches vs the row's **stored** `batches` projection (written by today's code at its last write): 0 status and 0 `request_id` difference;
  - (b) `apply_group` over the stored user rows and question lines, from an empty state, with the new extraction (no stored send) vs the migration module's embedded legacy reduce run on the row's facts **without** the `send:` keys (F3 table, row 2: old lines have bare UUIDs, so a send's line resolves with `request_id` `None` in both): 0 status and 0 `request_id` difference on the 50 batches. Also report the status-only comparison with the stored projection (expected 0). A difference is reported with its batch, never fixed silently.
- [ ] **Step 5: Checkpoint** — report to the owner: files, test results, mutants, replay. Remind: `migrate` and the backend restart are the owner's.

---

# Part B — Step 2: end of structured sends

Part B removes structured sends on certain facts only (design §5.5, §5.9) and adds the readers of the tombstone proofs. It needs no migration: Part A writes `published`, `also_sent` and removes `rejected` sends; the startup check of Task B2 removes every send that is already done.

### In-flight harness (used by B1-B3)

Added to `tests/async_question_helpers.py`, built on `harness` and `runtime_agent(harness)` (`tests/test_codex_async_question_send.py:45-95`, `:349-376`) and the `entered`/`release` pattern of `test_background_start_keeps_prepared_until_provider_outcome` (`:379-410`):

- `async def in_flight(harness, request_id, *, payload, outcome, route="scheduled", during=None, text="Answer") -> bool` — inside `writer_scope()` (it never starts a second writer nor stops the scenario's one), runs `harness.manager.send_to_session(..., text, async_questions=payload, request_id=request_id, send_origin="human")` as a task (a non-empty `text`, so the send never takes the empty-input branch, `manager.py:415-428`). The fake SDK call sets `entered`, awaits `release`, then returns (`"accepted"`), raises `JsonRpcError(-32602, "bad input")` (`"rejected"`) or `TimeoutError` (`"uncertain"`):
  - `route="scheduled"`: `thread.turn_with_policy` (as `:389-398`);
  - `route="steer"`: the agent is set `ASSISTANT_TURN` with `agent._current_turn = turn` and `_current_turn_ready` set, and `sdk._client.request` is the fake (`method == "turn/steer"`, returns `TurnSteerResponse(turn_id="physical-turn")`), as `tests/test_codex_attachments_with_async_questions.py:305-318`.
  Between `entered` and `release` it awaits `during()` when given. It returns the send result or re-raises the send error.
- The `harness` fixture (`tests/test_codex_async_question_send.py:45-95`) opens q1 today through the removed `merge_question_facts` (`:50-63`): A9 rewrites it to open nothing; tests open their own batches with `open_question(SID, …)`, where `SID = harness.session.id`.
- `async def compute_only_apply(sid, lines)` — what a COMPUTE_ONLY batch apply does without the gate: `await run_under_db_write_lock(lambda: sync_to_async(apply_source_facts)(sid, facts, group_lines=(1, n), last_line=n))` for user facts built from `lines`.
- `async def recovery_publication(sid, client_id)` — `await run_under_db_write_lock(lambda: sync_to_async(record_publication)(sid, client_id))` (the call `_capture` makes from a recovery).
- `outcome_writes` (A0) counts `record_send_outcome` calls; `removal_writes` = `spy` on `remove_done_send`, also recording `connection.in_atomic_block` at entry; it has a `gate` (an `asyncio.Event`, set by default) awaited by a wrapper of the event-loop task `schedule_removal` **before** it calls `run_under_db_write_lock`, so a held task owns neither the writer lock nor asgiref's thread; `harness.agent_send_count()` = `thread.turn_with_policy.await_count` + the number of `turn/steer` requests the fake `sdk._client.request` received;  `removal_pending(sid, request_id)` reads the live-set mark.

### Task B1: In-flight marks and outcome writes decided in memory

**Files:**
- Modify: `src/twicc/core/services/question_live_set.py`, `src/twicc/core/services/async_questions.py`, `src/twicc/providers/codex/agent/manager.py:325-342`
- Test: `tests/test_codex_structured_send_lifecycle.py` (new)

**Interfaces:**
- Produces:
  - Live set: `mark_in_flight(session_id, request_id)`, `end_in_flight(session_id, request_id)` (Task B2 adds the end check), `in_flight(session_id, request_id) -> bool`, `mark_uncertain(session_id, request_id)`, `has_uncertain_mark(...) -> bool`.
  - `send_outcome_needs_write` (structured): `False` when the live send is absent, already `accepted`, already has this `status`, or for `uncertain` over `prepared` (then `mark_uncertain` only); `False` for `rejected` when the send has the `uncertain` mark.
  - `record_send_outcome` applies the same mark under the writer lock: `rejected` over a `prepared` send with the `uncertain` mark is a no-op (the row keeps `prepared`, the mark keeps the rank guard of `codex/async_questions.py:368-372`).
  - Manager: inside `_send_to_session_under_gate` (still under `gate_for`, which `send_to_session` holds at `manager.py:325-342`), the structured branch is wrapped in `try: … finally: end_in_flight(session_id, request_id)`, with `mark_in_flight` right after the prepare. It covers every route: scheduled (the agent's `_finish_question_submission` runs before `_delivery_future` resolves), steer, goal steer and the failure routes (`:463-481`).

- [ ] **Step 1: Write the failing tests** (async scenario rule of Global Constraints; design tests 49, 52)

```python
PAYLOAD = {"revision": 1, "batch_ids": ["q1"], "answers": [ANSWER_Q1]}

async def test_second_outcome_with_same_status_takes_no_writer_lock(harness, outcome_writes):   # 49, 52
    open_question(SID, "q1", line=1)
    assert await in_flight(harness, "r1", payload=PAYLOAD, outcome="accepted", route="steer") is True
    assert len(outcome_writes) == 1                          # agent wrote `accepted`; the manager's write skipped
    assert committed_state(SID)["sends"]["r1"]["status"] == "accepted"

async def test_uncertain_over_prepared_is_memory_only(harness, outcome_writes):            # §5.5
    open_question(SID, "q1", line=1)
    with raises_code("send_uncertain"):
        await in_flight(harness, "r1", payload=PAYLOAD, outcome="uncertain")
    assert committed_state(SID)["sends"]["r1"]["status"] == "prepared" and has_uncertain_mark(SID, "r1")
    assert outcome_writes == []

async def test_rejected_never_removes_an_uncertain_send(harness):                          # §5.5 rank guard
    open_question(SID, "q1", line=1)
    with raises_code("send_uncertain"):
        await in_flight(harness, "r1", payload=PAYLOAD, outcome="uncertain")
    record_send_outcome(SID, structured_submission("r1"), "rejected")        # a late `rejected` evidence
    assert "r1" in committed_state(SID)["sends"]

async def test_agent_accept_after_compute_only_link_takes_no_writer_lock(harness, outcome_writes):  # 52
    open_question(SID, "q1", line=1)
    during = lambda: compute_only_apply(SID, [user_line("…", client_id=cid("r1"))])
    assert await in_flight(harness, "r1", payload=PAYLOAD, outcome="accepted", during=during) is True
    assert outcome_writes == []                              # the link made it `accepted`: both outcome writes skipped
    assert committed_state(SID)["batches"]["q1"]["request_id"] == "r1"
```

- [ ] **Step 2: Run them to verify they fail** — `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_structured_send_lifecycle.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them to verify they pass** → PASS.
- [ ] **Step 5: Checkpoint.**

### Task B2: Removal at the end of a structured send

**Files:**
- Modify: `src/twicc/providers/codex/question_rules.py`, `src/twicc/core/services/async_questions.py`, `src/twicc/core/services/question_live_set.py`, `src/twicc/cli/run.py` (bind the loop before the load)
- Test: `tests/test_codex_structured_send_lifecycle.py`

**Interfaces:**
- Produces:
  - `def send_is_done(state: dict, send: dict) -> bool` (rules) — `(status == "accepted" or not boundary["batch_ids"])` (design §5.9: only an accepted send leaves, except one with an empty `batch_ids`), and (1) `published`, and (2) no `excluded_batch_ids` entry is a ready batch. Condition (0) is the caller's: not `in_flight`, or status `accepted`. So a legacy unlinked `prepared` send that the migration marked `published` stays until its line links it.
  - Every write that changes a send's fact removes it in that same write when `send_is_done` and (0) hold: `record_publication` (its consumption), any write that resolves a batch (for the sends that exclude it), `record_send_outcome`.
  - Live set: `bind_event_loop(loop)`, called in `run.py` **before** `load_live_set` (`question_live_set.bind_event_loop(asyncio.get_running_loop())`, then `await asyncio.to_thread(question_live_set.load_live_set)`), so the startup check can schedule; the end check is one function, `check_send_end(session_id: str, request_id: str) -> None` (memory only); `end_in_flight` calls it, and every commit callback that changes a send calls it too. When done and still stored: set `removal_pending`, then `loop.call_soon_threadsafe(schedule_removal, session_id, request_id)`; the task runs `run_under_db_write_lock(lambda: sync_to_async(remove_done_send)(session_id, request_id))`, which re-checks on the row and removes in one write. A second commit sees `removal_pending` and schedules nothing. A closed loop → skip. A failure clears `removal_pending`. `load_live_set()` runs the same check for every stored send and schedules the removals (this also removes the sends Part A left done).
  - The timeline gate already requires `not published` (A5): a published send kept for its exclusions costs no read.

- [ ] **Step 1: Write the failing tests** (design tests 8, 17, 21, 22, 23, 26, 30, 34, 41, 45)

```python
def test_send_ends_on_publication_when_no_excluded_batch_is_ready(codex_slice):     # 8, 41
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"]); accept(SID, "r1")
    codex_slice.ingest([user_line("…", client_id=cid("r1"))])
    assert "r1" not in committed_state(SID)["sends"]

def test_send_kept_for_excluded_batch_until_it_resolves(codex_slice):               # 17, 23
    open_question(SID, "q1", line=1); open_question(SID, "q2", line=2)
    prepare_structured(SID, "r1", batch_ids=["q1"]); accept(SID, "r1")        # q2 excluded
    codex_slice.ingest([user_line("…", client_id=cid("r1"))])
    assert committed_state(SID)["sends"]["r1"] == {"request_id": "r1", "client_message_id": cid("r1"),
        "boundary": ANY, "status": "accepted", "published": True}
    resolve_by_outside_line(SID, "q2")
    assert "r1" not in committed_state(SID)["sends"]

def test_text_only_send_keeps_skipped_records_until_consumed(codex_slice):          # 45
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"], answers=[]); accept(SID, "r1")
    assert committed_state(SID)["sends"]["r1"]["answer_records"][0]["outcome"] == "skipped"
    with CaptureQueriesContext(connection) as ctx:
        codex_slice.ingest([user_line("text only", client_id=cid("r1"))])
    assert timeline_event_answers(SID)[0]["outcome"] == "skipped" and "r1" not in committed_state(SID)["sends"]
    assert table_count(ctx, "UPDATE", "core_asyncquestionstate") == 1     # removed in the consumption write

def test_late_recovery_publication_and_no_per_slice_work(codex_slice, query_log):   # 26
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"]); accept(SID, "r1")
    codex_slice.ingest([user_line("…", client_id=cid("r1"), timestamp=BEFORE_TIMELINE_SINCE)])  # `_capture` skips (`:278`)
    query_log.clear()
    codex_slice.ingest([user_line("other"), assistant_line("ok")])
    assert query_log.count("core_asyncquestionstate") == 0                 # nothing per slice while it waits
    saved_turn_end_with_ref(SID, NativeMessageRef("codex_client", cid("r1")))   # what `_saved_ref_groups` reads (`:730`)
    with transaction.atomic():                     # as the production caller `_apply_referenced_sources` (`timeline_decision_task.py:439-450`)
        recover_referenced_messages(SID)           # as `tests/test_timeline_messages.py:244-256`
    assert timeline_event_answers(SID) and "r1" not in committed_state(SID)["sends"]
async def test_compute_only_link_and_recovery_consumption_during_flight(harness, outcome_writes, removal_writes):  # 21, 22
    open_question(SID, "q1", line=1)
    async def during():
        await compute_only_apply(SID, [user_line("…", client_id=cid("r1"))])  # link: `accepted`, q1 resolved
        await recovery_publication(SID, cid("r1"))                             # consumption
        assert "r1" not in committed_state(SID)["sends"]                       # removed in the consumption write
    assert await in_flight(harness, "r1", payload=PAYLOAD, outcome="accepted", during=during) is True
    assert outcome_writes == [] and removal_writes == []                     # no outcome write, no deferred task

async def test_rejected_send_is_removed_at_first_rejected_write_and_sender_sees_it(harness, outcome_writes):  # 22
    open_question(SID, "q1", line=1)
    with pytest.raises(Exception):                 # the sender sees the rejection (as `tests/test_codex_async_question_send.py:422-423`)
        await in_flight(harness, "r1", payload=PAYLOAD, outcome="rejected")
    assert "r1" not in committed_state(SID)["sends"] and len(outcome_writes) == 1
    assert committed_state(SID)["batches"]["q1"]["status"] == "ready"

async def test_deferred_removal_runs_once_outside_any_transaction(harness, removal_writes):   # 30, 34
    # `removal_writes.gate` (an asyncio.Event) holds the scheduled removal task before it takes the writer lock,
    # so the second trigger below always runs while the first task is pending (no race with the send task).
    removal_writes.gate.clear()
    open_question(SID, "q1", line=1)
    empty = {"revision": 1, "batch_ids": [], "answers": []}                 # structured: q1 excluded, published at prepare
    async def during():
        await compute_only_apply(SID, [user_line("outside reply")])         # resolves q1: facts (1), (2) now hold
        assert "r1" in committed_state(SID)["sends"]                         # (0) fails: in flight, not accepted
    with raises_code("send_uncertain"):
        await in_flight(harness, "r1", payload=empty, outcome="uncertain", during=during)
    assert removal_pending(SID, "r1")                                        # set at the end mark, task scheduled
    question_live_set.check_send_end(SID, "r1")                              # a second trigger while the task waits
    removal_writes.gate.set()
    await drain_scheduled_removals()
    assert "r1" not in committed_state(SID)["sends"]
    assert [call["in_atomic_block"] for call in removal_writes] == [False]   # one task only (the `removal_pending`
                                                                             # guard), outside any transaction

async def test_done_sends_are_removed_at_load():                                    # 34, Part A leftovers
    store_row(SID, state_with(tombstone("q1", "sent", "r1"), send("r1", status="accepted", published=True),
                              send("r2", status="prepared", batch_ids=["q1"], published=True)))   # legacy unlinked
    bind_event_loop(asyncio.get_running_loop()); await asyncio.to_thread(load_live_set)
    await drain_scheduled_removals()
    assert list(committed_state(SID)["sends"]) == ["r2"]                   # status condition of `send_is_done`
```

- [ ] **Step 2: Run them to verify they fail** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them to verify they pass** (with `tests/test_timeline_question_answers.py`) → PASS.
- [ ] **Step 5: Checkpoint.**

### Task B3: Readers of the tombstone proofs

**Files:**
- Modify: `src/twicc/core/services/question_live_set.py`, `src/twicc/core/services/async_questions.py` (`reconcile_from_memory`), `src/twicc/providers/codex/agent/manager.py` (repeated `request_id`)
- Test: `tests/test_codex_structured_send_lifecycle.py`

**Interfaces:**
- Produces:
  - Live set: `def request_proved_accepted(session_id: str, request_id: str) -> bool` — a `sent` tombstone whose `request_id` is it, or any tombstone (`sent` or `dismissed`) whose `also_sent` lists it. A `dismissed` tombstone's `request_id` is a dismissal id and never proves a send.
  - Manager, repeated `request_id`: absent send and `request_proved_accepted` → `return True`, no read, no `async_questions_stale`; absent otherwise → delivered again (D3).
  - `reconcile_from_memory`: absent send and `request_proved_accepted` → `accepted`, plus the resolutions of the tombstones that name it.
  - The frontend `also_sent` readers ship in Part A (Task A12); B3 adds no frontend change.

- [ ] **Step 1: Write the failing tests** (design tests 24, 28, 37, D6)

```python
async def test_duplicate_frame_of_consumed_send_returns_true_without_reading(harness, query_log):   # 37
    open_question(SID, "q1", line=1)
    await in_flight(harness, "r1", payload=PAYLOAD, outcome="accepted")
    await recovery_publication(SID, cid("r1"))                                # consumed and removed
    assert "r1" not in committed_state(SID)["sends"]
    query_log.clear(); delivered_before = harness.agent_send_count()
    assert await harness.send(payload=PAYLOAD, request_id="r1") is True       # duplicate frame
    assert query_log.count("core_asyncquestionstate") == 0 and harness.agent_send_count() == delivered_before

async def test_late_reconcile_answers_accepted_from_tombstone(harness):                  # 24, D6
    open_question(SID, "q1", line=1); prepare_structured(SID, "r1", batch_ids=["q1"])   # tab 2 answers q1
    resolve(SID, "q1", request_id="r0")                                       # tab 1's send resolves q1 first
    with django_capture_on_commit_callbacks(execute=True):
        record_send_outcome(SID, structured_submission("r1"), "accepted")    # r1 selected a tombstone
    assert committed_state(SID)["batches"]["q1"]["also_sent"] == ["r1"]
    await recovery_publication(SID, cid("r1"))                                # removed
    result = reconcile_from_memory(SID, ["r1"])
    assert result["requests"] == {"r1": "accepted"}
    assert result["snapshot"]["resolutions"]["q1"]["also_sent"] == ["r1"]
def test_proof_rules_for_sent_and_dismissed_tombstones():                                # M1 round 2
    put_state(SID, state_with(tombstone("q1", "dismissed", "d1", also_sent=["r2"]), tombstone("q2", "sent", "r3")))
    assert not request_proved_accepted(SID, "d1")          # a dismissal id is not a send
    assert request_proved_accepted(SID, "r2")              # `also_sent` proves whatever the status
    assert request_proved_accepted(SID, "r3")
```

- [ ] **Step 2: Run them to verify they fail** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them to verify they pass** — `uv run pytest tests/test_codex_structured_send_lifecycle.py -q` and `cd /home/twidi/dev/twicc-poc/frontend && npm test` → PASS.
- [ ] **Step 5: Checkpoint.**

### Task B4: Part B verification

- [ ] **Step 1:** `cd /home/twidi/dev/twicc-poc && uvx ruff check .` — no new error.
- [ ] **Step 2:** full suites in the background (`uv run pytest -q`, `npm test`) — PASS.
- [ ] **Step 3:** mutants on `send_is_done`, `send_outcome_needs_write`, `record_publication`, `request_proved_accepted`: drop condition (2) of `send_is_done`; drop its status condition; treat `failed` as `found`; skip the `uncertain` mark; remove the `removal_pending` guard; accept a `dismissed` tombstone's `request_id` as proof; ignore `also_sent` on `dismissed` tombstones. Each must die; prove each landed.
- [ ] **Step 4:** checkpoint and report to the owner (files, results, mutants). Remind the backend restart.

---

## Self-review against the design

| Design item | Task |
|---|---|
| §5.2 schema 2, revision start, rows only for question sessions | A3, A4, A7 |
| §5.3 client id | A1, A9 |
| §5.4 live set (built before watcher, on_commit, lock, deletion) | A5 |
| §5.5 structured vs plain, fences, repeated id, plain R5 | A7, A9; B1 (outcome skips, uncertain mark), B3 (tombstone proof) |
| §5.6 R0-R7, pre-pass, R1 scan (both ranges), single slice write | A2, A3, A7, A8 |
| §5.7 read/write table | A3 (`relevant_facts`), A5, A7, A8, A11 |
| §5.8 snapshot and UI merge | A3, A11, A12 (incl. the frontend `also_sent` readers and the durable `reconciledUncertain` mark); B3 (backend tombstone proofs) |
| §5.9 lifetimes | A7 (`rejected`, `published`), B1, B2 |
| §5.10 paths (agent start, stop, SDK events) | A10 |
| §5.11 code removed | A10, A13 |
| §5.12 migration | A4 |
| §7 design tests 1-53 | cited next to each test; 3, 4, 5 also at path level (A8, A9); 9 and the protocol arrival orders through the R1 scan (A7, A13); 10 long-ago draft (A11); 53 at the view (A11) |
| §11 rejected approaches | Global Constraints; no task stores, reads or re-checks any of them |
