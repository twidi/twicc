# Timeline Feed Retrieval Performance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every timeline read of the spec answer within its bound (single filter < 100 ms, combination < 500 ms, memory and disk, with and without the hostile volume), without changing what any page returns.

**Architecture:** `turns_below` becomes one raw `UNION ALL` statement, computed only when the Timeline panel draws the turn rail (`turns_below=1`). A family filter page becomes kind-driven: a plain `kind IN (...)` forced onto `idx_timeline_kind` (global) or onto the new `idx_timeline_kind_project` (project scope) with `INDEXED BY`, through one helper `with_index`. `idx_timeline_external` leads with `via`. The final-message read, the session-table reads and the CLI/MCP listing (also through `with_index`) get their plan fixes. The opt-in bench gets a realistic mix, new cases, a reusable database file and a disk mode.

**Tech Stack:** Django 6.1 ORM + raw SQL on SQLite (3.37+; dev venv 3.53.1), pytest + pytest-django, Vue 3 + `node --test`.

**Spec:** `docs/plans/2026-11-21-timeline-feed-performance-spec.md` (single source of truth; section numbers below refer to it). Prototypes (throwaway, not code to copy): `/home/twidi/.twicc/scratch/4b011f11-a86a-4975-8e60-2cb776514abd/bench/variants.py` (`_tb`, `_kd6`), `measure.py`, `common.py`, `dbg5.py`, `dbg6.py`, `ANALYSIS.md`.

## Global Constraints

- **Repo:** `/home/twidi/dev/twicc-poc`. Prefix every command with `cd /home/twidi/dev/twicc-poc && ` (or `cd /home/twidi/dev/twicc-poc/frontend && `).
- **Spec and plan:** the owner commits the spec and this plan before Task 1. Implementers never edit either file.
- **Python:** always `uv run python …` / `uv run pytest …`. Lint: `uvx ruff check <paths>` (never `uv run ruff`). Never `uv pip`, never `uv add`, never `npm install`/`npm ci`.
- **No `migrate` on a real database.** pytest-django migrates its own test database; the bench migrates only its own bench files (Task 2). The owner applies migration 0177 (Task 6) and restarts the backend.
- **Never edit an existing migration. Never import application code in a migration.** 0177 imports only `from django.db import migrations, models`.
- **Shared checkout.** Other agents and the owner keep uncommitted changes, which change over time. Run `git status` before each commit. Never run `git stash`, `git restore`, `git checkout -- <path>`, `git checkout <ref>`, `git reset`, `git clean`, `git add -A`, `git add .`, `git add -p`, `git commit -a`.
- **Commit steps** stage ONLY the task's files by explicit path. Before `git add`, run `git diff --stat -- <task files>`. If a task file holds hunks you did not write, stage only your hunks: write your patch against the HEAD copy (`git show HEAD:<path>`) into a file, then `git apply --cached <patch>`. After staging, `git diff --cached --name-only` must list exactly the task's files.
- **Commit message:** Conventional Commit subject (`type(scope): lowercase summary`), a body that explains the change, then the trailer `Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>`. Replace `<MODEL>` with the exact name of the model the executor runs as (`CLAUDE.md`: never hardcode it).
- **No change of what a page returns** (spec section 2, non-goals): for the same request, rows, order, `has_more`, `sessions`, `truncated`, `latest_id` and (when asked) `turns_below` stay identical. One alignment only: a sessionless row with a provider value stays under a provider filter (spec 2).
- **Bounds:** `SINGLE_BOUND_MS = 100`, `COMBINATION_BOUND_MS = 500`, unchanged in every mode.
- **i18n:** the new 400 message has the key `backend.timeline.turns_below`, English text `turns_below must be 0 or 1.`, in all five catalogs next to `backend.timeline.include_muted`.
- **Frontend:** no package install, no `npm run build` (no non-HMR bundle is touched).
- **Bench runs:** the bench is opt-in and slow (generation ~130-150 s per million rows). Run it in the background with `timeout -k 5 <s>`, and from Task 2 on always with a cache file. Cache directory (outside every TwiCC data dir): `/home/twidi/.cache/twicc-timeline-bench`, one file per volume: `bench.sqlite3` (normal) and `bench-hostile.sqlite3` (hostile). Every bench command below starts with `mkdir -p /home/twidi/.cache/twicc-timeline-bench &&`, and redirects its output to a log file in that directory.
- **Bench before Task 8:** the bench still fails its bounds on the known cases (spec D3, D4, D7). A "bench result" step of Tasks 3 to 6 records the numbers of the affected cases in the task report; a failing final assertion is expected there. From Task 8 on, the bench must pass.
- **Long test runs:** the whole Python suite runs in the background: `timeout -k 5 3600 uv run pytest -q`. Each test item must stay well under the 120-second per-test limit (`pyproject.toml`).

## Review Focus

1. **Hostile session ids in the raw `turns_below` statement** (a quote, a `%`, `%s` in a session id): a person expects the same `turns_below` as for a plain id, never an SQL or formatting error. Test added to Task 3 (`test_turns_below_binds_hostile_session_ids`).
2. **The timestamp round-trip of the raw read** (microseconds, UTC `Z`): the value must be the exact string `format_occurred_at` gives for the stored row, as the ORM read gave. Test added to Task 3 (`test_turns_below_keeps_microseconds_and_utc`).
3. **A `before` page of the panel** must carry `turns_below=1` too, or the rail of an older page misses its turn starts. Test added to Task 4 (`feed.test.js`: `a before page carries turns_below like the first page`).
4. **A very large project scope under a family filter** (300 project ids, most with no row): the rows must stay right, and the page must stay at two forced statements. Test added to Task 8 (`test_a_large_scope_with_a_family_filter_keeps_two_statements`).
5. **A narrowing CLI selection whose session has rows in another project** (a moved session, a worktree): the project scope must still drop those rows, as today. Test added to Task 10 (`test_a_narrow_selection_keeps_the_project_scope`).

---

## File Structure

| File | Responsibility | Tasks |
|---|---|---|
| `tests/test_timeline_filters_bench.py` | opt-in bench: data, cases, runs, DB file, disk mode, plans | 1, 2, 8 |
| `tests/test_timeline_filters_bench_helpers.py` | NON-opt-in tests of the bench file helpers | 2 |
| `src/twicc/settings_test.py` | `_TEST_SWITCHES` | 2 |
| `src/twicc/core/services/timeline_feed.py` | turns_below statement, `turns_below` flag, `PageWalk`, `_page_walks`, kind-driven page, `.order_by()` of the side table, module doc | 3, 5, 8, 9 |
| `src/twicc/core/query_hints.py` | `with_index`, `unindexed` docstring | 7 |
| `src/twicc/core/services/timeline_filters.py` | module doc only | 8 |
| `src/twicc/core/models.py` | `TimelineEvent.Meta.indexes` | 6 |
| `src/twicc/core/migrations/0177_timeline_feed_indexes.py` | the two index operations | 6 |
| `src/twicc/core/services/timeline_final_messages.py` | `kind_in`, `.order_by()` | 9 |
| `src/twicc/core/services/timeline_listing.py` | session-driven targets through `with_index`, `LISTING_SESSION_IDS_MAX` | 10 |
| `src/twicc/tts/native_timeline.py` | drop `with_turns_below=False` | 5 |
| `src/twicc/views.py` | `timeline` docstring | 5 |
| `frontend/src/components/timeline/TimelinePanel.vue` | send `turns_below: '1'` with the rail | 4 |
| `frontend/src/utils/timeline/feed.js` | backfill drops `turns_below`; docs of the query | 4 |
| `frontend/src/composables/useTimelineFeed.js` | doc of the query | 4 |
| `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json` | `backend.timeline.turns_below` | 5 |
| `docs/plans/2026-10-15-timeline-display-design.md` | 7.1/7.2 parameter (Task 5), 12 "Multi-project cost" (Task 11) | 5, 11 |
| `docs/plans/2026-10-26-timeline-filters-design.md` | section 7 | 11 |
| Tests | see each task | all |

---

### Task 1: Bench data, cases and runs (spec 4.1, 4.2 "Cases" and "Runs")

**Files:**
- Modify: `tests/test_timeline_filters_bench.py` (docstring 1-56, constants 81-131, `COMBINATIONS` 133-161, `_generate` 294-360, `test_filtered_feed_speed` 410-483)

**Interfaces:**
- Consumes: nothing new.
- Produces (Task 2 and Task 8 rely on them): `KIND_SHARES` (new mix), `ABSENT_PROJECTS: tuple[str, ...]`, `ABSENT_INDEXES: range` (`range(21, 81)`), `WORKFLOW_FAILED_EVERY: int`, `MULTI_FAMILY_CASES: list[tuple[str, dict, str]]` (label, params, kind), scope name `"absent"`, `_timed(params)` sending `turns_below=1`.

- [ ] **Step 1: Replace `KIND_SHARES` with the mix of spec 4.1, and add the family check right after the definitions**

Values (percent of the main rows before the absent remap of Step 2; sum 100.0):

| Kind(s) | Share |
|---|---|
| `TURN_STARTED`, `TURN_ENDED` | 17.5 each |
| `USER_MESSAGE_SENT`, `ASSISTANT_MESSAGE_SENT` | 10.0 each |
| `AWAITING_INPUT_STARTED`, `AWAITING_INPUT_ENDED` | 5.0 each |
| `SESSION_CREATED` / `TITLE_CHANGED` | 1.5 / 13.5 |
| `PROCESS_STARTED`, `PROCESS_ENDED` | 5.0 each |
| `SETTINGS_CHANGED` | 4.0 |
| each of `FAMILIES["organization"]` (10 kinds) | 5.88 / 10 |
| `COMPACTION_REQUESTED`, `COMPACTION_COMPLETED` | 0.025 each |
| `WORKFLOW_STARTED`, `WORKFLOW_ENDED` | 0.01 each |
| `BACKEND_STARTED`, `BACKEND_ENDED` | 0.025 each |

Add the family check at module level, right after `_PEER_RELATION_KINDS`:

```python
_GENERATED_KINDS = frozenset(KIND_SHARES) | frozenset(_PEER_MESSAGE_KINDS) | frozenset(_PEER_RELATION_KINDS)
assert all(set(kinds) & _GENERATED_KINDS for kinds in FAMILIES.values()), "a family has no generated row"
assert abs(sum(KIND_SHARES.values()) - 100) < 1e-9
```

Update the comment above `KIND_SHARES`: the big families follow the order of size of the owner's database (one user, not a statistic); the rare ones are set at the low end on purpose (worst case for a scope walk); the absent remap (Step 2) moves about 20 % of the message rows to `turn.started`, so the real mix is about messages 16 % and `turn.started` 21.5 %.

- [ ] **Step 2: Add workflow problems and the absent projects to `_generate`**

