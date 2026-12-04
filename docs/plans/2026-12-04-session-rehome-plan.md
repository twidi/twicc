# Session Re-home Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When a provider moves an existing session to another working directory, TwiCC detects it and re-homes the session: project, recorded path, subagent rows, costs, timeline, search, live process and clients follow.

**Architecture:** One synchronous core, `rehome_session_sync`, changes every relational datum in one transaction and queues an outcome. An async step, `run_pending_rehome_effects`, runs the best-effort effects after the DB write lease. Three detectors call the core: the Claude Code watcher (file found in another project folder), the Claude Code boot sync (cross-folder pre-pass), and the Codex compute (thread cwd that encodes to another project).

**Tech Stack:** Django 6 (SQLite), asyncio, the TwiCC watcher / DB-writer / statistics pipeline, Vue 3 + Pinia, `node --test` for the frontend.

**Spec:** `docs/plans/2026-12-04-session-rehome-design.md`. Read it before any task. Section numbers below (§) refer to it.

Review round 1: FAIL (1 critical, 19 important, 18 minor). Round 2: FAIL (1 critical, 3 important, 13 minor). Round 3: PASS (12 minor). Round 4: PASS (2 minor, wording), answered in this version.

## Global Constraints

- `<checkout>` is the root of the checkout where this plan runs. Every command starts with `cd <checkout> && `. Never use another checkout's path.
- Python: `uv run pytest …`, `uv run python …`. Never a bare `python` or `pytest`.
- Frontend tests: `cd <checkout>/frontend && node --test <file>`; whole suite: `npm test`.
- Do not edit any file under `docs/plans/`.
- Never commit the directory `rehome-probes/` (local validation scripts, untracked on purpose).
- No extra I/O on the normal path (§3 anti-goals): an event whose path is in the row's project folder costs no new read, no new `stat`, no new query. These modules assert it: `tests/test_watcher_one_hop_slice.py`, `tests/test_prepared_slice_queries.py`, `tests/test_slice_session_row_reads.py`, `tests/test_live_slice_fixed_cost.py`. They pass with their statement and hop counts unchanged. Two changes to them are allowed, both in Task 11: one test of `test_watcher_one_hop_slice.py` is replaced, and the golden fixture is regenerated after a project id rename.
- **Fixture alignment rule.** After this plan, a project gets a directory only from a cwd that encodes to it, and a Codex session follows its thread cwd. An existing test whose fixture uses a project id that does not encode the directory or cwd it sends can then fail. The allowed repair is to align the pair in the fixture (project id = `path_to_project_id(<directory or cwd>)`), and nothing else. Any other failure of an existing test is a defect of the implementation.
- Never read `SessionItem` inside the re-home transaction. Never add an index on `SessionItem` or `SessionItemContent`.
- A migration imports no application code.
- `TimelineEvent` rows are written only through `record_event` / `record_event_sync`. The one direct statement allowed is the `project` rewrite of Task 6.
- Broadcasts, search indexing and agent stops run outside the DB write lease.
- `orjson`, never stdlib `json`. `NamedTuple` for immutable data.
- All UI text goes through i18n, in the five catalogs `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`, at the same position in each.
- Commit steps: run them only if the owner allowed commits for this execution. `git add` names each file. Message format: `type(scope): summary`, a body, and the trailer `Co-Authored-By: Claude MODEL <noreply@anthropic.com>` with the model you run as.
- Tests assert behaviour, never a copy of the code under test.

## Review Focus

1. **Event order of a rename.** Delete-then-create, create-then-delete, and a delete coalesced with a modify must give the same end state. Pinned in Task 12.
2. **Projects without directory.** A re-home into an unknown project, or out of a project with no directory, must not fail and must keep `plan_paths` valid. Pinned in Task 6 and Task 13.
3. **Large trees.** A root with hundreds of subagent rows is re-homed with set-based statements and one listing of the new sidecar, never one `stat` or one query per row. Pinned in Task 6.
4. **Hidden session.** A hidden root is re-homed, and no client frame reveals it. Pinned in Task 8.
5. **Unusual folder names.** A cwd with a character outside the BMP, or a folder name longer than 200 characters, still gets its project directory. Pinned in Task 1 and Task 2.

## File Structure

| File | Responsibility |
|---|---|
| `src/twicc/paths.py` | `cwd_encodes_to_project` (new). |
| `src/twicc/projects.py` | Directory rule guard in `ensure_project_directory`. |
| `src/twicc/core/models.py` | `Session.stated_cwd`, `StatisticsQueueEntry.former_project_ids`, `TimelineKind.SESSION_PROJECT_CHANGED`. |
| `src/twicc/core/migrations/0190…0192` | One migration per task that changes the schema. |
| `src/twicc/core/services/session_rehome.py` | New. The core, the outcome queue, the effects. |
| `src/twicc/core/services/session_timeline.py` | Project override for re-homed rows. |
| `src/twicc/providers/live_aggregates.py`, `statistics_queue.py`, `statistics_runtime.py` | Former projects of a moved session. |
| `src/twicc/providers/compute_base.py` | `CwdState`, `fold_cwd`, `detect_project_change` hooks. |
| `src/twicc/providers/claude_code/compute.py`, `providers/codex/compute.py` | Provider cwd rules. |
| `src/twicc/providers/sessions_watcher.py`, `providers/claude_code/sessions_watcher.py` | Row authority for the project; D1; delete hook. |
| `src/twicc/providers/claude_code/initial_sync.py`, `providers/db_writer.py` | D2 pre-pass, its payloads, the effects call sites. |
| `src/twicc/agent/base_agent.py`, `base_manager.py`, `registry.py` | Live agent reaction. |
| `src/twicc/asgi.py`, `providers/claude_code/agent/manager.py` | Launch directory from the row. |
| `frontend/src/…` | New WS case, feed reload, code-comment re-key, timeline row, i18n. |

---

### Task 1: `cwd_encodes_to_project`

**Files:**
- Modify: `src/twicc/paths.py` (next to `path_to_project_id`)
- Test: `tests/test_cwd_encodes_to_project.py` (create)

**Interfaces:**
- Produces: `cwd_encodes_to_project(cwd: str, project_id: str) -> bool` and the constant `CLAUDE_FOLDER_NAME_MAX = 200`.

- [ ] **Step 1: Write the failing tests**

```python
from twicc.paths import cwd_encodes_to_project, path_to_project_id

def test_plain_path_encodes_to_its_id():
    assert cwd_encodes_to_project("/home/u/dev/app", "-home-u-dev-app")

def test_another_path_does_not_encode():
    assert not cwd_encodes_to_project("/home/u/dev/app", "-home-u-dev-other")

def test_character_outside_the_bmp_accepts_both_schemes():
    cwd = "/home/u/\U0001F600x"
    assert cwd_encodes_to_project(cwd, "-home-u--x")    # TwiCC scheme: one dash
    assert cwd_encodes_to_project(cwd, "-home-u---x")   # Claude Code scheme: two dashes

def test_long_claude_folder_name_matches_by_prefix():
    cwd = "/" + "a" * 250
    stem = path_to_project_id(cwd)
    assert cwd_encodes_to_project(cwd, stem[:200] + "-1x2y3z")
    assert not cwd_encodes_to_project(cwd, stem[:200])              # no hash suffix
    assert not cwd_encodes_to_project("/" + "b" * 250, stem[:200] + "-1x2y3z")
```

- [ ] **Step 2: Run them, expect failure**

Run: `cd <checkout> && uv run pytest tests/test_cwd_encodes_to_project.py -v`
Expected: FAIL, `ImportError: cannot import name 'cwd_encodes_to_project'`.

- [ ] **Step 3: Implement**

The Claude Code folder name is not determined by the signature, so here is the rule (§2.1):

```python
CLAUDE_FOLDER_NAME_MAX = 200

def _claude_folder_stem(cwd: str) -> str:
    # One dash per UTF-16 unit: a character outside the BMP gives two.
    return "".join(
        ch if ch.isascii() and ch.isalnum() else "-" * (2 if ord(ch) > 0xFFFF else 1)
        for ch in cwd
    )

def cwd_encodes_to_project(cwd: str, project_id: str) -> bool:
    if path_to_project_id(cwd) == project_id:
        return True
    stem = _claude_folder_stem(cwd)
    if len(stem) <= CLAUDE_FOLDER_NAME_MAX:
        return stem == project_id
    prefix = stem[:CLAUDE_FOLDER_NAME_MAX] + "-"
    return project_id.startswith(prefix) and len(project_id) > len(prefix)
```

- [ ] **Step 4: Run the tests, expect PASS**
- [ ] **Step 5: Commit** (`git add src/twicc/paths.py tests/test_cwd_encodes_to_project.py`; `feat(projects): add the cwd-to-project encoding check`)

---

### Task 2: Directory rule (§5.6)

**Files:**
- Modify: `src/twicc/projects.py` (`ensure_project_directory`)
- Modify: `src/twicc/providers/compute_base.py` (`_apply_session_complete_final`, step "9. Update project directory" and step 10)
- Modify: `src/twicc/providers/db_writer.py` (the block that calls `auto_add_project_to_workspaces` after a `session_complete`)
- Modify: `tests/test_compute_project_notifications.py`, `tests/test_compute_continuation.py` (fixture pairs, see below)
- Test: `tests/test_project_directory_rule.py` (create)

**Interfaces:**
- Consumes: `cwd_encodes_to_project` (Task 1).
- Produces: `ensure_project_directory(project_id, cwd)` is a no-op when `cwd` does not encode to `project_id`.
- Existing tests whose fixture pair does not encode, to align by the Fixture alignment rule: `tests/test_compute_project_notifications.py` (project `recovery`, directory `/isolated-test-directory`), `tests/test_compute_continuation.py` (project `continuation-project`, same directory; two tests). Set their project id to `path_to_project_id("/isolated-test-directory")`.

- [ ] **Step 1: Write the failing tests**

```python
import pytest
from twicc.core.models import Project
from twicc.projects import ensure_project_directory

pytestmark = pytest.mark.django_db(transaction=True)

def test_a_foreign_cwd_never_replaces_the_directory():
    Project.objects.create(id="-srv-b", directory="/srv/b")
    ensure_project_directory("-srv-b", "/srv/a")
    assert Project.objects.get(id="-srv-b").directory == "/srv/b"

def test_a_foreign_cwd_never_sets_a_missing_directory():
    Project.objects.create(id="-srv-b", directory=None)
    ensure_project_directory("-srv-b", "/srv/a")
    assert Project.objects.get(id="-srv-b").directory is None

def test_an_encoding_cwd_sets_the_directory():
    Project.objects.create(id="-srv-b", directory=None)
    ensure_project_directory("-srv-b", "/srv/b")
    assert Project.objects.get(id="-srv-b").directory == "/srv/b"

def test_a_cwd_with_a_character_outside_the_bmp_sets_the_directory():
    Project.objects.create(id="-srv---x", directory=None)   # Claude Code folder name
    ensure_project_directory("-srv---x", "/srv/\U0001F600x")
    assert Project.objects.get(id="-srv---x").directory == "/srv/\U0001F600x"
```

