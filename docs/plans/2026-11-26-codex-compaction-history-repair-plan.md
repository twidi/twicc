# Codex Compaction History Repair Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rewrite the Codex `compacted` contents stored before commit `606f937b9` to their reduced form (no history copies), in the daily content maintenance, one item per writer-lock hold, so SQLite can reuse about 4.65 GB of pages.

**Architecture:** A new module `src/twicc/core/content_storage/compaction_repair.py` holds the synchronous parts: state read/write, session pages, candidates, the preparation (off the lock) and the publication (one item, one transaction). `content_maintenance_task.py` gets a new stage that drives a walk with the existing `prepare(...)` (codec worker) and `background_write(...)` (background lease) primitives, after the pass is recorded.

**Tech Stack:** Python ≥ 3.13, Django 6 (SQLite WAL), orjson, pytest (`uv run pytest`).

**Spec:** [docs/plans/2026-11-26-codex-compaction-history-repair-design.md](2026-11-26-codex-compaction-history-repair-design.md) (reviewed, PASS round 8). Read it first: section numbers below refer to it.

## Global Constraints

- No `DELETE` of any content row; no table scan under the writer lock (spec §3.3).
- Writer lock held for one item at a time, never for a batch (spec §3.4).
- No startup data migration; the only migration adds two nullable columns to `ContentCompressionSweep` (spec §3.5, §6).
- A migration never imports application code (project rule).
- In-place rewrite writes `payload`, `sha256`, `raw_size` together, `codec='plain'`, `dictionary_id=NULL`, `compression_attempt_version=NULL`, `compression_no_gain=FALSE` (spec §7.4).
- Emptied-row payload, exactly: `{"twicc_unreferenced_content":<row id>,"repaired_at":"<ISO 8601 UTC time>"}` serialized with `orjson.dumps`, `session_ids=[]` (spec §7.4).
- Reduction function: `get_provider_helpers('codex').source_line(text)` (spec §7.3).
- Outcomes are exactly `committed`, `stale`, `refused`, `failed` (spec §7.4).
- `orjson`, never stdlib `json`; `NamedTuple` for immutable records (project rule).
- Never commit `src/twicc/runtime_diagnostics.py`, `tests/test_runtime_diagnostics.py`, the `src/twicc/cli/run.py` diagnostic hunk, or the `README.md` diagnostic line (owner rule). Never edit an existing `docs/plans/` file.
- Tests run with `cd <checkout> && uv run pytest ...`; scripted loops (mutations) with `timeout -k 5 <s> ...`.

## Review Focus