- `WORKFLOW_FAILED_EVERY = 3`: a `workflow.ended` row whose row `index % WORKFLOW_FAILED_EVERY == 0` gets `data = {"task_id": f"bench-wf-{index}", "status": "failed"}` and counts in `problems`; the other `workflow.ended` rows get `status: "completed"`; a `workflow.started` row gets `{"task_id": f"bench-wf-{index}"}`. Chosen by the row index, never by `rng`.
- `ABSENT_INDEXES = range(21, 81)`, `ABSENT_PROJECTS = tuple(f"-bench-p{index:03d}" for index in ABSENT_INDEXES)` (about 20 % of the rows, outside `BIG_PROJECT` and `WORKSPACE`).
- Insert the remap inside the `else` branch, right after `session = rng.randrange(SESSIONS)` (line 342): if `kind in FAMILIES["messages"]` and `session_project[session] in ABSENT_INDEXES`, the kind becomes `TimelineKind.TURN_STARTED`. No extra `rng` draw (the choice derives from the session's project). The `author_counts` line (346) already follows the branch: nothing moves.

- [ ] **Step 3: Add the cases and the `absent` scope in `test_filtered_feed_speed`**

- `scopes["absent"] = ({"project_ids": ",".join(ABSENT_PROJECTS)}, ABSENT_INDEXES)`.
- Singles: prepend `("no filter", {})`.
- New list `MULTI_FAMILY_CASES` (module constant), appended per scope:

| Label | Params | Kind |
|---|---|---|
| `families=sessions,turns,messages` | `{"families": "sessions,turns,messages"}` | single |
| `families=all but twicc` | `{"families": ",".join(f for f in FAMILIES if f != "twicc")}` | single |
| `families=speech set` | `{"families": "turns,organization,compactions,peers,waits"}` | single |
| `families=compactions,workflows,peers` | `{"families": "compactions,workflows,peers"}` | single |
| `families=all but twicc/codex` | same families + `"provider": "codex"` | combination |

- `_timed(params)` parses `{**params, "turns_below": "1"}` (the browser's worst case; today's `parse_request` ignores the key and `fetch_feed` always computes `turns_below`, so the run is the same until Task 5).
- Right before the timing loop, assert the absent family: `assert fetch_feed(parse_request({"project_ids": ",".join(ABSENT_PROJECTS), "families": "messages"}))["events"] == []`.

- [ ] **Step 4: Update the module docstring**

- The mix: point at `KIND_SHARES` and spec 4.1 (no more "section 7: 45 % turns …"), and say that the absent remap moves about 20 % of the message rows to `turn.started` (real mix about messages 16 %, `turn.started` 21.5 %).
- Four scopes: global, a workspace of 20 projects, one project, `absent` (60 projects with no message row).
- The combination table, recomputed with the new mix: #4 `~0.018 %` (5.88 % × 1 % × 30 %), #11 `~0.03 %` (10 % × 1 % × 30 %); #6 (`~0.012 %`) and #10 (`~0.02 %`) are unchanged. Check every other "why" line against the new shares.
- Mention the "no filter" single, the multi-family cases and that every page sends `turns_below=1`.

- [ ] **Step 5: Lint and collect**

Run: `cd /home/twidi/dev/twicc-poc && uvx ruff check tests/test_timeline_filters_bench.py && uv run pytest tests/test_timeline_filters_bench.py -q`
Expected: `All checks passed!`, then `1 skipped` (the module assertions ran at import).

- [ ] **Step 6: Run the bench once (baseline of the corrected bench)**

Run (background): `cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/task1.log 2>&1`
Expected: the generation line, the share lines, `Scope absent: ~20 % of the rows`, the timing table, then a FAIL that lists the in-memory defects of spec D3: `family=messages` in the `absent` scope, `family=workflows` and `family=compactions` in the workspace. Other rare-family cases may also fail (for example `family=peers`, 41-84 ms in memory, is under the bound and only may fail on a loaded machine). Record the worst single, the worst combination and the failing cases in the task report.

- [ ] **Step 7: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git status && git add tests/test_timeline_filters_bench.py && git commit -m "test(timeline): give the filters bench a realistic mix and the missing cases

The bench predates the messages, compactions and workflows families. It now
generates every family with realistic shares, a common family absent from a
large scope, workflow problems, a no-filter case and multi-family cases, and
asks turns_below on every page like the browser.

Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>"
```

---

### Task 2: Bench database file and disk mode (spec 4.2 "Database file", "Disk", "Switches")

**Files:**
- Modify: `tests/test_timeline_filters_bench.py`
- Create: `tests/test_timeline_filters_bench_helpers.py`
- Modify: `src/twicc/settings_test.py:45-48` (`_TEST_SWITCHES`)

**Interfaces:**
- Consumes: Task 1 constants, `Generated`.
- Produces:
  - env switches `TWICC_TIMELINE_BENCH_DB=<path>` and `TWICC_TIMELINE_BENCH_DISK=1`, read once at module level into `DB_PATH: Path | None` (`Path(value).expanduser().resolve()`) and `DISK: bool`;
  - `GENERATOR_VERSION: str`; `PROD_DB_OPTIONS: dict`;
  - `_latest_core_migration() -> str`; `_bench_key() -> bytes`;
  - `_migrate_schema() -> None` (the build's schema step: `call_command("migrate", verbosity=0, interactive=False)` on the current default connection; the helper tests replace it);
  - `_facts_to_json(facts: Generated) -> bytes`; `_facts_from_json(data: bytes) -> Generated`;
  - `_on_file(path: Path, options: dict)` (context manager);
  - `class PreparedDatabase(NamedTuple): facts: Generated; path: Path | None; reused: bool`;
  - `_prepare_database(path: Path | None, *, disk: bool) -> PreparedDatabase`.

- [ ] **Step 1: Add the two switches**

In `src/twicc/settings_test.py`, `_TEST_SWITCHES` gains `"TWICC_TIMELINE_BENCH_DB"` and `"TWICC_TIMELINE_BENCH_DISK"`.

- [ ] **Step 2: Mark the bench transactional and add the key and the facts codec**

- `pytestmark`: `pytest.mark.django_db(transaction=True)` (no test transaction wraps the run).
- `PROD_DB_OPTIONS = copy.deepcopy(production_settings.DATABASES["default"]["OPTIONS"])` with `from twicc import settings as production_settings`: `settings_test` star-imports that module, then replaces `DATABASES` only in its own namespace, so the module keeps the production options (WAL, `cache_size=2000`, `mmap_size=134217728`, `timeout=30`).
- `GENERATOR_VERSION = "2026-11-21.1"`: bump it on every change of the generator LOGIC (a comment says so). The constants are in the key themselves.
- `_latest_core_migration()`: `MigrationRecorder.Migration.objects.filter(app="core").order_by("-name").values_list("name", flat=True).first()`, read on the in-memory test DB BEFORE any switch.
- `_bench_key()`: `orjson.dumps(..., option=orjson.OPT_SORT_KEYS)` of a dict with `GENERATOR_VERSION`, `SEED`, `ROWS`, `BATCH`, `PROJECTS`, `SESSIONS`, `T0` (ISO string), `STEP_SECONDS`, `PROJECT_SHARES`, `KIND_SHARES` (as `[kind, share]` pairs), `AUTHOR_SHARES`, `PROBLEM_SHARE_OF_PROCESS_ENDED`, `TURN_ENDED_REASON_EVERY`, `TURN_STOPPED_EVERY`, `WORKFLOW_FAILED_EVERY`, `NULL_PROVIDER_SHARE`, `HIDDEN_SESSION_SHARE`, `ABSENT_INDEXES` (start, stop), `PEER_ROWS`, `PEER_SESSION_SHARE`, `PEER_PROJECT_SHARE`, `PEERS`, `HOSTILE`, `HOSTILE_ROWS if HOSTILE else 0`, `HOSTILE_STEP_SECONDS`, and `_latest_core_migration()`. A file built before 0177 then has another key and is rebuilt.
- `_facts_to_json` / `_facts_from_json`: `orjson`. Store every `Counter` as a list of `[key, count]` pairs (the provider counter has a `None` key, which JSON objects cannot hold), the two lists as lists. Round trip must be exact: `assert _facts_from_json(_facts_to_json(facts)) == facts` right after every generation.

- [ ] **Step 3: Write `_on_file` and `_prepare_database`**

`_on_file(path, options)` points the default connection at the file and back. Django ignores `close()` on an in-memory database (`DatabaseWrapper.close`, `django/db/backends/sqlite3/base.py:221`), so a plain "close, set NAME, reconnect" keeps the in-memory handle. The context manager therefore:
1. saves `connection.settings_dict["NAME"]`, `["OPTIONS"]` and the raw handle `memory = connection.connection`;
2. sets `connection.connection = None` (the handle stays open: the shared-cache memory DB survives);
3. sets `NAME = str(path)`, `OPTIONS = options`, calls `connection.ensure_connection()`;
4. in `finally`: `connection.close()` (the file), restores `NAME` and `OPTIONS`, sets `connection.connection = memory`.

`_prepare_database(path, *, disk)`:
- `path is None`: `disk` alone is a `pytest.fail("TWICC_TIMELINE_BENCH_DISK requires TWICC_TIMELINE_BENCH_DB")`; otherwise `_generate()` in memory, as today: `PreparedDatabase(facts, None, False)`.
- `path.parent` missing: `pytest.fail(f"create {path.parent} first")`.
- Check, in this order:
  1. `path.exists()`: no -> build.
  2. Open `sqlite3.connect(f"file:{urllib.parse.quote(str(path))}?mode=ro", uri=True)` (the path is escaped: a `#`, `?` or `%` in it would otherwise open another file) and read `SELECT key, facts FROM bench_meta`. A missing `bench_meta` table, or `sqlite3.DatabaseError` ("file is not a database"), is the same `pytest.fail(f"{path} is not a bench database; refusing to overwrite it")`: the bench never deletes a file it did not write.
  3. Key equal to `_bench_key()`: reuse. Key different: delete the file and its `-wal`/`-shm`, then build.
- Build into `building = path.with_name(path.name + ".building")`: first delete a stale `building` and its `-wal`/`-shm`; then `with _on_file(building, PROD_DB_OPTIONS)`: `_migrate_schema()`, `_generate()`, `CREATE TABLE bench_meta (key BLOB NOT NULL, facts BLOB NOT NULL)` and one row. Leaving the context closes the file connection (this checkpoints the WAL). Then delete `path-wal` and `path-shm` if they exist (a `mode=ro` read of a WAL file leaves them behind, and a stale WAL could be replayed into the new file), and `os.replace(building, path)`. An interrupted build leaves only a `.building` file, which the next run replaces.
- In-memory mode (reuse or fresh build): open `source = sqlite3.connect(path)`, run `PRAGMA journal_mode=DELETE` on it, then `source.backup(connection.connection)`, close `source`, then `DROP TABLE bench_meta` in memory. The pragma matters: the file is built with the WAL option, a `backup` copies the WAL flag of the header (bytes 18-19) into the shared in-memory test DB, and later tests that back that DB up to files (`tests/test_content_write_transaction.py:165`, `tests/test_compute_continuation.py:32`, `tests/test_content_references.py:391`, …) would open their copies in WAL mode, an order-dependent change. The bench owns the file; disk mode turns WAL back on through `PROD_DB_OPTIONS`. Disk mode: no copy.
- Returns `PreparedDatabase(facts, path, reused)` (facts decoded from `bench_meta` on reuse).

In `test_filtered_feed_speed`: `prepared = _prepare_database(DB_PATH, disk=DISK)`; when `DISK`, wrap everything from the share prints to the end in `with _on_file(prepared.path, PROD_DB_OPTIONS)`. Print the mode (`memory` / `disk`) and `built` / `reused`. Update the docstring with the two switches and the run commands.

- [ ] **Step 4: Write the NON-opt-in helper tests**

`tests/test_timeline_filters_bench_helpers.py` (`pytestmark = pytest.mark.django_db(transaction=True)`; `import tests.test_timeline_filters_bench as bench`: the bench module's own `pytestmark` skip does not apply here). No test runs a real `migrate`: the whole module takes a few seconds.
- Fixture `schema_template(django_db_setup, tmp_path_factory, django_db_blocker)`, `scope="module"` (it requests `django_db_setup` explicitly: the `django_db` mark reaches it only at run time, so without it a first `fast_schema` test of the run would back up the unmigrated `:memory:` database): inside `django_db_blocker.unblock()`, back the already-migrated in-memory test DB up to `template.sqlite3` once (`connection.ensure_connection()`, then `connection.connection.backup(sqlite3.connect(template))`), then delete the rows of `core_timelineevent`, `core_session` and `core_project` from the copy.
- Fixture `fast_schema(monkeypatch, schema_template)`: `monkeypatch.setattr(bench, "_migrate_schema", <copy the template into the current default connection with sqlite3 backup, then run PRAGMA journal_mode=WAL on it, as the real build ends up>)`.
- Fixture `tiny_generate(monkeypatch)`: `monkeypatch.setattr(bench, "_generate", <create 2 projects, 2 sessions, 5 events with the ORM; return a hand-made Generated>)`.
- `test_the_facts_codec_round_trips_a_none_key()`: a hand-made `Generated` whose `provider_counts` has a `None` key: `bench._facts_from_json(bench._facts_to_json(facts)) == facts`.
- `test_the_bench_key_changes_with_each_input(monkeypatch)`: for each of `GENERATOR_VERSION`, `SEED`, `ROWS`, `HOSTILE`, `KIND_SHARES`, `NULL_PROVIDER_SHARE`, and `_latest_core_migration` (monkeypatched to return another name), the key differs from the base key.
- `test_a_file_is_built_reused_and_rebuilt(tmp_path, fast_schema, tiny_generate, monkeypatch)` (disk mode on `tmp_path / "b.sqlite3"`, one test for the three cases): first call `reused is False`, the file holds `bench_meta`, no `.building`, `-wal` or `-shm` file of the build remains; second call `reused is True`, same facts; after `monkeypatch.setattr(bench, "SEED", bench.SEED + 1)`, third call `reused is False`.
- `test_a_foreign_file_is_refused(tmp_path)`: an empty file and a file with a plain table: `pytest.fail` is raised (`pytest.fail.Exception`), and the file is still there, unchanged.
- `test_a_stale_building_file_is_replaced(tmp_path, fast_schema, tiny_generate)`: write garbage into `b.sqlite3.building`, call: the build succeeds, `b.sqlite3` holds `bench_meta`, no `.building` remains.
- `test_the_memory_copy_holds_the_rows_and_no_wal_flag(tmp_path, fast_schema, tiny_generate)`: memory mode: after the call, `TimelineEvent.objects.count() == 5` on the default connection; `bench_meta` is absent from the memory DB; a backup of the memory DB to `tmp_path / "copy.sqlite3"` reads `PRAGMA journal_mode` == `"delete"` (the copy carries no WAL flag, so later suite tests that back the memory DB up are unaffected).
- `test_disk_without_a_file_fails()`: `_prepare_database(None, disk=True)` raises `pytest.fail.Exception`.

- [ ] **Step 5: Lint and run the helper tests**

Run: `cd /home/twidi/dev/twicc-poc && uvx ruff check tests/test_timeline_filters_bench.py tests/test_timeline_filters_bench_helpers.py src/twicc/settings_test.py && uv run pytest tests/test_timeline_filters_bench.py tests/test_timeline_filters_bench_helpers.py -q`
Expected: `All checks passed!`; the bench `1 skipped`; the helper tests all pass, in a few seconds in total (check the `-q` duration; a real `migrate` in this module is a defect).

- [ ] **Step 6: Build the file, then reuse it, then run on disk**

Run (background, one after the other):
```bash
cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_DB=/home/twidi/.cache/twicc-timeline-bench/bench.sqlite3 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/task2-build.log 2>&1
cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_DB=/home/twidi/.cache/twicc-timeline-bench/bench.sqlite3 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/task2-reuse.log 2>&1
cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_DB=/home/twidi/.cache/twicc-timeline-bench/bench.sqlite3 TWICC_TIMELINE_BENCH_DISK=1 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/task2-disk.log 2>&1
```
Expected:
- build log: `built`; the build goes through `bench.sqlite3.building`, and no `.building` file remains after the run;
- reuse log: `reused`, the preparation takes a few seconds (the `backup` copy); the share lines and the `events` column of the timing table are identical to the build log (same cases);
- disk log: `disk`, and the known failures: the D3 singles (workspace `family=workflows` about 435 ms, `family=compactions` about 401 ms) and the D4 combinations over 500 ms (#4, #10, #27).

- [ ] **Step 7: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git status && git add tests/test_timeline_filters_bench.py tests/test_timeline_filters_bench_helpers.py src/twicc/settings_test.py && git commit -m "test(timeline): reuse a bench database file and measure on disk

TWICC_TIMELINE_BENCH_DB writes the generated database and its facts once and
reuses them while the generator, its constants and the latest migration
match. The build goes through a .building file, so an interrupted run never
blocks the next one. TWICC_TIMELINE_BENCH_DISK=1 times the cases on that file
with the production connection options. Fast helper tests pin the codec, the
key and the file handling.

Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>"
```

---

### Task 3: `turns_below` in one statement (spec 3.1, D1)

**Files:**
- Modify: `src/twicc/core/services/timeline_feed.py:578-621` (`_TURN_BOUNDARIES`, `build_turns_below`)
- Test: `tests/test_timeline_api.py` (turns_below section, lines 822-890)

**Interfaces:**
- Consumes: `format_occurred_at`, `connection.ops.adapt_datetimefield_value`, `connection.ops.convert_datetimefield_value(value, None, connection)`.
- Produces: `TURNS_BELOW_CHUNK = 400` (module constant, read at call time so a test can monkeypatch it); `build_turns_below(events: list[TimelineEvent], has_more: bool) -> dict[str, str]` (same signature and contract).

- [ ] **Step 1: Write the failing tests**

In `tests/test_timeline_api.py`, turns_below section. A test-local reference, written from the definition (docstring of `build_turns_below`), never from the old code:

```python
def turns_below_reference(page: list[TimelineEvent], has_more: bool) -> dict[str, str]:
    """For each session of the page whose oldest boundary ON the page is not a turn.started: the nearest
    boundary of that session strictly older than the page edge, kept when it is a turn.started."""
```
(Body: plain Python over `TimelineEvent.objects.all()`, ordered by `(occurred_at, id)`.)

Tests (the ones that go through `fetch_feed` or `call` are marked "page"; Task 5 adds the flag to them):
- `test_turns_below_matches_the_per_session_definition_on_mixed_pages(projects)`: sessions `a` (a `turn.started` on the page), `b` (oldest boundary on the page is a `turn.ended`, a `turn.started` below), `c` (no boundary on the page, a `turn.started` below), `d` (no boundary on the page, a `turn.ended` below), `e` (no boundary at all), plus one instance row on the page. For the first page (`limit=6`) and the next `before` page (rows from `timeline_feed._fetch_page`): `timeline_feed.build_turns_below(events, has_more) == turns_below_reference(events, has_more)`, and the first page gives `{"b": …, "c": …}` exactly.
- `test_turns_below_at_the_page_limit(projects)` (page): 100 sessions, each with a `turn.started` at `at=i` and an `assistant_message.sent` at `at=1000 + i`; `fetch_feed(parse_request({"limit": "100"}))` has `has_more is True`, 100 entries in `turns_below`, equal to the reference.
- `test_turns_below_costs_one_statement_per_page(projects)` (page; replaces `test_turns_below_costs_one_indexed_read_per_session_that_needs_it`, lines 878-890): same data as today; captured statements with `"core_timelineevent"` and `"turn.ended"` in their SQL: exactly one, and `sql.count("UNION ALL") == 1` (`a` and `c` need a member, `b` none).
- `test_turns_below_sends_no_statement_without_a_member(projects)` (page): every session of the page has a `turn.started` as its oldest boundary on the page, `has_more` is true: `turns_below == {}` and no captured statement holds `"turn.ended"`.
- `test_turns_below_splits_its_members_in_chunks(projects, monkeypatch)` (page): `monkeypatch.setattr(timeline_feed, "TURNS_BELOW_CHUNK", 2)` (the constant is read at call time), 5 sessions that need a member: 3 captured statements with `"turn.ended"`, same result as with the default chunk.
- `test_turns_below_binds_hostile_session_ids(projects)` (page; Review Focus 1): session ids `"it's"`, `"100%"`, `"%s"`: the result equals the reference.
- `test_turns_below_keeps_microseconds_and_utc(projects)` (page; Review Focus 2): a `turn.started` at `at=0.123456`: the value is `"2026-10-14T10:00:00.123456Z"`.

The existing tests of lines 822-875 stay as they are (they call the default page, which still carries `turns_below` until Task 5).

- [ ] **Step 2: Run them to verify the statement tests fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_api.py -q -k turns_below`
Expected: `test_turns_below_costs_one_statement_per_page` and `test_turns_below_splits_its_members_in_chunks` FAIL (several statements; no `TURNS_BELOW_CHUNK`); the others PASS (the contract is unchanged).

- [ ] **Step 3: Rewrite the read of `build_turns_below`**

Keep the session selection and the docstring contract. No session needs a member: return without any statement. Otherwise replace the per-session ORM loop with one raw statement per chunk of at most `TURNS_BELOW_CHUNK` sessions (sorted ids; read the module constant inside the function). The member SQL is fixed by spec 3.1:

```python
_TURNS_BELOW_MEMBER = (
    "SELECT * FROM ("
    "SELECT session_id, kind, occurred_at FROM core_timelineevent "
    "WHERE session_id = %s AND +kind IN (%s, %s) AND (occurred_at, id) < (%s, %s) "
    "ORDER BY occurred_at DESC, id DESC LIMIT 1)"
)
```

Statement: `" UNION ALL ".join([_TURNS_BELOW_MEMBER] * len(chunk))`. Params per member: `session_id, TURN_STARTED, TURN_ENDED, connection.ops.adapt_datetimefield_value(edge.occurred_at), edge.id`. Read with `connection.cursor()`. Each `occurred_at` goes through `connection.ops.convert_datetimefield_value(value, None, connection)`, then `format_occurred_at`. Rewrite the docstring's last paragraph: one statement per page (a `UNION ALL` of one sliced member per session; raw SQL because Django cannot compose sliced compound members on SQLite; at most 100 members, chunks of `TURNS_BELOW_CHUNK`, SQLite's compound limit is 500).

- [ ] **Step 4: Run the tests**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_api.py tests/test_timeline_hidden_sessions.py -q`
Expected: all pass.

- [ ] **Step 5: Bench result of the affected cases**

Run (background): `cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_DB=/home/twidi/.cache/twicc-timeline-bench/bench.sqlite3 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/task3.log 2>&1`
Expected: `no filter` drops by about 20 ms against `task2-reuse.log` (spec 3.1: phase 28.3 -> 1.0 ms); the run still fails on the rare-family cases. Report `no filter` per scope before/after.

- [ ] **Step 6: Lint and commit**

```bash
cd /home/twidi/dev/twicc-poc && uvx ruff check src/twicc/core/services/timeline_feed.py tests/test_timeline_api.py && git status && git add src/twicc/core/services/timeline_feed.py tests/test_timeline_api.py && git commit -m "perf(timeline): read turns_below in one statement per page

build_turns_below ran one ORM query per session of the page (up to 87 for a
100-row page, 80 % of a page with no filter). It now sends one UNION ALL of
the same per-session searches, in raw SQL because Django cannot compose
sliced compound members on SQLite. The result is unchanged.

Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>"
```

---

### Task 4: `turns_below` flag, frontend (spec 3.2 "Timeline panel", "Backfill", "Other callers")

Frontend before backend on purpose: the current server ignores an unknown `turns_below` key and always answers it, so the shared checkout never shows a rail without its data between the two commits.

**Files:**
- Modify: `frontend/src/components/timeline/TimelinePanel.vue:83-98`, and `:135` (`turnRail`)
- Modify: `frontend/src/utils/timeline/feed.js` (header doc 16-24, `buildTimelineUrl` doc 57, `createTimelineFeed` doc 119, `runBackfill` 333-338)
- Modify: `frontend/src/composables/useTimelineFeed.js:13-14` (doc)
- Test: `frontend/src/components/timeline/TimelinePanel.test.js` (fake server line 133; expected queries), `frontend/src/utils/timeline/feed.test.js` (fake server line 58; turnsBelow tests 1564-1594; backfill tests), `frontend/src/stores/sessionEvents.integration.test.js`

**Interfaces:**
- Consumes: `showsTurnRail(filters)`, `toQuery(filters)`, `queryKey(query)` (`frontend/src/utils/timeline/filters.js`).
- Produces: the panel's feed query `{ ...toQuery(filters), turns_below: '1' }` when `showsTurnRail(filters)`, else `toQuery(filters)`. The server contract of Task 5: `turns_below` answered only for `turns_below=1`.

- [ ] **Step 1: Make the fake servers answer like the new server**

- `TimelinePanel.test.js` fixture `respond` (line ~133): `turns_below` only when `params.query.turns_below === '1' && params.afterId === null`.
- `feed.test.js` `compute` (line ~58): the page body carries `turns_below: belowFor(events)` only when `query.turns_below === '1'`.
- The two `turnsBelow` tests of `feed.test.js` (lines 1564-1594) call `feed.setScope([], { turns_below: '1' })` and `feed.setScope(['p1'], { turns_below: '1' })`.

- [ ] **Step 2: Write the failing tests**

`TimelinePanel.test.js`:
- `test('the panel asks for turns_below exactly when it draws the turn rail', …)`: one fixture per case, the expected value pinned per case (and, as a cross-check, equal to `showsTurnRail(filtersFor('__all__'))`):

| Filters | `query.turns_below` |
|---|---|
| none | `'1'` |
| families `turns,messages` | `'1'` |
| view `messages` | `'1'` |
| session `s1` | `'1'` |
| families `messages` alone | `undefined` |
| families `turns` alone | `undefined` |
| view `without_turns` | `undefined` |
| authors `you` | `undefined` |

  The other keys of the query equal `toQuery(filters)`.
- Update every expected query whose filters draw the rail: add `turns_below: '1'` at lines 253, 267, 634 (first entry only), 664, 717, 728, 752, 766. The queries `{ view: 'waits_problems', families: 'processes' }` (634, second entry) and `{ families: 'processes' }` (764, 768, 772) draw no rail and stay as they are. Re-check each line against `showsTurnRail`. The "No events yet" assertions of lines 664 and 752 stay: the no-match state keeps reading `filterQueryKey`, never the feed query.

`feed.test.js`:
- `test('a before page carries turns_below like the first page', …)` (Review Focus 3): `setScope([], { turns_below: '1' })` on a server with more rows than a page, `loadMore()`: the `before` call's query is exactly `{ turns_below: '1' }`.
- `test('a backfill drops turns_below and keeps the other filters', …)`: the setup of the existing test at line 1393 with the scope query `{ turns_below: '1' }`: the backfill call's query is exactly `{ session: 's2' }`; the first page and the live fetch of the same list carry `turns_below: '1'`.

`sessionEvents.integration.test.js`:
- `test('the session notices read the timeline without turns_below', …)`: on the existing `source` (`data.js`), `assert.match(source, /query: \{ session: sessionId, view: 'without_turns', include_muted: '1' \}/)` and `assert.ok(!source.includes('turns_below'))`. The speech store is already pinned by `timelineSpeech.test.js:250` (exact query without `turns_below`).

- [ ] **Step 3: Run them to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/components/timeline/TimelinePanel.test.js src/utils/timeline/feed.test.js src/stores/sessionEvents.integration.test.js`
Expected: the new panel tests and the updated expected queries FAIL (no `turns_below` sent); the backfill test FAILS (the backfill forwards the key).

- [ ] **Step 4: Implement**

- `TimelinePanel.vue`: keep `filterQuery` and `filterQueryKey` (the no-match state reads them). Add one `turnRail = computed(() => showsTurnRail(filters.value))`, reused by `buildTimelineRows` (line 135) and by `feedQuery = computed(() => turnRail.value ? { ...filterQuery.value, turns_below: '1' } : filterQuery.value)`; `feedQueryKey = computed(() => queryKey(feedQuery.value))`. The watch of line 95 keys on `feedQueryKey` and calls `feed.setScope(ids, feedQuery.value)`. One comment: the rule lives here, where the rail is drawn; `toQuery` stays the filters.
- `feed.js` `runBackfill`: build `const backfillQuery = { ...query, session: sessionId }`, then `delete backfillQuery.turns_below`, and send it.
- Docs of the query: `feed.js` header lines 16-17 and 19-24, the `params.query` doc of `buildTimelineUrl` (line 57), the `fetchPage` doc of `createTimelineFeed` (line 119), and `useTimelineFeed.js` lines 13-14: the query is the filter parameters (`toQuery`) plus the panel's `turns_below`; the backfill sends that query without `turns_below`, plus `session=<id>`, and never merges `turns_below`.

- [ ] **Step 5: Run the frontend tests**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/components/timeline/TimelinePanel.test.js src/utils/timeline/feed.test.js src/stores/sessionEvents.integration.test.js src/stores/timelineSpeech.test.js src/composables/useTimelineFeed.test.js && npm test`
Expected: all pass (`# fail 0`).

- [ ] **Step 6: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git status && git add frontend/src/components/timeline/TimelinePanel.vue frontend/src/utils/timeline/feed.js frontend/src/composables/useTimelineFeed.js frontend/src/components/timeline/TimelinePanel.test.js frontend/src/utils/timeline/feed.test.js frontend/src/stores/sessionEvents.integration.test.js && git commit -m "feat(timeline): ask turns_below only when the panel draws the turn rail

The Timeline panel adds turns_below=1 to its feed query exactly when
showsTurnRail is true; the session backfill drops it. The server ignores the
key until it reads it, so this change is safe on its own.

Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>"
```

---

### Task 5: `turns_below` flag, backend, catalogs and docs (spec 3.2 "Server", "Docs")

**Files:**
- Modify: `src/twicc/core/services/timeline_feed.py:130-138` (`FeedRequest`), `:207-236` (`parse_request`), `:629-657` (`fetch_feed`)
- Modify: `src/twicc/tts/native_timeline.py:615`
- Modify: `src/twicc/views.py:3680-3712` (`timeline` docstring)
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json` (next to `backend.timeline.include_muted`, line ~4199)
- Modify: `docs/plans/2026-10-15-timeline-display-design.md` sections 7.1 and 7.2
- Test: `tests/test_timeline_api.py`, `tests/test_timeline_hidden_sessions.py:415`

**Interfaces:**
- Consumes: Task 3 `build_turns_below`.
- Produces: `FeedRequest.turns_below: bool = False` (LAST field: positional constructions such as `FeedRequest((), 50, None, None)` and `native_timeline.py:369` keep working); `fetch_feed(request: FeedRequest) -> dict` (the `with_turns_below` keyword is gone).

- [ ] **Step 1: Write the failing tests**

`tests/test_timeline_api.py`:
- `test_turns_below_is_answered_only_when_asked(projects)`: with data that has a turn below: `call()` and `call(turns_below="0")` have no `turns_below` key; `call(turns_below="1")` has it; `call(turns_below="1", after_id=0)` has no key. Also, `timeline_feed.fetch_feed(parse_request({"limit": "1"}))` under `CaptureQueriesContext`: no captured statement holds `"turn.ended"` (no turn-boundary lookup runs without the flag).
- `test_turns_below_must_be_0_or_1()`: for `"yes"`, `"2"`, `""`: status 400, `json()["ui_message"]["key"] == "backend.timeline.turns_below"`, `json()["error"] == "turns_below must be 0 or 1."`.
- Update `test_an_empty_feed_has_a_null_latest_id_and_after_id_zero_fetches_the_first_event` (line 473): `call()` body has no `turns_below` key; `call(turns_below=1)` body ends with `"turns_below": {}`.
- Add the flag (`turns_below=1` in `call(...)`, `"turns_below": "1"` in `parse_request(...)`) to every page call that reads `turns_below` or counts its statements:
  - the existing tests of lines 822-875: `test_turns_below_names_the_turn_started_under_the_page_for_a_session_with_no_boundary_on_it`, `test_turns_below_gives_the_start_of_a_turn_whose_end_is_the_oldest_boundary_of_the_page`, `test_turns_below_is_empty_for_a_session_outside_a_turn_or_whose_start_is_on_the_page`, `test_turns_below_is_empty_on_the_last_page_and_on_live_responses`, `test_turns_below_looks_for_the_nearest_boundary_before_the_oldest_row_of_the_page_only`;
  - Task 3's page tests: `test_turns_below_at_the_page_limit`, `test_turns_below_costs_one_statement_per_page`, `test_turns_below_sends_no_statement_without_a_member`, `test_turns_below_splits_its_members_in_chunks`, `test_turns_below_binds_hostile_session_ids`, `test_turns_below_keeps_microseconds_and_utc`. Without the flag, the statement-count tests would count zero statements and pass for the wrong reason.

`tests/test_timeline_hidden_sessions.py:415`: the impossible-filter body is `{"events": [], "has_more": False, "truncated": False, "latest_id": last.id, "sessions": {}}` (no flag sent).

- [ ] **Step 2: Run them to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_api.py tests/test_timeline_hidden_sessions.py -q`
Expected: the new tests and the two exact bodies FAIL (the key is always there; `"yes"` is accepted).

- [ ] **Step 3: Implement**

- `FeedRequest`: `turns_below: bool = False`, with a one-line comment (pages only; the browser sends it when it draws the turn rail).
- `parse_request`: read `params.get("turns_below", "0")`; not `"0"`/`"1"` -> `FeedError(ui_message_text("turns_below must be 0 or 1.", 'backend.timeline.turns_below'))`; pass `turns_below == "1"`.
- `fetch_feed(request)`: drop the keyword; add `{"turns_below": build_turns_below(events, has_more)}` to a page only when `request.turns_below`; never on `after_id`. Docstring updated.
- `native_timeline.py:615`: `fetch_feed(request)`.
- Catalogs: the key goes right after `backend.timeline.include_muted`, at the same position in every file:
  - en: `"turns_below must be 0 or 1."`
  - fr: `"turns_below doit valoir 0 ou 1."`
  - de: `"turns_below muss 0 oder 1 sein."`
  - es: `"turns_below debe ser 0 o 1."`
  - pt-BR: `"turns_below deve ser 0 ou 1."`
- `views.py` `timeline` docstring: add `turns_below` (`1`: a page also returns `turns_below`, the turn starts below the page, for the turn rail; `0` default: no key; never on `after_id`; anything else 400); families list adds `compactions`, `workflows`, `peers`; authors list adds `peer`; the "Returns" line names `turns_below` (pages, when asked).
- Display design 7.1: one table row `turns_below` (same meaning); 7.2: one bullet for the `turns_below` key.

- [ ] **Step 4: Run the tests and the i18n checks**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_api.py tests/test_timeline_hidden_sessions.py tests/test_timeline_api_filters.py tests/test_native_tts_timeline.py tests/test_core_ui_messages.py tests/test_ui_messages.py tests/test_timeline_final_messages_read.py tests/test_timeline_messages.py -q`
Expected: all pass.
Run: `cd /home/twidi/dev/twicc-poc/frontend && npm run lint:i18n && node --test src/i18n/index.test.js`
Expected: no lint error, `# fail 0`.

- [ ] **Step 5: Bench result**

Run the bench as in Task 3 Step 5, log `/home/twidi/.cache/twicc-timeline-bench/task5.log`. Expected: unchanged against `task3.log` (the bench sends the flag; the server now honours it). Report a `no filter` line.

- [ ] **Step 6: Lint and commit**

```bash
cd /home/twidi/dev/twicc-poc && uvx ruff check src/twicc/core/services/timeline_feed.py src/twicc/tts/native_timeline.py src/twicc/views.py tests/test_timeline_api.py tests/test_timeline_hidden_sessions.py && git status && git add src/twicc/core/services/timeline_feed.py src/twicc/tts/native_timeline.py src/twicc/views.py tests/test_timeline_api.py tests/test_timeline_hidden_sessions.py frontend/src/i18n/locales/en.json frontend/src/i18n/locales/fr.json frontend/src/i18n/locales/de.json frontend/src/i18n/locales/es.json frontend/src/i18n/locales/pt-BR.json docs/plans/2026-10-15-timeline-display-design.md && git commit -m "feat(timeline): compute turns_below only for turns_below=1

GET /api/timeline/ answers turns_below on a page only when the request asks
for it; any value other than 0 or 1 is a 400 with a localized message. The
fetch_feed keyword goes away. The view docstring also lists the missing
families and the peer author.

Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>"
```

---

### Task 6: Indexes and migration 0177 (spec 3.4, D3, D7)

**Files:**
- Modify: `src/twicc/core/models.py:2507-2526` (`TimelineEvent.Meta.indexes`)
- Create: `src/twicc/core/migrations/0177_timeline_feed_indexes.py`
- Create: `tests/test_timeline_feed_indexes.py`
- Modify: `tests/test_timeline_api.py` (Query plans section; `test_external_authors_walk_the_partial_external_index`, lines 757-770)

**Interfaces:**
- Produces: index `idx_timeline_kind_project` on `(kind, project_id, occurred_at)`; `idx_timeline_external` on `(via, occurred_at, id)` with the same condition. Task 8 forces the first by name.

- [ ] **Step 1: Write the failing tests**

`tests/test_timeline_feed_indexes.py` (`pytestmark = pytest.mark.django_db`):
- `test_the_kind_project_index_leads_with_the_kind()`: `connection.introspection.get_constraints(cursor, "core_timelineevent")["idx_timeline_kind_project"]["columns"] == ["kind", "project_id", "occurred_at"]`; the model declares `["kind", "project", "occurred_at"]`.
- `test_the_external_index_leads_with_via_and_keeps_its_condition()`: columns `["via", "occurred_at", "id"]`; `SELECT sql FROM sqlite_master WHERE name = 'idx_timeline_external'` contains `"actor" = 'external'` and `"via" IS NOT NULL`.
- `test_migration_0177_imports_no_application_code()`: `module = importlib.import_module("twicc.core.migrations.0177_timeline_feed_indexes")`; the import lines of `inspect.getsource(module)` are exactly `from django.db import migrations, models`; `[type(op) for op in module.Migration.operations] == [migrations.AddIndex, migrations.RemoveIndex, migrations.AddIndex]`.

`tests/test_timeline_api.py` (Query plans section, where the `busy` fixture and `CURSOR` live):
- `test_scope_driven_pages_never_use_the_kind_project_index(busy, params)` (spec 5 "Plans"): for params `{}`, `{"view": "messages"}`, `{"authors": "you"}`, `{"provider": "codex"}`, each with `"project_ids": "-tl-api-a,-tl-api-b"` and with and without `before=CURSOR`, no `_page_querysets` plan contains `idx_timeline_kind_project`.
- `test_external_authors_walk_the_partial_external_index`: also assert `"USING INDEX idx_timeline_external (via=?" in plan`.

- [ ] **Step 2: Run them to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_feed_indexes.py tests/test_timeline_api.py -q -k "index or external"`
Expected: FAIL (no `idx_timeline_kind_project`, external columns `occurred_at, id`, no migration module).

- [ ] **Step 3: Implement the model and the migration**

Model, after `idx_timeline_kind`, with a comment in the existing style: why (the kind-driven page of a family filter in a project scope, `timeline_feed._page_walks`, seeks each (kind, project) pair and stops each early); the column order is a contract (never `project` first: a project-first index makes today's `project_id IN (...) AND +kind IN (...)` plans switch to it and sort every row of each project, 0.60 -> 30.85 ms); the cost (+0.03 ms per insert, ~65 bytes per row). Rewrite the `idx_timeline_external` comment for `(via, occurred_at, id)`: an external-author query compares a plain `via`, so it seeks its own path; same rows as before (only external rows with a known path).

Migration (shape fixed by spec 3.4, style of 0175, a header comment that names the spec):

```python
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0176_strip_message_decision_context_copies'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='timelineevent',
            index=models.Index(fields=['kind', 'project', 'occurred_at'], name='idx_timeline_kind_project'),
        ),
        migrations.RemoveIndex(
            model_name='timelineevent',
            name='idx_timeline_external',
        ),
        migrations.AddIndex(
            model_name='timelineevent',
            index=models.Index(condition=models.Q(('actor', 'external'), ('via__isnull', False)), fields=['via', 'occurred_at', 'id'], name='idx_timeline_external'),
        ),
    ]