- [ ] **Step 2: Run them.** Expected: the first two FAIL; the last two already pass and guard against a regression.
- [ ] **Step 3: Implement**
  - `ensure_project_directory`: return at once when `not cwd_encodes_to_project(cwd, project_id)`. Put the check before the cache lookup.
  - `_apply_session_complete_final`: run step 10 (`ensure_project_git_root(project_id, project_directory)`) with `project_directory=None` when the pair does not encode.
  - `db_writer.py`: add `cwd_encodes_to_project(project_directory, project_id)` to the condition that guards `auto_add_project_to_workspaces`, `ensure_worktree_link` and `ensure_project_color`.
- [ ] **Step 4: Run the whole suite**: `cd <checkout> && uv run pytest` — expect PASS. Apply the Fixture alignment rule to any other test that fails for that reason.
- [ ] **Step 5: Commit** (`fix(projects): set a project directory only from a cwd that encodes to it`)

---

### Task 3: Timeline kind `session.project_changed`

**Files:**
- Modify: `src/twicc/core/models.py` (`TimelineKind`, next to `PEER_MESSAGE_PROJECT_CHANGED`)
- Create: `src/twicc/core/migrations/0190_timeline_session_project_changed.py` (`AlterField` on `TimelineEvent.kind` choices; copy `0185_timeline_turn_trigger_kind.py`)
- Modify: `src/twicc/core/timeline.py` (payload type + `PAYLOAD_TYPES` entry)
- Modify: `src/twicc/core/services/timeline_filters.py` (`FAMILIES`: add the kind to `"organization"`)
- Modify: `frontend/src/utils/timeline/describeEvent.js` (`describeKind` switch)
- Modify: `frontend/src/components/timeline/TimelinePanel.vue`, `frontend/src/components/session/detail/SessionItemsList.vue` (the two places that build the `describeEvent` context)
- Modify: the five i18n catalogs (new key `session.timeline.projectChanged`, placed right before `session.timeline.question`, so the keys stay sorted)
- Test: `tests/test_timeline_enums_sync.py`, `tests/test_timeline_model.py`, `tests/test_timeline_filters.py` (existing, must pass), `frontend/src/utils/timeline/describeEvent.test.js`

**Interfaces:**
- Produces: `TimelineKind.SESSION_PROJECT_CHANGED = "session.project_changed", "Session project changed"`; payload `SessionProjectChangedData(old_project_id: str, new_project_id: str)`; a new optional member of the `describeEvent` context, `projectName: (id: string) => string | null`; the description of the kind: icon `folder`, severity `neutral`, parts = `messageParts('session.timeline.projectChanged', { old: valuePart(<old>), arrow: arrowPart(), new: valuePart(<new>) })`, built as `session.timeline.renamed` is. A project value is its name from `context.projectName`, else its id.
- Catalog values: en `Project {old}{arrow}{new}`, fr `Projet {old}{arrow}{new}`, de `Projekt {old}{arrow}{new}`, es `Proyecto {old}{arrow}{new}`, pt-BR `Projeto {old}{arrow}{new}`.
- The two context builders add `projectName: (id) => <name of the project in the data store, or null>`.

- [ ] **Step 1: Write the failing frontend test** in `describeEvent.test.js`, with the file's `describe` and `words` helpers:

```js
test('session.project_changed shows the old and the new project', () => {
    const names = { a: 'Alpha', b: 'Beta' }
    const data = { old_project_id: 'a', new_project_id: 'b' }
    const named = describe('session.project_changed', { data }, { projectName: (id) => names[id] ?? null })
    assert.equal(named.icon, 'folder')
    assert.equal(named.severity, 'neutral')
    assert.equal(words(named), 'Project [Alpha] → [Beta]')
    assert.equal(words(describe('session.project_changed', { data })), 'Project [a] → [b]')
})
```

Also add the kind to the table of the test `'the 23 kinds: …'`, and raise the count in its title and in its `assert.equal(cases.length, 23)`.

- [ ] **Step 2: Run** `cd <checkout>/frontend && node --test src/utils/timeline/describeEvent.test.js` — expect FAIL.
- [ ] **Step 3: Implement** the enum member, the migration, the payload type, the family entry, the `describeKind` case, the two context builders and the i18n key.
- [ ] **Step 4: Run** `cd <checkout> && uv run pytest tests/test_timeline_enums_sync.py tests/test_timeline_model.py tests/test_timeline_filters.py -v` and the frontend test — expect PASS.
- [ ] **Step 5: Commit** (`feat(timeline): add the session project-changed kind`)

---

### Task 4: Statistics follow a session that changes project

**Files:**
- Modify: `src/twicc/core/models.py` (`StatisticsQueueEntry`)
- Create: `src/twicc/core/migrations/0191_statistics_queue_former_projects.py`
- Modify: `src/twicc/providers/statistics_queue.py` (`append_roots`, `QueueBatch`, `_ENTRIES`, `capture_queue`)
- Modify: `src/twicc/providers/live_aggregates.py` (`apply_contribution_changes`)
- Modify: `src/twicc/providers/statistics_runtime.py` (`_prepare_tree_slice`, `_run_batch`)
- Test: `tests/test_statistics_cost_partials.py`, `tests/test_statistics_queue.py`

**Interfaces:**
- Produces:
  - `StatisticsQueueEntry.former_project_ids = models.JSONField(null=True)`.
  - `append_roots(root_ids, *, force_cost_session_ids=(), daily_keys=None, former_project_ids=())`.
  - `QueueBatch.former_projects: tuple[tuple[str, tuple[str, ...]], ...] = ()` — `(root_id, former project ids)` pairs.
  - `apply_contribution_changes(...)` passes to `append_roots` the old `project_id` of every session present before and after with a different project.
- Behaviour: for a root with former projects, the consumer recomputes, for each former project, the daily rows of every day of the root's tree, the derived weekly rows and `Project.total_cost`, and names the former projects in `statistics_updated`, `activity_updated` and `project_updated`. The queue row is what makes this survive a backend stop.

- [ ] **Step 1: Write the failing tests** in `tests/test_statistics_cost_partials.py`, with the module's helpers (`world`, `at`, `DAY`; `World` creates the projects `p` and `q`):

```python
def test_a_whole_tree_moved_to_another_project_leaves_nothing_in_the_old_one(world):
    world.session('r', project='p')
    world.session('k', project='p', parent='r')
    world.items('r', (at(0, 10), '1.00'))
    world.items('k', (at(0, 11), '0.25'))
    world.batch()
    world.today.day = DAY + timedelta(days=2)       # no day of the tree is in the cached days any more
    world.move('r', 'q')
    world.move('k', 'q')
    world.batch()
    world.exact()                                   # stored rows equal a computation from scratch
    assert not DailyActivity.objects.filter(project_id='p', cost__gt=0).exists()
    assert not WeeklyActivity.objects.filter(project_id='p', cost__gt=0).exists()
    assert Project.objects.get(id='p').total_cost in (None, Decimal('0'))
    assert Project.objects.get(id='q').total_cost == Decimal('1.25')

def test_the_former_project_is_named_in_the_published_projects(world):
    # same sessions, batches and moves
    assert 'p' in world.last_notified_project_ids()      # the ids of the LAST batch only

def test_the_former_project_survives_a_restart_of_the_consumer(world):
    # same sessions and first batch; then both moves WITHOUT a batch
    world.restart()            # new in-memory runtime (empty tree cache and cost partials), same database
    world.batch()
    world.exact()
    assert Project.objects.get(id='p').total_cost in (None, Decimal('0'))
```

Add `last_notified_project_ids()` and `restart()` to `World` if no equivalent exists: the first returns the project ids its `notify` double received during the last `batch()` (the first batch also names `p`, so an all-time list proves nothing); the second rebuilds the in-memory runtime of the fixture without touching the database. The existing test `test_a_session_moved_to_another_project_reads_its_days_again` keeps a subagent in the old project; these tests move the whole tree.

- [ ] **Step 2: Run them, expect FAIL** (the old project keeps its daily rows and its total).
- [ ] **Step 3: Add the queue test** in `tests/test_statistics_queue.py`: two entries for one root, one with `former_project_ids=("p",)`, one without; `capture_queue().former_projects == (("root", ("p",)),)`.
- [ ] **Step 4: Implement**
  - Model field and migration.
  - `append_roots` stores the ids; `_ENTRIES` selects the column; `capture_queue` unions them per root.
  - `apply_contribution_changes`: collect `before[sid].project_id` for each `sid` in both maps whose project differs; pass the sorted tuple.
  - `_prepare_tree_slice`: for each full root that has former projects, call `prepare_affected_days((root,), partials)` for that root alone and add `DailyKey(p, key.provider, key.day)` for every returned key with a project and every former project `p`. Other full roots keep their single shared call.
  - `_run_batch`: the project ids used for project costs and passed to `notify_statistics_published` are `tree.project_ids` plus every former project of the batch.
- [ ] **Step 5: Run** `cd <checkout> && uv run pytest tests/test_statistics_cost_partials.py tests/test_statistics_queue.py tests/test_statistics_tree_cache.py tests/test_statistics_producers.py -v` — expect PASS.
- [ ] **Step 6: Commit** (`fix(statistics): recompute the former project of a moved session`)

---

### Task 5: Timeline project override

**Files:**
- Modify: `src/twicc/core/services/session_timeline.py`
- Modify: `tests/conftest.py` (`fresh_process_state`)
- Test: `tests/test_timeline_project_override.py` (create)

**Interfaces:**
- Produces:
  - `set_session_project_override(session_ids: Iterable[str], project_id: str) -> None`. After it, `record_event_sync_outcome` and `record_events_bulk_sync` store `project_id` for an event of one of these sessions, whatever project the caller passes. Process-local, no read per event.
  - `clear_session_project_overrides() -> None`, called by `fresh_process_state` next to `clear_provider_cache()`, at setup and at teardown.

- [ ] **Step 1: Write the failing tests**

```python
import pytest
from twicc.core.models import Project, Session, TimelineEvent, TimelineKind
from twicc.core.services.session_timeline import record_event_sync, set_session_project_override

pytestmark = pytest.mark.django_db(transaction=True)

def test_an_event_written_with_the_old_project_is_stored_with_the_new_one():
    Project.objects.create(id="a"); Project.objects.create(id="b")
    Session.objects.create(id="s", project_id="b", provider="claude_code", file_path="b/s.jsonl")
    set_session_project_override(["s"], "b")
    record_event_sync(TimelineKind.HIDDEN_STARTED, session_id="s", project_id="a", provider="claude_code")
    assert TimelineEvent.objects.get(session_id="s").project_id == "b"

def test_other_sessions_keep_the_project_of_the_caller():
    Project.objects.create(id="a"); Project.objects.create(id="b")
    Session.objects.create(id="t", project_id="a", provider="claude_code", file_path="a/t.jsonl")
    set_session_project_override(["s"], "b")
    record_event_sync(TimelineKind.HIDDEN_STARTED, session_id="t", project_id="a", provider="claude_code")
    assert TimelineEvent.objects.get(session_id="t").project_id == "a"

def test_a_later_override_replaces_the_first():          # A -> B -> A
    Project.objects.create(id="a"); Project.objects.create(id="b")
    Session.objects.create(id="s", project_id="a", provider="claude_code", file_path="a/s.jsonl")
    set_session_project_override(["s"], "b")
    set_session_project_override(["s"], "a")
    record_event_sync(TimelineKind.HIDDEN_STARTED, session_id="s", project_id="b", provider="claude_code")
    assert TimelineEvent.objects.get(session_id="s").project_id == "a"
```