1. A very long Codex session (100,000+ items, many compactions): the preparation reads stay off the lock and each publication stays one item → tested in Task 4 (one `background_write` per item) and measured in Task 5.
2. The maintenance stops in the middle of a walk (shutdown): no state written by the interrupted page, the next pass resumes from the last hint → Task 4 test `test_stop_mid_walk_writes_no_state_and_resumes_from_hint`.
3. A zstd row compressed with a provider dictionary: decoded and rewritten plain → Task 2 test `test_prepare_decodes_a_zstd_row`, Task 3 test `test_rewrite_makes_a_zstd_row_plain`.
4. Live slices writing while the stage runs: the stage never takes the lock for longer than one item and yields to foreground demand → Task 4 test `test_each_item_is_one_background_write`.
5. A database with no Codex compaction item: the first walk is a confirmation walk and writes the marker at once → Task 4 test `test_no_candidate_writes_the_marker_on_the_first_walk`.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/twicc/core/models.py` (modify `ContentCompressionSweep`) | Two new nullable fields. |
| `src/twicc/core/migrations/0184_compaction_repair_state.py` (create) | `AddField` × 2, no data operation. |
| `src/twicc/core/content_storage/compaction_repair.py` (create) | State helpers, pages, candidates, preparation, publication. Synchronous; no asyncio. |
| `src/twicc/content_maintenance_task.py` (modify) | The stage driver (`repair_compaction_history`) and its call after `record_sweep_state`. |
| `tests/test_compaction_repair.py` (create) | Tasks 1-3 unit tests. |
| `tests/test_compaction_repair_stage.py` (create) | Task 4 walk tests. |

---

### Task 1: State columns and their helpers

**Files:**
- Modify: `src/twicc/core/models.py` (`ContentCompressionSweep`)
- Create: `src/twicc/core/migrations/0184_compaction_repair_state.py`
- Create: `src/twicc/core/content_storage/compaction_repair.py`
- Test: `tests/test_compaction_repair.py`

**Interfaces:**
- Produces:
  - fields `ContentCompressionSweep.compaction_repair_after = CharField(max_length=<Session.id max_length>, null=True)` and `compaction_repair_done_at = DateTimeField(null=True)`;
  - `class RepairState(NamedTuple): after: str | None; done_at: datetime | None`;
  - `read_repair_state() -> RepairState | None` (None when the sweep row does not exist);
  - `write_repair_hint(after: str | None, active: frozenset[str]) -> None` and `write_repair_done(now: datetime, active: frozenset[str]) -> None`: each opens `immediate_content_transaction()` (as `record_sweep_state` does) and runs `ContentCompressionSweep.objects.filter(pk=1).update(...)` of its own column only (no create). `active` is ignored: `_apply` appends it (`content_maintenance_task.py:782`).

- [ ] **Step 1: Write the failing tests**

```python
def test_state_is_none_without_a_sweep_row(): assert read_repair_state() is None
def test_hint_and_marker_round_trip(sweep_row):
    write_repair_hint("s-42", frozenset()); assert read_repair_state() == RepairState("s-42", None)
    write_repair_done(NOW, frozenset()); assert read_repair_state() == RepairState("s-42", NOW)
def test_record_sweep_state_keeps_the_repair_columns(sweep_row):
    write_repair_hint("s-42", frozenset()); write_repair_done(NOW, frozenset())
    record_sweep_state(frozenset(), {}, False, frozenset())
    assert read_repair_state() == RepairState("s-42", NOW)
def test_repair_writes_keep_the_sweep_columns(sweep_row):
    before = read_sweep_state(); write_repair_hint(None, frozenset()); assert read_sweep_state() == before
```
(`sweep_row`: a fixture creating `ContentCompressionSweep(pk=1, completed_at=NOW)`. Both new test files use
`pytestmark = pytest.mark.django_db(transaction=True)`: `immediate_content_transaction()` refuses to run inside the
plain `django_db` atomic wrapper.)

- [ ] **Step 2: Run them to verify they fail** — `uv run pytest tests/test_compaction_repair.py -q` → FAIL (import error).
- [ ] **Step 3: Add the two fields and migration `0184`** (`AddField` only, dependency on `0183_async_question_state_schema2`, no import from `twicc`), then the `RepairState` type and the three helpers.
- [ ] **Step 4: Run the tests** — same command → PASS. Also `uv run python -m django makemigrations --check --dry-run --settings=twicc.settings_test` → "No changes detected".
- [ ] **Step 5: Commit** — `git add` the four files one by one; message `feat(content): state columns for the compaction history repair`, with a body and the `Co-Authored-By` trailer (every commit of this plan).

---

### Task 2: Pages, candidates and preparation

**Files:**
- Modify: `src/twicc/core/content_storage/compaction_repair.py`
- Test: `tests/test_compaction_repair.py`

**Interfaces:**
- Consumes: Task 1 module.
- Produces:
  - `PAGE_SIZE = 50`;
  - `repair_session_page(after: str | None) -> list[str]`: Codex session ids ordered by id, after `after` (no `id__gt` when None), at most `PAGE_SIZE` (spec §7.1);
  - `class RepairCandidate(NamedTuple): item_id: int; session_id: str; current_id: int | None; original_id: int | None`;
  - `repair_candidates(session_ids: Sequence[str]) -> list[RepairCandidate]`: one `kind='compact_summary'` query per session (index `idx_session_kind_line`), items in line order (spec §7.2);
  - `class RowRewrite(NamedTuple): content_id: int; observed_sha256: bytes; encoded: EncodedContent`;
  - `class RepairPlan(NamedTuple): item_id: int; session_id: str; current: RowRewrite | None; original: RowRewrite | None; merge: bool; empty_original: bool; original_id: int | None; observed_current_id: int; observed_original_sha256: bytes | None` (set whenever `empty_original`; the emptying guard needs it);
  - `prepare_repair(candidate: RepairCandidate) -> RepairPlan | None`: `None` = skip (spec §7.3, general skip rule first); raises `ContentIntegrityError` on a corrupt row (the stage maps it to `failed`).

Branch table to implement (spec §7.3), `C'`/`O'` = `source_line` of the decoded current/original. "Distinct
original" means `original_id is not None and original_id != current_id`.

| Case | Plan |
|---|---|
| `current_id` None | `None` (skip) |
| no distinct original, `C'` == text | `None` |
| no distinct original, `C'` != text | `current=RowRewrite(...)`, merge False |
| distinct original, `O' == C'`, original `session_ids == [S]`, no other item of S references it | merge True, `empty_original=True`, `current` always set (even when `C'` == current text) |
| same, but another item of S references it (`SessionItem.objects.filter(session_id=S).filter(Q(current_content_id=X)\|Q(original_content_id=X)).exclude(pk=item).exists()`) | merge True, `empty_original=False`, `current` always set |
| distinct original, `O' == C'`, other owners | `current` set only when `C'` != current text, merge False; else `None` |
| distinct original, `O' != C'` | `current` set when it changes, `original` set when it changes, merge False; both unchanged → `None` |