```

- [ ] **Step 4: Run the tests**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_feed_indexes.py tests/test_timeline_provider.py tests/test_timeline_api.py tests/test_timeline_api_filters.py tests/test_timeline_filters.py tests/test_tts_peer_speech_facts.py -q`
Expected: all pass (`test_the_models_and_the_migrations_agree` proves the model and 0177 agree). `tests/test_tts_peer_speech_facts.py:281` asserts `"idx_timeline_kind" not in plan`, a substring that also matches the new name: check it still holds; if the plan of the guarded query names `idx_timeline_kind_project`, the guard is broken, which is a finding to report, never an assertion to loosen. Its control (line 284, `"idx_timeline_kind" in plan` for the plain query) holds with either kind index.

- [ ] **Step 5: Bench result (the files are rebuilt: their key names 0177)**

Run the bench as in Task 3 Step 5, log `/home/twidi/.cache/twicc-timeline-bench/task6.log`; then the hostile volume: `cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_HOSTILE=1 TWICC_TIMELINE_BENCH_DB=/home/twidi/.cache/twicc-timeline-bench/bench-hostile.sqlite3 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/task6-hostile.log 2>&1`. Expected: `author=external_mcp` and #26/#24/#14 drop (spec 3.4: 23-27 -> 3-4 ms under the hostile volume); the plans of the no-family cases are unchanged; the rare-family failures remain until Task 8.