- [ ] **Step 2: Run, expect FAIL** (import error).
- [ ] **Step 3: Implement** a module-level `dict[str, str]`; apply it at the top of `record_event_sync_outcome`, before the `final_message_resolution` branch, and per row in `record_events_bulk_sync`. Add the clear function and the two calls in `fresh_process_state`.
- [ ] **Step 4: Run** `cd <checkout> && uv run pytest tests/test_timeline_project_override.py tests/test_timeline_flag_hooks.py -v` — expect PASS.
- [ ] **Step 5: Commit** (`feat(timeline): let a re-homed session override the project of late writers`)

---

### Task 6: The re-home core

**Files:**
- Create: `src/twicc/core/services/session_rehome.py`
- Modify: `tests/conftest.py` (`fresh_process_state`: empty the pending queue at setup and teardown)
- Test: `tests/test_session_rehome.py` (create)

**Interfaces:**
- Consumes: `apply_contribution_changes` with former projects (Task 4), `set_session_project_override` (Task 5), `TimelineKind.SESSION_PROJECT_CHANGED` (Task 3), `cwd_encodes_to_project` (Task 1), `register_project_db_only`, `update_project_metadata` (`twicc.projects`), `resolve_stored_path` / `normalize_stored_path` (`twicc.providers.plan_docs`), `BaseSessionCompute._plan_doc_roots`.
- Produces:

```python
class RehomeOutcome(NamedTuple):
    session_id: str
    provider: str
    old_project_id: str
    new_project_id: str
    subagent_ids: tuple[str, ...]
    hidden: bool

def rehome_session_sync(session_id: str, new_project_id: str, *,
                        new_file_path: str | None = None,
                        directory: str | None = None) -> RehomeOutcome | None
def update_subagent_path_sync(session_id: str, file_path: str) -> bool
def has_pending_rehome() -> bool
def take_pending_rehomes() -> list[RehomeOutcome]
```

- Contract of `rehome_session_sync` (§5.4, §5.5):
  - Sync. In production the caller holds the DB write lease and runs on the compute worker. It opens its own `transaction.atomic()`, which nests in the caller's transaction when there is one.
  - Returns `None` and changes nothing when the row is missing, is not of type `session`, or its project already is `new_project_id`.
  - Re-homed rows: the root; plus, when the root's provider is Claude Code, every row whose `parent_session_id` is the root (Claude Code subagent rows are flat under their root).
  - Project B: `register_project_db_only(new_project_id, directory=<d>)`, where `<d>` is `directory`, else the root's `stated_cwd` (column added in Task 9; until then read it with `getattr(root, "stated_cwd", None)`), and is used only when it encodes to B.
  - In the transaction, in this order: read `before` contributions and the old plan roots; register B; update the rows with `QuerySet.update`; rewrite `plan_paths` of the root; `apply_contribution_changes([], [], before_sessions=…, after_sessions=…)`; `TimelineEvent.objects.filter(session_id__in=ids, project_id=old).update(project_id=new)`; `ArtifactBookmark.objects.filter(session_id=root).update(project_id=new)`; `update_project_metadata(old)` and `update_project_metadata(new)`; `record_event_sync(TimelineKind.SESSION_PROJECT_CHANGED, session_id=root, project_id=new, provider=…, actor=TimelineActor.SYSTEM, data={"old_project_id": old, "new_project_id": new})`.
  - Row updates. Root: `project_id`, `search_version=None`; and, only when `new_file_path` is given, `file_path` and `stale=False`. Subagents: `project_id`; and, for each row whose file is in the new sidecar, `file_path` (old folder prefix replaced by the new one) and `stale=False`.
  - The new sidecar is listed once (`os.walk` of `<projects dir>/<new folder>/<session id>/`), never one `stat` per row. It is listed only when `new_file_path` is given.
  - `plan_paths`: for each relative entry, `absolute = resolve_stored_path(entry["path"], old_roots)`; when it resolves, `entry["path"] = normalize_stored_path(absolute, <directory of B>)`; with no directory for B, the entry becomes absolute. An entry that does not resolve is left as it is.
  - `transaction.on_commit`: `set_session_project_override(ids, new)` and append the outcome to the pending queue.
- `update_subagent_path_sync`: sets `file_path` and `stale=False` of a subagent row; returns `False` when the row is missing or already has that path.
- The pending queue is a module-level `collections.deque`. `take_pending_rehomes` pops item by item (`popleft` until empty): the append runs on another thread.

- [ ] **Step 1: Write the failing tests** (`pytestmark = pytest.mark.django_db(transaction=True)`). The tests call `rehome_session_sync` directly on the test thread: the core needs no lock helper. The fixture `setup` creates projects `a` (`/srv/a`) and `b` (`/srv/b`), a Claude Code root `s` (`file_path="a/s.jsonl"`, `created_at` set, `user_message_count=1`) its subagent `sub` (`file_path="a/s/subagents/agent-sub.jsonl"`), and one timeline event of `s` recorded with project `a`; `row(id)` re-reads a `Session`; `rehome(...)` is `rehome_session_sync`.

```python
def test_root_and_claude_subagents_move(setup):
    outcome = rehome("s", "b", new_file_path="b/s.jsonl")
    assert outcome.old_project_id == "a" and outcome.new_project_id == "b"
    assert outcome.subagent_ids == ("sub",)
    assert row("s").project_id == "b" and row("s").file_path == "b/s.jsonl"
    assert row("s").stale is False and row("s").search_version is None
    assert row("sub").project_id == "b"

def test_subagent_path_follows_only_when_its_file_is_in_the_new_sidecar(setup, projects_dir):
    touch(projects_dir / "b/s/subagents/agent-sub.jsonl")     # moved; "sub" was stale
    # a second subagent "sub2" has no file under b/
    rehome("s", "b", new_file_path="b/s.jsonl")
    assert row("sub").file_path == "b/s/subagents/agent-sub.jsonl" and row("sub").stale is False
    assert row("sub2").file_path == "a/s/subagents/agent-sub2.jsonl"

def test_codex_subagent_rows_do_not_move(codex_setup):        # Codex root "root" with a child row "child"
    rehome("root", "b")
    assert row("child").project_id == "a"

def test_a_rehome_without_a_new_path_keeps_the_path_and_the_stale_flag(codex_setup):
    Session.objects.filter(id="root").update(stale=True)
    before = row("root").file_path
    rehome("root", "b")
    assert row("root").stale is True and row("root").file_path == before

def test_timeline_events_of_the_old_project_are_rewritten_and_a_move_event_is_recorded(setup):
    rehome("s", "b", new_file_path="b/s.jsonl")
    assert set(TimelineEvent.objects.filter(session_id="s").values_list("project_id", flat=True)) == {"b"}
    move = TimelineEvent.objects.get(kind=TimelineKind.SESSION_PROJECT_CHANGED)
    assert move.data == {"old_project_id": "a", "new_project_id": "b"} and move.actor == TimelineActor.SYSTEM

def test_events_of_another_project_or_session_are_untouched(setup):
    # before: event E1 on "s" with project "c", event E2 on session "t" with project "a"
    rehome("s", "b", new_file_path="b/s.jsonl")
    assert event("E1").project_id == "c" and event("E2").project_id == "a"

def test_bookmarks_follow(setup):
    rehome("s", "b", new_file_path="b/s.jsonl")
    assert set(ArtifactBookmark.objects.filter(session_id="s").values_list("project_id", flat=True)) == {"b"}

def test_project_counters_are_right_in_the_same_transaction(setup):
    rehome("s", "b", new_file_path="b/s.jsonl")
    assert Project.objects.get(id="a").sessions_count == 0
    assert Project.objects.get(id="b").sessions_count == 1

def test_the_statistics_queue_names_the_former_project(setup):
    rehome("s", "b", new_file_path="b/s.jsonl")
    assert any("a" in (entry.former_project_ids or ()) for entry in StatisticsQueueEntry.objects.all())

def test_plan_paths_still_designate_the_same_file(setup):
    Session.objects.filter(id="s").update(plan_paths=[plan_entry("docs/p.md")])
    rehome("s", "b", new_file_path="b/s.jsonl")
    assert row("s").plan_paths[0]["path"] == "/srv/a/docs/p.md"

def test_unknown_target_project_is_created_without_directory(setup):
    rehome("s", "zz", new_file_path="zz/s.jsonl")
    assert Project.objects.get(id="zz").directory is None

def test_a_given_directory_that_encodes_to_the_new_project_is_set(setup):
    rehome("s", "-srv-zz", new_file_path="-srv-zz/s.jsonl", directory="/srv/zz")
    assert Project.objects.get(id="-srv-zz").directory == "/srv/zz"

def test_a_given_directory_that_does_not_encode_is_ignored(setup):
    rehome("s", "-srv-zz", new_file_path="-srv-zz/s.jsonl", directory="/srv/a")
    assert Project.objects.get(id="-srv-zz").directory is None

def test_old_project_without_directory_does_not_fail(setup_a_without_directory):
    Session.objects.filter(id="s").update(plan_paths=[plan_entry("docs/p.md")])
    assert rehome("s", "b", new_file_path="b/s.jsonl") is not None
    assert row("s").plan_paths[0]["path"] == "docs/p.md"      # does not resolve: left as it is

def test_a_second_call_changes_nothing(setup):
    rehome("s", "b", new_file_path="b/s.jsonl")
    assert rehome("s", "b", new_file_path="b/s.jsonl") is None
    assert TimelineEvent.objects.filter(kind=TimelineKind.SESSION_PROJECT_CHANGED).count() == 1

def test_move_back_returns_the_whole_history(setup):
    rehome("s", "b", new_file_path="b/s.jsonl"); rehome("s", "a", new_file_path="a/s.jsonl")
    assert not TimelineEvent.objects.filter(session_id="s").exclude(project_id="a").exists()

def test_a_tree_of_300_subagents_uses_a_bounded_number_of_queries(setup_300, django_assert_max_num_queries):
    with django_assert_max_num_queries(40):
        rehome("s", "b", new_file_path="b/s.jsonl")

def test_the_outcome_is_pending_only_after_the_commit(setup):
    with pytest.raises(RuntimeError), transaction.atomic():
        rehome("s", "b", new_file_path="b/s.jsonl")
        raise RuntimeError                                     # rolled back
    assert not has_pending_rehome() and row("s").project_id == "a"
    rehome("s", "b", new_file_path="b/s.jsonl")
    assert [o.session_id for o in take_pending_rehomes()] == ["s"] and not has_pending_rehome()
```

`plan_entry(path)` builds one `plan_paths` entry with the keys the model documents (`path`, `exists`, `created_at`, `updated_at`, `source`).

- [ ] **Step 2: Run, expect FAIL** (module missing).
- [ ] **Step 3: Implement** `session_rehome.py` to the contract above, and the queue reset in `fresh_process_state`.
- [ ] **Step 4: Run** `cd <checkout> && uv run pytest tests/test_session_rehome.py -v` — expect PASS.
- [ ] **Step 5: Commit** (`feat(sessions): add the re-home core`)

---

### Task 7: Live agent reaction (§5.9)

**Files:**
- Modify: `src/twicc/agent/base_agent.py`, `src/twicc/agent/base_manager.py`, `src/twicc/agent/registry.py`
- Test: `tests/test_agent_rehome.py` (create; agent factory as `_make_agent` of `tests/test_agent_hidden_broadcast_gate.py`, manager as in `tests/test_timeline_process_hooks.py`)