- [ ] **Step 1: Write the failing tests** (one per row above, plus):

```python
def test_page_orders_codex_ids_after_the_cursor_and_ignores_other_providers(...)
def test_candidates_read_only_compact_summary_items(...)
def test_prepare_decodes_a_zstd_row(content_row_factory, ...)  # compressed=True: plan's encoded text == source_line(text)
def test_prepare_raises_on_a_corrupt_row(...)  # payload bytes changed under the same sha256 -> ContentIntegrityError
def test_prepare_keeps_a_merge_when_another_item_of_the_session_references_the_original(...)
```
Each plan assertion checks `encoded.payload.decode() == source_line(old_text)` and `orjson.loads(...)` has none of the three keys.

- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement** the five symbols; decode with `decode_content`, encode with `encode_plain`; take `session_ids` and `sha256` from the `SessionItemContent` instance loaded for `decode_content` (a second read of a column after `payload` would walk its overflow chain again).
- [ ] **Step 4: Run the tests → PASS.**
- [ ] **Step 5: Commit** — `git add` `src/twicc/core/content_storage/compaction_repair.py` then `tests/test_compaction_repair.py`; `feat(content): prepare the compaction history repair`.

---

### Task 3: Publication of one item

**Files:**
- Modify: `src/twicc/core/content_storage/compaction_repair.py`
- Test: `tests/test_compaction_repair.py`

**Interfaces:**
- Consumes: Task 2 `RepairPlan`.
- Produces: `publish_repair(plan: RepairPlan, active: frozenset[str]) -> str` returning `"committed"`, `"stale"` or `"refused"`. It opens `immediate_content_transaction()` itself, so it must be called outside any atomic block (as `_apply` does), and receives `active` as its last positional argument (`_apply` appends it).

Statement order inside the transaction (spec §7.4): for a merge, (1) item `UPDATE original_content_id = current id` guarded by `id`, `current_content_id`, `original_content_id`; (2) when `empty_original`: empty the original row, guarded by `id`, observed `sha256` and `session_ids=[S]` (JSONField exact lookup); (3) rewrite the current row (always, guarded by `id` and observed `sha256`); (4) the fence: `roots = native_root_ids([S])`, ids = distinct of `{root, S}` without `None`, capture `capture_plaintext_certificate` for each, `invalidate_roots(ids)`, carry each non-`None` snapshot. Without a merge: rewrite `current` and/or `original` (guarded), no fence. Any guarded statement with a zero row count raises a private `_Stale` exception inside the block → `"stale"`. `IntegrityError` caught outside the `with` block → `"refused"` (log once at info with item and content ids).

- [ ] **Step 1: Write the failing tests:**

