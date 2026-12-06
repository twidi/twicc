# Projectless sessions implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a user start a session without a project, in a private folder under `<data_dir>/projectless/`, with all such sessions shown under one special project, and move such a session into a project later.

**Architecture:** One pure module (`src/twicc/projectless.py`) owns the membership rule: a path inside a session folder maps to the fixed project id `projectless`. Every place that derives a project from a path calls it. A session row stores its session folder (`Session.projectless_folder`); the launch directory, file roots, terminal and trust of a projectless session come from that folder, never from `Project.directory`. Trust is one row per folder (`ProjectlessFolder`). The existing move flow gains an optional, human-only file copy that runs just before the provider move.

**Tech stack:** Python 3.13, Django 6, Channels, SQLite, pytest · Vue 3, Pinia, Web Awesome, vue-i18n, Node test runner (`node --test`).

**Spec:** [Projectless sessions — design](2026-12-05-projectless-sessions-design.md). It builds on the [session re-home design](2026-12-04-session-rehome-design.md) and the [session move design](2026-12-04-session-move-dialog-design.md). Read the three before a task.

## Global constraints

- Run every command from the root of the execution checkout. Python: `uv run pytest <files>`. Frontend: `cd frontend && node --test <files>`.
- Fixed values: project id `projectless`; root `<data_dir>/projectless/`; folder name = 6 characters from `a-z0-9`; global setting `projectlessTrustByDefault`, default `false`.
- Display names: en `Projectless`, fr `Hors projet`, de `Ohne Projekt`, es `Sin proyecto`, pt-BR `Sem projeto`. Sidebar entry: en `Projectless sessions`, fr `Sessions hors projet`, built from the same term in de, es, pt-BR. The directory name and the path prefix `projectless/` are never translated.
- All new interface text goes through i18n in the five catalogs (`frontend/src/i18n/locales/`). Backend messages shown in the UI use `ui_message_text` / `ui_error` with a `backend.*` key. Backend keys keep the machine-code spelling of their neighbors (`backend.projects.projectless_directory`, not camelCase). Add one glossary row for "projectless" in `docs/i18n-glossary.md`.
- Trust is human-only: no CLI option, RPC route or MCP tool changes the global setting or a folder decision.
- TwiCC never writes a provider trust entry for the projectless root. It never deletes a session folder.
- No work on the normal path: a session outside the projectless root costs no extra file read and no extra query. Path checks are string operations on a cached root.
- `orjson`, never `json`. `NamedTuple` for immutable data. No app import in the migration. No index on `SessionItem`.
- DB writes run under the DB write lock, as `register_project` does in `session_creation.py`.
- The owner applies the migration and restarts the dev server. Do not run `migrate` or `devctl.py`.
- Each task ends with one scoped commit: Conventional Commit title, a body, the model trailer. Stage files one by one (`git add <file> <file>`), then check `git diff --cached --name-only`. Leave unrelated files untouched.

## Two vocabulary rules for the whole plan

- **Transcript folder** (Claude Code only): the first part of `Session.file_path`, the directory under `<claude home>/projects/` that holds the transcript. For an ordinary session it equals the project id. For a projectless session it does not: the project id is `projectless`, the transcript folder is the name Claude Code derives from the working directory. Any code that builds a path under `<claude home>/projects/` uses the transcript folder, never the project id.
- **Session directory**: where a session runs. `session_directory(session)` (task 3) is the session folder for a projectless session, else `session.project.directory`. Any code that today reads `project.directory` to launch, validate or describe an existing session uses it.

And one invariant: **every write of `Session.projectless_folder` to a folder goes with `ensure_folder_sync(folder)`** (task 3) in the same transaction. So every folder a session points to has a `ProjectlessFolder` row, and the backend and the interface read the same trust decision.

## Review focus

- A path that only looks like the root (`<data_dir>/projectless-old/x`, `<data_dir>/projectless-abc123`) gives the same Claude Code folder name as a real session folder. It must stay an ordinary project (tasks 1, 6, 7).
- The first watcher event of a new Claude Code transcript carries header lines with no `cwd`. The session must not land in an ordinary project (task 6).
- A session folder deleted by hand, then a resume: the folder is created again; the root itself is never created as a session folder (task 8).
- Copy: a symlink that points outside, a `.git` directory, a file/directory clash, a file that becomes a conflict after the preview, a target that resolves outside the destination (task 12).
- `create-session` from a projectless agent with the id `projectless` over MCP joins the caller's folder; the same value from a human creates a new folder (task 14).

## File map and execution order

| # | Task | Main files |
|---|---|---|
| 1 | Membership rule (pure) | `src/twicc/projectless.py`, `src/twicc/paths.py` |
| 2 | Schema, special project, global setting | `src/twicc/core/models.py`, migration `0194`, `src/twicc/projects.py`, `src/twicc/synced_settings.py` |
| 3 | Folder service and trust | `src/twicc/core/services/projectless_folders.py`, `src/twicc/core/services/trust.py` |
| 4 | Re-home into, out of and inside projectless | `src/twicc/core/services/session_rehome.py`, `src/twicc/providers/db_writer.py` |
| 5 | Codex ingestion and D3 | `src/twicc/providers/codex/` |
| 6 | Claude Code live watcher | `src/twicc/providers/claude_code/sessions_watcher.py`, `src/twicc/providers/sessions_watcher.py`, `src/twicc/providers/compute_base.py` |
| 7 | Claude Code boot sync | `src/twicc/providers/claude_code/initial_sync.py` |
| 8 | Session directory: launch, guards, tools | `src/twicc/core/session_availability.py`, `src/twicc/agent/base_manager.py`, `src/twicc/core/services/session_update.py`, `src/twicc/terminal.py`, `src/twicc/roots.py` |
| 9 | Trust reads | agents, `src/twicc/core/services/attachments/target.py` |
| 10 | Session creation, refusals, payloads | `src/twicc/core/services/session_creation.py`, `src/twicc/asgi.py`, `src/twicc/views.py` |
| 11 | Move: source, destination refusal | `src/twicc/core/services/session_move*.py`, `src/twicc/providers/session_move.py`, `src/twicc/providers/claude_code/session_move.py` |
| 12 | Copy engine | `src/twicc/core/services/projectless_copy.py` |
| 13 | Copy in the move flow | `src/twicc/core/services/session_move.py`, `session_move_socket.py`, `session_move_command.py` |
| 14 | CLI, RPC, MCP | `src/twicc/cli/` |
| 15 | Frontend foundation, icon, i18n | `frontend/src/utils/projectless.js`, `frontend/src/stores/data.js` |
| 16 | Selectors | `frontend/src/views/ProjectView.vue`, `frontend/src/components/project/`, `frontend/src/commands/staticCommands.js` |
| 17 | Session and project display | `frontend/src/components/session/`, `frontend/src/components/files/` |
| 18 | Folder trust dialog and Settings section | `frontend/src/components/project/ProjectlessFolderTrustDialog.vue`, `frontend/src/components/settings/ProjectlessSettings.vue` |
| 19 | Copy in the move dialog | `frontend/src/components/session/SessionMoveDialog.vue`, `frontend/src/composables/useSessionMove.js` |
| 20 | Skills, docs, final checks | `src/twicc/agent/plugin/`, `SKILLS-AND-CLI.md` |

Execute in this order. Tasks 1–4 define the interfaces that every later task consumes. Tasks 5–7 make ingestion correct before any session is created (task 10). Frontend tasks 15–19 need tasks 10 and 13.

---

### Task 1. Membership rule

**Files:** create `src/twicc/projectless.py`, `tests/test_projectless_paths.py`; modify `src/twicc/paths.py`.

**Interfaces (produces):**

```python
# src/twicc/paths.py
def get_projectless_root() -> Path            # get_data_dir() / "projectless"
def claude_folder_stem(cwd: str) -> str       # public name of _claude_folder_stem; update its users
def claude_transcript_folder(file_path: str) -> str   # first part of a provider-relative Claude Code path

# src/twicc/projectless.py — imports twicc.paths only; no Django import at module level
PROJECTLESS_PROJECT_ID = "projectless"
PROJECTLESS_DISPLAY_NAME = "Projectless"      # English name for logs, CLI and non-localized notifications
FOLDER_NAME_LENGTH = 6
FOLDER_NAME_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
VCS_DIRECTORY_NAMES = frozenset({".git", ".hg", ".svn", ".jj"})

class TranscriptMembership(NamedTuple):
    known: bool          # False: the transcript states no cwd yet
    folder: str | None   # the session folder when the transcript is projectless

def projectless_root() -> str                                   # realpath of the root, cached per data dir
def is_projectless(project_id: str | None) -> bool
def is_at_or_inside_root(path: str | None) -> bool               # the root itself counts
def session_folder_of(path: str | None) -> str | None           # "<root>/<first segment>"; None for the root or outside
def project_id_for_cwd(cwd: str) -> str                         # PROJECTLESS_PROJECT_ID or path_to_project_id(cwd)
def claude_folder_may_be_projectless(folder_name: str) -> bool
def claude_stated_cwd(transcript: Path) -> str | None           # last relocated cwd, else first cwd, else None
def claude_transcript_membership(transcript: Path) -> TranscriptMembership
def new_folder_name(is_taken: Callable[[str], bool]) -> str     # random; loops while is_taken(name)
```

- `session_folder_of` and `is_at_or_inside_root` use `os.path.normpath` and string comparison against `projectless_root()`. No file system call. The cache key is the value of `get_data_dir()`, so a test that changes `TWICC_DATA_DIR` gets a new root.
- `claude_folder_may_be_projectless(name)`: `name` starts with `(claude_folder_stem(root) + "-")[:CLAUDE_FOLDER_NAME_MAX]`. Claude Code cuts a long name at 200 characters and adds a hash (`project_id_for_move`); the cut prefix keeps the test valid.
- `claude_stated_cwd` reads the **whole file**, line by line, with a cheap bytes test (`b'"cwd"'`, `b'"relocatedCwd"'`) before any JSON parse. It returns the `relocatedCwd` of the last line of type `relocated` (the rule of `ClaudeCodeSessionCompute.fold_cwd`), else the first string `cwd`, else `None`. There is no byte window: a first cwd can follow a large line, and a `relocated` line can be anywhere. Callers run it once per transcript path (tasks 6 and 7), never per event.
- `claude_transcript_membership`: `known=False` when `claude_stated_cwd` is `None` or the file is missing; else `folder=session_folder_of(cwd)`.

- [ ] Write `tests/test_projectless_paths.py` with the `fresh_data_dir` fixture:
  - `test_session_folder_of`: `<root>/k3x9q2` and `<root>/k3x9q2/sub/x` give `<root>/k3x9q2`; `<root>/My Folder/x` gives `<root>/My Folder` (a foreign name is a folder); `<root>`, `<root>-old/x`, `<data_dir>/projectless-abc123`, `None`, `/srv/a` give `None`.
  - `test_is_at_or_inside_root`: true for the root and for `<root>/a/b`; false for `<root>-old`.
  - `test_project_id_for_cwd`: `projectless` inside a folder; `path_to_project_id(cwd)` for the root itself and for `/srv/a`.
  - `test_claude_folder_may_be_projectless`: true for `claude_folder_stem(f"{root}/k3x9q2")` and for the lookalike `claude_folder_stem(f"{data_dir}/projectless-abc123")`; false for `claude_folder_stem("/srv/a")`; true for the name `project_id_for_move(Provider.CLAUDE_CODE, …)` gives a session folder under a root longer than 200 characters.
  - `test_membership_first_cwd`; `test_membership_relocated_wins` (first `cwd` outside, last `relocatedCwd` inside → the folder); `test_membership_relocated_out` (first `cwd` inside, last `relocatedCwd` outside → known, no folder); `test_membership_lookalike` (cwd `<data_dir>/projectless-abc123` → known, no folder); `test_membership_header_only` (lines `last-prompt`, `mode`, `permission-mode` with no cwd → `known False`); `test_membership_cwd_after_large_line` (a 300 KiB first line, then a cwd line → the folder); `test_membership_missing_file` → `known False`.
  - `test_new_folder_name`: length 6, alphabet respected, retried while `is_taken` returns true.
- [ ] Run it. Expected: import error.
- [ ] Implement the two files.
- [ ] Run `uv run pytest tests/test_projectless_paths.py tests/test_cwd_encodes_to_project.py`. Expected: pass.
- [ ] Commit as `feat(projectless): add the membership rule for session folders`.

### Task 2. Schema, special project, global setting

**Files:** modify `src/twicc/core/models.py`, `src/twicc/projects.py`, `src/twicc/workspaces.py`, `src/twicc/synced_settings.py`, `src/twicc/cli/settings/_keys.py`, `src/twicc/cli/run.py`, `src/twicc/core/serializers.py`, `src/twicc/cli/_session_payload.py`, `src/twicc/asgi.py` (`_get_project_display_name`), `src/twicc/providers/sessions_watcher.py` (`ParsedSessionFile`), `src/twicc/pending_session_attributes.py`; create `src/twicc/core/migrations/0194_projectless.py`, `tests/test_projectless_project.py`.

**Interfaces (produces):**

```python
# core/models.py
class ProjectlessFolder(models.Model):
    path = models.CharField(max_length=500, primary_key=True)   # absolute session folder path
    trusted = models.BooleanField()
    projected_claude = models.BooleanField(default=False)        # Claude Code entry written by TwiCC
    projected_codex = models.BooleanField(default=False)         # Codex entry written by TwiCC
    created_at = models.DateTimeField(auto_now_add=True)

Session.projectless_folder = models.CharField(max_length=500, null=True, blank=True)   # no index

# projects.py
def ensure_projectless_project_sync() -> Project   # register_project_db_only(PROJECTLESS_PROJECT_ID)[0]

# providers/sessions_watcher.py — two new __init__ keywords and two new __slots__ entries
ParsedSessionFile.projectless_folder: str | None = None
ParsedSessionFile.row_ready: bool = True           # False: do not create a row for this event (task 6)

# pending_session_attributes.py
PendingSessionAttributes.projectless_folder: str | None = None   # also a keyword of set_pending_session_attributes
```