**Interfaces:**
- Produces:
  - `BaseAgent.set_project(self, project_id: str, cwd: str | None) -> None` — sets `project_id`; sets `cwd` only when `cwd` is not `None`.
  - `BaseAgentManager.kill_agent(self, session_id, reason="manual", *, only_if_state: AgentState | None = None) -> bool` — new keyword. When given, the method returns `False` without stopping anything, and without cancelling auto-resume, if the agent's state under the manager lock is not `only_if_state`.
  - `BaseAgentManager.update_rehomed_agent(self, session_id: str, project_id: str, cwd: str | None) -> Literal["updated", "idle"] | None` (sync):
    - `None` when the manager holds no live agent for the session.
    - A non-hybrid agent (`getattr(agent, "is_hybrid", False)` is false) in `AgentState.USER_TURN`: nothing is changed, return `"idle"`.
    - Every other case: `agent.set_project(project_id, cwd)`, return `"updated"`.
  - `async BaseAgentManager.stop_rehomed_agent(self, session_id: str, project_id: str, cwd: str | None) -> Literal["stopped", "updated"] | None`: `with system_marker(): stopped = await self.kill_agent(session_id, reason="manual", only_if_state=AgentState.USER_TURN)`. When `stopped`, return `"stopped"`. When a turn started meanwhile (no stop), `agent.set_project(project_id, cwd)` and return `"updated"`. `None` when no live agent.
  - `AgentManagerRegistry.update_rehomed_agent(...)` and `async AgentManagerRegistry.stop_rehomed_agent(...)` — same returns, through `find_manager_for_session`.
  - `AgentManagerRegistry.set_project_directory(self, project_id: str, directory: str) -> None` and its manager twin: every live agent whose `project_id` equals `project_id` gets `cwd = directory`.
- `reason="manual"` is one of `DELIBERATE_STOP_REASONS`: no cron restart, no auto-resume. `system_marker()` (`twicc/request_origin.py`) makes the stop origin "system", not "UI".

- [ ] **Step 1: Write the failing tests**

```python
def test_a_hybrid_agent_waiting_for_the_user_is_updated(...):
    assert manager.update_rehomed_agent("s", "b", "/srv/b") == "updated"
    assert (agent.project_id, agent.cwd) == ("b", "/srv/b")

def test_a_plain_agent_waiting_for_the_user_is_left_for_the_stop(...):
    assert manager.update_rehomed_agent("s", "b", "/srv/b") == "idle"
    assert (agent.project_id, agent.cwd) == ("a", "/srv/a")

def test_a_plain_agent_in_a_turn_is_updated(...):             # ASSISTANT_TURN
    assert manager.update_rehomed_agent("s", "b", "/srv/b") == "updated"

def test_a_starting_agent_is_updated(...):                    # STARTING
    assert manager.update_rehomed_agent("s", "b", "/srv/b") == "updated"

def test_no_agent_gives_none(...):
    assert manager.update_rehomed_agent("zz", "b", "/srv/b") is None

async def test_the_stop_is_a_manual_stop_with_the_system_origin(...):
    assert await manager.stop_rehomed_agent("s", "b", "/srv/b") == "stopped"
    assert agent.kill_reason == "manual" and agent.project_id == "a"
    assert captured_origin == SYSTEM_ORIGIN       # the origin `capture_origin()` returned during the kill

async def test_a_turn_that_starts_before_the_stop_turns_it_into_an_update(...):
    # the agent is in ASSISTANT_TURN when stop_rehomed_agent runs
    assert await manager.stop_rehomed_agent("s", "b", "/srv/b") == "updated" and agent.project_id == "b"
    assert agent.kill_reason is None and auto_resume_cancel.call_count == 0

def test_set_project_with_no_directory_keeps_the_cwd(...):
    agent.set_project("b", None); assert agent.cwd == "/srv/a"

def test_a_project_that_gets_its_directory_updates_its_live_agents(...):
    manager.set_project_directory("b", "/srv/b")
    assert agent_of_b.cwd == "/srv/b" and agent_of_a.cwd == "/srv/a"
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** next to `set_session_hidden` / `set_hidden`.
- [ ] **Step 4: Run** `cd <checkout> && uv run pytest tests/test_agent_rehome.py tests/test_agent_hidden_broadcast_gate.py tests/test_cron_stop_reasons.py -v` — expect PASS.
- [ ] **Step 5: Commit** (`feat(agent): let a live agent follow a re-homed session`)

---

### Task 8: Effects after the commit

**Files:**
- Modify: `src/twicc/core/services/session_rehome.py`
- Modify: `src/twicc/providers/db_writer.py` (`_drain_one`)
- Modify: `src/twicc/providers/sessions_watcher.py` (`_process_parsed_session_change`; the block that refreshes a project with no directory)
- Modify: `tests/conftest.py` (`fresh_process_state`: reset the runner state of the effects at setup and teardown)
- Test: `tests/test_session_rehome_effects.py` (create)

**Interfaces:**
- Consumes: `take_pending_rehomes`, `has_pending_rehome` (Task 6); `update_rehomed_agent`, `stop_rehomed_agent`, `set_project_directory` of the registry (Task 7); `broadcast_session_row` (`core/services/session_update.py`); `note_subagent_changed(session_id)` (`providers/subagents_signal.py`; it takes the id of a **subagent** row); `_broadcast_project_updated`, `_broadcast_live_process_state` (`core/services/session_visibility.py`); `broadcast_artifact_bookmark_updated` (`core/services/artifact_bookmark_mutation.py`); `areindex_session` (`search.py`); `auto_add_project_to_workspaces`, `ensure_worktree_link`, `ensure_project_color`.
- Produces:
  - `async def run_pending_rehome_effects() -> None` — runs the effects of every pending outcome.
  - `def start_pending_rehome_effects() -> None` — when an outcome is pending and no runner is alive, starts `run_pending_rehome_effects()` as a **detached** task with the repository's helper, `thread_lane_task("rehome-effects", <coroutine>, fresh=True)` (`twicc/thread_lanes.py`; the helper gives the task its own lane, and `fresh=True` drops the caller's context), and returns at once. It never awaits. A runner is alive while its task is not done (`not task.done()`; no reference cleared by a done-callback). While a runner is alive, the function does nothing: there is one runner at a time, so the frames of two moves of one session keep their order.
  - `run_pending_rehome_effects` loops until the pending queue is empty, and returns with no `await` after its last empty check, so an outcome queued while it runs is not lost.
  - `async def wait_rehome_effects() -> None` — awaits the runner when one is alive. For tests only.
  - The runner reference is process-global state: `fresh_process_state` resets it. A test that re-homes through a call site awaits `wait_rehome_effects()` before it ends.
  - New WS frame `{"type": "session_rehomed", "session_id": …, "old_project_id": …, "new_project_id": …}`.
- Why detached: a stop of a Claude Code agent ends in the watcher (`_transition_to_dead` → title path → `process_path` → `wait_drained`). Awaited from the watcher's own consumer turn, it would never return. No call site may await the effects.
- Behaviour of `run_pending_rehome_effects`, per outcome, each step in its own `try/except` that logs and continues:
  1. Live agent, first phase: `result = registry.update_rehomed_agent(session_id, new_project_id, <directory of B or None>)`.
  2. `broadcast_session_row(root)`; `note_subagent_changed(sid)` for each id of `outcome.subagent_ids`; `_broadcast_project_updated` for A and B; `broadcast_artifact_bookmark_updated` for each bookmark of the root.
  3. Unless `outcome.hidden`: the `session_rehomed` frame. It is sent after the session row frame.
  4. When `result == "updated"`: `_broadcast_live_process_state(root)`.
  5. When B has a directory: `auto_add_project_to_workspaces`, `ensure_worktree_link`, `ensure_project_color` for B.
  6. When `result == "idle"`: `final = await registry.stop_rehomed_agent(session_id, new_project_id, <directory of B or None>)`; when `final == "updated"`, `_broadcast_live_process_state(root)`. After the frames, because a stop can wait for the process; before the re-index, so the idle agent is not left in A longer than needed.
  7. `await areindex_session(root)`.
- Call sites of `start_pending_rehome_effects()`, each guarded by `if has_pending_rehome():` so the normal path costs one truth test:
  - `_process_parsed_session_change`: after `run_under_db_write_lock(...)` returns.
  - `_drain_one`: after `await _background_turn(ingest)` returns, and after **each** of its two `await _advance_pending_compute()` calls.
- `sessions_watcher.py`, in the block that runs when a project just got its directory (`if project_created or project_had_no_directory:` then `refresh_project`): after the auto-add, call `get_agent_manager_registry().set_project_directory(project.id, project.directory)`. This is how a live agent updated in place gets B's directory "as soon as B has one" (§5.9).

- [ ] **Step 1: Write the failing tests** (patch the broadcast helpers with `AsyncMock`, as `tests/test_timeline_flag_hooks.py` does; patch `auto_add_project_to_workspaces`, `ensure_worktree_link` and `ensure_project_color` too, they send frames of their own; `sent` collects the frames; `calls` records the order of the patched helpers):

```python
async def test_a_visible_session_sends_the_row_then_the_move_frame(...):
    assert [f["type"] for f in sent] == ["session_updated", "project_updated", "project_updated", "session_rehomed"]
    assert sent[-1] == {"type": "session_rehomed", "session_id": "s", "old_project_id": "a", "new_project_id": "b"}

async def test_each_subagent_row_is_announced(...):
    assert noted == ["sub", "sub2"]

async def test_a_hidden_session_sends_no_move_frame_and_no_row(...):
    assert not any(f["type"] in {"session_rehomed", "session_updated"} for f in sent)

async def test_an_idle_agent_is_stopped_after_the_frames_and_before_the_reindex(...):
    # update_rehomed_agent returns "idle", stop_rehomed_agent returns "stopped"
    assert calls[0] == "update_rehomed_agent"
    assert calls.index("session_rehomed") < calls.index("stop_rehomed_agent") < calls.index("reindex")
    assert "process_state" not in calls

async def test_two_starts_run_one_runner_and_keep_the_order_of_the_frames(...):
    # outcome 1 (a -> b) pending; start; while the runner waits in its stop, outcome 2 (b -> a) is queued; start again
    await wait_rehome_effects()
    assert [f["new_project_id"] for f in sent if f["type"] == "session_rehomed"] == ["b", "a"]

async def test_a_stop_that_became_an_update_sends_the_process_state(...):
    # stop_rehomed_agent returns "updated"
    process_state.assert_awaited_once_with("s")

async def test_an_updated_agent_has_its_state_sent_again_and_is_not_stopped(...):
    process_state.assert_awaited_once_with("s"); stop.assert_not_awaited()

async def test_a_failing_step_does_not_block_the_next_ones(...):
    # broadcast_session_row raises
    assert any(f["type"] == "session_rehomed" for f in sent); reindex.assert_awaited_once_with("s")

async def test_nothing_runs_when_nothing_is_pending(...):
    start_pending_rehome_effects(); await wait_rehome_effects()
    assert sent == [] and not reindex.await_count

async def test_start_does_not_wait_for_a_slow_stop(...):
    # stop_rehomed_agent waits on an asyncio.Event that the test sets later
    start_pending_rehome_effects()                  # returns at once
    assert any(f["type"] == "session_rehomed" for f in await frames_within(1.0))
    release.set(); await wait_rehome_effects()