```python
def test_rewrite_replaces_text_digest_and_size_in_place(...)  # same id, decode == reduced, session_ids and item FKs unchanged
def test_rewrite_makes_a_zstd_row_plain(...)  # codec 'plain', dictionary None, compression fields reset; row in plain partial index query
def test_merge_points_both_slots_to_the_reduced_row_and_empties_the_original(...)  # payload == {"twicc_unreferenced_content": id, "repaired_at": ...}, session_ids == []
def test_merge_without_emptying_keeps_the_original(...)
def test_merge_fences_the_root_and_carries_the_certificate(...)  # native child S with a distinct root, certified hot session (plaintext_verified_epoch == content_state_epoch): both epochs bumped, certificates carried
def test_plain_rewrite_bumps_no_epoch(...)
def test_changed_row_or_item_is_stale_and_changes_nothing(...)  # parametrize: current sha changed, original sha changed (both on a plain rewrite or a merge), and, on a merge plan with empty_original=True: item original FK changed, item current FK changed, original session_ids changed
def test_merge_whose_original_already_holds_the_reduced_text_succeeds(...)  # emptied first, then the current rewrite: committed
def test_merge_supersedes_a_compute_application_prepared_before_it(...)  # begin a compute application, publish the merge, apply: validate_compute_application / guard_storage reject it
def test_unique_digest_conflict_is_refused_and_the_next_item_publishes(...)  # same connection, second publish committed
def test_publication_never_deletes(...)  # CaptureQueriesContext: no statement starts with DELETE
```
- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement `publish_repair`** with `SessionItemContent.objects.filter(...).update(...)` / `SessionItem.objects.filter(...).update(...)` (row counts give the guards), `orjson.dumps` for the marker, `timezone.now().isoformat()` for `repaired_at`.
- [ ] **Step 4: Run the tests → PASS.**
- [ ] **Step 5: Commit** — `git add` the module then the test file; `feat(content): publish one compaction history repair`.

---

### Task 4: The maintenance stage

**Files:**
- Modify: `src/twicc/content_maintenance_task.py`
- Test: `tests/test_compaction_repair_stage.py`

**Interfaces:**
- Consumes: Tasks 1-3.
- Produces: `async def repair_compaction_history(prepare, publish_one, write_state, stop_event) -> None` at module level:
  - `prepare(function, *args)`: the codec-worker call (the closure of `start_content_maintenance_task`);
  - `publish_one(plan) -> str | None`: built in `start_content_maintenance_task` as an `async def` holding `holder = [None]` and a sync wrapper `(plan, active) -> outcome` that stores `publish_repair(plan, active)` into the holder; it calls `background_write(wrapper, plan, waiting=True)` and returns `holder[0]` when it ran, else `None` (stop: the stage returns at once);
  - `write_state(function, *args) -> None`: `await _apply(function, *args)` without a lease (a foreground grant, like `record_sweep_state`), for the hint and the marker. No background lease is taken for state writes, so a pass that changed nothing still takes no background lease (`content_maintenance_task.py:1319-1321`).
  - Call site: an `else:` clause of the `try` around `_apply(record_sweep_state, ...)` (`content_maintenance_task.py:1318-1324`), inside `if done and not stop_event.is_set()`, wrapped in its own `try/except Exception` that logs at warning level and never changes `outcome`. `background_write` and `flush_certifications` stay unchanged.
  - **Deviation from spec §5 / §7.5:** state writes use a foreground grant, like `record_sweep_state` (`content_maintenance_task.py:1319-1322`), so a pass that changed nothing takes no background lease (tests `test_content_maintenance.py:222-225` and `test_content_maintenance_end_to_end.py:87-97` reject any).

Walk (spec §7): read the state (`None` → return); done → return; `after = state.after`; `from_first = after is None`; counts `committed = stale = refused = failed = 0`; check `stop_event` before each page, each item and each state write (set → return without writing); loop pages; once a page is read, `after = page[-1]` (before its candidates are handled, whatever happens to them); per page, per candidate: prepare (`ContentIntegrityError` → `failed += 1`, logged once at info with the item and content ids, continue; any other exception propagates: the call site logs it at warning level); `None` → continue; publish (`None` → return without state write); count; at the end of a page with ≥ 1 commit → `write_state(write_repair_hint, after)`; empty page → if `from_first and committed == stale == 0` → `write_state(write_repair_done, now)`, else `write_state(write_repair_hint, None)`; then return (one walk per pass). Log one info line with the four counts at the end of a walk.