- `register_project_db_only`: when `is_projectless(project_id)`, force `directory=None`, `stale=None`, `worktree_of_id=None`. This is the central guard: the project never gets a directory, so the directory-keyed hooks (workspace auto-add, worktree link, color, icon) never run for it.
- `projects.py` `ensure_project_git_root(project_id, directory=None)`: returns `None` at once for the projectless id, with no git resolution and no write. A caller can pass an explicit directory (the background apply does it after a re-home, `compute_base.py` step 10), so the directory guard alone does not cover it. The project's `git_root` stays `None`.
- `workspaces.py`: `auto_add_project_to_workspaces` and `add_project_to_workspaces` return at once for the projectless id. `create_workspace_atomic` and `update_workspace_atomic` reject it with a `WorkspaceMutationError(field, "projectless_project", …)`.
- Boot: call `ensure_projectless_project_sync()` under the DB write lock in `cli/run.py`, next to `refresh_all_project_directory_states`, so the row always exists before any client connects.
- Setting: add `"projectlessTrustByDefault": False` to `_GENERIC_SYNCED_SETTINGS_DEFAULTS`, follow the duties listed in the comment above that dict, and add the key to `HUMAN_ONLY_KEYS`.
- Serializers:
  - `serialize_project` gains `"projectless": bool` (the id) and `"projectless_root": bool` (its `directory` equals `projectless_root()`).
  - `serialize_session` gains `"projectless_folder"`. Add it to `SESSION_LISTING_FIELDS`.
  - `cli/_session_payload.py`: `project_directory` is the session folder for a projectless session (the field says where the session runs).
- `_get_project_display_name` returns `PROJECTLESS_DISPLAY_NAME` for the projectless id. External notifications therefore print "Projectless". The Android push gets its localized name in task 15.

- [ ] Write `tests/test_projectless_project.py`:
  - `test_register_never_sets_directory`: `register_project_db_only("projectless", directory="/x", stale=True)` → `directory is None`, `stale` false.
  - `test_ensure_project_directory_is_a_no_op`: `ensure_project_directory("projectless", f"{root}/k3x9q2")` leaves `directory` `None`.
  - `test_git_root_is_never_resolved`: with a session folder inside a git repository, `ensure_project_git_root("projectless", folder)` returns `None` and the row's `git_root` stays `None`.
  - `test_workspace_refuses_projectless`: `create_workspace_atomic` and `update_workspace_atomic` with the id return the `projectless_project` error; `auto_add_project_to_workspaces("projectless", "/x")` writes nothing.
  - `test_setting_default_and_human_only`: `SYNCED_SETTINGS_DEFAULTS["projectlessTrustByDefault"] is False`; the key is in `HUMAN_ONLY_KEYS`.
  - `test_serializers`: project markers; session `projectless_folder`; CLI `project_directory` equals the folder.
  - `test_backend_display_name`: `_get_project_display_name` of the row is `Projectless`.
- [ ] Run it. Expected: fail.
- [ ] Implement. Write the migration by hand in the style of `0193`: `CreateModel` + `AddField`, no app import.
- [ ] Run `uv run pytest tests/test_projectless_project.py tests/test_settings_cli.py tests/test_project_directory_rule.py tests/test_listing_compatibility.py`. Expected: pass.
- [ ] Commit as `feat(projectless): add the folder table, the special project and the trust setting`.

### Task 3. Folder service and trust

**Files:** create `src/twicc/core/services/projectless_folders.py`, `tests/test_projectless_folders.py`; modify `src/twicc/core/services/trust.py`, `src/twicc/providers/codex/trust.py` (write functions return `bool`), `src/twicc/views.py` (`project_trust_resolve`, `project_trust_decide`, `project_icon_manage`).

**Interfaces (produces):**

```python
# core/services/projectless_folders.py
def default_folder_trust() -> bool                            # synced setting, False when unset
def ensure_folder_sync(path: str) -> ProjectlessFolder        # get_or_create(trusted=default_folder_trust())
def folder_trusted(path: str | None) -> bool                  # row value; default_folder_trust() for an unknown folder; False for None
def folder_session_count(path: str) -> int                    # root sessions with this folder
def session_directory(session: Session) -> str | None         # folder for a projectless session, else session.project.directory
def reserve_session_folder() -> str                           # chooses a free name; no disk or DB write
async def create_session_folder(path: str) -> None            # mkdir, row, broadcast; no provider write
async def ensure_folder_projected(path: str, provider: Provider) -> None   # writes that provider's entry once (its flag)
async def set_folder_trust(path: str, trusted: bool) -> None  # save, project to both providers, broadcast

# core/services/trust.py
def project_is_untrusted(project_id: str, *, directory: str | None = None) -> bool
async def resolve_project_trust(project_id: str, *, directory: str | None = None) -> dict
```

- `reserve_session_folder`: `new_folder_name` is taken when `<root>/<name>` exists or when `claude_projects_dir() / project_id_for_move(Provider.CLAUDE_CODE, f"{root}/{name}")` exists.
- `create_session_folder`: `os.makedirs(root, exist_ok=True)`, then `os.mkdir(path)`. A `FileExistsError` is raised to the caller (task 10 turns it into a creation error).
- **Row creation always tells the interface.** `ensure_folder_sync` registers `transaction.on_commit` to broadcast when it created the row; `create_session_folder` and `set_folder_trust` broadcast too. The frame, to the `updates` group: `{"type": "projectless_folder_updated", "path": path, "trusted": trusted}`. From sync code, send it with `async_to_sync(layer.group_send)` inside the `on_commit` callback, as `src/twicc/providers/codex/question_snapshots.py` does.
- Projection (`ensure_folder_projected`, `set_folder_trust`): Claude Code `write_trust(path, trusted)`. Codex `write_trust` only when `_codex_root_key(path) == os.path.realpath(path)` (a folder inside a git repository has no own Codex key). Reuse the wrappers `_claude_write` / `_codex_write` and the projection locks of `trust.py`. Refuse any path where `session_folder_of(path) != path`.
- **Projection is lazy and per provider.** A Codex write starts a short-lived app-server process (`providers/codex/trust.py`, `_write_value`), so a creation must not pay it for nothing.
  - `create_session_folder` writes no provider entry.
  - `ensure_folder_projected(path, provider)` writes the entry of that provider only, when its flag (`projected_claude` / `projected_codex`) is false, then sets the flag. The agent manager calls it at each start (task 8); after the first start it is one row read.
  - `set_folder_trust` writes both providers and sets both flags (a human action, rare).
- **Projection order and failures.**
  - Both functions take the lock `_projection_locks.setdefault(os.path.realpath(path), asyncio.Lock())` of `trust.py` first. They read `trusted` and the flag **inside** the lock, then write. A start that waits behind a trust change therefore writes the current decision, never an older one.
  - `set_folder_trust` saves the row before it takes the lock, so the interface answers from the row at once.
  - `ensure_folder_projected` calls `ensure_folder_sync(path)` first, inside the lock, through `run_under_db_write_lock(lambda: sync_to_async(ensure_folder_sync)(path))` (the creation service calls `register_project` the same way). A joined folder can have no row yet (a directory under the root that no session points to); without the row, a folder trusted by the global setting would launch with no provider entry.
  - `ensure_folder_projected` never raises to its caller. A failed write is logged and leaves the flag false: the next start tries again.
  - To know that a Codex write failed, `providers/codex/trust.py` `_write_value`, `write_trust` and `clear_trust` return `bool` (`True` on success; today they return `None` and swallow the error). `_codex_write` returns that value. Existing callers ignore it.
  - `set_folder_trust` sets a flag only for a write that succeeded; a failure leaves it false, so the next start of that provider writes the entry.
  - **Accepted limit:** the Claude Code write logs and returns when the provider config is not valid JSON (`providers/claude_code/trust.py`, pinned by `tests/test_claude_own_dirs_trust.py`). The flag is then set with no entry written. Ordinary projects have the same behavior; the TwiCC clamp still follows the row.
- **Tests never start Codex.** `tests/test_projectless_folders.py` and every other new test file that reaches a projection (tasks 9 and 10) has an autouse fixture that replaces `trust._codex_write` and `trust._codex_clear` by stubs that return `True` (precedent: `tests/test_session_move_service.py`, which patches the same two names). A test that needs a failure replaces the stub itself.
- **No trust entry for the root, on any path.** The wrappers `_claude_write`, `_codex_write`, `_claude_clear` and `_codex_clear` of `trust.py` return without a write when the path equals `projectless_root()`, and log a warning. This covers the project trust flows (`_project_decision`, `_materialize`, seed import) for the ordinary project of the root itself.
- `decide_project_trust` returns `{"ok": False, "error": "projectless_project"}` for the projectless id and for a project whose directory is the root. The views `project_trust_resolve`, `project_trust_decide` and `project_icon_manage` answer 400 with `ui_error` (key `backend.projects.projectless_read_only`) for the projectless id.
- `project_is_untrusted` / `resolve_project_trust`: when `is_projectless(project_id)`, the answer is the folder decision of `session_folder_of(directory)`: `not folder_trusted(...)`, and `{"state": <bool>, "source_id": "projectless", "via": <the value the resolver uses for a project's own explicit decision>}`. No provider file is read (no import). `backfill_unimported_trust` already skips the project (no directory).

- [ ] Write `tests/test_projectless_folders.py` (`fresh_data_dir`, `provider_home`, `db`):
  - `test_create_folder`: reserve then create → path is `<root>/<6 chars>`, directory exists, row has `trusted False` and both projection flags false, one broadcast with `trusted False`, and no provider write (patch `_claude_write` and `_codex_write`: neither is called).
  - `test_reserve_writes_nothing`: after `reserve_session_folder()`, the root has no child and the table is empty.
  - `test_create_uses_setting`: with the setting `True`, the row is trusted. After `ensure_folder_projected(path, Provider.CLAUDE_CODE)`, the Claude Code config has `hasTrustDialogAccepted: true` for the folder path and no entry for the root; `projected_claude` is true, `projected_codex` is false, and `_codex_write` was not called.
  - `test_projection_once_per_provider`: a second `ensure_folder_projected` for the same provider writes nothing; the first call for the other provider writes its entry.
  - `test_set_folder_trust_projects_both`: both wrappers are called and both flags are true.
  - `test_projection_creates_the_missing_row`: with the setting `True` and a session folder that has no row, `ensure_folder_projected(path, Provider.CLAUDE_CODE)` creates the row (trusted) and writes the Claude Code entry.
  - `test_failed_projection_retries`: `_codex_write` patched to return `False` → `projected_codex` stays false and a second `ensure_folder_projected` calls it again; `_claude_write` patched to raise → no exception reaches the caller and `projected_claude` stays false.
  - `test_projection_reads_the_row_under_the_lock`: hold the folder's projection lock, start `ensure_folder_projected` for a trusted folder, set the row to untrusted, release → the wrapper is called with `False`. The test must change the row only when the task waits on the lock, else a read outside the lock passes too: use a lock subclass that signals when a contender waits (precedent: `tests/test_session_move_service.py`, the test near line 541). The test keeps its own reference to the lock (the map is a `WeakValueDictionary`) and uses the `os.path.realpath(path)` key.
  - `test_reserve_skips_taken_claude_folder`: a Claude project folder exists for the first name → another name is used.
  - `test_first_sight_broadcasts`: `ensure_folder_sync` of a new path broadcasts once; a second call does not. The `db` fixture never fires `on_commit`: use `django_capture_on_commit_callbacks(execute=True)`.
  - `test_no_import_from_provider_files`: the Claude Code config already trusts the folder path, the setting is `False` → `ensure_folder_sync` gives `trusted False`.
  - `test_set_folder_trust_changes_one_folder`: two folders; only the target row and its provider entry change; one broadcast.
  - `test_projection_refuses_root_and_subdirectory`: `set_folder_trust(root, True)` and `set_folder_trust(f"{folder}/sub", True)` raise `ValueError`.
  - `test_frozen_at_creation`: change the setting after `ensure_folder_sync` → the row keeps its value.
  - `test_unknown_folder_uses_setting`: `folder_trusted` of a path with no row follows the setting.
  - `test_project_is_untrusted_by_directory`: true for an untrusted folder, false after `set_folder_trust(path, True)`, true with `directory=None`.
  - `test_root_project_never_projects_trust`: an ordinary project whose directory is the root; `_project_decision(root, True, key)` writes nothing; `decide_project_trust` on it, and on `projectless`, returns `projectless_project`.
  - `test_session_dirs_cleanup_ignores_root`: a session folder older than 30 days, with all its sessions archived, survives one pass of `src/twicc/session_dirs_cleanup_task.py` (it scans the artifacts and scratch bases only; the test pins that).
- [ ] Run it. Expected: fail.
- [ ] Implement.
- [ ] Run `uv run pytest tests/test_projectless_folders.py tests/test_claude_own_dirs_trust.py tests/test_session_move_service.py`. Expected: pass.
- [ ] Commit as `feat(projectless): store and project one trust decision per session folder`.

### Task 4. Re-home into, out of and inside projectless

**Files:** modify `src/twicc/core/services/session_rehome.py`, `src/twicc/providers/db_writer.py` (`RehomeSessionPayload`, `_apply_rehome_session_payload`); create `tests/test_projectless_rehome.py`.

**Interfaces (produces):**

```python
def rehome_session_sync(session_id: str, new_project_id: str, *, new_file_path: str | None = None,
                        directory: str | None = None, projectless_folder: str | None = None) -> RehomeOutcome | None
# RehomeSessionPayload gains: projectless_folder: str | None = None
```