async def test_the_writer_starts_the_effects_after_a_payload_turn(...):
    # a pending outcome and one payload in the thread queue
    await db_writer._drain_one(); await wait_rehome_effects()
    assert any(f["type"] == "session_rehomed" for f in sent)

async def test_a_project_that_gets_its_directory_reaches_the_registry(...):
    # a watcher event gives its directory to a project that had none
    set_project_directory.assert_called_once_with("b", "/srv/b")
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** the three functions, the call sites and the `set_project_directory` call.
- [ ] **Step 4: Run** `cd <checkout> && uv run pytest tests/test_session_rehome_effects.py tests/test_watcher_one_hop_slice.py tests/test_prepared_slice_queries.py tests/test_slice_session_row_reads.py tests/test_live_slice_fixed_cost.py -v` — expect PASS.
- [ ] **Step 5: Commit** (`feat(sessions): run the client and agent effects of a re-home`)

---

### Task 9: Session cwd folding and `relocated` (§5.5)

**Files:**
- Modify: `src/twicc/core/models.py` (`Session.stated_cwd = models.CharField(max_length=500, null=True, blank=True)`)
- Create: `src/twicc/core/migrations/0192_session_stated_cwd.py`
- Modify: `src/twicc/providers/compute_base.py` (both cwd loops: full compute near "Extract runtime environment fields", live slice near "keep last non-null value"; the two places that write `cwd`; `_apply_session_complete_final` step 9)
- Modify: `src/twicc/providers/db_writer.py` (the auto-add / worktree-link / color block of Task 2)
- Modify: `src/twicc/providers/claude_code/compute.py`
- Modify: `src/twicc/core/services/session_rehome.py` (replace the `getattr(root, "stated_cwd", None)` of Task 6 by the field)
- Test: `tests/test_claude_relocated_cwd.py` (create; use `drain_live_sync` from `tests/live_sync_helpers.py`)

**Interfaces:**
- Produces, in `compute_base.py`:

```python
class CwdState(NamedTuple):
    first: str | None
    last: str | None
    stated: str | None   # last cwd stated by a provider settings line

class BaseSessionCompute:
    def fold_cwd(self, state: CwdState, parsed_json: dict, runtime: dict, session_id: str) -> CwdState
```

  - Base `fold_cwd`: today's behaviour (`runtime.get("cwd")` sets `first` when unset, and `last`).
  - Both loops start from `CwdState(None, None, <session.stated_cwd for the live slice, None for the full compute>)` and replace their `first_cwd` / `last_cwd` handling with `fold_cwd`.
  - `Session.stated_cwd` is saved when it changed: live slice through `session_update_fields`, full compute through `session_fields`.
  - When `stated` changed and the session is a root: `ensure_project_directory(session.project_id, state.stated)` in the live slice. In the full compute, the message carries a new key `stated_cwd`; `_apply_session_complete_final` calls `ensure_project_directory(project_id, stated_cwd)` in its step 9; the `db_writer.py` block uses `stated_cwd` as the directory when `project_directory` does not encode to the project and `stated_cwd` does.
- Claude Code `fold_cwd`: for a line of type `relocated` with a string `relocatedCwd` that differs from `state.stated`, return `CwdState(state.first or value, value, value)`; for a `relocated` line with the same value, return `state` unchanged; otherwise the base behaviour.

- [ ] **Step 1: Write the failing tests** (JSONL lines written to a file under `provider_home`, row created with `Session.objects.create`):

```python
def test_relocated_sets_the_session_cwd(...):           # lines: user cwd=/srv/a ; relocated /srv/b
    assert session.cwd == "/srv/b" and session.stated_cwd == "/srv/b"

def test_a_repeated_relocated_line_does_not_bring_the_cwd_back(...):
    # slice 1: relocated /srv/b ; slice 2: user cwd=/srv/b/wt ; relocated /srv/b (repeat)
    assert session.cwd == "/srv/b/wt"

def test_a_second_move_counts(...):                      # relocated /srv/b … relocated /srv/c
    assert session.cwd == "/srv/c"

def test_a_full_compute_gives_the_same_cwd_as_the_live_slices(...):
    # same file as the repeat test, computed in full
    assert session.cwd == "/srv/b/wt" and session.stated_cwd == "/srv/b"

def test_relocated_sets_the_directory_of_the_project_it_encodes_to(...):
    # session in project "-srv-b" with no directory, first line cwd=/srv/a, then relocated /srv/b
    assert Project.objects.get(id="-srv-b").directory == "/srv/b"

def test_a_full_compute_never_writes_the_first_cwd_into_the_new_project(...):     # scenario 8
    # same session, project "-srv-b" already at /srv/b, full compute
    assert Project.objects.get(id="-srv-b").directory == "/srv/b"

def test_the_rehome_core_takes_the_directory_from_the_stated_cwd_of_the_row(...):
    # row with stated_cwd="/srv/zz", project "a"; rehome_session_sync("s", "-srv-zz", new_file_path="-srv-zz/s.jsonl")
    assert Project.objects.get(id="-srv-zz").directory == "/srv/zz"
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.** Keep `extract_runtime_fields` unchanged for Claude Code; the `relocated` rule lives in `fold_cwd`.
- [ ] **Step 4: Run** `cd <checkout> && uv run pytest tests/test_claude_relocated_cwd.py tests/test_session_rehome.py tests/test_live_sync_slices.py tests/test_watcher_one_hop_slice.py tests/test_prepared_slice_queries.py tests/test_slice_session_row_reads.py tests/test_live_slice_fixed_cost.py -v` — expect PASS. If one of the four "no extra I/O" modules fails because of the new column, fix the code, not the test.
- [ ] **Step 5: Commit** (`feat(claude): read the cwd stated by a relocated line`)

---

### Task 10: Codex thread cwd (§5.2)

**Files:**
- Modify: `src/twicc/providers/codex/compute.py` (`extract_runtime_fields`; new `fold_cwd`)
- Test: `tests/test_codex_thread_cwd.py` (create)

**Interfaces:**
- Consumes: `CwdState`, `fold_cwd` (Task 9); the fork fields the module already keeps: the `_fork_fields` cache, filled from the lines or, after a restart, by `_live_fork_fields(session_id)`. The fork flag is read from that cache; it adds no read per slice once cached.
- Produces:
  - `extract_runtime_fields` adds, next to `cwd`: `cwd_source: "session_meta" | "turn_context"`, and for a `session_meta` line `meta_id = payload.get("id")`. For an `event_msg` whose `payload.type == "thread_settings_applied"`: `settings_cwd = payload.thread_settings.cwd`, `settings_thread_id = payload.get("thread_id")`.
  - Codex `fold_cwd`, with `fork` = the session has a `forked_from_id`:
    - `settings_cwd` present: ignored when `fork` and `settings_thread_id != session_id`; else `CwdState(state.first or value, value, value)`.
    - `cwd` from `session_meta`: when `fork` and `meta_id != session_id`, ignored (the parent's copy); else base behaviour.
    - `cwd` from `turn_context`: when `fork` and `state.stated is None`, ignored; else base behaviour.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_resume_with_another_cwd_and_no_turn_changes_the_cwd(...):
    # session_meta cwd=/srv/a ; turn_context /srv/a ; thread_settings_applied cwd=/srv/b
    assert session.cwd == "/srv/b"

def test_a_turn_cwd_still_counts_for_a_plain_thread(...):
    assert session.cwd == "/srv/b"     # turn_context /srv/b after /srv/a

def test_a_fork_ignores_the_lines_copied_from_its_parent(...):
    # fork: session_meta (own id) cwd=/srv/fork ; session_meta (parent id) cwd=/srv/parent ;
    # turn_context /srv/parent ; thread_settings_applied (parent id) /srv/parent
    assert session.cwd == "/srv/fork"

def test_the_parent_session_meta_is_ignored_when_it_comes_in_a_later_slice(...):
    # slice 1: the fork's own session_meta alone ; slice 2: the parent's session_meta
    assert session.cwd == "/srv/fork"

def test_a_fork_counts_its_own_lines_after_its_settings_line(...):
    # … then thread_settings_applied (fork id) /srv/fork2 ; turn_context /srv/fork3
    assert session.cwd == "/srv/fork3"

def test_the_fork_rule_holds_across_live_slices(...):
    # slice 1 ends with the fork's own thread_settings_applied (/srv/fork2); slice 2 has turn_context /srv/fork3
    assert session.cwd == "/srv/fork3" and session.stated_cwd == "/srv/fork2"
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cd <checkout> && uv run pytest tests/test_codex_thread_cwd.py tests/test_codex_compressed_watcher.py tests/test_codex_compressed_initial_sync.py tests/test_codex_agent_runs_live.py tests/test_codex_agent_runs_batch.py -v` — expect PASS.
- [ ] **Step 5: Commit** (`feat(codex): follow the thread cwd of settings lines and ignore fork copies`)

---

### Task 11: Row authority and Codex detection (D3)

**Files:**
- Modify: `src/twicc/providers/sessions_watcher.py` (`_locked_slice`, `sync_and_broadcast`)
- Modify: `src/twicc/providers/compute_base.py` (live slice where `session.cwd` is written; `_apply_session_complete_final`)
- Modify: `src/twicc/providers/codex/compute.py`
- Modify: `tests/codex_agent_run_fixtures.py` (`PROJECT_ID`), `tests/fixtures/live_slice_fixed_cost.json` (regenerated), `tests/test_watcher_one_hop_slice.py` (one test replaced)
- Test: `tests/test_codex_rehome_detection.py` (create)