Report note: between this task and Task 9, the project-scoped final-message read (`resolve_final_messages` with `project_ids`, plain `kind`) can move to `idx_timeline_kind_project`. That search is bounded by the cited keys and is cheaper than the old kind walk: not a regression. Task 9 fixes the read.

- [ ] **Step 6: Lint and commit**

```bash
cd /home/twidi/dev/twicc-poc && uvx ruff check src/twicc/core/models.py src/twicc/core/migrations/0177_timeline_feed_indexes.py tests/test_timeline_feed_indexes.py tests/test_timeline_api.py && git status && git add src/twicc/core/models.py src/twicc/core/migrations/0177_timeline_feed_indexes.py tests/test_timeline_feed_indexes.py tests/test_timeline_api.py && git commit -m "perf(timeline): add the kind-project index and lead the external index with via

idx_timeline_kind_project (kind, project_id, occurred_at) lets a family
filter seek each kind and project pair. idx_timeline_external keeps its name
and condition but becomes (via, occurred_at, id), so an external author with
no row no longer walks every external row.

Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>"
```

---

### Task 7: `with_index` (spec 3.3 "`with_index`")

**Files:**
- Modify: `src/twicc/core/query_hints.py`
- Create: `tests/test_query_hints.py`

**Interfaces:**
- Produces: `with_index(sliced_queryset: QuerySet, index_name: str) -> RawQuerySet`. Contract (fixed by the spec): compile with `sliced_queryset.query.sql_with_params()`; the top-level `FROM "core_timelineevent"` must appear exactly once, else `ValueError`. Django 6.1 quotes aliases, so a same-model subquery reads `FROM "core_timelineevent" "U0"` and counts as a second occurrence; the visibility subqueries read `FROM "core_session" "U0"` and do not count. Match the table with a regex such as `r'FROM "core_timelineevent"(?=[\s)]|$)'`. Insert `INDEXED BY "<index_name>"` right after the top-level occurrence; return `TimelineEvent.objects.raw(sql, params)`. Import `TimelineEvent` inside the function (`timeline_filters` imports this module).