- [ ] **Step 1: Write the failing tests** (fake `prepare` = `asyncio.to_thread(function, *args)`; fake `publish_one` = `asyncio.to_thread(publish_repair, plan, frozenset())` or a scripted outcome; fake `write_state` = `asyncio.to_thread(function, *args, frozenset())`; ORM calls never run on the event loop thread):

```python
def test_repairing_walk_resets_the_hint_then_confirmation_walk_writes_the_marker(...)
def test_resumed_walk_never_writes_the_marker(...)
def test_failed_and_refused_items_do_not_block_the_marker(...)
def test_stale_result_resets_the_hint(...)
def test_stop_mid_walk_writes_no_state_and_resumes_from_hint(...)  # publish_one returns None
def test_other_preparation_error_ends_the_stage_without_state(...)
def test_done_marker_makes_only_the_state_query(...)  # the fakes record the functions they run: exactly [read_repair_state]
def test_each_item_is_one_background_write(...)  # count publish_one calls == published items (any outcome)
def test_no_candidate_writes_the_marker_on_the_first_walk(...)
def test_stage_runs_after_a_recorded_pass_and_its_failure_keeps_the_pass_complete(...)  # real start_content_maintenance_task with writer_state (import it as tests/test_content_maintenance_end_to_end.py:20 does) and compute_executor_started, as tests/test_content_maintenance_end_to_end.py:26-98 does (INITIAL_DELAY 0, patched _wait); patch repair_compaction_history to raise
def test_real_wiring_grants_one_background_lease_per_published_item(...)  # same harness, real stage; count background grants only while the stage runs: grants == published items
def test_pair_with_different_reduced_texts_publishes_both_rows(...)
def test_compute_pending_between_preparation_and_publication_publishes_nothing(...)  # real background_write: nothing published while compute is pending; then a stop gives no state write
def test_pages_without_candidates_or_with_only_refused_items_advance_the_cursor(...)
def test_override_between_two_walks_delays_the_marker_by_one_walk(...)
def test_inline_item_does_not_block_the_marker(...)
def test_shared_original_residue_then_marker_on_the_next_walk(...)  # parametrize: original owned by another session; original referenced by another item of the same session
def test_flush_certifications_still_removes_a_batch_that_certifies_nothing(...)
```
- [ ] **Step 2: Run them to verify they fail.**
- [ ] **Step 3: Implement** `repair_compaction_history` and its call site. Only publications go through `publish_one` / `background_write`; the hint and the marker go through `write_state` (foreground `_apply`, no lease).
- [ ] **Step 4: Extend the `_apply` whitelist** of `tests/test_content_maintenance_compute_gate.py:121-131` with the stage's state writers (`write_repair_hint`, `write_repair_done`) (that test creates no sweep row, so the stage stops at its state read there); then run by name `tests/test_content_maintenance.py::test_combined_timer_empty_pages_take_no_lease_and_preserve_filesystem_flag`, `tests/test_content_maintenance_end_to_end.py::test_compute_then_conformant_pass_has_zero_payload_or_publication` and `tests/test_content_maintenance_compute_gate.py` → PASS.
- [ ] **Step 5: Run the tests → PASS**, then the suites that run the real loop: `uv run pytest tests/test_content_maintenance*.py tests/test_compaction_repair*.py tests/test_content_compression_sweep.py tests/test_content_session_promotion.py tests/test_codex_compute_recovery.py tests/test_compute_continuation.py tests/test_compute_publication_integration.py -q` → PASS.
- [ ] **Step 6: Commit** — `git add` `src/twicc/content_maintenance_task.py`, `tests/test_compaction_repair_stage.py`, `tests/test_content_maintenance_compute_gate.py` one by one; `feat(content): repair old Codex compaction contents in the daily maintenance`.