- **Destination projectless:** the caller always passes `projectless_folder` (the row's `stated_cwd` is not yet updated when the re-home runs). The root and its Claude Code subagent rows get it; `ensure_folder_sync(folder)` runs in the transaction. `directory` is not applied to the project.
- **Destination not projectless:** the rows get `projectless_folder=None`.
- **Same project, both projectless** (today's early `return None`): when `new_file_path` or `projectless_folder` differs from the row, update `file_path`, `stale=False`, the sidecar paths and `projectless_folder` (root and Claude Code subagent rows), and run `ensure_folder_sync(folder)`. Record no move event and touch no counter. Queue a `RehomeOutcome` whose two project ids are equal, then return `None`. Every other same-project call still returns `None` at once.
- `_run_rehome_effects` keeps **two values** where it has one `directory` today:
  - the **agent cwd**: `Project.directory`, or the row's `projectless_folder` for a projectless destination. `update_rehomed_agent` and `stop_rehomed_agent` get this value.
  - the **project directory**: `Project.directory`, so `None` for projectless. The three destination-project hooks (`auto_add_project_to_workspaces`, `ensure_worktree_link`, `ensure_project_color`) run only with this value. With the folder, `ensure_worktree_link` would link the projectless project to the git repository that holds the data directory.
  - For an outcome with equal project ids, run only the agent part and the session broadcast: `update_rehomed_agent`, then, when it answers `idle`, `stop_rehomed_agent` (the pair must stay whole: `update_rehomed_agent` arms an event that only `stop_rehomed_agent` clears), then the process-state broadcast. Skip the move reconciliation, the project broadcasts, the `session_rehomed` frame, the destination-project hooks and the reindex.

- [ ] Write the tests with the helpers of `tests/test_session_rehome.py`:
  - `test_rehome_into_projectless`: project `a` → `projectless`; folder set on root and subagent; folder row created with the setting; `Project.directory` of projectless stays `None`; one move event.
  - `test_rehome_out_of_projectless`: folder column cleared; the destination directory follows the existing rule.
  - `test_move_between_folders`: same project, new path and folder → `file_path` and folder updated, not stale, no move event, counters unchanged.
  - `test_effects_between_folders`: the queued outcome updates the live agent `cwd` to the new folder and broadcasts the session; no `session_rehomed` frame.
  - `test_effects_into_projectless_use_folder`: the agent update receives the folder, not `None`.
  - `test_effects_into_projectless_skip_project_hooks`: the session folder is inside a git worktree → `ensure_worktree_link` and `ensure_project_color` are not called; the projectless row keeps `worktree_of_id` `None`.
  - `test_effects_between_folders_idle_agent`: `update_rehomed_agent` answers `idle` → `stop_rehomed_agent` is called.
- [ ] Run. Expected: fail.
- [ ] Implement.
- [ ] Run `uv run pytest tests/test_projectless_rehome.py tests/test_session_rehome.py tests/test_session_rehome_effects.py tests/test_agent_rehome.py`. Expected: pass.
- [ ] Commit as `feat(projectless): re-home sessions that enter, leave or change a session folder`.

### Task 5. Codex ingestion and D3

**Files:** modify `src/twicc/providers/codex/sessions_watcher.py` (`parse_session_file`), `src/twicc/providers/codex/initial_sync.py` (`_sync_subagents`, `sync_all`, `_build_plain_create_payload`), `src/twicc/providers/codex/compute.py` (`detect_project_change`), `src/twicc/providers/sessions_watcher.py` (`create_session_sync`, the two `project_had_no_directory` reads), `src/twicc/providers/db_writer.py` (`_apply_create_session_payload`); create `tests/test_projectless_codex_ingestion.py`.

**Interfaces:**
- Consumes: `project_id_for_cwd`, `session_folder_of`, `ensure_folder_sync`, `ParsedSessionFile.projectless_folder`.
- Produces: base `create_session_sync` writes `parsed.projectless_folder` on the new row and calls `ensure_folder_sync` when it is set. `_apply_create_session_payload` calls `ensure_folder_sync(payload.session.projectless_folder)` when set.

- Replace `path_to_project_id` by `project_id_for_cwd` at the four Codex sites (`sessions_watcher.py:762`, `initial_sync.py:388`, `:773`, `compute.py:4820`).
- A projectless row gets `projectless_folder = session_folder_of(cwd)`: in the watcher through `ParsedSessionFile`, at boot on the unsaved `Session` of the create payload. `_build_plain_create_payload` passes `new_project_directory=None`, `new_project_stale=False` for the projectless id.
- `detect_project_change(session, cwd)`:
  - a change of project to projectless calls `rehome_session_sync(session.id, "projectless", projectless_folder=session_folder_of(cwd))`;
  - when the project is unchanged and projectless and `session_folder_of(cwd)` differs from `session.projectless_folder`, call `rehome_session_sync` with the same project and the new folder (task 4, same-project branch).
- `project_had_no_directory` (base watcher: the new-row branch of `sync_and_broadcast`, and `_locked_slice`) is false for the projectless id. Without this, every live event of a projectless session runs `refresh_project`.

- [ ] Write the tests, with the line builders of `tests/test_codex_thread_cwd.py` and `tests/test_codex_rehome_detection.py`:
  - `test_watcher_new_rollout_in_folder`: project `projectless`, `projectless_folder` set, a `ProjectlessFolder` row exists, `Project.directory` stays `None`, `sessions_count` of the projectless project is 1.
  - `test_boot_sync_two_folders_one_project`: two rollouts in two folders → one project, two rows, two folders.
  - `test_rollout_at_root_is_ordinary`: cwd = the root → project id `path_to_project_id(root)`.
  - `test_subagent_shares_folder`: a Codex subagent with the parent's cwd gets the same project and folder.
  - `test_turn_cwd_to_other_folder`: the row stays in `projectless`, `projectless_folder` changes, no move event is recorded.
  - `test_turn_cwd_into_subdirectory`: no change.
  - `test_no_project_refresh_per_event`: a second event on a projectless row does not call `refresh_project`.
- [ ] Run. Expected: fail.
- [ ] Implement.
- [ ] Run `uv run pytest tests/test_projectless_codex_ingestion.py tests/test_codex_rehome_detection.py tests/test_codex_flat_parenthood.py tests/test_codex_thread_cwd.py`. Expected: pass.
- [ ] Commit as `feat(projectless): map Codex sessions of a session folder to the projectless project`.

### Task 6. Claude Code live watcher

**Files:** modify `src/twicc/providers/claude_code/sessions_watcher.py`, `src/twicc/providers/sessions_watcher.py`, `src/twicc/providers/compute_base.py`, `src/twicc/providers/claude_code/compute.py`, `src/twicc/providers/claude_code/workflow_synthesis.py`, `src/twicc/providers/db_writer.py` (workflow envelope, about line 3470); create `tests/test_projectless_claude_watcher.py`.

**Interfaces:**
- Consumes: `claude_folder_may_be_projectless`, `claude_transcript_membership`, `claude_transcript_folder`, `ParsedSessionFile.projectless_folder`, `ParsedSessionFile.row_ready`, `PendingSessionAttributes.projectless_folder`, `rehome_session_sync(..., projectless_folder=)`.
- Produces: `BaseSessionCompute.detect_stated_cwd_change(self, session: Session, stated_cwd: str | None) -> str | None` (base: returns `None`; Claude Code overrides it).

**Design rule: `parsed.project_id` does not change meaning.** For Claude Code it stays the transcript folder name, exactly as today. `parse_session_file` is not modified and reads nothing. The base watcher already takes the project of an existing row from the row (`_locked_slice`, then `parsed.project_id = session.project_id`). So the mapping to `projectless` happens at the three places where the row's project is chosen or compared:

1. **New row.** The membership is resolved **before the DB write lock**, in `_existing_session`, when it finds no row for a root transcript in a candidate folder (`claude_folder_may_be_projectless(parsed.project_id)`). `_new_row_project_id` runs under the lock and must not read a file.
   - Resolution, in this order:
     1. the pending session attributes of this session id carry a `projectless_folder` (a session TwiCC just created, task 10) → `parsed.projectless_folder` is that folder;
     2. else `claude_transcript_membership(path)` in a thread: `known False` → `parsed.row_ready = False`; a folder → `parsed.projectless_folder`; no folder → nothing (an ordinary project).
   - Base `sync_and_broadcast`: for a new row with `parsed.row_ready` false, it returns `SessionChangeResult('failed')` and creates nothing, exactly as it does for a file with no content. The next event of the file builds a new `parsed` and resolves again.
   - `_new_row_project_id(parsed, parent_session)`:
     - root: `projectless` when `parsed.projectless_folder` is set, else `parsed.project_id` (today's value). A root outside a candidate folder costs no read and no extra test beyond the prefix check.
     - subagent: the parent's project, as today. The sidecar check compares `claude_transcript_folder(parent_session.file_path)` with `parsed.project_id` (for an ordinary parent this equals today's comparison). It sets `parsed.projectless_folder` to the parent's.
2. **Existing row** — `_existing_session`, root branch: when the row is projectless or the event folder is a candidate, `relocated` is `claude_transcript_folder(session.file_path) != parsed.project_id`. Otherwise the existing project comparison stays. So an event on the recorded path of a projectless row is never a relocation, and costs no read: **the row is the authority for its recorded path.** When a relocation into a candidate folder is accepted as a move, read `claude_transcript_membership(path)` once and set `parsed.projectless_folder` (`known False` counts as "not projectless").
3. **Move** — `sync_and_broadcast`: the destination project is `projectless` when `parsed.projectless_folder` is set, else `parsed.project_id`. Call `rehome_session_sync(session_id, destination, new_file_path=parsed.file_path, projectless_folder=parsed.projectless_folder)`.

- The move-gate comparisons of `_existing_session` (`unconfirmed_destination(...) == parsed.project_id`, `is_move_destination(...)`) keep folder names: a TwiCC move never targets projectless.
- **The stated cwd can re-home.** This is the Claude Code counterpart of Codex `detect_project_change`. `detect_stated_cwd_change(session, stated_cwd)` is called where a **changed** `stated_cwd` is applied, next to the two existing `detect_project_change` calls of `compute_base.py`: the live slice (near `stated_changed`) and the apply of a background result (`_apply_session_complete_final`, which runs in the main process; the compute subprocess does not touch the DB). Its result counts as `moved_project`, so the project-directory step that follows is skipped.
  - Live slice, exact place: right after the existing block `moved_project = self.detect_project_change(session, cwd_state.last)`, when `moved_project` is still `None` and `cwd_state.stated != session.stated_cwd`. A non-`None` result gets the same two lines as the existing block: `session.project_id = moved_project` and the refresh of `session.plan_paths`. The slice reads the in-memory row later (`session_contribution(session)`), so the row must carry the new project. The call runs before the "Update runtime environment fields" step that tests `moved_project is None`.
  - Background apply: right after its `detect_project_change` call, when that call gave `None` and `session_fields` carries a `stated_cwd` (it is there only when it changed), before step 9 ("Update project directory").
  - Claude Code override: for a root row that is projectless, or whose transcript folder is a candidate, when `folder := session_folder_of(stated_cwd)`:
    - the row is not projectless → `rehome_session_sync(session.id, "projectless", projectless_folder=folder)`;
    - the row is projectless with another folder → the same call (task 4, same-project branch).
  - It repairs two cases the watcher cannot see: a rename processed before its `relocated` line (the row first lands in the project named after the transcript folder, or keeps the old folder), and a `relocated` line with no rename.
  - **Accepted limits** (same behavior as ordinary projects today, no new mechanism):
    - The hook is one-way. A projectless row whose transcript stays in place, with a `relocated` line to a path outside the root, keeps the projectless project and its folder. For Claude Code, the project follows the transcript folder; only a rename moves a session out (the watcher handles it).
    - The repair of a rename processed before its `relocated` line can leave the project named after the transcript folder in the list, with no session. TwiCC never deletes a project; the owner can archive it.
  - Codex keeps `detect_project_change` only (base no-op here).
  - Normal path: the call happens only when `stated_cwd` changed; for a row outside a candidate folder it is one prefix test.
- **Transcript folder sweep.** Every Claude Code path that builds `<claude home>/projects/<x>/…` from a row uses `claude_transcript_folder(session.file_path)` for `<x>`. Known sites: `workflow_synthesis.py` (`_journal_path`, `_wf_json_path`, `_script_start_time_ms`, `_read_journal`, `_run_resumed`, `enrich_previews`: rename their first parameter to `transcript_folder`), their callers in `sessions_watcher.py` (`_upsert_workflow_run`, `_save_workflow_run`) and `db_writer.py`. Grep `claude_projects_dir() /` and `projects_dir /` in `src/twicc/` and check each hit; a hit that uses `session.file_path` whole is already right. Workflow broadcasts keep the row's project id.

- [ ] Write the tests with the `watcher` fixture pattern of `tests/test_claude_rehome_watcher.py` (`append(path, cwd=…)`, `process_path`):
  - `test_header_only_then_cwd`: first event with header lines only → no row and no project; second event with a cwd line → row in `projectless` with the folder; `Project.directory` `None`.
  - `test_pending_folder_gives_row_at_first_event`: pending attributes with `projectless_folder`, header-only event → the row exists in `projectless`; `claude_transcript_membership` is not called.
  - `test_later_events_ingest_lines`: two more events → `last_line` grows; `claude_transcript_membership` is not called again.
  - `test_lookalike_sibling_stays_ordinary`: transcript in the Claude folder of `<data_dir>/projectless-abc123`, cwd that path → ordinary project with that folder name as id.
  - `test_two_folders_one_project`: two transcripts in two session folders → same project, two folders.
  - `test_subagent_follows_parent`: sidecar transcript → project and folder of the parent.
  - `test_no_read_outside_prefix`: patch `claude_transcript_membership` with a mock; an event in `/srv/a`'s folder never calls it.
  - `test_external_move_into_folder`: a transcript of project `a` renamed into the Claude folder of a session folder, with a `relocated` line → row in `projectless`, folder set, one move event.
  - `test_move_between_folders`: renamed from one session folder's Claude folder to another's → same project, new `file_path` and folder, no move event.
  - `test_move_out_of_projectless`: renamed into the folder of `/srv/a` → row in that project, folder column `None`.
  - `test_rename_before_relocated_line`: between two session folders: rename first (folder still the old one), then the `relocated` line → the folder becomes the new one.
  - `test_rename_into_folder_before_relocated_line`: from project `a`: rename first (the row lands in the project named after the transcript folder), then the `relocated` line → the row is in `projectless` with the folder, at the same `file_path`.
  - `test_membership_is_read_outside_the_lock`: the membership read happens in `_existing_session`; `_new_row_project_id` with `claude_transcript_membership` patched to raise still works.
  - `test_workflow_paths_use_transcript_folder`: a workflow journal under the transcript folder of a projectless session is found and its run is saved.
- [ ] Run. Expected: fail.
- [ ] Implement.
- [ ] Run `uv run pytest tests/test_projectless_claude_watcher.py tests/test_claude_rehome_watcher.py tests/test_claude_relocated_cwd.py`, plus every test file that `grep -l workflow_synthesis tests/*.py` lists. Expected: pass.
- [ ] Commit as `feat(projectless): map Claude Code transcripts of a session folder to the projectless project`.

### Task 7. Claude Code boot sync

**Files:** modify `src/twicc/providers/claude_code/initial_sync.py`; create `tests/test_projectless_claude_boot_sync.py`.

**Interfaces (produces):**

```python
class ProjectlessRemap(NamedTuple):
    inventory: dict[str, dict[str, Path]]     # same shape; projectless files moved under the key "projectless"
    folders: dict[str, str]                   # session id -> session folder, for the files under that key
    path_updates: tuple[tuple[str, str, str], ...]   # (session id, new relative file path, folder)

def remap_projectless_inventory(inventory: dict[str, dict[str, Path]]) -> ProjectlessRemap
```

- `remap_projectless_inventory` looks only at folders where `claude_folder_may_be_projectless(name)`. One query (chunked by id) loads the Claude Code root rows whose id is a file of these folders (`id`, `project_id`, `file_path`, `projectless_folder`), whatever their project.
  - **The row is the authority for its recorded path, with no file read.** A file whose relative path equals the recorded `file_path` of a row keeps that row's project: under `projectless` with the row's folder for a projectless row; under its folder key for an ordinary row (a lookalike path, already classified).
  - Any other file of these folders is resolved with `claude_transcript_membership`:
    - a folder → under `projectless`;
    - known, no folder → it stays under its folder key;
    - not yet known (no cwd line) and **no row has this id** → the file is removed from the inventory: boot creates no row for it, as the live watcher does. The watcher creates the row at the first event with a cwd;
    - not yet known and a row has this id → it stays under its folder key (the existing move and `foreign` rules decide).
  - **Duplicate ids:** when two files of candidate folders carry the id of one projectless row, the file at the recorded path goes under `projectless`; the other stays under its folder key, where the existing `foreign` rule of `find_moved_sessions` handles it.
  - A projectless file whose row is projectless with another recorded path that no longer exists gives a `path_updates` entry (a move between two session folders while TwiCC was stopped). `sync_all` turns each into `RehomeSessionPayload(Provider.CLAUDE_CODE, session_id, PROJECTLESS_PROJECT_ID, new_file_path, projectless_folder=folder)`.
- `sync_all`: apply the remap after the inventory loop and before `find_moved_sessions`. The key `projectless` is synced like a folder: `sync_project("projectless", …, session_files=remap.inventory["projectless"])`. `projects_to_sync` uses the remapped keys. A move into projectless found by `find_moved_sessions` emits its `RehomeSessionPayload` with `projectless_folder=remap.folders[session_id]`.
- `sync_project`: a new row of the projectless key gets `projectless_folder=remap.folders[session_id]` (pass the mapping with a new keyword `projectless_folders: dict[str, str] | None = None`).
- **Transcript folder, not project id:** `_sync_session_subagents` and the workflow backfill call `scan_subagents(...)` and `scan_workflow_files(...)` with `claude_transcript_folder(session.file_path)` (for a new row: `file_path.parent.name`). New subagent rows copy the parent's `projectless_folder`.

- [ ] Write the tests with the `tree` / `sync()` pattern of `tests/test_claude_rehome_boot_sync.py`:
  - `test_boot_two_folders_one_project`: two session folders, one transcript each → one `projectless` project, two rows with their folders, no project named after a Claude folder.
  - `test_boot_existing_rows_cost_no_read`: second `sync()` with `claude_transcript_membership` patched to raise → passes.
  - `test_boot_no_false_move`: second `sync()` records no move event and marks nothing stale.
  - `test_boot_lookalike_stays_ordinary`; a second `sync()` does not read its transcript again.
  - `test_boot_header_only_creates_no_row`: a transcript with no cwd line, in a candidate folder → no row and no project at all; a later boot with a cwd line creates the projectless row, never stale.
  - `test_boot_subagents_and_workflows_found`: sidecar and workflow files under the transcript folder → subagent row in `projectless`, workflow run saved.
  - `test_boot_move_between_folders_while_stopped`: the transcript is in another candidate folder, the recorded path is gone → `file_path` and folder updated, not stale.
  - `test_boot_duplicate_id_keeps_recorded_path`: a copy of the transcript in a second candidate folder → the row keeps its path and folder.
  - `test_boot_rebuild_gives_same_result`: delete all rows, `sync()` again → same project and folders (spec scenario 14).
  - `test_boot_stale_when_file_gone`: delete one transcript → that row is stale, the other is not.
- [ ] Run. Expected: fail.
- [ ] Implement.
- [ ] Run `uv run pytest tests/test_projectless_claude_boot_sync.py tests/test_claude_rehome_boot_sync.py`. Expected: pass.
- [ ] Commit as `feat(projectless): group session folders under one project at boot sync`.

### Task 8. Session directory: launch, guards, tools

**Files:** modify `src/twicc/core/session_availability.py`, `src/twicc/agent/base_manager.py`, `src/twicc/asgi.py`, `src/twicc/core/services/send_message.py`, `src/twicc/core/services/session_update.py`, `src/twicc/cli/_drop_request/session_lookup.py`, `src/twicc/providers/claude_code/agent/manager.py`, `src/twicc/terminal.py`, `src/twicc/roots.py`, `src/twicc/agent/system_prompt.py`; create `tests/test_projectless_launch.py`.

**Interfaces:** consumes `session_directory`, `session_folder_of`, `ensure_folder_projected`.

- `writable_session_location` also reads `projectless_folder` and returns it as the directory of a projectless session. This makes every resume that goes through `_start_agent` use the folder.
- **Guard sweep.** Every guard "the project has a directory" on an existing session becomes "the session has a directory": replace `project.directory` / `get_project_directory(project_id)` by `session_directory(session)` at:
  - `session_update.py` `_lookup_session_for_update` (it serves rename, archive, pin, settings, stop, pending questions and process kill) and the launch read near line 411;
  - `cli/_drop_request/session_lookup.py` (the `project_no_directory` check);
  - `send_message.py` `_send` (the check and the `send_to_session` call);
  - `asgi.py` `_handle_send_message_admitted`, existing-session branch;
  - `manager.py` `_send_saved_content`, `adopt_running_hybrid_sessions`, `_apply_pending_settings_now`.

  A query that uses `.only(...)` or `.values(...)` on the session must add `projectless_folder`. Then grep `project_no_directory`, `get_project_directory(` and `project.directory` in `src/twicc/` and check each remaining hit against the rule.
- `_start_agent`: when `is_projectless(project_id)` and `folder := session_folder_of(cwd)`, run `os.makedirs(folder, exist_ok=True)` and `await ensure_folder_projected(folder, self.provider)` before `_check_launch_directory` (only the launching provider's entry is written). `_start_agent` runs under the manager lock. A creation has already projected its folder outside that lock (task 10), so this call is one row read. It writes only for a folder that never went through a TwiCC creation with this provider (a session made by the provider CLI, then resumed in TwiCC): one Codex process start under the lock, once per folder. Accepted. The `cwd` itself is not created when it is a subdirectory (a cron restart uses `Session.cwd`): the existing check handles it. A projectless session with no folder has `cwd=None` and fails with the existing "working directory missing" start error. The root is never created here.
- `get_terminal_cwd`: for a session of the projectless project, the candidates are `git_directory`, then `projectless_folder`. For the projectless project without a session row, keep the existing fallback (`~`); the interface never opens that terminal (task 17).
- `allowed_base_dirs`: add `session.projectless_folder` when set.
- `_project_descriptor(project_id, *, directory: str | None = None)`: for the projectless project, the text is `projectless (name: Projectless) — <directory>`. `build_dynamic_block`, `compose_addendum` and `mutable_context_fields_from_resolved` accept and forward an optional `projectless_folder`; their callers pass the session folder.
- Plan paths: `compute_base.py` reads `get_project_directory(session.project_id)` to store paths relative to the project. For a projectless session the value is `None`, so paths stay absolute. No change.

- [ ] Write `tests/test_projectless_launch.py` (pattern of `tests/test_send_message_row_project.py`):
  - `test_resume_uses_folder`: `send_to_session` of a projectless row reaches the manager with `cwd == folder`.
  - `test_update_and_stop_accept_projectless`: rename, archive and stop of a projectless session succeed (no `project_no_directory`); the CLI lookup of `session_lookup.py` accepts it.
  - `test_folder_recreated_before_launch`: folder removed → `_start_agent` creates it; `launch_directory_failure` is not raised.
  - `test_cron_cwd_in_subdirectory`: `cwd = <folder>/sub`, folder removed → the folder is created; the missing subdirectory gives the existing start error.
  - `test_no_folder_is_a_start_error`: `cwd=None` → start error, and the root is not created.
  - `test_first_launch_projects_trust_once`: the first start of a manager writes its provider's entry and sets its flag; a second start writes nothing; the other provider's flag stays false.
  - `test_terminal_cwd_is_folder`.
  - `test_file_tree_allows_folder`: `validate_path` accepts a path inside the folder for that session and refuses it for a session of another project.
  - `test_context_block_names_folder`: the `project` line ends with the folder path.
- [ ] Run. Expected: fail.
- [ ] Implement.
- [ ] Run `uv run pytest tests/test_projectless_launch.py tests/test_send_message_row_project.py tests/test_agent_start_failure.py tests/test_file_tree.py tests/test_system_prompt_spawned_by.py`. Expected: pass.
- [ ] Commit as `feat(projectless): run each session in its own folder`.

### Task 9. Trust reads

**Files:** modify the call sites listed below; modify `src/twicc/core/services/attachments/target.py`, `src/twicc/views.py` (`commands`); create `tests/test_projectless_trust_reads.py`.

- Sites that hold an agent: pass `directory=<agent cwd>` to `project_is_untrusted`: `claude_code/agent/agent.py` (start, `_resolve_untrusted_now`, `set_permission_mode`), `claude_code/agent/hybrid/agent.py` (start, auto-approve gate), `claude_code/agent/manager.py` (`_hybrid_trust_clamped`), `codex/agent/manager.py` (thread start and resume), `codex/agent/agent.py` (each turn, `_project_untrusted_now`).
- Sites with no agent: read the folder from the session row: `claude_code/ws.py` (`_clamp_setmode_permissions_for_trust`: `directory=Session.projectless_folder`), `cli/_drop_request/settings_resolution.py` (the resolved session object gains `projectless_folder`), `codex/session_move.py` (`directory=target.source_directory`).
- `claude_code/agent/hybrid/launch.py` receives `untrusted` as a parameter: no change.
- `attachments/target.py` `_project_is_trusted(directory)`: a directory inside a session folder uses `folder_trusted(session_folder_of(directory))`.
- `views.commands`: the projectless project returns the global commands only, whatever the trust (the spec: no scan of a session folder).

- [ ] Write the tests:
  - `test_agents_read_folder_decision`: for a Claude Code agent and a Codex agent built with `project_id="projectless"`, `cwd=folder`, the untrusted flag follows `set_folder_trust`.
  - `test_ws_and_settings_resolution_read_row_folder`.
  - `test_no_bare_call`: a test that reads the source files above and fails when a `project_is_untrusted(` call has no `directory=` argument (allow-list: `views.py`, `cli/create_session/command.py`, handled in tasks 9 and 14).
  - `test_attachment_target_in_folder`, `test_attachment_target_in_reserved_folder` (a path with no row follows the setting), `test_commands_global_only`.
- [ ] Run. Expected: fail.
- [ ] Implement.
- [ ] Run `uv run pytest tests/test_projectless_trust_reads.py tests/test_codex_permission_modes.py tests/test_claude_forced_cli_settings.py tests/test_hybrid_launch_bypass_dialog.py tests/test_composer_attachment_target.py`. Expected: pass.
- [ ] Commit as `feat(projectless): apply the folder trust decision to live agents`.

### Task 10. Session creation, refusals, payloads

**Files:** modify `src/twicc/core/services/session_creation.py`, `src/twicc/asgi.py`, `src/twicc/views.py` (`_create_project`, `project_detail`, `home_data`, the bootstrap view, new folder-trust view), `src/twicc/urls.py`, `src/twicc/core/services/project_mutation.py`, `src/twicc/core/services/worktree_creation.py`, `src/twicc/core/services/session_move_targets.py` (`MoveProjectRegistrations.destination`), `src/twicc/core/services/send_message.py`; create `tests/test_projectless_creation.py`, `tests/test_projectless_api.py`.

**Interfaces (produces):**
- Creation payload (WS and drop): `project_id == "projectless"`, optional `projectless_folder: <absolute path>`.
- Order inside `_create_session_from_payload`, for the projectless id:
  1. Refuse `worktree_branch` / `worktree_path`, and `ephemeral`, with `SessionCreationError("project_id", "invalid_project", …)`.
  2. Folder: with `projectless_folder`, it must be an existing directory and equal `session_folder_of` of itself, else `SessionCreationError("project_id", "projectless_folder_not_found", …)`. Without it, `reserve_session_folder()` (no write).
  3. The project row comes from `ensure_projectless_project_sync()` under the write lock. `cwd` is the folder path. `directory` in the payload is ignored.
  4. All existing validations run with that `cwd` (spawn tree, title, settings, hidden constraints, attachment plan).
  5. After the last validation and **before the first stash** (`set_pending_title`, `set_pending_agent_settings`, about line 455): for a reserved folder, `await create_session_folder(path)`; a `FileExistsError` gives `SessionCreationError("project_id", "projectless_folder_conflict", …)`. Then, for a new folder and for a joined one, `await ensure_folder_projected(path, provider)` with the provider of the new session: this place is outside the agent manager lock, so a Codex write (one process start) blocks no other session. Then the stashes run as today, with `set_pending_session_attributes(..., projectless_folder=path)` (the Claude Code watcher reads it, task 6).

  A creation refused at step 4 therefore leaves no folder, no row and no stash. A failure of `manager.create_session` itself leaves an empty folder and its row (accepted: TwiCC never deletes a session folder).
- For any other project id, the existing `directory` hint branch (`register_project(pid, directory=d)`) refuses a directory where `is_at_or_inside_root(d)` with `invalid_project`: a forged payload must not register an ordinary project inside the root.
- WS `send_message`, new session with `project_id == "projectless"`: skip the `get_project_directory` check; the service allocates. The handler builds its creation payload key by key (`asgi.py`, the `payload = {…}` dict before `create_session_from_payload`): add `"projectless_folder": content.get("projectless_folder")`, so a frame can join an existing folder (task 17 uses it). The service validates the value (step 2).
- The `/api/bootstrap/` response gains `"projectless_root": <projectless_root()>`.
- `home_data` response gains `"projectless": {"trusted_folders": [<path>, …]}`: the paths of the trusted rows only. A folder absent from the list is untrusted.
- `GET /api/projectless/folder-trust/?session_id=<id>` → `{"path", "trusted", "session_count"}`. `POST` with `{"session_id", "trusted": bool}` → `set_folder_trust`, same response. Unknown or non-projectless session, or a session with no folder → 404. No CLI command uses these views.
- Project creation is refused when `is_at_or_inside_root(directory)`: `views._create_project` (`ui_error`, key `backend.projects.projectless_directory`), `create_project_from_payload` (`ProjectMutationError("DIRECTORY", "projectless_directory", …)`), `create_worktree_from_source` and `adopt_existing_worktree` (same code on the worktree path), `MoveProjectRegistrations.destination` (`MoveTargetError("invalid_target")`).
- `project_detail` (`PUT /api/projects/projectless/`): only `default_provider` and `default_agent_settings` are accepted; any other field is refused with `ui_error` (key `backend.projects.projectless_read_only`).
- **Read-only root project** (spec §4.2 "The root itself"): a project whose `directory` equals `projectless_root()` stays an ordinary, visible project. It cannot receive a message: `send_message.py` and the WS handler answer `project_read_only` (key `backend.sessions.project_read_only`), and a creation in it is refused with the same code. `_picker_projects` (move targets) excludes it. Nothing else changes for it: its name, color and archive state stay editable; only its trust decision is refused (task 3).

- [ ] Write `tests/test_projectless_creation.py` (pattern of `tests/test_tree_detached_creation.py`):
  - `test_new_folder`: payload with the id only → `manager.create_session` receives `project_id="projectless"` and a `cwd` that is a new 6-character folder; the folder and its row exist; the pending attributes carry the folder.
  - `test_join_folder`: payload with an existing folder → same `cwd`, no new directory.
  - `test_ws_frame_forwards_folder`: a WS `send_message` frame for a new projectless session with `projectless_folder` → `create_session_from_payload` receives the key (patch the service and read its payload argument).
  - `test_join_missing_folder_refused`, `test_join_root_or_subdirectory_refused`, `test_worktree_keys_refused`, `test_ephemeral_refused`.
  - `test_refused_creation_leaves_nothing`: an invalid title → the root has no child, the table is empty and no pending title or settings is stashed.
  - `test_directory_hint_inside_root_refused`: an ordinary project id with `directory=<root>/x` → `invalid_project`, no project row.
  - `test_uses_projectless_defaults`: `default_provider` and `default_agent_settings` of the projectless row apply to a creation with no explicit setting.
- [ ] Write `tests/test_projectless_api.py`: project creation refusals (REST, drop payload, worktree), `PUT` field restriction, bootstrap and `home_data` shapes, folder-trust `GET`/`POST`, read-only root project (send and creation refused, absent from move targets, trust decide refused).
- [ ] Run. Expected: fail.
- [ ] Implement.
- [ ] Run `uv run pytest tests/test_projectless_creation.py tests/test_projectless_api.py tests/test_tree_detached_creation.py tests/test_session_move_targets.py tests/test_core_ui_messages.py`. Expected: pass.
- [ ] Commit as `feat(projectless): create sessions in a new or shared session folder`.

### Task 11. Move: source and destination

**Files:** modify `src/twicc/core/services/session_move_targets.py`, `src/twicc/core/services/session_move.py`, `src/twicc/core/services/session_move_command.py`, `src/twicc/core/services/session_move_socket.py`, `src/twicc/providers/session_move.py`, `src/twicc/providers/claude_code/session_move.py`, `src/twicc/providers/claude_code/agent/move_recovery.py`; extend `tests/test_session_move_targets.py`, `tests/test_session_move_service.py`, `tests/test_session_move_providers.py`.

**Interfaces (produces):**

```python
class MoveTarget(NamedTuple):
    ...                                   # the six existing fields
    source_slot: str | None = None        # Claude Code transcript folder of a projectless source

async def recorded_move_target(session_id: str, provider: Provider, source_id: str, destination_id: str) -> MoveTarget
```

- `require_move_target`: for a projectless source, `source_directory` is `session.projectless_folder` (realpath) and, for Claude Code, `source_slot = claude_transcript_folder(session.file_path)`. A projectless session with no folder is `session_unavailable`. `_saved_root`: add `projectless_folder` to `.only(...)`.
- Claude Code `_transcript_location`: the slot is the source when it equals `target.source_slot or target.source_id`.
- `classify_directory`: a directory is the source also when the source is projectless and `session_folder_of(directory) == target.source_directory` (the agent can run in a subdirectory of its folder).
- `recorded_move_target` builds a target from project rows, as `move_recovery.confirmed_project` and `session_move._reconcile_move` do today, and for a projectless source fills `source_directory` and `source_slot` from the session row **while the row is still in projectless**. After the re-home, they stay `None`: the destination checks still work, a source check answers `other`. Use it at these two sites and in `read_move_target`'s fallback.
- `_picker_projects` excludes the projectless project by id. `move_session_from_payload` answers `projectless_destination` (new entry in `_MESSAGES`) when the requested project is the projectless id or a path at or inside the root. The WS `preview`/`start` with that destination answer `invalid_target`.
- Trust of a projectless source: `_snapshot` builds the source `ProjectTrustRow` from the folder decision (explicit `trust`, no propagation); `preview_target` calls `resolve_project_trust(source_id, directory=target.source_directory)`. `_reconcile` uses the same directory.
- The re-home that follows the move clears `projectless_folder` (task 4). The folder and its row stay.

- [ ] Add tests:
  - `test_projectless_never_a_target`: absent from `move_targets`; `require_move_target` to it raises `invalid_target`.
  - `test_projectless_source_target`: `source_directory` is the folder; `source_slot` is the transcript folder for Claude Code, `None` for Codex.
  - `test_claude_locates_projectless_source` (`tests/test_session_move_providers.py`): `_transcript_location` returns `source` before the move and `destination` after it.
  - `test_classify_subdirectory_of_folder_is_source`.
  - `test_recorded_target_after_rehome`: source fields `None`; `locate_session` still answers `destination`.
  - `test_command_refuses_projectless_destination` (id and path forms).
  - `test_source_trust_is_folder_decision`: untrusted folder → trusted destination gives the existing warning state; trusted folder → no warning.
  - `test_move_out_keeps_other_sessions`: two rows share a folder; one moves; the other keeps project and folder.
- [ ] Run. Expected: fail.
- [ ] Implement.
- [ ] Run `uv run pytest tests/test_session_move_targets.py tests/test_session_move_service.py tests/test_session_move_socket.py tests/test_session_move_flow.py tests/test_session_move_providers.py tests/test_session_move_gate.py`. Expected: pass.
- [ ] Commit as `feat(session-move): move a projectless session into a project`.

### Task 12. Copy engine

**Files:** create `src/twicc/core/services/projectless_copy.py`, `tests/test_projectless_copy.py`.

**Interfaces (produces):**

```python
NEW_ENTRY_LIMIT = 2000

class CopyEntry(NamedTuple):
    path: str            # relative to the session folder, "/" separators
    kind: str            # "file" | "directory"
    status: str          # "new" | "conflict" | "excluded"
    reason: str | None   # for "excluded": "symlink" | "vcs" | "type_clash"

class CopyPreview(NamedTuple):
    target: str                      # resolved absolute target directory
    entries: tuple[CopyEntry, ...]   # depth-first, directories before their children, sorted by name
    new_count: int                   # total number of "new" files
    truncated: bool                  # some "new" entries are not in `entries`
    empty: bool                      # the session folder has no entry at all

class CopyReport(NamedTuple):
    copied: tuple[str, ...]
    overwritten: tuple[str, ...]
    skipped: tuple[str, ...]         # conflicts not selected
    excluded: tuple[str, ...]
    error: str | None                # set when the copy stopped early

class CopyError(Exception):          # .code: "copy_target_outside" | "copy_target_invalid" | "copy_failed"; .report
COPY_ERROR_CODES = frozenset({"copy_target_outside", "copy_target_invalid", "copy_failed", "copy_not_available"})

def folder_has_entries(source: str) -> bool
def resolve_copy_target(destination_directory: str, target: str | None) -> str
def preview_copy(source: str, destination_directory: str, target: str | None) -> CopyPreview
def execute_copy(source: str, destination_directory: str, target: str | None, *,
                 overwrite: frozenset[str] = frozenset(), overwrite_all: bool = False,
                 cancelled: threading.Event | None = None) -> CopyReport
```

- `resolve_copy_target`: `target` empty → the destination directory. A relative `target` is joined to it. The `realpath` of the result must be the `realpath` of the destination directory or inside it, else `copy_target_outside`. An existing non-directory → `copy_target_invalid`. A missing target is valid; `execute_copy` creates it.
- The walk uses `os.scandir` and never follows a link. Excluded and not descended into: a symlink (`symlink`), a directory whose name is in `VCS_DIRECTORY_NAMES` (`vcs`), an entry that is a file on one side and a directory on the other (`type_clash`). An excluded directory is one entry.
- A file is a `conflict` when a file exists at the same relative path under the target. A directory is never a conflict.
- **Preview size.** The walk is always complete. `entries` always holds every `conflict` and every `excluded` entry, with their parent directories: each needs its own line. `new` files are listed up to `NEW_ENTRY_LIMIT`; beyond it, `truncated` is true and `new_count` gives the total. (A session folder can hold a dependency tree of tens of thousands of files.)
- `execute_copy` recomputes the statuses at run time. It copies `new` files with `shutil.copy2` and creates directories as needed. It overwrites a conflict only when `overwrite_all` or its path is in `overwrite`. So a file that became a conflict after the preview is skipped. Between two files it checks `cancelled` and stops with the partial report. On `OSError` it raises `CopyError("copy_failed")` with the partial report. There is no rollback and no size limit. The source is never modified.

- [ ] Write `tests/test_projectless_copy.py` (plain `tmp_path`):
  - `test_preview_new_and_conflict`, `test_preview_excludes_symlink_file_and_dir` (a link to a file outside and a link to a directory), `test_preview_excludes_git_directory`, `test_preview_type_clash_both_ways`, `test_preview_empty`.
  - `test_preview_truncates_new_files_only`: `NEW_ENTRY_LIMIT + 5` new files and 3 conflicts → the 3 conflicts are present, `truncated` true, `new_count` exact.
  - `test_execute_copies_tree_and_keeps_source`, including the files a truncated preview did not list.
  - `test_execute_skips_unselected_conflict`, `test_execute_overwrites_selected`, `test_execute_overwrite_all`.
  - `test_execute_conflict_after_preview_is_skipped`: create the destination file between preview and execute, with `overwrite` built from the preview.
  - `test_target_subfolder_is_created`, `test_target_outside_refused` (`../x`, an absolute path elsewhere, a symlinked directory that leaves the destination), `test_target_is_a_file_refused`.
  - `test_failure_reports_partial_copy`: an unwritable target subdirectory → `CopyError`, `report.copied` lists the files already done.
  - `test_cancel_stops_between_files`.
- [ ] Run. Expected: fail.
- [ ] Implement.
- [ ] Run `uv run pytest tests/test_projectless_copy.py`. Expected: pass.
- [ ] Commit as `feat(projectless): add the file copy engine for session moves`.

### Task 13. Copy in the move flow

**Files:** modify `src/twicc/core/services/session_move.py`, `src/twicc/core/services/session_move_socket.py`, `src/twicc/core/services/session_move_command.py`, `src/twicc/core/services/session_update.py` (`UpdateSessionResult`), `src/twicc/drop_requests_watcher.py`, `src/twicc/cli/_drop_request/output.py`, `src/twicc/cli/__init__.py` (`_session_move`), the five catalogs; extend `tests/test_session_move_service.py`, `tests/test_session_move_socket.py`; create `tests/test_session_move_copy_cli.py`.

**Interfaces (produces):**

```python
REPORT_LIST_LIMIT = 200       # paths per list in a WS frame

class CopyRequest(NamedTuple):
    target: str | None
    overwrite: frozenset[str] = frozenset()
    overwrite_all: bool = False

def start_move(owner, request_id, preview, edit, *, reapply=False, after_turn=False,
               on_change=None, admit=None, copy: CopyRequest | None = None)
# MoveOperation gains: copy: CopyRequest | None = None, copy_report: CopyReport | None = None
```

- `_execute`: when `op.copy` is set, run `execute_copy(target.source_directory, target.destination_directory, …)` in a thread **after the last revalidation and before `op.control_started = True`** (one place, about lines 506–514). The turn is over at that point, so files written during it are included.
  - A `CopyError` stores its report in `op.copy_report` and raises `MoveError(error.code)`.
  - A copy request for a source that is not projectless raises `MoveError("copy_not_available")`.
  - A cancellation during the copy sets the `cancelled` event; the partial report is kept.
  - A copy can be long. After it, run the same revalidation again (the checks of lines 506–509) before `op.control_started = True`. A failure there keeps the report.
  - Reconciliation-only runs and `reapply` runs never copy. A `reapply` run (the answer to a `needs_trust` challenge, which the provider gives after the copy) inherits `copy_report` from the operation whose challenge it answers, so the final success carries the report.
- `_run`: a `MoveError` whose code is in `COPY_ERROR_CODES` gives the phase **`failed`** (today every `MoveError` but a cancellation gives `changed`). `known` stays true: the provider was not asked.
- WS:
  - The `preview` body gains `"copy": {"available": bool}`: true when the source is projectless and `folder_has_entries(source)`.
  - New action `session_move_copy_preview`, extra keys `destination_id`, `target`. Body: `{"phase": "copy_preview", "destination_id", "target", "entries": [{path, kind, status, reason}], "new_count", "truncated"}`. Errors use `_error` with the copy codes. The walk runs in a thread (`asyncio.to_thread`), never on the event loop.
  - `start` accepts `copy: {"target": str | null, "overwrite": [str]}`. Add the key to `FIELDS`. Validate types; a bad shape is `invalid_move`.
  - `snapshot(op)` adds, when the operation has a report: `"copy_report": {"copied": [...], "copied_count", "overwritten": [...], "overwritten_count", "skipped": [...], "skipped_count", "excluded": [...], "excluded_count"}`. Each list holds at most `REPORT_LIST_LIMIT` paths; the counts are exact.
  - Add four entries to `ERROR_KEYS`, with single-word suffixes like the existing ones: `copy_target_outside` → `outside`, `copy_target_invalid` → `folder`, `copy_failed` → `copy`, `copy_not_available` → `nocopy`. This task adds the four `backend.sessionMove.<suffix>` messages to the five catalogs.
- Command (`move_session_from_payload`): new keys `copy_files: bool`, `copy_to: str | None`, `overwrite: bool`. They are accepted only when `current_origin()` has `actor == ACTOR_USER` and `via == VIA_CLI`. Any other caller that sets one gets `copy_not_allowed` (new `_MESSAGES` entry). `copy_to` or `overwrite` without `copy_files` is `invalid_move`. `UpdateSessionResult` gains `status_extra: dict | None = None`; the command fills `{"copy": {"copied": [...], "overwritten": [...], "skipped": [...], "excluded": [...]}}` with the full lists, **on success and on failure** (a copy failure, or a provider failure after the copy).
  - `projectless_destination` and `copy_not_allowed` are entries of the CLI message map `_MESSAGES` (plain English, like its other entries). They need no catalog key.
  - The origin is an audit value, not a security boundary (`src/twicc/request_origin.py`). This check stops every honest caller, which is the spec's intent: TwiCC offers agents no copy tool.
- **The report must reach the CLI output.** Today `drop_requests_watcher.py` merges `status_extra` into the status only on success, and `cli/_drop_request/output.py` copies only whitelisted keys:
  - `drop_requests_watcher.py`: merge `status_extra` into the `rejected` status too, next to `errors`;
  - `output.py`: add `copy` to `_OPTIONAL_FIELDS`, and emit it for a rejected outcome as well.
- CLI: `--copy-files`, `--copy-to TEXT`, `--overwrite` on `session move`. They appear in RPC and MCP schemas; the service refuses them there (the help text says "human CLI only"). The command waits `--timeout` seconds (default 90). A copy longer than that ends the wait with `timeout`; the move continues and its report is not printed (accepted: the help text of `--copy-files` says to raise `--timeout` for a large folder).

- [ ] Add tests:
  - `test_copy_runs_before_provider_move`: the adapter mock asserts the destination file exists when `move_session` is called.
  - `test_copy_failure_stops_move`: `execute_copy` raises → phase `failed`, code `copy_failed`, adapter never called, report kept.
  - `test_other_move_errors_keep_their_phase`: a non-copy `MoveError` still gives `changed`.
  - `test_copy_after_turn_includes_late_files`: a file written while the operation waits is copied.
  - `test_copy_refused_for_project_source`; `test_reapply_never_copies_and_keeps_report`: copy, then `needs_trust`, then `reapply` → `execute_copy` ran once; the final snapshot has the report.
  - `test_revalidation_after_copy`: the destination becomes invalid during the copy → the provider is not asked; the report is kept.
  - `tests/test_session_move_copy_cli.py`: the final CLI JSON of `session move --copy-files` has the `copy` lists on success, and on a `copy_failed` rejection next to `errors`.
  - `test_command_copy_human_cli_only`: origins `agent/cli`, `agent/mcp_internal`, `external/mcp_external`, `user/rpc` → `copy_not_allowed`; `user/cli` → accepted; `status_extra["copy"]` lists the files.
  - Socket: `test_preview_reports_copy_available`, `test_copy_preview_frame`, `test_start_with_copy`, `test_start_rejects_bad_copy_shape`, `test_snapshot_report_lists_and_counts` (250 copied files → 200 listed, `copied_count` 250).
- [ ] Run. Expected: fail.
- [ ] Implement.
- [ ] Run `uv run pytest tests/test_session_move_service.py tests/test_session_move_socket.py tests/test_session_move_flow.py tests/test_mcp_tools.py tests/test_ui_messages.py`. Expected: pass.
- [ ] Commit as `feat(session-move): copy the files of a projectless session on request`.

### Task 14. CLI, RPC, MCP

**Files:** modify `src/twicc/cli/_drop_request/project.py`, `src/twicc/cli/create_session/command.py`, `src/twicc/cli/create_project.py`, `src/twicc/cli/update_project/command.py`, `src/twicc/cli/create_workspace.py`, `src/twicc/cli/update_workspace.py`, `src/twicc/mcp/descriptions.py`; create `tests/test_projectless_cli.py`.

**Interfaces (produces):**

```python
# cli/_drop_request/project.py
class ProjectlessTarget(NamedTuple):
    folder: str | None      # None = allocate a new folder

def resolve_projectless(value: str | None, *, flag: bool, caller_folder: str | None) -> ProjectlessTarget | None
```

- `derive_project_id` and `resolve_project`, before any other rule: the exact value `projectless` gives the projectless id; after the cwd default and `realpath`, a directory where `is_at_or_inside_root(path)` gives the projectless id (`directory=None`). So every project argument (`project`, `projects get`, `sessions`, `sessions stop`, `sessions wait-reply`, `artifacts`, `share`, `timeline`, `search`, `info`) accepts both forms.
- `resolve_projectless` implements the table of spec §4.4:

  | Input | Result |
  |---|---|
  | `flag` | `ProjectlessTarget(None)` |
  | value `projectless`, or a path equal to the root | `ProjectlessTarget(caller_folder)` |
  | a path inside a session folder (given, or the cwd default) | `ProjectlessTarget(session_folder_of(path))` |
  | anything else | `None` |

- `create-session`: new option `--projectless` (`typer.Option(False, "--projectless", help=…)`). `--projectless` with `--project`, `--worktree-branch` or `--worktree-path` → `emit_error(..., code=2)`.
  - **Caller.** `caller_folder` is the `projectless_folder` of the session that `resolve_current_session()` returns, when that session is projectless. It is the same call and the same source as the automatic `spawned_by` of this command, in CLI, RPC and MCP modes. Move that call before the project resolution and reuse its result for both.
  - For a `ProjectlessTarget`: skip the `invalid_project` check, read the default provider and defaults with the projectless id, compute `untrusted` as `not folder_trusted(folder)` (or `not default_folder_trust()` for a new folder), and submit `project_id="projectless"`, `projectless_folder=<folder or absent>`, no `directory`.
- `create-project`: local refusal `ValidationError("DIRECTORY", "projectless_directory", …)` when the resolved directory is at or inside the root.
- `update-project` (and its `settings` sub-command), `create-workspace --add-project`, `update-workspace --add-project/--remove-project`: local refusal `ValidationError(<field>, "projectless_project", …)`.
- `MCP_DESCRIPTIONS["create-session"]`: one sentence on `--projectless` and on joining the caller's folder.

- [ ] Write `tests/test_projectless_cli.py` (fixtures `data_dir` / `submitted` of `tests/test_cli_attach.py`; for API mode, the runner pattern of `tests/test_cli_lookup_items.py`):
  - `test_flag_new_folder`: payload has the projectless id and no `projectless_folder`.
  - `test_reserved_id_from_human_is_new_folder`; `test_reserved_id_from_projectless_caller_joins`; `test_root_path_from_projectless_caller_joins`; `test_path_inside_folder_joins`; `test_cwd_default_inside_folder_joins`; `test_cwd_default_outside_is_unchanged`; `test_flag_from_projectless_caller_is_new_folder`.
  - `test_mcp_caller_with_own_cwd_joins` and `test_mcp_caller_with_reserved_id_joins` through `mcp_server.dispatch_tool(..., session_id=…)`.
  - `test_flag_conflicts`: with `--project`, with `--worktree-branch`.
  - `test_project_argument_accepts_reserved_id_and_paths`: `project projectless`, `sessions --project projectless`, `sessions --project <folder path>`, `search --project projectless`, `timeline --project projectless`, `artifacts --project projectless` resolve to the projectless id (not `-projectless`); the `search` case returns only projectless sessions.
  - `test_create_project_refused`, `test_update_project_refused`, `test_workspace_commands_refused`.
  - `test_project_payload_has_marker`: `project projectless` output has `"projectless": true`.
- [ ] Run. Expected: fail.
- [ ] Implement.
- [ ] Run `uv run pytest tests/test_projectless_cli.py tests/test_cli_attach.py tests/test_mcp_tools.py tests/test_listing_compatibility.py tests/test_cli_lookup_items.py`. Expected: pass.
- [ ] Commit as `feat(cli): create and address projectless sessions`.

### Frontend rule for tasks 15–19

Many frontend tests compile a component and inject its imports from a fixed map (`frontend/tests/helpers/scrollerComponentHarness.js` throws `Missing dependency <path>`), or evaluate a getter with a fixed scope. A new import in `App.vue`, `SettingsPopover.vue`, `SessionListItem.vue`, `SessionMoveDialog.vue`, `ProjectList.vue`, `ProjectCard.vue`, `ProjectSelectOptions.vue`, `NewSessionProjectPicker.vue`, `ProjectDetailNavList.vue` or the display-name getter breaks them. **Each of tasks 15–19 ends with `cd frontend && npm test` (whole suite) and updates the harness maps it breaks.** Known ones: `SessionMoveDialog.flow.test.js` (import map), `components/project/projectActivityUi.test.js` and `homeCardCosts.test.js` (scopes), `stores/projectDisplayName.test.js` (getter scope).

### Task 15. Frontend foundation, icon, i18n

**Files:** modify `frontend/src/constants.js`, `frontend/src/main.js`, `frontend/src/stores/data.js`, `frontend/src/stores/settings.js`, `frontend/src/utils/projectIcon.js`, `frontend/src/utils/projectLists.js`, `frontend/src/utils/projectActivity.js`, `frontend/src/utils/ephemeralSessions.js`, `frontend/src/providers/utils/path.js`, `frontend/src/components/project/ProjectMark.vue`, `frontend/src/composables/useTrustGate.js`, `frontend/src/composables/useWebSocket.js`, `frontend/src/composables/useSessionAgentSettings.js`, `frontend/src/components/message/MessageInput.vue`, the five catalogs, `docs/i18n-glossary.md`, `src/twicc/android_push/messages.py`, `src/twicc/external_notifications.py`, `android/i18n/messages.json` and the files its generator writes, `tests/test_android_push_messages.py`; create `frontend/src/utils/projectless.js`, `frontend/src/utils/projectless.test.js`, `frontend/src/utils/projectlessIcon.js`, `frontend/src/stores/projectlessStore.test.js`, `frontend/public/icons/projectless.svg`.

**Interfaces (produces):**

```js
// constants.js
export const PROJECTLESS_PROJECT_ID = 'projectless'      // also add 'projectlessTrustByDefault' to SYNCED_SETTINGS_KEYS

// utils/projectless.js — pure
export function isProjectlessProjectId(id)
export function isProjectlessSession(session)              // session?.project_id === PROJECTLESS_PROJECT_ID
export function splitProjectlessPath(path, root)           // { prefix: 'projectless/', rest } or null
export function projectlessDisplayPath(path, root)         // 'projectless/<folder>/…' or null

// utils/projectlessIcon.js
export const PROJECTLESS_ICON_SRC = resolvePublicAssetUrl('icons/projectless.svg')

// providers/utils/path.js
export function setProjectlessRoot(root)                   // module state, set once from bootstrap, before the app mounts
// formatRelativePath(path, baseDir): unchanged signature; a result still inside the root becomes 'projectless/<folder>/…'

// stores/data.js
state.projectless = { root: null, trustedFolders: new Set() }
actions: setProjectlessRoot(root), setProjectlessTrustedFolders(paths), updateProjectlessFolder(path, trusted)
getters: isSessionUntrusted(session), projectlessProject, isSessionTargetProject(project)
```

- **Root**: `main.js` reads `projectless_root` from `/api/bootstrap/` and calls `setProjectlessRoot` (module and store) before the stores initialize. The value never changes during a page life, so tool summaries cached in computeds stay right. The share viewer has no bootstrap: it shows absolute paths (accepted).
- **Trust**: `loadHomeData` stores `projectless.trusted_folders`. The WS frame `projectless_folder_updated` calls `updateProjectlessFolder`.
  - `isSessionUntrusted(session)`: projectless session with a folder → `!trustedFolders.has(session.projectless_folder)`; projectless session with no folder yet (a draft, or a row not yet arrived) → `!settings.projectlessTrustByDefault`; any other session → today's expression, unchanged: `resolveProjectTrust(session.project_id, projects).state !== true` (a project absent from the store stays untrusted).
  - A `projectless_folder_updated` frame missed during a socket gap is repaired by the next `/api/home/` read only (accepted: project trust has the same limit today).
  - `untrustedProjectIds` never contains the projectless id (its `trust` is null; the palette and `ProjectBadge` read that set for the lock icon).
  - Replace the project-trust reads that concern a session by this getter: `useSessionAgentSettings.js`, `_resolveDraftAgentSettings`, `MessageInput.vue`.
  - `ensureProjectTrust('projectless')` returns `{ state: settings.projectlessTrustByDefault }` at once: no request, no dialog. In `MessageInput.vue`, the first-send trust gate block (which re-seeds the permission mode when the gate answers trusted) is skipped for a projectless draft.
  - `ensureProjectTrust(<id of the `projectless_root` project>)` returns `false` at once (the "abort" answer): no request, no dialog, no draft. This one gate stops every creation path that calls it (`useNewSessionCreation`, `create.session`, `create.session-in`, `handleWorktreeResolved` in `App.vue`, `PeerMessageReviewDialog`, `useAndroidShareFlow.js`, the first send of `MessageInput.vue`). The check runs first, before the local resolve.
  - New store action `setDraftProjectlessFolder(sessionId, folder)`: for a projectless draft, it sets `projectless_folder` on the store row. No-op for a session that is not a draft. It does not persist the value (`serializeDraftSession` keeps a fixed field list): its only caller, task 17, sends the draft in the same function. The promoted row then has the folder until the server row arrives, so `isSessionUntrusted` reads the folder decision.
- **No ephemeral projectless session** (the server refuses it, task 10; an ephemeral session leaves no transcript, a projectless one keeps a folder). `MessageInput.vue` hides the ephemeral button and its `AppTooltip` for a projectless draft (both have `v-if="isDraft"` today; both become `v-if="isDraft && !isProjectless"`). `setDraftEphemeral` (`utils/ephemeralSessions.js`) is a no-op for a draft of the projectless project, so no other caller can set the flag. The file `frontend/src/utils/ephemeralSessions.js` is part of this task.
- **Lists**: `getListableProjects` (in `utils/projectLists.js`) excludes the projectless project only. Lists built from it never show it; tasks 16 and 17 add the explicit entries. The ordinary project of the root (`projectless_root`) stays listed. `isSessionTargetProject(project)` is false for that project only (`projectless_root`); it changes no archived or stale rule. New session pickers and the palette add it to their existing filters (task 16).
- **Name**: `getProjectDisplayName` returns `t('project.projectless.name')` for the projectless id **before** it reads `localState.projectDisplayNames`, and never stores it there (that cache is not cleared on a locale change). `computeProjectDisplayName` does the same. Notifications: for the projectless id, `useWebSocket.js` ignores `msg.project_name` and uses `getProjectDisplayName`.
- **Icon**: `resolveProjectIconUrl(projectId, projectsById)` (`utils/projectIcon.js`) returns `PROJECTLESS_ICON_SRC` for the projectless id. It is the one source for `resolvedProjectIcons` and for the command palette. `ProjectMark` renders `<wa-icon :src="iconUrl">` instead of `<img>` when `iconUrl === PROJECTLESS_ICON_SRC`, so the icon follows the text color.
- Settings store: follow the `autoUnpinOnArchive` trace (schema `null`, validator, getter `isProjectlessTrustByDefault`, setter `setProjectlessTrustByDefault`, `collectAllSyncedSettings`).
- Catalog keys of this task (five locales): `project.projectless.name`, `project.projectless.sessions`, `project.projectless.pathPrefixTooltip`, and the `backend.*` keys named in tasks 3 and 10 (`backend.projects.projectless_directory`, `backend.projects.projectless_read_only`, `backend.sessions.project_read_only`, `backend.sessions.projectless_folder_not_found`, `backend.sessions.projectless_folder_conflict`, and the keys of the workspace and project mutation messages for `projectless_project`, when those messages already use a key). Task 13 owns its `backend.sessionMove.*` keys. Glossary: one row "projectless".
- **Android push** (`src/twicc/android_push/messages.py`). Its producer accepts only the keys of `_PARAMETERS`, and a test compares every emitted key with the Android manifest and the compiled catalogs. A project name is plain text there today. Steps:
  - `agent_messages` and `peer_message_messages` get the project id (`info.project_id`, `routing.project_id`; pass it from `external_notifications.py`). For the projectless id, `_project()` returns `ui_message('project.projectless.name')` instead of the name string.
  - Add `'project.projectless.name': ()` to `_PARAMETERS` and the key to `android/i18n/messages.json`.
  - Run `cd frontend && npm run i18n:android:generate`, commit the generated files, then run `npm run i18n:android:check` and `npm run lint:i18n:android`.
  - Add one case to `tests/test_android_push_messages.py` and run that file.
  - Read `android/app/src/main/java/com/twidi/twicc/push/PushPayload.kt` and report what an APK built before this change shows for the unknown key. Do not build an APK: tell the owner that the localized name needs a new build.

- [ ] **Icon choice (blocking, owner decision).** Draw three SVG variants (24×24, `currentColor`, one path set each; none may resemble the `comment` icon or a folder). Show them to the owner as an artifact. Save the chosen one as `frontend/public/icons/projectless.svg`.
- [ ] Write `frontend/src/utils/projectless.test.js`: `splitProjectlessPath` for the folder, a file inside, the root itself (`null`), a lookalike sibling (`null`), a `null` root (`null`); `formatRelativePath` with a root set (inside `baseDir` → relative as today; inside the root but outside `baseDir` → `projectless/…`; no `baseDir` → `projectless/…`; elsewhere → unchanged).
- [ ] Write `frontend/src/stores/projectlessStore.test.js` in the style of `stores/projectDisplayName.test.js`:
  - `isSessionUntrusted`: folder in the set → false; folder not in the set → true; no folder → follows the setting; ordinary session → follows its project trust (`true` → false; `false` or `null` → true); a project absent from the store → true.
  - `ensureProjectTrust` for the root project returns `false` and sends no request.
  - In `frontend/src/utils/ephemeralSessions.test.js`: `setDraftEphemeral(id, true)` leaves `ephemeral` false for a draft of the projectless project, and still sets it for an ordinary draft.
  - `updateProjectlessFolder` adds and removes.
  - `untrustedProjectIds` excludes the projectless id.
  - `listable` excludes the projectless project and keeps the root project; `isSessionTargetProject` is false for the root project and true for an archived project.
- [ ] Extend `stores/projectDisplayName.test.js` (update its injected scope): the projectless name comes from `t`, follows a locale change, and is never cached.
- [ ] Run these three files. Expected: fail, then pass after implementation.
- [ ] Run `cd frontend && npm test && npm run lint:i18n && npm run i18n:android:check && npm run lint:i18n:android`, then `uv run pytest tests/test_android_push_messages.py`. Expected: pass.
- [ ] Commit as `feat(projectless): add the frontend model, icon and translations`.

### Task 16. Selectors

**Files:** modify `frontend/src/views/ProjectView.vue`, `frontend/src/components/project/NewSessionProjectPicker.vue`, `ProjectSelectOptions.vue`, `ProjectTargetSelect.vue`, `ProjectDetailNavList.vue`, `ProjectSelectorRow.vue`, `frontend/src/composables/usePickerScope.js`, `frontend/src/components/app/SearchOverlay.vue`, `AndroidShareDialog.vue`, `frontend/src/components/peer/PeerInboxDialog.vue`, `PeerComposeDialog.vue`, `PeerMessageReviewDialog.vue`, `frontend/src/commands/staticCommands.js`, the message and terminal snippet dialogs (`MessageSnippetsDialog.vue`, `TerminalSnippetsDialog.vue`), `frontend/src/composables/useNewSessionCreation.js`, `frontend/src/utils/projectLists.js`; extend `frontend/src/components/project/NewSessionProjectPicker.test.js`; create `frontend/src/components/project/projectSelectOptionsProjectless.test.js`, `frontend/src/composables/usePickerScopeProjectless.test.js`, `frontend/src/commands/staticCommands.projectless.test.js`, and `frontend/src/utils/projectLists.test.js` if it is absent.

- **Sidebar selector** (`ProjectView.vue`): one `wa-dropdown-item` with value `PROJECTLESS_PROJECT_ID`, `ProjectMark` + `$t('project.projectless.sessions')` + the same `AggregatedProcessIndicator` as a project row, placed after the `ALL_PROJECTS_ID` item and before the workspaces, in both row orders (with and without an active workspace). `handleSelectorSelect` already routes a project id. The trigger label shows the same text when it is the current project.
- **All Projects quick navigation** (`ProjectDetailNavList.vue`): one explicit Projectless entry, first.
- **New session menu** (`NewSessionProjectPicker.vue`): one row with value `PROJECTLESS_PROJECT_ID` right after the `__new_project__` row, hidden in move mode (`moveOptions != null`). It emits `select-project` like any project. The project rows of this picker add `isSessionTargetProject` to their existing filter (the archived and stale rules, and their test, do not change).
- **`ProjectSelectOptions`**: new prop `includeProjectless: Boolean` (default false). When true, the first option is the projectless project. `ProjectTargetSelect` forwards the same prop. Pass it from: `SearchOverlay`, `PeerComposeDialog`, `PeerMessageReviewDialog` (assignment select and new-session target), `AndroidShareDialog`. `PeerInboxDialog` passes it only when `projectIdsWithMessages` has the projectless id (its filter lists only projects that own messages). Do **not** pass it from `WorkspaceManageDialog` or `SessionPicker`.
- **`usePickerScope.js`**: `isSelectableProject(PROJECTLESS_PROJECT_ID)` is true. The dialogs above validate presets and the current selection with it (`PeerComposeDialog.offeredProjectId`, `AndroidShareDialog` default, `PeerMessageReviewDialog` default delivery project), so a projectless choice is kept.
  - `PeerInboxDialog` validates its filter against its own option list: the watcher resets a projectless filter when projectless owns no message any more.
  - The two dialogs that create a session without the composer (`AndroidShareDialog`, the new-session delivery of `PeerMessageReviewDialog`) add `isSessionTargetProject` to their project list, so the root project is not offered.
- **Command palette** (`staticCommands.js`): the project lists go through two pure helpers added to `utils/projectLists.js`: `paletteProjects(projects)` (drops the projectless project) and `sessionTargetProjects(projects)` (also drops the root project). `pickerEntries()` and the direct `data.getProjects` lists use the first; their archived rule does not change.
  - `nav.project` and `create.session-in` get one explicit Projectless row.
  - `create.session-in` and `create.session-in-new-worktree` use `sessionTargetProjects`.
  - `create.session` (new session in the route project) is hidden when the route project is not an `isSessionTargetProject` project. `ProjectView.vue` hides its **New session** button in the same case, and `ProjectSelectorRow.vue` hides its new-session button for the root project.
  - `ui.edit-project`, `ui.archive-project`, `ui.unarchive-project` are hidden when the route project is the projectless id; the `-pick` lists never contain it. A palette command hides through its `when` property.
  - `nav.project-tab.files`, `.git`, `.terminal` are hidden on the projectless project page.
- **Snippet dialogs**: for a projectless session, the default scope is `global` (no project scope exists for it).
- The rail of recent projects (`useRailRecentProjects.js`) gets no entry: it is built from `listable`.
- Artifact bookmarks need no change: their scope is the sidebar scope. Verify by hand in the final check.
- Catalog keys: none new (the rows use `project.projectless.name` / `.sessions`).

- [ ] Extend `NewSessionProjectPicker.test.js`: the row is present in new-session mode, absent in move mode, and selecting it emits `select-project` with `projectless`.
- [ ] Write `projectSelectOptionsProjectless.test.js` (style of `components/project/projectActivityUi.test.js`: evaluate the component script in an injected scope): the option list starts with projectless only with the prop.
- [ ] Write `usePickerScopeProjectless.test.js`: `isSelectableProject('projectless')` is true; an unknown id is still false. The composable imports the stores and `vue-router`, which plain `node --test` cannot load: use the style of `NewSessionProjectPicker.test.js` (strip the imports, evaluate the source with injected `useDataStore`, `useWorkspacesStore` and `useRoute` stubs).
- [ ] Test the two helpers in `frontend/src/utils/projectLists.test.js` (create it if absent): `paletteProjects` drops only the projectless project; `sessionTargetProjects` also drops the root project; both keep archived projects.
- [ ] Add `frontend/src/commands/staticCommands.projectless.test.js` in the style of `staticCommands.displayToggles.test.js` (it matches the source text; `initStaticCommands` cannot run without the stores): `pickerEntries` calls `paletteProjects`; `create.session-in` calls `sessionTargetProjects`; the `when` guards (the only guard property of a palette command) of `ui.edit-project`, `ui.archive-project`, `ui.unarchive-project` and of the three project-tab entries test the projectless id; the `when` guard of `create.session` calls `isSessionTargetProject`.
- [ ] Run these files. Expected: fail, then pass after implementation.
- [ ] Run `cd frontend && npm test && npm run lint:i18n && npm run i18n:android:check`. Expected: pass.
- [ ] Commit as `feat(projectless): offer projectless in the project selectors`.

### Task 17. Session and project display

**Files:** create `frontend/src/components/project/ProjectlessPathText.vue`; modify `frontend/src/components/session/detail/SessionHeader.vue`, `frontend/src/components/session/list/SessionListItem.vue`, `frontend/src/components/session/detail/SessionItemsList.vue`, `frontend/src/components/session/detail/items/codex/PlanImplementationBody.vue`, `frontend/src/utils/ephemeralSessions.js`, `frontend/src/components/project/ProjectEditDialog.vue`, `frontend/src/views/SessionView.vue`, `frontend/src/components/files/FilesPanel.vue`, `FilePickerPopup.vue`, `frontend/src/components/browser/BrowserPane.vue`, `frontend/src/utils/projectRoots.js`, `frontend/src/utils/projectTabs.js`, `frontend/src/components/project/ProjectDetailPanel.vue`, `ProjectDetailHeader.vue`, `ProjectList.vue`, `ProjectCard.vue`, `ProjectSelectorRow.vue`, `ProjectBadge.vue`; extend `frontend/src/utils/projectTabs.test.js`; create `frontend/src/utils/projectRootsProjectless.test.js`.

- `ProjectlessPathText` (prop `path`, optional `emphasizeLast`): renders `<span class="projectless-prefix">projectless/</span>` + the rest when `splitProjectlessPath` matches, else the plain path. The prefix has a distinct color (a design token already used for muted accents) and the tooltip `project.projectless.pathPrefixTooltip`.
- `SessionHeader`: the project row already shows the name and mark through `ProjectBadge`; make its link target the projectless project page. The directory row uses `ProjectlessPathText`; the copy action still copies the absolute path.
- `ProjectBadge`: for the projectless id, no directory tooltip, no lock icon, no parent. `SessionListItem`: the compact dot tooltip is the display name.
- **File roots.** `deriveFileRoots` gets a new input `projectlessFolder`. When set, the first root has the key `projectless-folder` and the label `project.roots.sessionFolder` (next to the other root labels of `buildFileRootLabel`); `gitDirectory` and `cwd` follow when they differ. `deriveFileRoots` has three direct callers plus `fileRootsFromStore`:
  - `fileRootsFromStore` passes `session.projectless_folder`;
  - `FilesPanel.vue` gets a new prop `projectlessFolder`, passed by `SessionView.vue`;
  - `FilePickerPopup.vue` passes `session.projectless_folder`;
  - `ProjectDetailPanel.vue` passes nothing (the projectless page has no Files tab).

  The root menu of `FilesPanel` prints paths with `ProjectlessPathText`.
- **Draft of a projectless session** (`SessionView.vue`): the Files tab and the Terminal tab render an empty state (`session.projectless.noFolderYet`) instead of `FilesPanel` / `TerminalPanel`. `FilePickerPopup` lists nothing. The Git tab follows `hasGitRepo`, unchanged.
- **Browser tab** (`BrowserPane.vue`): the saved-URL menu offers no `project` level for a projectless session.
- `visibleProjectTabs({ hasGitRepo, projectless })` and `directTab(index, { hasGitRepo, projectless })`: for the projectless project, only `timeline` and `stats`. `ProjectDetailPanel` passes the flag and redirects a `files`/`git`/`terminal` route to `timeline`.
- `ProjectDetailHeader`: no archive, unarchive or edit button and no directory row for the projectless project. `ProjectSelectorRow`: no row menu for it.
- Home (`ProjectList.vue`): one `ProjectCard` for the projectless project above the named projects, shown when `sessions_count > 0`. `ProjectCard` hides its menu and directory for it.
- **Root project** (`projectless_root`): it stays an ordinary editable project (name, color, archive). Two differences only:
  - `SessionItemsList.vue` renders a banner in place of `MessageInput` for a main session of this project. Copy the stale banner (`v-else-if` branch with the `stale-banner` classes, placed right after the stale branch) and print `session.projectless.rootReadOnly`. A subagent tab keeps its current behavior.
  - `ProjectEditDialog.vue` hides its trust fields for this project (the server refuses a trust decision for it).
- **"Implement in a new session"** (`PlanImplementationBody.vue`, Codex plan request): it creates a draft and sends the first message itself, without the trust gate. For a projectless source session, the new session joins the source's folder (spec §4.4, child sessions): the plan names files of that folder.
  - After `createDraftSession(projectId)`: `dataStore.setDraftProjectlessFolder(draftId, current.projectless_folder)`.
  - The `send_message` frame gains `projectless_folder: current.projectless_folder ?? null`.
  - A retry must keep the folder. The promoted row stays a draft until the server row arrives, and both retry paths (`FailedSendBanner.vue`, the composer) build a new creation frame through `applyCreationSendMode` (`frontend/src/utils/ephemeralSessions.js`). That function copies `session.projectless_folder` into the payload when the row has one.
  - A source with no folder yet sends `null`: the service then gives a new folder.
- The session menu item **Edit project** is hidden for a projectless session (task 18 adds its replacement).
- Catalog keys: `project.roots.sessionFolder`, `session.projectless.noFolderYet`, `session.projectless.rootReadOnly`.

- [ ] Write the tests: `projectTabs.test.js` (projectless → two tabs; `directTab` never returns files, git or terminal for it); `projectRootsProjectless.test.js` (folder first with the key `projectless-folder`; a draft with no folder → no root; a normal session unchanged).
- [ ] Write `frontend/src/components/session/detail/items/codex/planImplementationProjectless.test.js` (source-text style of `staticCommands.displayToggles.test.js`): the script of `PlanImplementationBody.vue` calls `setDraftProjectlessFolder` with the source's folder, and its `send_message` frame has the key `projectless_folder`.
- [ ] Extend `frontend/src/utils/ephemeralSessions.test.js`: `applyCreationSendMode` adds `projectless_folder` for a draft row that has one, and adds no key for a draft without it.
- [ ] Run. Expected: fail, then pass after implementation.
- [ ] Run `cd frontend && npm test && npm run lint:i18n`. Expected: pass.
- [ ] Commit as `feat(projectless): show projectless sessions and their folder paths`.

### Task 18. Folder trust dialog and Settings section

**Files:** create `frontend/src/components/project/ProjectlessFolderTrustDialog.vue`, `frontend/src/components/settings/ProjectlessSettings.vue`, `frontend/src/components/project/ProjectlessFolderTrustDialog.test.js`; modify `frontend/src/components/session/list/SessionListItem.vue`, `frontend/src/App.vue`, `frontend/src/components/app/SettingsPopover.vue`, `frontend/src/components/app/settingsNavigation.test.js`, `frontend/src/main.js` (only if a `wa-*` component is new to the app).

- Session menu: item `folder-trust` (`session.projectless.folderTrust`, "Folder trust…"), shown for a projectless session that has a folder, at the place of **Edit project**. It dispatches `twicc:open-folder-trust-dialog` with `{ sessionId }`. `App.vue` mounts the dialog once and listens.
- `ProjectlessFolderTrustDialog`: follow the dialog-form rules of `CLAUDE.md` (copy `ProjectEditDialog.vue`: form id, external submit button with `setAttribute('form', …)`, focus in `@wa-after-show`, scoped `wa-*` event handlers, `--width: min(480px, calc(100vw - 2rem))`, errors in `wa-callout variant="danger"`). Title: `session.projectless.folderTrustTitle`. On open: `GET /api/projectless/folder-trust/?session_id=`. Content:
  - the folder path (`ProjectlessPathText`);
  - a two-choice control with the existing labels `project.trust.options.trusted` / `.untrusted`;
  - always, the sentence `session.projectless.folderTrustSessions` (plural message with `{count}`: how many sessions use the folder), and, when `session_count > 1`, `session.projectless.folderTrustAppliesToAll`.

  Save: `POST` with `{ session_id, trusted }`; the store updates from the WS frame.
- Settings: add `{ id: 'projectless', label: t('settings.sections.projectless') }` to `sections` and render `<ProjectlessSettings v-if="activeSection === 'projectless'">`.
  - A `wa-switch` bound to `projectlessTrustByDefault` (`settings.projectless.trustByDefault.label`, hint `.hint`: applies to new folders only), with the `setting-group` / `setting-after-label` markup.
  - `ProjectAgentDefaultsSection` with `:project="store.projectlessProject"` and a Save button that sends its `getChangedFields()` in `PUT /api/projects/projectless/`.

- [ ] Write `ProjectlessFolderTrustDialog.test.js` (SSR style of `frontend/src/i18n/dialogErrors.test.js`, `renderToString`): the count sentence is always present; the "applies to all" sentence appears only when `session_count > 1`; the two choices use the existing trust labels.
- [ ] Update `settingsNavigation.test.js` for the new section.
- [ ] Run these two files. Expected: fail, then pass after implementation.
- [ ] Run `cd frontend && npm test && npm run lint:i18n`. Expected: pass.
- [ ] Commit as `feat(projectless): edit folder trust and projectless defaults`.

### Task 19. Copy in the move dialog

**Files:** create `frontend/src/components/session/SessionMoveCopySection.vue`, `frontend/src/components/session/CopyPreviewTree.vue`, `frontend/src/utils/copyPreviewTree.js`, `frontend/src/utils/copyPreviewTree.test.js`; modify `frontend/src/composables/useSessionMove.js`, `frontend/src/components/session/SessionMoveDialog.vue`, `frontend/src/App.vue` (success toast); extend `frontend/src/composables/useSessionMove.test.js`, `frontend/src/components/session/SessionMoveDialog.flow.test.js` (import map).

**Interfaces (produces):**

```js
// utils/copyPreviewTree.js — pure
export function buildCopyTree(entries)                 // nested nodes { name, path, kind, status, reason, children }
export function conflictPaths(entries)                 // string[]
// useSessionMove state.copy
{ available: false, enabled: false, target: '', entries: [], newCount: 0, truncated: false,
  overwrite: [], loading: false, error: null, report: null }
// useSessionMove API
setCopyEnabled(bool), setCopyTarget(path), toggleOverwrite(path), selectAllOverwrite(), clearOverwrite()
```

**State machine rules** (the composable has one `lookup` request id for targets and preview; a `failed` frame on it closes the dialog flow):
- The copy preview uses its own request id, `copyLookup`.
- A frame with that id never changes `state.phase` or `state.error`. A `copy_preview` frame fills `state.copy`; a `failed` frame sets `state.copy.error` and clears `entries`.
- A frame with an older copy id is dropped.
- `copyLookup` is cleared, with `copy.loading`, at every place that clears `lookup`: `open()`, `disconnect()`, `submit()`, `dismiss()`, `cancel()` and the failure paths. `open()` resets `state.copy` through `initialState()`; there is no separate reset function.
- A copy preview is requested only in phase `ready` with a destination, when: the copy is enabled; the target changes; `setPreview` reaches `state.phase = 'ready'` while the copy is enabled. The last case covers every way back to `ready` (destination change, `changed`, `needs_trust`, a failed start, a reconnect).
- `canSubmit` is false while the copy is enabled and `copy.loading` is true or `copy.error` is set. Unchecking the copy makes the move possible again.
- Every copy preview answer replaces `entries` and clears `overwrite` (the conflicts are recomputed).
- A change of destination resets `copy.target` to the root and keeps `enabled`.
- `state.copy.available` comes from the move preview frame (`copy.available`). The section is hidden when it is false. A preview with `available: false` also sets `copy.enabled` to false and clears `copy.error`, `copy.loading` and `copyLookup` (the source can change while the dialog is open, and a hidden checkbox must never block the move).
- `submit()` adds `copy: { target, overwrite }` to the `start` frame when `enabled`. It is not sent with `reconcile`.
- `state.copy.report` is the `copy_report` of the latest snapshot of a move that is not `succeeded`.
- On `succeeded`, the composable calls `onSuccess(record.destination_id, record.session_id, frame.copy_report ?? null)`. `dismiss()` can run before it, so the toast never reads `state`.

**`SessionMoveCopySection`:**
- A checkbox `session.move.copy.enable` ("Copy the files into the project"), with the source shown by `ProjectlessPathText` (`session.move.copy.from`).
- Target: the current target shown relative to the destination (`session.move.copy.targetRoot` for the root). A button `session.move.copy.chooseFolder` opens a folder chooser built like `FileMoveDialog.vue`: it loads `/api/projects/<destination id>/directory-tree/?directories_only=1` itself and gives `FileTreePanel` the props `tree`, `rootPath`, `lazyLoadFn`, `projectId` and `directoriesOnly` (there is no `api-prefix` prop). A text field `session.move.copy.newSubfolder` appends one new folder name to the chosen folder. The folder is created at copy time, not before.
- `CopyPreviewTree`: an expandable tree with the look of `FileTree.vue`. Its styles are scoped: copy the rules it needs; do not extract a shared stylesheet. A `conflict` row has a `wa-checkbox` `session.move.copy.overwrite`; an `excluded` row is dimmed with its reason (`session.move.copy.excluded.<reason>`, with the reason codes of task 12 as written: `symlink`, `vcs`, `type_clash`). Above the tree: `session.move.copy.selectAll` / `.deselectAll`, shown when there is at least one conflict. When `truncated`: the notice `session.move.copy.truncated` ("{count} more new files are not listed. They are copied too.").
- On `succeeded` with a `copy_report` (third argument of `onSuccess` in `App.vue`), the success toast adds `session.move.copy.done`, a neutral form with three values ("Copied: {copied}. Overwritten: {overwritten}. Skipped: {skipped}."). On a failure with a report, the error block shows `session.move.copy.failedCopied` and `.failedOverwritten` with the listed paths and, when a count exceeds its list, `session.move.copy.andMore`.

- [ ] Write `copyPreviewTree.test.js`: nesting, order, `conflictPaths`, an excluded directory has no children.
- [ ] Extend `useSessionMove.test.js`:
  - `copy.available` from the preview; a preview with `available: false` turns `copy.enabled` off and `canSubmit` follows the ordinary rule;
  - the copy-preview request carries its own id; its answer fills `entries`;
  - a failed copy preview sets `copy.error` and leaves `phase` unchanged;
  - a stale copy answer is dropped;
  - overwrite toggles and select-all; a new answer clears `overwrite`;
  - a destination change resets the target and requests a new copy preview;
  - `start` carries `copy`; `reconcile` never does;
  - `canSubmit` is false while the copy preview loads or has an error, and true again when the copy is unchecked;
  - `disconnect()` clears `copy.loading`, and a copy answer that arrives after it is dropped;
  - a second `setPreview` for the same destination requests a new copy preview;
  - `copy_report` of a `failed` snapshot reaches `state.copy.report`;
  - `onSuccess` receives the `copy_report` as its third argument, after `dismiss()`.
- [ ] Run these two files. Expected: fail, then pass after implementation.
- [ ] Run `cd frontend && npm test && npm run lint:i18n`. Expected: pass.
- [ ] Commit as `feat(session-move): choose the files to copy from a projectless session`.

### Task 20. Skills, docs, final checks

**Files:** modify, under `src/twicc/agent/plugin/twicc/skills/`: `twicc-create-session/SKILL.md`, `twicc-session/move.md`, `twicc-projects/SKILL.md`, `twicc-project/SKILL.md`, `twicc-create-project/SKILL.md`, `twicc-update-project/SKILL.md`, `twicc-create-workspace/SKILL.md`, `twicc-update-workspace/SKILL.md`, `twicc-sessions/list.md`, `twicc-search/SKILL.md`, `twicc-timeline/SKILL.md`, `twicc-artifacts/SKILL.md`, `twicc-share/SKILL.md`; and `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json`, `SKILLS-AND-CLI.md`, `.gitignore`.

- Read `src/twicc/agent/plugin/README.md` first. Bullet lists, one sentence per option, no internal detail.
  - `twicc-create-session`: `--projectless`; a session created from a projectless session without another project joins the caller's folder.
  - `twicc-session/move.md`: a projectless session can move into a project; projectless is never a destination; the copy options are for a human at the CLI.
  - `twicc-projects`, `twicc-project`: the `projectless` field and the reserved id.
  - `twicc-create-project`, `twicc-update-project`, `twicc-create-workspace`, `twicc-update-workspace`: the new refusal codes.
  - `twicc-sessions/list.md`, `twicc-search`, `twicc-timeline`, `twicc-artifacts`, `twicc-share`: `--project projectless`, one line each; the session payload field `projectless_folder` in `twicc-sessions/list.md`.
- `plugin.json`: `0.122.0` → `0.123.0` (new flag: minor).
- `SKILLS-AND-CLI.md`: same facts under the matching headings.
- `.gitignore`: add `/projectless/` next to `/db/` (a development worktree's data directory is its checkout).

- [ ] Edit the files above.
- [ ] Run `uv run pytest tests/test_session_wait_documentation.py tests/test_sessions_wait_reply_documentation.py tests/test_pending_question_documentation.py tests/test_timeline_documentation.py tests/test_mcp_tools.py`. Expected: pass.
- [ ] Run the full suites: `uv run pytest` and `cd frontend && npm test`. Expected: pass. Report any failure with its output.
- [ ] Run `uvx ruff check .` and `cd frontend && npm run lint:i18n && node --test eslint.i18n.test.js && npm run lint:i18n:android && npm run build`. Expected: clean.
- [ ] Ask the owner to apply the migration and restart the dev server. Then check the 18 acceptance scenarios of the spec (§7) in the running application, with both providers for scenarios 1, 7, 11 and 14. Check also by hand: the artifact bookmark scope and the search filter with Projectless selected; a notification of a projectless session shows the localized name. Record each result.
- [ ] Commit as `docs(projectless): document projectless sessions for agents`.