- [ ] **Step 1: Write the failing tests**

`tests/test_query_hints.py` (`pytestmark = pytest.mark.django_db`; rows with `make_event` from `tests.test_timeline_api`):
- `test_with_index_inserts_the_clause_once_after_the_table()`: `raw = with_index(TimelineEvent.objects.filter(kind__in=["turn.started"]).order_by("-occurred_at", "-id")[:5], "idx_timeline_kind")`; `raw.raw_query.count('INDEXED BY "idx_timeline_kind"') == 1`; `'FROM "core_timelineevent" INDEXED BY "idx_timeline_kind"' in raw.raw_query`; `[e.id for e in raw]` equals the ORM ids; `occurred_at` of a raw row equals the ORM row's (aware datetime).
- `test_with_index_keeps_subqueries_on_other_tables()`: a queryset filtered by `visible_sessions_q()` works and keeps its `FROM "core_session" "U0"` subquery.
- `test_with_index_refuses_a_query_without_the_timeline_table()`: `with_index(Session.objects.order_by()[:1], "idx_timeline_kind")` raises `ValueError`.
- `test_with_index_refuses_a_repeated_timeline_table()`: `with_index(TimelineEvent.objects.filter(id__in=TimelineEvent.objects.values("id"))[:1], "idx_timeline_kind")` raises `ValueError` (its subquery reads `FROM "core_timelineevent" "U0"`).
- `test_a_missing_index_is_an_sql_error()`: `list(with_index(TimelineEvent.objects.order_by("-id")[:1], "idx_nope"))` raises `django.db.OperationalError` (never a silent slow plan).