---

### Task 5: Verification on a copy of the real database (not committed)

**Files:** a scratch script only, in the session scratch dir (`/home/twidi/.twicc/scratch/<session>/repair_dry_run.py`); nothing in the repository.

- [ ] **Step 1: Copy the database** — check free space ≥ 2 × 30 GB (copy plus its own WAL) with `df`. Copy in one
  backup step from a read-only source: `src = sqlite3.connect('file:/home/twidi/.twicc/db/data.sqlite?mode=ro',
  uri=True); dst = sqlite3.connect(<scratch copy path>); src.backup(dst)` (default `pages=-1`: a consistent snapshot;
  a stepped backup restarts on every live write). The long read lets the live WAL grow during the copy: run it when the
  backend is quiet. Never open the real database read-write.
- [ ] **Step 2: Migrate the copy only** — the dedicated settings module lives in the scratch dir, starts with
  `from twicc.settings_migration import *` (the startup migration settings and backend), overrides `NAME` with the copy
  path, and asserts at import time that `NAME` resolves inside the scratch dir and is not `~/.twicc/db/data.sqlite`
  (the same module serves Step 3). Run `cd /home/twidi/dev/twicc-poc && PYTHONPATH=<scratch> TWICC_DATA_DIR=<scratch>
  uv run python -m django migrate core 0184 --settings=<module>` (leave `TWICC_SQLITE_STANDARD_MIGRATIONS` unset).
  This migrates the scratch copy, never the real database (the owner keeps the real `migrate`). Then assert that the
  `ContentCompressionSweep` row `pk=1` exists on the copy (else the stage returns at once and reports nothing).
- [ ] **Step 3: Run the real stage on the copy** — `TWICC_DATA_DIR` set to the scratch dir for that run, and a
  dedicated settings module whose `DATABASES['default']['NAME']` is the copy path; before any write, assert that `NAME` resolves inside the scratch dir and is not
  `~/.twicc/db/data.sqlite`. Snapshot first, for every Codex `compact_summary` item, `sha256(source_line(old current))`
  and the count and `sum(raw_size)` of all non-`compact_summary` content rows. Drive the real
  `repair_compaction_history` twice with thread adapters for `prepare`, `publish_one` and `write_state` (repairing
  walk, then confirmation walk), timing each publication.
- [ ] **Step 4: Check on the copy** — the `prepare` and `publish_one` adapters record each item's outcome; every touched
  row decodes; for the `committed` items and the items skipped as already reduced, the current digest equals its
  snapshot and none of the three keys remains; the `refused` and `failed` items and the kept originals are listed apart
  with their count and remaining bytes; no item references a row holding `twicc_unreferenced_content`; every emptied row has
  `session_ids == []`; the second walk counts 0 `committed` and 0 `stale`; the marker is written; non-`compact_summary`
  rows unchanged (count and `sum(raw_size)`); freed space = change of `PRAGMA freelist_count` × `page_size`, plus the
  change of `sum(length(payload))` of the touched rows; max and p95 publication time.
- [ ] **Step 5: Report** the numbers to the owner; delete the copy.

---

### Task 6: Mutation pass and full suite

- [ ] **Step 1: Mutants** (each with `ulimit -v 4000000; timeout -k 5 900`; back up the file with `cp` to the scratch dir and restore it with `cp`, never `git checkout --` or `git restore`; check each mutant really applied before running): the digest guards (current and original), the item FK guards (current and original), the `session_ids` guard, the merge order (rewrite before emptying), the merge condition (`O' == C'` and `session_ids == [S]`), the general skip rule, the confirmation condition (`from_first` and `committed == stale == 0`), the refusal handling, the `failed` mapping, the provider and kind filters, the fence call. Each must make at least one test fail; add a test for any survivor.
- [ ] **Step 2: Full suite** — `cd <checkout> && timeout -k 5 2400 uv run pytest -q` → all pass.
- [ ] **Step 3: Owner TODO** — the owner applies migration `0184` (startup does it) and restarts the backend; the repair then runs in the next daily pass (30 min to 24 h after the start).