**Interfaces:**
- Consumes: `rehome_session_sync` (Task 6), Codex `fold_cwd` (Task 10).
- Produces:
  - `_locked_slice`: when the row exists, it registers `session.project_id`, not the `project_id` argument.
  - `sync_and_broadcast`: after the post-slice refresh of the row, `parsed.project_id = session.project_id`. Every later use (metadata refresh, `session_items_added`, agent links, `agent_interaction`, `workflow_link_created`, run outcome) then carries the row's project. The delete branch uses the project of the row it reads.
  - `BaseSessionCompute.detect_project_change(self, session, cwd: str | None) -> str | None` — base returns `None`. Codex: for a row of type `session` with a cwd, when `path_to_project_id(cwd) != session.project_id`, it calls `rehome_session_sync(session.id, path_to_project_id(cwd), directory=cwd)` and returns the new project id.
  - Live slice: called once per slice that observed a cwd, with the last cwd, whether or not it differs from `session.cwd` (an old change is found at its next observation). On a non-`None` result, `session.project_id` is set in memory at once, and `session.plan_paths` is read again from the row (the re-home rewrote it): every later read or write of the slice, timeline writes and a plan-doc save included, uses the new values.
  - `_apply_session_complete_final`: called after the session fields are written (the re-home rewrites `plan_paths`, so it must come after the compute's own value), with the row and the computed `cwd`, inside its transaction.
- Existing tests that this task changes, and why:
  - `tests/test_watcher_one_hop_slice.py::test_a_known_session_whose_project_row_is_missing_announces_it_before_its_slice` asserts that a known row with a foreign `parsed.project_id` creates and announces that project. Row authority removes this behaviour. Replace it with `test_a_known_session_ignores_the_project_of_its_path`: same setup; assert that no project `-tmp-one-hop-other` exists and that the slice takes the hops of a normal known session.
  - Codex fixtures whose project id does not encode their thread cwd are now re-homed by D3. `tests/codex_agent_run_fixtures.py`: set `PROJECT_ID = "-tmp-codex-agent-runs"` (its cwd is `/tmp/codex-agent-runs`). Then regenerate the golden file: `cd <checkout> && TWICC_UPDATE_FIXTURES=1 uv run pytest tests/test_live_slice_fixed_cost.py`. Check with `git diff tests/fixtures/live_slice_fixed_cost.json` that only project ids changed.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_turn_in_another_cwd_rehomes_the_session(...):                 # scenario 6
    assert session.project_id == "-srv-b"
    assert Project.objects.get(id="-srv-b").directory == "/srv/b"

def test_a_resume_without_turn_rehomes_the_session(...):                 # scenario 5
    assert session.project_id == "-srv-b"

def test_a_fork_stays_in_the_project_of_its_own_cwd(...):                # scenario 7
    assert fork.project_id == "-srv-fork" and parent.project_id == "-srv-parent"

def test_an_old_cwd_change_is_picked_up_at_the_next_observation(...):    # scenario 16
    # row: project "-srv-a", cwd already "/srv/b"; a new turn_context /srv/b arrives
    assert session.project_id == "-srv-b"

def test_a_full_compute_rehomes_too_and_keeps_the_directory_of_b(...):   # scenario 8
    assert session.project_id == "-srv-b" and Project.objects.get(id="-srv-b").directory == "/srv/b"

def test_a_codex_subagent_row_is_never_rehomed(...):
    # subagent row in project "-srv-a" whose turn_context says /srv/b
    assert subagent.project_id == "-srv-a"

def test_frames_of_a_rehomed_codex_session_carry_the_row_project(...):
    # after the re-home, a new line arrives
    assert items_frame["project_id"] == "-srv-b"

def test_a_thread_cwd_inside_the_same_project_changes_nothing(...):
    assert not TimelineEvent.objects.filter(kind=TimelineKind.SESSION_PROJECT_CHANGED).exists()

def test_a_rehome_from_a_full_compute_runs_its_effects_without_another_event(...):
    # the writer applies the compute result; then `await wait_rehome_effects()`
    assert any(f["type"] == "session_rehomed" for f in sent)

def test_a_plan_doc_event_in_the_slice_that_rehomes_keeps_the_rewritten_paths(...):
    # row: plan_paths [{"path": "docs/p.md", …}] under A (/srv/a); the slice has a turn_context /srv/b and a plan-doc event
    assert all(not entry["path"].startswith("docs/") or resolves_under("/srv/b", entry) for entry in session.plan_paths)
    assert any(entry["path"] == "/srv/a/docs/p.md" for entry in session.plan_paths)
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement**, then apply the two test changes above.
- [ ] **Step 4: Run the whole suite**: `cd <checkout> && uv run pytest`. For any other Codex test that fails because its fixture row has a project id that does not encode its thread cwd, align the fixture (project id = `path_to_project_id(<cwd>)`); change nothing else in it. Expect PASS.
- [ ] **Step 5: Commit** (`feat(codex): re-home a session whose thread cwd changed project`)

---

### Task 12: Claude Code live detection (D1)

**Files:**
- Modify: `src/twicc/providers/sessions_watcher.py` (delete branch hook; new-row project hook)
- Modify: `src/twicc/providers/claude_code/sessions_watcher.py`
- Test: `tests/test_claude_rehome_watcher.py` (create; follow the end-to-end pattern of `tests/test_watcher_source_identity.py`)

**Interfaces:**
- Consumes: `rehome_session_sync`, `update_subagent_path_sync` (Task 6); `run_compute_sync`; `claude_projects_dir()`.
- Produces:
  - Base hooks: `_ignores_delete(self, session, parsed) -> bool` (base `False`), called in the delete branch right after the row is read and only when a row was found: when true, return `SessionChangeResult('drained')` without marking stale. `_new_row_project_id(self, parsed, parent_session) -> str` (base `parsed.project_id`), used where a new row's project is registered.
  - Claude Code overrides:
    - `_ignores_delete`: `session.file_path != parsed.file_path`.
    - `_new_row_project_id`: the parent row's project for a subagent.
    - `_existing_session`: after the base read, it classifies the event in memory and stores the result for this path, replacing any earlier one (a normal event removes the entry):
      - Root whose row has another project (`parsed.project_id != session.project_id`): one check of the recorded path (`claude_projects_dir() / session.file_path`). Absent → **move**; present → **copy**.
      - Subagent whose recorded path is in another folder than `parsed.project_id`: recorded path absent **and** root transcript present next to the sidecar (`<projects dir>/<parsed.project_id>/<root id>.jsonl`) → **path update**. Any other case: no entry, the event is processed as today.
      - A move or a path update discards `path` from `_replaced_paths`.
      - No `stat` when the row's project (root) or folder (subagent) equals `parsed.project_id`.
    - `sync_and_broadcast`, before `super()`, and only for a change that is not a delete: it takes the entry of the path. **copy** → return `SessionChangeResult('drained')`. **move** → `await run_compute_sync(rehome_session_sync, parsed.session_id, parsed.project_id, new_file_path=parsed.file_path)`. **path update** → `await run_compute_sync(update_subagent_path_sync, parsed.session_id, parsed.file_path)`. Then `super()`.

- [ ] **Step 1: Write the failing tests** (each creates files under `watcher.projects_dir`, ingests them, then renames):

```python
async def test_a_moved_transcript_rehomes_the_session(...):                    # scenario 1
    assert session.project_id == "b" and session.file_path == "b/s.jsonl" and not session.stale

async def test_delete_then_create_gives_the_same_end_state(...):               # Review Focus 1
async def test_create_then_delete_gives_the_same_end_state(...):
async def test_a_delete_coalesced_with_a_modify_gives_the_same_end_state(...):
    # each of the three ends with the three assertions of the first test

async def test_lines_appended_after_the_move_are_ingested_once(...):
    assert session.last_line == lines_before + lines_after

async def test_a_move_back_is_followed_without_a_restart(...):                 # scenario 4
    assert session.project_id == "a" and session.file_path == "a/s.jsonl" and not session.stale

async def test_a_copy_changes_nothing(...):                                    # scenario 9
    assert session.project_id == "a" and session.file_path == "a/s.jsonl"
    assert session.last_line == lines_before

async def test_a_line_cwd_in_another_project_never_rehomes(...):               # §5.2
    # the transcript stays in a/; its new lines have cwd=/srv/b
    assert session.project_id == "a"

async def test_the_sidecar_moved_with_the_transcript_moves_the_subagent_rows(...):
    assert sub.project_id == "b" and sub.file_path == "b/s/subagents/agent-sub.jsonl"

async def test_a_subagent_file_that_arrives_later_updates_its_path(...):
    assert sub.file_path == "b/s/subagents/agent-sub.jsonl"

async def test_a_subagent_event_alone_never_rehomes(...):
    # the sidecar moved to b/, the root transcript is still in a/
    assert root.project_id == "a" and sub.file_path == "a/s/subagents/agent-sub.jsonl"

async def test_a_new_subagent_row_takes_the_project_of_its_root_row(...):
    assert new_sub.project_id == root.project_id

async def test_a_deleted_transcript_with_no_other_file_is_still_stale(...):
    assert session.stale and session.project_id == "a"

async def test_the_effects_run_after_the_event(...):
    await wait_rehome_effects()
    assert any(f["type"] == "session_rehomed" for f in sent)

async def test_the_watcher_keeps_draining_while_an_idle_agent_is_stopped(...):          # scenario 11
    # an idle non-hybrid agent is registered for "s"; its stop awaits `watcher.process_path(<another file>)`,
    # as the real title path does. The transcript of "s" is moved; then a line is appended to it.
    await wait_rehome_effects()
    assert session.last_line == lines_before + 1 and stop.await_count == 1

async def test_a_delete_event_does_not_use_an_entry_left_by_an_earlier_event(...):
    # the recorded path a/s.jsonl is absent; b/s.jsonl is shorter than the ingested offset, so its event
    # fails on the size check and leaves a MOVE entry; then b/s.jsonl is deleted
    assert session.project_id == "a" and session.file_path == "a/s.jsonl"
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cd <checkout> && uv run pytest tests/test_claude_rehome_watcher.py tests/test_watcher_source_identity.py tests/test_watcher_catch_up.py tests/test_nested_subagents_watcher.py tests/test_stale_session_metadata.py tests/test_watcher_content_prefetch.py tests/test_watcher_post_slice_reads.py tests/test_title_check_triggers.py tests/test_watcher_one_hop_slice.py tests/test_prepared_slice_queries.py tests/test_slice_session_row_reads.py tests/test_live_slice_fixed_cost.py -v` — expect PASS.
- [ ] **Step 5: Commit** (`feat(claude): re-home a session whose transcript moved`)

---

### Task 13: Claude Code boot detection (D2)

**Files:**
- Modify: `src/twicc/providers/db_writer.py` (two payloads, two apply functions, two branches in `_process_thread_message`)
- Modify: `src/twicc/providers/claude_code/initial_sync.py` (`sync_all`, `sync_project`, `_sync_session_subagents`)
- Test: `tests/test_claude_rehome_boot_sync.py` (create)

**Interfaces:**
- Consumes: `rehome_session_sync`, `update_subagent_path_sync` (Task 6).
- Produces:
  - `RehomeSessionPayload(provider, session_id: str, new_project_id: str, new_file_path: str)` and `UpdateSubagentPathPayload(provider, session_id: str, file_path: str)` in `db_writer.py`; `_apply_rehome_session_payload(msg)` and `_apply_update_subagent_path_payload(msg)` are sync and call the Task 6 functions; their branches in `_process_thread_message` run them with `run_compute_sync`, as the other payloads do.
  - In `initial_sync.py`:

```python
class MovedSession(NamedTuple):
    session_id: str
    old_project_id: str
    new_project_id: str
    new_file_path: str

class FolderMoves(NamedTuple):
    moved: tuple[MovedSession, ...]          # to re-home
    moved_in: dict[str, frozenset[str]]      # folder -> session ids that arrive in it
    moved_out: dict[str, frozenset[str]]     # folder -> session ids that left it
    foreign: dict[str, frozenset[str]]       # folder -> ids on disk there whose row is elsewhere and that are not moved

def find_moved_sessions(inventory: dict[str, dict[str, Path]]) -> FolderMoves
```

    `inventory` maps a project folder to its `scan_sessions` result. A session is moved when its row's project is not the folder that holds the file, the recorded path no longer exists, and exactly one folder holds the id. One query: Claude Code root rows as `(id, file_path, project_id)`.
  - `sync_project(project_id, sync_queue, on_session_progress=None, stop_event=None, *, session_files=None, moved_in=frozenset(), moved_out=frozenset(), foreign=frozenset())`:
    - `session_files` replaces its own `scan_sessions` call.
    - A file whose id is in `foreign` is skipped: no payload (a copy, or one of several candidates — §5.3, limitation 5).
    - Rows whose id is in `moved_in` are loaded by id and handled as existing sessions of this folder. The writer has not applied the re-home yet when the producer reads them, so the producer sets `session.project_id = project_id` in memory, and uses `Project(id=project_id)` when the project row does not exist yet.
    - Ids in `moved_out` are never marked stale.
  - `sync_all`: builds the inventory once, calls `find_moved_sessions`, puts one `RehomeSessionPayload` per moved session **before** any per-project payload, then passes `session_files`, `moved_in`, `moved_out`, `foreign` to each `sync_project`.
  - `_sync_session_subagents`: looks rows up by `parent_session` only (no project filter); a new row takes the project of the folder being synced; an existing row whose `file_path` is not the path on disk and whose recorded path no longer exists gets an `UpdateSubagentPathPayload` — except for the subagents of a `moved_in` session: the re-home payload already moves their paths, so no `stat` and no payload per subagent.

- [ ] **Step 1: Write the failing tests** (rows in the database, files on disk under `provider_home`, a `queue.Queue` as `sync_queue`; payloads are applied one by one, in order, with their sync `_apply_*_payload` functions, as `tests/test_content_ingestion.py` does):

```python
def test_a_transcript_moved_while_twicc_was_stopped_is_rehomed(...):          # scenario 2
    assert session.project_id == "b" and session.file_path == "b/s.jsonl" and not session.stale

def test_the_moved_transcript_is_not_read_again_from_the_start(...):
    assert stats["sessions_created"] == 0 and stats["items_added"] == lines_added_after_the_move

def test_the_rehome_payload_comes_before_the_payloads_of_the_folders(...):
    assert isinstance(payloads[0], RehomeSessionPayload)

def test_a_move_into_a_folder_twicc_does_not_know_with_a_new_subagent_file(...):   # Review Focus 2
    # no Project row for "b"; b/s/subagents/agent-new.jsonl exists
    assert session.project_id == "b" and Session.objects.get(id="new").project_id == "b"

def test_a_copy_is_not_a_move_and_is_not_ingested(...):       # recorded path still exists
    assert not any(isinstance(p, (RehomeSessionPayload, CreateSessionPayload)) for p in payloads)
    assert session.project_id == "a" and session.last_line == lines_before

def test_two_candidates_are_not_a_move(...):                  # limitation 5
    assert session.project_id == "a" and session.stale and session.last_line == lines_before

def test_subagents_are_found_whatever_project_their_row_has(...):
    # root row in "b", its subagent row still in "a", file under b/
    assert stats["sessions_created"] == 0 and Session.objects.filter(id="sub").count() == 1

def test_a_subagent_file_moved_later_updates_its_path(...):
    assert subagent.file_path == "b/s/subagents/agent-sub.jsonl"

def test_the_subagents_of_a_moved_session_get_no_payload_of_their_own(...):
    assert not any(isinstance(p, UpdateSubagentPathPayload) for p in payloads)

def test_the_provider_tree_is_scanned_once(monkeypatch, ...):
    assert scan_sessions_calls == len(folders)
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cd <checkout> && uv run pytest tests/test_claude_rehome_boot_sync.py tests/test_aggregate_inventory_gate.py tests/test_content_ingestion.py -v` — expect PASS.
- [ ] **Step 5: Commit** (`feat(claude): re-home at boot a session moved while TwiCC was stopped`)

---

### Task 14: Launch directory from the row (§5.8)

**Files:**
- Modify: `src/twicc/asgi.py` (`_handle_send_message_admitted`; new helper next to `get_session_provider`)
- Modify: `src/twicc/providers/claude_code/agent/manager.py` (`_apply_pending_settings`)
- Modify: `tests/test_composer_attachment_send.py`, `tests/test_claude_attachment_delivery.py` (their `Session.objects` stubs used by the pending-settings tests)
- Test: `tests/test_send_message_row_project.py` (create)

**Interfaces:**
- Produces:
  - `get_session_project_id(session_id: str) -> str | None` in `asgi.py` (sync, `values_list("project_id", flat=True).first()`).
  - `_handle_send_message_admitted`: `get_session_provider` stays as it is. After the lookup that sets `exists`, and after the early return of an ephemeral admission, when `exists` and `await sync_to_async(get_session_project_id)(session_id)` returns a value, that value replaces the client's `project_id`. Every later use in the handler (directory, attachments, `send_to_session`, compaction record) then follows the row.
  - `_apply_pending_settings`: the project id and directory passed to `_broadcast_agent_state` and `_restart_after_kill` come from the row, through a module-level helper `_session_launch_location(session_id) -> tuple[str, str | None] | None` in `manager.py` (`Session.objects.filter(id=…).values_list("project_id", "project__directory").first()`, called with `sync_to_async`). The agent's copies are the fallback when the row or its directory is missing.
- The pending-settings tests of the two modules above stub `Session.objects` with an object that has only `first`. They must patch `_session_launch_location` instead (return `None` to keep their current expectations).

- [ ] **Step 1: Write the failing tests** (`pytestmark = pytest.mark.django_db(transaction=True)`). The module has its own fake manager whose `send_to_session(session_id, project_id, cwd, *args, **kwargs)` records the three values in `manager.sent`, and its own `consumer` fixture: the one of `tests/test_send_message_hidden_settings.py`, **without** its patch of `get_project_directory`, and with `twicc.asgi.create_session_from_payload` patched by an `AsyncMock` named `created`.

```python
async def test_an_existing_session_is_sent_with_the_project_of_its_row(consumer, manager):   # scenario 12
    # database: project "a" (/srv/a), project "b" (/srv/b), session "s" in "b"; the client sends project_id="a"
    await _send(consumer, session_id="s", project_id="a", text="hi")
    assert manager.sent == [("s", "b", "/srv/b")]

async def test_a_new_session_keeps_the_project_of_the_client(consumer, created):
    await _send(consumer, session_id="new", project_id="a", text="hi")
    created.assert_awaited_once()
    assert "a" in (*created.await_args.args, *created.await_args.kwargs.values())

async def test_the_pending_settings_restart_uses_the_row(...):
    # agent.project_id == "a", agent.cwd == "/srv/a"; row "s" in "b" (/srv/b)
    restart.assert_awaited_once()
    assert restart.await_args.args[:3] == ("s", "b", "/srv/b")
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement**, and update the two stubs.
- [ ] **Step 4: Run the whole suite**: `cd <checkout> && uv run pytest` — expect PASS. Many modules call this handler; a module that fails because its `Session` double has no project needs the same kind of change as the two stubs.
- [ ] **Step 5: Commit** (`fix(agent): start an existing session in the directory of its project row`)

---

### Task 15: Frontend follows a re-homed session (§5.10)

**Files:**
- Modify: `frontend/src/composables/useWebSocket.js` (new `case 'session_rehomed'`, next to `case 'subagents_changed'`)
- Modify: `frontend/src/stores/data.js` (new action; the subagent URL in `refreshSessionRecord`)
- Modify: `frontend/src/utils/timeline/feed.js` (public `reload`), `frontend/src/utils/timeline/liveEvents.js` (new binder)
- Modify: `frontend/src/components/timeline/TimelinePanel.vue`
- Modify: `frontend/src/composables/reconcileSweep.js`
- Modify: `frontend/src/views/SessionView.vue` (the comment above `projectId`)
- Test: `frontend/src/composables/sessionRehomedDispatch.test.js` (create), `frontend/src/utils/timeline/feed.test.js`, `frontend/src/utils/timeline/liveEvents.test.js`, `frontend/src/stores/subagentRefresh.store.test.js`, `frontend/src/composables/reconcileSweep.test.js`

**Interfaces:**
- Consumes: the `session_rehomed` frame (Task 8).
- Produces:
  - Store action `applySessionRehomed({ session_id, new_project_id })`: sets `project_id` of `processStates[session_id]` when that entry exists.
  - `case 'session_rehomed'`: calls `store.applySessionRehomed(msg)`, then `window.dispatchEvent(new CustomEvent('twicc:session-rehomed', { detail: msg }))`.
  - `feed.reload()`: starts a new generation and loads the first page with the current scope and query, as `setScope` does.
  - `liveEvents.js`: new export `SESSION_REHOMED_EVENT = 'twicc:session-rehomed'` and a new function `bindSessionRehomed(target, feed) -> () => void` that calls `feed.reload()` on that event. `bindTimelineEvents` is **not** changed: its other callers pass objects that have no `reload`.
  - `TimelinePanel.vue`: binds `bindSessionRehomed(window, feed)` in `onMounted` and unbinds it in `onBeforeUnmount`, for its whole mounted life, active or not. A panel that missed the frame during an outage keeps its loaded rows until its scope changes or the page reloads; §5.10 asks the resynchronization of a disconnected client for rows only.
  - `refreshSessionRecord`: for a subagent row, the URL uses the project of its parent row when that row is in the store, else its own.
  - `reconcileSweep.js`: after a reconnect, the subagent rows of a root are refreshed after the read of that root has been merged, not in parallel with it, so the URL above is built with the root's current project.
  - `SessionView.vue`: the comment says that `session.project_id` can change when the session is re-homed, and that `projectId` follows it.

- [ ] **Step 1: Write the failing tests**

```js
// sessionRehomedDispatch.test.js — `wsCase` is the helper of subagentsChangedDispatch.test.js
test('session_rehomed patches the store and announces the move', () => {
    const code = wsCase('session_rehomed')
    const calls = []
    const events = []
    const store = { applySessionRehomed: (msg) => calls.push(msg) }
    const window = { dispatchEvent: (event) => events.push(event) }
    class CustomEvent { constructor(type, init) { this.type = type; this.detail = init.detail } }
    const run = new Function('store', 'window', 'CustomEvent', 'msg', `switch (msg.type) { ${code} }`)
    const msg = { type: 'session_rehomed', session_id: 's', old_project_id: 'a', new_project_id: 'b' }
    run(store, window, CustomEvent, msg)
    assert.deepEqual(calls, [msg])
    assert.equal(events[0].type, 'twicc:session-rehomed')
    assert.equal(events[0].detail, msg)
})

// feed.test.js — with the file's existing fixture for a feed and its recorded requests
test('reload loads the first page again with the same scope', async () => {
    // first load of scope ['a'] gives rows [1, 2]; the server then answers [3]
    await feed.reload()
    assert.equal(requests.length, 2)
    assert.deepEqual(requests[1].projectIds, ['a'])
    assert.equal(requests[1].beforeId, undefined)         // a first page, not a tail and not a next page
    assert.deepEqual(feed.rows().map((row) => row.id), [3])
})

// liveEvents.test.js
test('a re-homed session reloads the bound feed and unbinding stops it', () => {
    const target = new EventTarget()
    let reloads = 0
    const unbind = bindSessionRehomed(target, { reload: () => { reloads += 1 } })
    target.dispatchEvent(new Event(SESSION_REHOMED_EVENT))
    unbind()
    target.dispatchEvent(new Event(SESSION_REHOMED_EVENT))
    assert.equal(reloads, 1)
})

// subagentRefresh.store.test.js — its fixture already cuts `async refreshSessionRecord`
test('a subagent row is refreshed through the project of its parent', async () => {
    // sessions: parent { id: 'p', project_id: 'b' }, subagent { id: 'x', project_id: 'a', parent_session_id: 'p' }
    await store.refreshSessionRecord('x')
    assert.equal(requests[0].url, '/api/projects/b/sessions/p/subagent/x/')
})

// reconcileSweep.test.js — with the file's existing fixture
test('the subagent rows of a root are read after its own row', async () => {
    // `order` records 'root:start', 'root:merged', 'sub:start'
    assert.ok(order.indexOf('root:merged') < order.indexOf('sub:start'))
})
```

Use the accessor names the fixtures of `feed.test.js` really have in place of `requests[1].projectIds`, `beforeId` and `feed.rows()`.

- [ ] **Step 2: Run each file with `cd <checkout>/frontend && node --test <file>`, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cd <checkout>/frontend && npm test` — expect PASS.
- [ ] **Step 5: Commit** (`feat(frontend): follow a session that changed project`)

---

### Task 16: Code comments stay on the session

**Files:**
- Modify: `frontend/src/stores/codeComments.js`
- Modify: `frontend/src/stores/data.js` (`applySessionRehomed`, created in Task 15; new action `readSessionRowsById`)
- Modify: `frontend/src/main.js` (the `hydrateComments` call), `frontend/src/composables/useReconciliation.js`
- Test: `frontend/src/stores/codeComments.test.js`, `frontend/src/composables/sessionRehomedDispatch.test.js`

**Interfaces:**
- Consumes: `saveCodeComment`, `deleteCodeComment` (`frontend/src/utils/codeCommentsStorage.js`), `buildCommentKey`, `buildKeyArray`; `ROOT_ROWS_PER_READ` (`frontend/src/utils/rootRowsReread.js`); the route `POST /api/sessions/rows/` (body `{ ids }`, answer `{ sessions: [...] }`, at most `ROOT_ROWS_PER_READ` ids per request, hidden sessions left out).
- `codeComments.js` must stay importable by `node --test`: it does not import `apiFetch` (`utils/api.js` is not loadable under plain Node). The row reader is handed in.
- Produces, in `codeComments.js`:
  - Pure export `rekeyedComments(comments, sessionId, projectId) -> { comments, moved }`. `comments` is the store map (key → comment). Every comment of `sessionId` whose `projectId` differs gets the new `projectId` and its new key. `moved` lists `{ oldKey, comment }`, where `oldKey` is the old `buildKeyArray` value and `comment` the re-keyed comment. When nothing moves, it returns the same `comments` object and an empty `moved`.
  - Pure export `commentedSessionIds(comments) -> string[]`: the distinct session ids, sorted.
  - Store action `rekeySessionComments(sessionId, projectId)`: applies `rekeyedComments`; for each moved comment, `deleteCodeComment(oldKey)` then `saveCodeComment(comment)`; then `_rebuildCounts()`. No storage call when nothing moves.
  - Store action `async reconcileCommentProjects(readRows)`: `readRows(ids) -> Promise<Array<{ id, project_id }>>`. With no comment, it does nothing and does not call `readRows`. Else it calls `readRows(commentedSessionIds(this.comments))` and then `this.rekeySessionComments(row.id, row.project_id)` for each row returned. A rejected `readRows` is logged and ignored.
  - `hydrateComments({ readRows } = {})`: at its end, when `readRows` is given, it calls `reconcileCommentProjects(readRows)` without awaiting it.
- Produces, in `data.js`:
  - Action `async readSessionRowsById(ids)`: reads the rows through `POST /api/sessions/rows/`, in requests of `ROOT_ROWS_PER_READ` ids, and returns the rows it got. It merges nothing in the store. It throws on a response that is not OK; `reconcileCommentProjects` then logs and ignores.
  - `applySessionRehomed` also calls `useCodeCommentsStore().rekeySessionComments(session_id, new_project_id)`. `codeComments.js` imports no store, so a static import of it in `data.js` closes no cycle.
- Call sites of the reconciliation, all with `readRows = (ids) => dataStore.readSessionRowsById(ids)`:
  - `main.js`: `codeCommentsStore.hydrateComments({ readRows })` — a browser that was closed during the move.
  - `useReconciliation.js`: in the real-reconnect branch (next to `store.rereadRootRowsReadBefore(lastReconnectAt)`) and in `runResyncPass` — a browser that stayed open but missed the frame.
- Result (§5.10): a live browser re-keys on the frame; a browser that missed it re-keys at its next start or reconnect, before any session is opened. Comments of a hidden session are re-keyed at the first start or reconnect after it is shown again.

- [ ] **Step 1: Write the failing tests**

```js
// codeComments.test.js
import { readFileSync } from 'node:fs'
import { buildCommentKey, commentedSessionIds, rekeyedComments } from './codeComments.js'

const comment = { projectId: 'a', sessionId: 's', filePath: 'x.py', source: 'file', sourceRef: '', lineNumber: 3, content: 'hi' }

test('comments of a re-homed session move to its new project', () => {
    const other = { ...comment, sessionId: 't' }
    const before = { [buildCommentKey(comment)]: comment, [buildCommentKey(other)]: other }
    const { comments, moved } = rekeyedComments(before, 's', 'b')
    const expected = { ...comment, projectId: 'b' }
    assert.deepEqual(comments, { [buildCommentKey(expected)]: expected, [buildCommentKey(other)]: other })
    assert.deepEqual(moved, [{ oldKey: ['a', 's', 'x.py', 'file', '', 3], comment: expected }])
})

test('a session already in its project moves nothing', () => {
    const before = { [buildCommentKey(comment)]: comment }
    const { comments, moved } = rekeyedComments(before, 's', 'a')
    assert.equal(comments, before)
    assert.deepEqual(moved, [])
})

test('the commented sessions are listed once each', () => {
    const second = { ...comment, lineNumber: 4 }
    const other = { ...comment, sessionId: 't' }
    const all = { [buildCommentKey(comment)]: comment, [buildCommentKey(second)]: second, [buildCommentKey(other)]: other }
    assert.deepEqual(commentedSessionIds(all), ['s', 't'])
})

// The action, cut out of the source as the store tests of data.js do.
const source = readFileSync(new URL('./codeComments.js', import.meta.url), 'utf8')
const action = (name) => {
    const start = source.indexOf(`        ${name}(`)
    assert.notEqual(start, -1, `action ${name} not found`)
    return source.slice(start, source.indexOf('        /**', start))
}
const reconcile = new Function('commentedSessionIds', 'console',
    `return { ${action('async reconcileCommentProjects')} }`)(commentedSessionIds, console).reconcileCommentProjects

test('the reconciliation re-keys each commented session to the project of its row', async () => {
    const rekeys = []
    const asked = []
    const self = { comments: { [buildCommentKey(comment)]: comment }, rekeySessionComments: (...args) => rekeys.push(args) }
    await reconcile.call(self, async (ids) => { asked.push(ids); return [{ id: 's', project_id: 'b' }] })
    assert.deepEqual(asked, [['s']])
    assert.deepEqual(rekeys, [['s', 'b']])
})

test('the reconciliation asks nothing when there is no comment', async () => {
    let asked = 0
    await reconcile.call({ comments: {}, rekeySessionComments: () => {} }, async () => { asked += 1; return [] })
    assert.equal(asked, 0)
})

test('a failed read is ignored', async () => {
    const self = { comments: { [buildCommentKey(comment)]: comment }, rekeySessionComments: () => { throw new Error('no') } }
    await reconcile.call(self, async () => { throw new Error('network') })      // does not reject
})

// sessionRehomedDispatch.test.js — cut `applySessionRehomed` out of data.js the same way, and inject `useCodeCommentsStore`
test('applySessionRehomed patches the process state and re-keys the comments', () => {
    const rekeys = []
    const useCodeCommentsStore = () => ({ rekeySessionComments: (...args) => rekeys.push(args) })
    const self = { processStates: { s: { project_id: 'a' } } }
    const apply = new Function('useCodeCommentsStore', `return { ${dataAction('applySessionRehomed')} }`)(useCodeCommentsStore).applySessionRehomed
    apply.call(self, { session_id: 's', old_project_id: 'a', new_project_id: 'b' })
    assert.equal(self.processStates.s.project_id, 'b')
    assert.deepEqual(rekeys, [['s', 'b']])
})

// sessionRehomedDispatch.test.js
test('rows are read in requests of ROOT_ROWS_PER_READ ids', async () => {
    const bodies = []
    const apiFetch = async (url, options) => {
        const ids = JSON.parse(options.body).ids
        bodies.push({ url, ids })
        return { ok: true, json: async () => ({ sessions: ids.map((id) => ({ id, project_id: 'b' })) }) }
    }
    const read = new Function('apiFetch', 'ROOT_ROWS_PER_READ',
        `return { ${dataAction('async readSessionRowsById')} }`)(apiFetch, 2).readSessionRowsById
    const rows = await read.call({}, ['x', 'y', 'z'])
    assert.deepEqual(bodies, [{ url: '/api/sessions/rows/', ids: ['x', 'y'] }, { url: '/api/sessions/rows/', ids: ['z'] }])
    assert.deepEqual(rows.map((row) => row.id), ['x', 'y', 'z'])
})

test('a response that is not OK makes the read throw', async () => {
    const read = new Function('apiFetch', 'ROOT_ROWS_PER_READ',
        `return { ${dataAction('async readSessionRowsById')} }`)(async () => ({ ok: false, status: 500 }), 2).readSessionRowsById
    await assert.rejects(read.call({}, ['x']))
})
```

`dataAction` is the same cutting helper as `action`, reading `../stores/data.js`. The helper cuts an action from its name to the next `/**` at 8 spaces: put a JSDoc before the action that follows each new one, and no `/**` comment inside a new action.

- [ ] **Step 2: Run** `cd <checkout>/frontend && node --test src/stores/codeComments.test.js src/composables/sessionRehomedDispatch.test.js` — expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cd <checkout>/frontend && npm test` — expect PASS.
- [ ] **Step 5: Commit** (`fix(frontend): keep code comments on a session that changed project`)

---

### Task 17: Whole-suite verification

**Files:** none.

- [ ] **Step 1:** `cd <checkout> && uv run pytest` — expect PASS.
- [ ] **Step 2:** `cd <checkout>/frontend && npm test` — expect PASS.
- [ ] **Step 3:** `cd <checkout> && uvx ruff check src/twicc tests` — expect no new finding in the touched files.
- [ ] **Step 4:** Map each acceptance scenario of §8 to its test and report the table:

| §8 | Test |
|---|---|
| 1, 3, 4, 9 | `tests/test_claude_rehome_watcher.py` |
| 2 | `tests/test_claude_rehome_boot_sync.py` |
| 5, 6, 7, 16 | `tests/test_codex_rehome_detection.py`, `tests/test_codex_thread_cwd.py` |
| 8 | `tests/test_claude_relocated_cwd.py`, `tests/test_codex_rehome_detection.py` |
| 10, 11 | `tests/test_agent_rehome.py`, `tests/test_session_rehome_effects.py`, `tests/test_claude_rehome_watcher.py` (the watcher keeps draining during the stop) |
| 12 | `tests/test_send_message_row_project.py` |
| 13 | `frontend/src/composables/reconcileSweep.test.js`, `frontend/src/stores/subagentRefresh.store.test.js` |
| 14 | `frontend/src/stores/codeComments.test.js`, `frontend/src/composables/sessionRehomedDispatch.test.js` |
| 15 | `tests/test_statistics_cost_partials.py` (restart test), `tests/test_session_rehome.py` (queue row, `search_version`, counters) |

- [ ] **Step 5:** Remind the owner of the reserved operations: the three migrations need `migrate` (a `devctl.py start` applies them), and the backend needs a restart.
- [ ] **Step 6 (only when the owner asks):** validate with the real providers, following `rehome-probes/README.md`. That directory is untracked in the checkout where this plan was written, and is never committed. Each turn costs real tokens.