- [ ] **Step 2: Run them to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_query_hints.py -q`
Expected: FAIL with `ImportError: cannot import name 'with_index'`.

- [ ] **Step 3: Implement `with_index`, and reword the `unindexed` docstring**

- `with_index`: docstring says why `INDEXED BY` (the planner picks `idx_timeline_project` with one project or a `before` cursor, spec 1.2; without ANALYZE the plan can also depend on the length of an `IN` list, spec 3.6), and why a missing or repeated table is refused.
- `unindexed` docstring (lines 13-18): it says a plain `kind IN (...)` "drives `idx_timeline_kind` and sorts every matching row". That is false (spec 1.2): with `ORDER BY … LIMIT n` on an index in that order, SQLite reads at most `n` rows per value. Reword: the unary plus keeps a column out of the planner's choice where another index must drive (the scope index of a scope-driven page, the primary key of a key read); a second scope column would steal the index of the first.

- [ ] **Step 4: Run the tests**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_query_hints.py tests/test_timeline_filters.py -q`
Expected: all pass.

- [ ] **Step 5: Lint and commit**

```bash
cd /home/twidi/dev/twicc-poc && uvx ruff check src/twicc/core/query_hints.py tests/test_query_hints.py && git status && git add src/twicc/core/query_hints.py tests/test_query_hints.py && git commit -m "feat(core): add with_index to force a timeline index by name

with_index compiles a sliced TimelineEvent queryset, inserts INDEXED BY after
its single top-level table and returns a RawQuerySet. A missing index is then
an SQL error instead of a silent slow plan. The unindexed docstring no longer
claims that a plain kind IN sorts every matching row.

Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>"
```

---

### Task 8: Kind-driven page for family filters (spec 3.3, D3, D4; spec 5 "Kind-driven page", "Plans"; spec 4.2 `_plans()`)

**Files:**
- Modify: `src/twicc/core/services/timeline_feed.py` (module doc 1-78; new `PageWalk`, `KIND_INDEX`, `KIND_PROJECT_INDEX`, `_kind_driven`, `_kind_walks`, `_page_walks` near `_page_querysets` 272; `_fetch_page` 376-389)
- Modify: `src/twicc/core/services/timeline_filters.py:1-17` (module doc)
- Modify: `tests/test_timeline_filters_bench.py` (`_plans`, lines 399-407)
- Create: `tests/test_timeline_kind_page.py`
- Modify: `tests/test_timeline_api.py` (plan tests 638-788), `tests/test_timeline_hidden_sessions.py:373-389`

**Interfaces:**
- Consumes: `with_index` (Task 7), `idx_timeline_kind_project` (Task 6), `before_condition`, `match_q`, `possible_kinds`, `can_match`, `visible_sessions_q`, `unindexed`, `EXTERNAL_AUTHORS`, `INSTANCE_FAMILIES`.
- Produces:
  - `class PageWalk(NamedTuple): queryset: QuerySet; index: str | None` (unsliced, ordered `-occurred_at, -id`; `index` = name to force, or `None`).
  - `KIND_INDEX = "idx_timeline_kind"`, `KIND_PROJECT_INDEX = "idx_timeline_kind_project"`.
  - `_kind_driven(request: FeedRequest) -> bool`: `flt.families` set, no session filter, not external authors alone, not instance families alone, `can_match(flt)`.
  - `_page_walks(request: FeedRequest) -> list[PageWalk]`: the kind-driven walks when `_kind_driven`, else `[PageWalk(q, None) for q in _page_querysets(request)]`.
  - `_page_querysets` and `_scoped_querysets`: unchanged (range readers: `native_timeline._read_range`, `fetch_click_boundary`).

**Shape** (spec 3.3; prototype `_kd6`): `kinds = sorted(possible_kinds(flt))`, a PLAIN `kind__in=kinds`.
- Common terms, on every walk (the instance walk included): the cursor (`before_condition`), `match_q(flt)`.
- Provider term, on every walk except the instance walk: with a provider filter, `Q(In(unindexed("provider"), providers)) | Q(IsNull(unindexed("provider"), True)) | Q(IsNull(unindexed("session_id"), True))`.
- Visibility `visible_sessions_q(include_muted=…, include_hidden_received=…)`: the LAST term of every walk except the instance walk.

| Scope | Walk | Terms | Index |
|---|---|---|---|
| global | main | common, provider term, `kind IN`, visibility | `KIND_INDEX` |
| project(s) | main | common, provider term, `kind IN`, plain `project_id IN (<ids>)`, visibility | `KIND_PROJECT_INDEX` |
| project(s) | instance | common, `kind IN`, plain `project_id IS NULL`, `IsNull(unindexed("session_id"), True)` | `KIND_PROJECT_INDEX` |

`_fetch_page`: for each walk, `sliced = walk.queryset[:wanted]` (`wanted = limit + 1`); iterate `with_index(sliced, walk.index)` when `walk.index`, else `sliced`; merge by id, sort, cut as today.

- [ ] **Step 1: Write the failing tests — rows**

`tests/test_timeline_kind_page.py` (`pytestmark = pytest.mark.django_db`; it calls `timeline_feed.fetch_feed(parse_request(...))` directly, so no transactional mode; rows with `make_event`, `make_instance_event`, `make_session` from `tests.test_timeline_api`; `as_mapping` from `tests.test_timeline_filters` (line 64)).

Corpus fixture (`corpus`), all through `make_event` with explicit fields:
- projects `-tl-kind-a`, `-tl-kind-b`, `-tl-kind-c`;
- sessions: `s-a1` (a, codex), `s-a2` (a, claude_code), `s-b1` (b, codex), `s-hid` (a, `hidden=True`), `s-mut` (b, `mute_on_user_turn=True`);
- one row of every kind of `TimelineKind.values` (except `twicc` and `workflows`) per session `s-a1`, `s-a2`, `s-b1`, with authors spread over `(agent, None)`, `(user, "ui")`, `(system, None)`, `(agent, "cli")`; a few rows of `s-a1` with `provider=None`;
- workflow rows only in project a (`workflow.ended` with `data={"task_id": "t", "status": "failed"}` and one `completed`): the scope `b,c` has no workflow row;
- problem rows: `process.ended reason="error"`, `turn.ended reason="error" data={"stop_error": "limit"}`;
- peer kinds: project rows (`session_id=None`, project a, `provider=None`), instance rows, author `(external, "peer")` and `(user, "ui")`; one project row with `provider="claude_code"`;
- one instance row of a non-peer kind written directly: `settings.changed`, no session, no project, `actor="user", via="ui"`;
- rows of `s-hid` (one `peer_message.received` among them) and of `s-mut`;
- the `twicc` instance rows (`make_instance_event`);
- two rows of a session id with no `Session` row (`s-ghost`, project a): no rule hides them;
- times strictly increasing, plus two equal timestamps (the `id` tie-break).

Reference (test-local, from the pure rules, never from the queries): `reference_ids(params) -> list[int]`, over all rows in Python: the scope rule (global: every row; project scope: `row.project_id in ids` or `row.session_id is None and row.project_id is None`); the provider rule (`provider in providers` or `provider is None` or `session_id is None`); the view (`view_kinds(view)` for `all`, `messages`, `without_turns`; for `waits_problems`: `kind in FAMILIES["waits"] + PEER_WAITS_VIEW_KINDS` or a Python problem mirror of `problem_q` using `PROBLEM_REASONS`, `PROBLEM_WORKFLOW_STATUSES`); the families (`kind` in their kinds); the authors (`author_of(as_mapping(row))`); the visibility (`Session.hidden` excludes, except a `peer_message.received` with `include_hidden_received`; `mute_on_user_turn` excludes unless `include_muted`; a session id with no `Session` row stays); newest first by `(occurred_at, id)`.

Tests:
- `test_the_kind_driven_page_matches_the_pure_rules(corpus, families, scope)`, parametrized by `families` (each family alone, `sessions,turns,messages`, all but `twicc`, the speech set `turns,organization,compactions,peers,waits`, `compactions,workflows,peers`, `twicc,turns`: 11 single families + 5 mixes = 16 values) and by `scope` (`global`, `one` = `a`, `several` = `a,b`, `many` = `b,c` + 300 ids `-tl-kind-ghost-NNN`): 64 items, each a few seconds at most. Inside one item, loop over the extras: `{}`, `{"provider": "codex"}`, `{"authors": "you"}`, `{"authors": "peer,you"}`, `{"view": "messages"}`, `{"view": "waits_problems"}`, `{"include_muted": "1"}`, `{"include_muted": "1", "include_hidden_received": "1"}` (`include_hidden_received=1` requires `include_muted=1`, else a 400). For each case, page with `limit=5` and `before` until `has_more` is false (bounded loop): the concatenated ids equal `reference_ids(...)`, and every page's `has_more` equals "more reference rows remain". Assertion message: the case params.
- `test_peer_instance_and_project_rows_appear_in_a_project_scope(corpus)`: `families=peers`, scope `a`: the project rows of a and the instance peer rows are in the page; the project rows of other projects are not.
- `test_a_sessionless_instance_row_of_a_non_peer_kind_appears(corpus)`: `families=settings`, scope `a,b`: the instance `settings.changed` row is in the page.
- `test_a_sessionless_row_with_a_provider_stays_under_a_provider_filter(corpus)`: `families=peers`, `provider=codex`, scopes global and `a`: the project row with `provider="claude_code"` is kept (spec 2 alignment).
- `test_hidden_and_muted_sessions_stay_excluded(corpus)`: `families=turns,peers`: no row of `s-hid` / `s-mut`; with `include_muted=1`: `s-mut` rows appear; with `include_muted=1&include_hidden_received=1`: only the `peer_message.received` of `s-hid` appears.
- `test_a_large_scope_with_a_family_filter_keeps_two_statements(corpus)` (Review Focus 4): scope `a` + 300 ghost ids, `families=workflows`: the rows equal the reference; `CaptureQueriesContext` around `timeline_feed._fetch_page(request)` holds exactly two statements reading `core_timelineevent`, and both contain `INDEXED BY "idx_timeline_kind_project"` (so the test fails before the change).

- [ ] **Step 2: Write the failing tests — shapes and plans**

`tests/test_timeline_kind_page.py`:
- `test_only_eligible_filters_take_the_kind_driven_shape(corpus)`: `families=turns` -> walks with an index; `families=turns&session=s-a1` -> index `None`; `authors=peer` with `families=peers` -> `None` (external authors alone); `families=twicc` -> `None`; `view=without_turns&families=turns` -> `_fetch_page` returns `([], False)`; `view=messages` (no family) -> `None`.
- `test_the_range_readers_keep_the_scope_driven_shapes(corpus, monkeypatch)`: `monkeypatch.setattr(timeline_feed, "_page_walks", <raise AssertionError>)`; `timeline_feed.fetch_click_boundary(parse_request({"families": "turns", "project_ids": a}), boundary)` and `native_timeline._read_range(parse_request({"families": "turns", "project_ids": a}), boundary)` return the rows of the reference after `boundary`; the plan of `_page_querysets(request)[0].filter(occurred_at__gt=…)` uses `idx_timeline_project` (one project) / `idx_timeline_occurred` (global) and never `idx_timeline_kind_project`.

`tests/test_timeline_api.py` (Query plans section, where `busy`, `CURSOR` and `plan_of` live):
- Plan helper `walk_plan(walk, limit=51) -> tuple[str, str]` next to `plan_of` (SQL and plan; with an index it EXPLAINs `raw.raw_query` with `raw.params` of `with_index(walk.queryset[:limit], walk.index)`; else `plan_of(walk.queryset[:limit])`). The hidden-session tests import it.
- `test_kind_driven_walks_use_their_named_index(busy, before, scope)`, parametrized by `before` (none, `CURSOR`) and scope (global, `-tl-api-a`, `-tl-api-a,-tl-api-b`), `families` in (`turns`, `sessions,processes`, `peers`, `workflows`): global -> one walk, plan contains `USING INDEX idx_timeline_kind (kind=?`; a project scope -> two walks, both plans contain `USING INDEX idx_timeline_kind_project (kind=? AND project_id=?`. No assertion on `USE TEMP B-TREE` (spec 1.2: the line still prints; SQLite stops each kind early).
- `test_a_family_or_view_filter_keeps_the_ordered_index_and_sorts_nothing` and `test_a_family_or_view_filter_in_a_multi_project_scope_never_uses_the_kind_index` (lines 678-700): keep their assertions on `_page_querysets`; rename them `test_a_family_or_view_filter_keeps_the_ordered_index_for_the_range_readers` and `test_a_family_or_view_filter_in_a_multi_project_scope_never_uses_the_kind_index_for_the_range_readers`, with a comment: the range readers keep these shapes; the pages of a family filter are kind-driven.
- New `test_a_family_filter_page_uses_its_named_kind_index(busy, params, scope)`: for the family entries of `FILTER_PARAMS` (`turns`, `sessions,processes`), `_page_walks` walks have `index == KIND_INDEX` (global) or `KIND_PROJECT_INDEX` (scoped); for the view-only entries, `index is None` and the old assertions hold on `walk.queryset`.
- `test_the_peers_family_alone_walks_the_kind_index_per_kind` (lines 775-780) becomes `test_the_peers_family_page_is_kind_driven_for_the_range_readers_too`: `_page_walks` has 1 walk in the global scopes (`{}` and `{"provider": "codex"}`) and 2 in the project scopes of `EXTERNAL_SCOPES`; `_page_querysets` still has 18 queries (range readers), and each of their plans contains exactly `USING INDEX idx_timeline_kind (kind=?` (the bare substring `idx_timeline_kind` would also match `idx_timeline_kind_project`).

`tests/test_timeline_hidden_sessions.py` `test_every_page_query_carries_the_exclusion_as_one_uncorrelated_subquery` (373-389): add params `{"families": "turns"}`, `{"families": "peers", "project_ids": "-tl-hid-a,-tl-hid-b"}`, `{"families": "turns", "provider": "codex", "project_ids": "-tl-hid-a"}`; iterate `timeline_feed._page_walks(...)` and use `walk_plan`; the instance walk (SQL contains `"project_id" IS NULL` and `+"core_timelineevent"."session_id" IS NULL`) is the stated exception: it carries no exclusion (its rows always pass it); every other walk ends with the exclusion term and plans `SEARCH U0 USING INDEX idx_session_hidden (hidden=?)`.

- [ ] **Step 3: Run them to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_kind_page.py tests/test_timeline_api.py tests/test_timeline_hidden_sessions.py -q`
Expected, before the change:
- every test that reads `_page_walks` or `walk_plan` FAILS with `AttributeError: module 'twicc.core.services.timeline_feed' has no attribute '_page_walks'`;
- `test_a_large_scope_with_a_family_filter_keeps_two_statements` FAILS (no `INDEXED BY`);
- of the 64 pure-rule items, exactly `families=peers` × scopes `global`, `one` and `several` FAIL, on the provider alignment case (`{"provider": "codex"}`: today's Peers shape drops the project row of `a` with `provider="claude_code"`). The `many` scope holds no such row, and the mixes that contain `peers` take today's general shape, which keeps the row: those items PASS;
- `test_a_sessionless_row_with_a_provider_stays_under_a_provider_filter` FAILS for the same reason;
- the other row tests PASS (the rows do not change).

- [ ] **Step 4: Implement**

`PageWalk`, the constants, `_kind_driven`, `_kind_walks`, `_page_walks` and `_fetch_page` as in the Interfaces and the Shape. `_page_querysets` docstring: it now serves the range readers and the non-kind-driven pages.

Module docs:
- `timeline_feed`: replace the "Peers-family shape" bullet for pages with the kind-driven page (eligibility; global: one statement on `idx_timeline_kind`; project scope: two statements on `idx_timeline_kind_project`; a plain `kind IN` with `ORDER BY … LIMIT` stops each kind early, the `USE TEMP B-TREE` line notwithstanding; `INDEXED BY` because the planner picks `idx_timeline_project` with one project or a `before` cursor; the pair cost `len(kinds) × len(project_ids)`, about 1-3 µs a pair, and why the kind index with the scope inline is not used: a kind with few rows in the scope walks that kind in the whole table). The Peers-family shape stays documented for the range readers.
- `timeline_filters`: reword the unary-plus rule: it holds for the scope-driven shapes, where the scope index must drive; the kind-driven page adds its own plain `kind IN` and keeps `match_q` as a plain filter.

Bench `_plans(params)`: iterate `timeline_feed._page_walks(request)` with the same slice as `_fetch_page` (`[: request.limit + 1]`); with an index, EXPLAIN `with_index(sliced, walk.index)` (`raw_query`, `params`); else the sliced queryset as today. Prefix each printed plan line with `walk.index or "-"`: EXPLAIN prints `USING INDEX`, never `INDEXED BY`.

- [ ] **Step 5: Run the tests**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_kind_page.py tests/test_timeline_api.py tests/test_timeline_hidden_sessions.py tests/test_timeline_api_filters.py tests/test_timeline_filters.py tests/test_native_tts_timeline.py tests/test_core_ui_messages.py tests/test_timeline_peers.py -q`
Expected: all pass.

- [ ] **Step 6: Bench result (must pass from here)**

Run (background, one after the other):
```bash
cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_DB=/home/twidi/.cache/twicc-timeline-bench/bench.sqlite3 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/task8-memory-normal.log 2>&1
cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_HOSTILE=1 TWICC_TIMELINE_BENCH_DB=/home/twidi/.cache/twicc-timeline-bench/bench-hostile.sqlite3 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/task8-memory-hostile.log 2>&1
cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_DB=/home/twidi/.cache/twicc-timeline-bench/bench.sqlite3 TWICC_TIMELINE_BENCH_DISK=1 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/task8-disk-normal.log 2>&1
```
Expected: `1 passed` in every run; no single at or over 100 ms, no combination at or over 500 ms; rare families in the workspace near 7-12 ms (spec 3.3). Report the sums and maxima against `task6.log` / `task6-hostile.log`.

- [ ] **Step 7: Lint and commit**

```bash
cd /home/twidi/dev/twicc-poc && uvx ruff check src/twicc/core/services/timeline_feed.py src/twicc/core/services/timeline_filters.py tests/test_timeline_kind_page.py tests/test_timeline_api.py tests/test_timeline_hidden_sessions.py tests/test_timeline_filters_bench.py && git status && git add src/twicc/core/services/timeline_feed.py src/twicc/core/services/timeline_filters.py tests/test_timeline_kind_page.py tests/test_timeline_api.py tests/test_timeline_hidden_sessions.py tests/test_timeline_filters_bench.py && git commit -m "perf(timeline): drive family filter pages by kind

A family filter page walked the scope index until enough rows matched, so a
rare or absent family read the whole scope (up to 435 ms on disk). The page
now asks a plain kind IN on idx_timeline_kind (global) or on
idx_timeline_kind_project (project scope, plus one instance statement),
forced with INDEXED BY. The range readers keep their shapes; rows are
unchanged.

Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>"
```

Reminder for the owner (repeat in the task report): the backend must not run this code before migration 0177 is applied, or a family filter page is an SQL error (`no such index`).

---

### Task 9: Final messages and session sorts (spec 3.5, 3.7, D5, D8)

**Files:**
- Modify: `src/twicc/core/services/timeline_final_messages.py:66-73`
- Modify: `src/twicc/core/services/timeline_feed.py` `build_sessions_table` (~line 536)
- Test: `tests/test_timeline_final_messages_read.py`, `tests/test_timeline_api.py` (near the side-table tests, ~line 600)

**Interfaces:**
- Consumes: `kind_in` (`timeline_filters`).
- Produces: unchanged signatures.

- [ ] **Step 1: Write the failing tests**

`tests/test_timeline_final_messages_read.py` (fixtures `session`, `pair`). The plan depends on the number of cited ids: with 1 or 2 ids even a plain kind gives a key search; from about 5 ids, a plain kind walks `idx_timeline_kind` (no project) or `idx_timeline_kind_project` (with a project, after Task 6). So both plan tests resolve D5's real batch: 100 endings from `pair(session, state=('ready', 'pending', 'none')[i % 3])`, as `test_resolve_batch_reads_saved_text_only` does.
- `test_the_endings_read_searches_by_key_without_a_project_scope(session)`: capture `resolve([ending.pk for ending, _ in pairs])`; the statement reading `core_timelineevent` with `turn.ended` in its SQL: its EXPLAIN (on the captured, interpolated SQL, as `tests/test_timeline_listing.py:162` does) satisfies `"rowid=?" in plan and "idx_timeline_kind" not in plan`.
- `test_the_endings_read_with_projects_searches_by_key(session)`: same batch with `project_ids=[session.project_id]`: the same assertion.
- `test_the_session_read_has_no_sort(session)`: the captured `core_session` statement has no `ORDER BY`.
- `test_resolve_batch_reads_saved_text_only` stays as it is (results unchanged).

`tests/test_timeline_api.py`:
- `test_the_sessions_table_reads_without_a_sort(projects)`: `build_sessions_table({...})` under `CaptureQueriesContext`: no `core_session` statement has `ORDER BY`.

- [ ] **Step 2: Run them to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_final_messages_read.py tests/test_timeline_api.py -q -k "by_key or no_sort or without_a_sort"`
Expected: FAIL. Without a project, the plan walks `idx_timeline_kind`. With a project, it walks `idx_timeline_kind_project` (the index of Task 6 that a plain kind picks): expected. Both session reads carry `ORDER BY "core_session"."mtime" DESC`.

- [ ] **Step 3: Implement** — `resolve_final_messages`: `kind_in(TimelineKind.TURN_ENDED)` replaces `kind=TimelineKind.TURN_ENDED`, and its `Session` read adds `.order_by()`; `build_sessions_table`: `.order_by()` before `.values(...)`. One comment each (the unary plus lets the primary-key search drive; the sort of `Session.Meta.ordering` is read by nobody).

- [ ] **Step 4: Run the tests**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_final_messages_read.py tests/test_timeline_api.py tests/test_timeline_hidden_sessions.py -q`
Expected: all pass.

- [ ] **Step 5: Bench result** — run the memory bench as in Task 3 Step 5, log `/home/twidi/.cache/twicc-timeline-bench/task9.log`. Expected: `1 passed`; the side-table phase is not measured per case; report the `no filter` lines.

- [ ] **Step 6: Lint and commit**

```bash
cd /home/twidi/dev/twicc-poc && uvx ruff check src/twicc/core/services/timeline_final_messages.py src/twicc/core/services/timeline_feed.py tests/test_timeline_final_messages_read.py tests/test_timeline_api.py && git status && git add src/twicc/core/services/timeline_final_messages.py src/twicc/core/services/timeline_feed.py tests/test_timeline_final_messages_read.py tests/test_timeline_api.py && git commit -m "perf(timeline): let the final-message read search by key and drop useless sorts

resolve_final_messages compared a plain kind, so for a real batch SQLite
walked every turn.ended row of the history (37 ms). The unary plus lets the
primary-key search drive (under 4 ms). Its session read and the side table
no longer sort by mtime.

Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>"
```

---

### Task 10: CLI/MCP listing with a narrowing selection (spec 3.6, D6)

**Files:**
- Modify: `src/twicc/core/services/timeline_listing.py:56-89` (`fetch_timeline_page`)
- Test: `tests/test_timeline_listing.py`

**Interfaces:**
- Consumes: `with_index` (Task 7, `twicc.core.query_hints`), `unindexed` (`twicc.core.query_hints`), `In` (`django.db.models.lookups`).
- Produces: `LISTING_SESSION_IDS_MAX = 2000` (module constant). `fetch_timeline_page` signature unchanged.

**Rule** (inside `if project_ids != ():`, before the target query is built): when `require_session_metadata` and `session_id is None`, read `ids = list(selected_sessions.order_by().values_list("id", flat=True)[:LISTING_SESSION_IDS_MAX + 1])`.
- `len(ids) <= LISTING_SESSION_IDS_MAX`:
  - zero ids: no target query;
  - else the target is `ordered.filter(session_id__in=ids)` (plain `session_id IN`), plus `In(unindexed("project_id"), project_ids)` when `project_ids is not None`; it is sliced first, then forced: `with_index(target[:limit + 1], "idx_timeline_session")`. The cursor (`before_condition`) stays on `ordered`, as today.
- More ids: today's target query, unchanged.
- The instance query (`include_instance`) is unchanged. The merge loop must not slice the forced branch again: it is already sliced (`with_index(target[:limit + 1], …)`); iterate it as is. The other branches keep their `[:limit + 1]` slice.

- [ ] **Step 1: Write the failing tests**

`tests/test_timeline_listing.py` (fixture `corpus`; for volume, `Session.objects.bulk_create` and `TimelineEvent.objects.bulk_create`):
- Fixture `many_sessions(corpus)`: 2,001 sessions `ls-0000`…`ls-2000` in `corpus`, one event each (`at=i`), plus one event of `ls-0005` in another project `-timeline-listing-other`.
- `test_a_narrow_selection_returns_the_same_items(corpus, many_sessions, size)`, `size` in (2000, 2001): `selected = Session.objects.filter(id__in=<first size ids>)`; `page(selected_sessions=selected, require_session_metadata=True, include_instance=False, project_ids=(corpus.id,), limit=20)` and the next `before` page: ids equal a Python reference (rows of the selected sessions whose `project_id` is in the scope, newest first).
- `test_a_narrow_selection_drives_the_session_index(corpus, many_sessions)`: `page(selected_sessions=<first size ids>, require_session_metadata=True, include_instance=False, project_ids=(corpus.id,))`; size 2000: the captured event statement contains `INDEXED BY "idx_timeline_session"`, has no `IN (SELECT`, and its EXPLAIN contains exactly `USING INDEX idx_timeline_session (`; size 2001: the event statement holds `IN (SELECT` and no `INDEXED BY` (today's shape).
- `test_an_empty_narrow_selection_reads_no_events(corpus)`: `page(selected_sessions=Session.objects.filter(id="none"), require_session_metadata=True, include_instance=False)` (the `page()` helper defaults to `require_session_metadata=False, include_instance=True`): no captured statement reads `core_timelineevent`; the page is empty.
- `test_a_narrow_selection_keeps_the_project_scope(corpus, many_sessions)` (Review Focus 5): `page(selected_sessions=Session.objects.filter(id="ls-0005"), require_session_metadata=True, include_instance=False, …)`: with `project_ids=(corpus.id,)` only its `corpus` row; with `project_ids=None` both rows.
- `test_the_selection_ids_are_read_without_a_sort(corpus, many_sessions)`: `page(selected_sessions=<the first 10 sessions>, require_session_metadata=True, include_instance=False)`; first assert that exactly one captured `core_session` statement holds `LIMIT 2001` (the id read; `_reference_tables` reads sessions with `in_bulk`, which keeps `Meta.ordering`); then assert that this statement has no `ORDER BY`.
- `test_an_empty_project_scope_reads_no_session_ids(corpus)`: `page(project_ids=(), require_session_metadata=True, include_instance=False)`: no captured statement holds `LIMIT 2001`.

- [ ] **Step 2: Run them to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_listing.py -q`
Expected, before the change:
- FAIL: `test_a_narrow_selection_drives_the_session_index` (subquery shape), `test_an_empty_narrow_selection_reads_no_events` (an event statement is sent), `test_the_selection_ids_are_read_without_a_sort` (no `LIMIT 2001` statement);
- PASS, as guards of behaviour and placement: `test_a_narrow_selection_returns_the_same_items` (rows unchanged), `test_a_narrow_selection_keeps_the_project_scope` (today's scope already drops the other project's row), `test_an_empty_project_scope_reads_no_session_ids` (no id read exists yet).

- [ ] **Step 3: Implement** the rule above, with a comment that gives the reason (a plain `project_id IN` drives and walks the whole scope for a few sessions: 261 ms; a broad selection is served by the scope index: 7.2 ms against 547 ms session-driven; `INDEXED BY` because without ANALYZE the plan depends on the `IN` length and on the schema: 2,000 ids once picked `idx_timeline_session_kind`; 2,000 ids fit one statement).

- [ ] **Step 4: Run the tests**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_listing.py tests/test_core_ui_messages.py tests/test_query_hints.py -q`
Expected: all pass. No bench case covers the listing (the numbers of spec 3.6 come from the analysis harness): no bench step.

- [ ] **Step 5: Lint and commit**

```bash
cd /home/twidi/dev/twicc-poc && uvx ruff check src/twicc/core/services/timeline_listing.py tests/test_timeline_listing.py && git status && git add src/twicc/core/services/timeline_listing.py tests/test_timeline_listing.py && git commit -m "perf(timeline): drive a narrow CLI timeline selection by its sessions

With a session filter (--spawned-by, --annotation, --state, ...) in a project
scope, the plain project_id IN drove the listing and walked the whole scope.
Up to 2,000 selected sessions are now read first and drive
idx_timeline_session, forced with INDEXED BY; a broader selection keeps
today's query.

Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>"
```

---

### Task 11: Design text (spec 4.3)

**Files:**
- Modify: `docs/plans/2026-10-26-timeline-filters-design.md` section 7 (~line 179)
- Modify: `docs/plans/2026-10-15-timeline-display-design.md` section 12 "Known limits", bullet "Multi-project cost" (~line 434)

- [ ] **Step 1: Edit the filters design, section 7**: the mix sentence matches spec 4.1 (turns 35 %, messages 20 %, waits 10 %, sessions 15 %, processes 10 %, settings 4 %, organization 5.88 %, compactions 0.05 %, workflows 0.02 %, backend 0.05 %), names the 2,000 peer rows, and names the fourth scope `absent` (60 projects, about 20 % of the rows, with no message row); the speed bounds also hold on disk (production connection options); one line: the kind-driven page and the two indexes (`idx_timeline_kind_project`, `idx_timeline_external` on `via`) serve the family filters and the external authors.

- [ ] **Step 2: Edit the display design, section 12**: the "Multi-project cost" bullet stays in "Known limits", reworded in the present tense with spec 1.2:
  - a multi-project page stops each project early, so a common filter is cheap (0.12 ms on a 20-project workspace);
  - a rare FAMILY filter is kind-driven (`idx_timeline_kind_project`), so it no longer walks the scope;
  - a rare non-family filter (a view, an author, a provider) still walks each project to its end. Accepted.

- [ ] **Step 3: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git status && git add docs/plans/2026-10-26-timeline-filters-design.md docs/plans/2026-10-15-timeline-display-design.md && git commit -m "docs(timeline): align the filters and display designs with the feed performance work

The filters design states the new bench mix and scopes, the disk bound and
the indexes that serve family filters. The display design's multi-project
cost limit now says that common filters are cheap, that family filters are
kind-driven, and that a rare non-family filter still walks each project.

Co-Authored-By: Claude <MODEL> <noreply@anthropic.com>"
```

---

### Task 12: Final verification (spec 6 step 8)

No code change. No commit unless a fix is needed (a fix goes back to its owning task's files and gets its own commit).

- [ ] **Step 1: Whole Python suite** (background): `cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && timeout -k 5 3600 uv run pytest -q > /home/twidi/.cache/twicc-timeline-bench/suite.log 2>&1`. Expected: `0 failed`. A failure in a test this plan never touched, tied to the owner's uncommitted files, is reported to the owner, never fixed here (no branch, no worktree on our own initiative).
- [ ] **Step 2: Frontend suite and i18n**: `cd /home/twidi/dev/twicc-poc/frontend && npm test && npm run lint:i18n`. Expected: `# fail 0`, no lint error.
- [ ] **Step 3: Lint**: `cd /home/twidi/dev/twicc-poc && uvx ruff check src/twicc/core src/twicc/tts/native_timeline.py src/twicc/views.py src/twicc/settings_test.py tests/test_timeline_*.py tests/test_query_hints.py`. Expected: `All checks passed!`.
- [ ] **Step 4: The full bench, four runs** (background, one after the other):
  ```bash
  cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_DB=/home/twidi/.cache/twicc-timeline-bench/bench.sqlite3 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/final-memory-normal.log 2>&1
  cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_HOSTILE=1 TWICC_TIMELINE_BENCH_DB=/home/twidi/.cache/twicc-timeline-bench/bench-hostile.sqlite3 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/final-memory-hostile.log 2>&1
  cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_DB=/home/twidi/.cache/twicc-timeline-bench/bench.sqlite3 TWICC_TIMELINE_BENCH_DISK=1 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/final-disk-normal.log 2>&1
  cd /home/twidi/dev/twicc-poc && mkdir -p /home/twidi/.cache/twicc-timeline-bench && TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_HOSTILE=1 TWICC_TIMELINE_BENCH_DB=/home/twidi/.cache/twicc-timeline-bench/bench-hostile.sqlite3 TWICC_TIMELINE_BENCH_DISK=1 timeout -k 5 1800 uv run pytest tests/test_timeline_filters_bench.py -s -q > /home/twidi/.cache/twicc-timeline-bench/final-disk-hostile.log 2>&1
  ```
  Expected: `1 passed` in all four; report per run the sum, the worst single, the worst combination and the three slowest plans (each plan line prefixed with its forced index, or `-`).
- [ ] **Step 5: Plan check of the range readers and the forced indexes**: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_kind_page.py tests/test_timeline_api.py -q -k "range_readers or named_index or named_kind_index"`. Expected: all pass. The selected tests are `test_the_range_readers_keep_the_scope_driven_shapes`, `test_kind_driven_walks_use_their_named_index`, `test_a_family_filter_page_uses_its_named_kind_index`, `test_a_family_or_view_filter_keeps_the_ordered_index_for_the_range_readers`, `test_a_family_or_view_filter_in_a_multi_project_scope_never_uses_the_kind_index_for_the_range_readers`, `test_the_peers_family_page_is_kind_driven_for_the_range_readers_too` (native bootstrap and click boundary keep `_page_querysets`; their plans use the scope index, never `idx_timeline_kind_project`).
- [ ] **Step 6: Report to the owner**: the four bench summaries; then the reminders: apply migration 0177 (`migrate`, or `uv run ./devctl.py start`) and restart the backend (`uv run ./devctl.py restart back`); nothing is pushed.
