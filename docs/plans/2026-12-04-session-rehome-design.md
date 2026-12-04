# Session re-home: follow a session that changed project — design

Date: 2026-12-04. Status: design, not implemented.
Review round 1: FAIL (8 important, 15 minor). Round 2: PASS (15 minor). Round 3:
PASS (5 minor, wording). Round 4: PASS (1 minor, wording), answered in this
version.

## 1. Problem

A session belongs to one project. TwiCC derives that project once, when it
first sees the session, and never changes it.

Both providers can now move an existing session to another working directory
(§2.1). The move can come from anywhere: a `/cd` typed in the Claude Code CLI,
a host that sends the `set_cwd` control request, a transcript file moved by
hand, a Codex client that resumes a thread with another cwd.

TwiCC does not follow such a move. After a Claude Code move, the session is
broken in TwiCC: it keeps the old project, and after the next restart it is
marked stale, so no message can be sent to it (§2.2).

This design covers the **reaction**: TwiCC detects that a session changed
project and re-homes it. The **action** (a TwiCC command that asks the provider
to move a session) is a later, separate design. It will rely on this reaction:
the action only asks the provider to move, and the reaction does the rest.

## 2. Facts

### 2.1 Providers

Tested on 2026-12-04 in a worktree with its own provider homes: Claude Code CLI
2.1.332 (bundled with `claude-agent-sdk` 0.2.189), Codex 0.174.0.

**Claude Code**

- A transcript lives at `<claude home>/projects/<project folder>/<session id>.jsonl`.
  Its subagent transcripts live in the sidecar directory
  `<project folder>/<session id>/subagents/`.
- The project folder name is the cwd with every non-alphanumeric character
  replaced by `-`. Two details, read in the bundled CLI: the replacement works
  per UTF-16 unit, so a character outside the BMP gives two dashes; a name
  longer than 200 characters is cut at 200 and gets a `-<hash>` suffix.
  `path_to_project_id` (`src/twicc/paths.py`) replaces per code point and does
  not cut.
- `/cd` (CLI 2.1.169+) and the `set_cwd` control request move the session to a
  new directory. They rename the transcript **and** its sidecar directory into
  the new project folder. The session id does not change. Nothing stays in the
  old folder.
- The move appends a line `{"type":"relocated","sessionId":…,"relocatedCwd":…}`
  to the transcript. `relocatedCwd` is the new working directory.
- The CLI writes the same `relocated` line again later, with its other tail
  metadata lines. It can also write one without a rename, when the new
  directory has the same project folder name.
- `set_cwd` works on a freshly resumed process, without a turn.
- Since CLI 2.1.223, a resume finds a transcript in any project folder. A
  resume from another cwd runs the agent there but leaves the transcript in its
  folder, and writes no `relocated` line.
- A transcript file moved by hand into another project folder resumes normally.
  No `relocated` line exists in that case.
- The `cwd` field of transcript lines follows the process cwd. It changes
  without any move (shell `cd`, worktree entry, resume from another directory).

**Codex**

- A rollout file never moves. Its first line (`session_meta`) holds the cwd of
  the thread at creation, and never changes.
- The thread cwd can change: `cwd` on a turn (applies to that turn and the next
  ones) or `cwd` on a resume (persists even without a turn).
- Each turn writes a `turn_context` line with the thread cwd. A resume writes a
  `thread_settings_applied` line whose `thread_settings.cwd` is the thread cwd.
  `thread_settings_applied` carries the thread id (absent in older histories);
  `turn_context` never does.
- A resume without `cwd` keeps the last cwd of the thread. TwiCC resumes
  without `cwd` (`CodexAgentManager`, `thread_resume_with_policy` call).
- A Codex subagent is its own thread, with its own `session_meta.cwd`.
- A forked rollout replays lines of its parent thread, among them the parent's
  `session_meta` and `turn_context` lines
  (`CodexSessionCompute._latch_fork_fields`, `extract_runtime_fields`).

### 2.2 TwiCC today

Code facts (paths under `src/twicc/`):

- `Session.project` is a non-null FK. `Session.file_path` is unique and is
  written at creation; only the Codex source binding
  (`providers/codex/source_binding.py`) updates it later, and never across
  projects.
- Claude Code: the watcher derives project, session id and path from the event
  path (`ClaudeCodeSessionsWatcher.parse_session_file`). It loads the row by
  session id and reads the event path from the row's `last_offset`
  (`_locked_slice` in `providers/sessions_watcher.py`). It never compares the
  event path or its project with the row.
- Claude Code: a delete event marks the session stale. The flag is cleared by a
  live event that brings no new line (`sync_and_broadcast`), or by boot sync for
  a row found in its own project folder.
- Claude Code boot sync works one project folder at a time (`sync_project` in
  `providers/claude_code/initial_sync.py`). It loads the rows of that project
  only, marks stale the rows with no file in that folder, and treats a file
  whose row belongs to another project as a new session.
- Codex: the watcher derives the project from `path_to_project_id(meta.cwd)` of
  the first line at every event (`CodexSessionsWatcher.parse_session_file`).
  Boot sync does the same for new rows and uses the row's project for existing
  rows. `turn_context.cwd` feeds `Session.cwd` only.
  `thread_settings_applied` is parsed nowhere.
- A project directory has two sources. The first cwd of a root session is
  applied to the session's current project, with no check
  (`ensure_project_directory(session.project_id, first_cwd)` in
  `providers/compute_base.py`, live slice and full compute). Codex boot sync
  sets it from `session_meta.cwd` when it creates a row. Git root, workspace
  auto-add, worktree link and color follow from the directory.
- Claude Code compute reads a cwd from the `cwd` field of lines only. It knows
  the `relocated` type only to classify the line as system noise (item kind).
- Data that copies or depends on the session's project: `DailyActivity` /
  `WeeklyActivity` rows and `Project.total_cost`, `sessions_count`, `mtime`;
  `TimelineEvent.project`; `ArtifactBookmark.project`; the `project_id` stored
  in search documents; `Session.plan_paths` (entries relative to the project
  directory); the `project_id` of each subagent row.
- The statistics pipeline does not fully handle a session whose project
  changed. `prepare_affected_days` (`providers/statistics_prepare.py`) derives
  the days to recompute from the current project of the rows. For the old
  project, only the days still in its in-memory cache are republished. Its older
  days and its `total_cost` keep the session.
- Hide/unhide (`core/services/session_visibility.py`) commits the flag, the
  statistics invalidation and a timeline event in one transaction. Activity
  rows are published later by the statistics consumer. Project counters, search
  and the push to the live agent run after the commit, best-effort.
- Final-message resolution requires the project of an ending event to equal the
  session's project (`resolve_final_messages` in
  `core/services/timeline_final_messages.py`).
- A live agent stores `project_id` and `cwd` at construction
  (`BaseAgent.__init__`). No code updates them later. Timeline events and
  process-state frames of the agent use this copy. Runtime trust checks read it
  at each access; the trust clamp of the launch is resolved once, at start.
- Launch paths of an existing session, and their directory source:

  | Path | Source today |
  |---|---|
  | UI send (`send_message` handler in `asgi.py`) | directory of the project id **sent by the client**, no check against the row |
  | CLI/MCP send, auto-resume (`core/services/send_message.py`) | directory of the row's project |
  | Hybrid CLI adoption at boot (`ClaudeCodeAgentManager`) | directory of the row's project |
  | Restart of a live Claude Code agent for pending settings | `project_id` and `cwd` of the live agent |
  | Cron restart (`providers/claude_code/cron_restart.py`) | `Session.cwd` |

- A live idle agent receives a new message in its existing process; no
  directory is resolved then.
- The mutable context block recomputes the `project` line at each turn
  (`agent/system_prompt.py`): an agent learns a new project at its next message.
- Routes nested under a project return "not found" when the session is not in
  that project.
- Frontend: sessions are a flat map by id; lists derive from
  `session.project_id`. `SessionView.vue` assumes `session.project_id` never
  changes. Code comments in IndexedDB use `projectId` as the first part of
  their key (`frontend/src/utils/draftStorage.js`).

Observed in the worktree after a Claude Code move (by `set_cwd`, and by a
manual file move):

- New lines are still ingested, because the offset lives on the row.
- The row keeps the old project and the old `file_path`. The new project is
  created with no directory and no session.
- The watcher logs a `FileNotFoundError` for the old path.
- After a backend restart, the session is `stale`. A subagent that had no row
  yet gets one under the new project, apart from its parent. The boot log counts
  the moved sessions as created: their files are read again in full.

### 2.3 Owner corpus

Read-only counts on the owner's data, 2026-12-04. They size the work; they do
not prove that a case cannot exist for another user.

| Measure | Result |
|---|---|
| Claude Code rows whose project differs from their transcript folder | 0 of 14 564 |
| Stale Claude Code sessions whose transcript exists in another folder | 0 |
| Session ids present in two project folders | 0 |
| Claude Code sessions whose last line `cwd` is outside their project | 143 of 3 461 |
| Codex rollouts with a turn cwd different from `session_meta.cwd` | 0 of 763 |
| Projects whose directory does not encode to their id | 0 of 138 with a directory |
| Longest project id | 105 characters |

## 3. Goals, non-goals, anti-goals

**Goals**

1. A session moved at provider level, by any actor, ends in the right project
   in TwiCC, with all its history.
2. A moved session stays usable: the move does not leave it stale, and it is
   launched in the right directory.
3. The result is the same whether TwiCC was running or stopped during the move.
4. Everything derived from the session's project is consistent after the
   re-home: costs, timeline, search, bookmarks, lists, live process.

**Non-goals**

- The action: a TwiCC command, button or CLI verb that moves a session.
- A display-only project, different from the real one.
- Moving provider-side per-project state that the provider does not move itself
  (Claude Code auto memory of the old project folder).
- A compute-version bump or a backfill pass.
- Trust decisions about a move. Whoever performs the move owns them.

**Anti-goals**

- A session left stale, or read again in full at each boot, because it moved.
- The directory of the new project overwritten with a path of the old project.
- Costs counted twice, or left in the old project.
- A re-home triggered by a Claude Code line `cwd` (143 sessions of the owner
  would move wrongly).
- Work added to the normal path: no extra I/O on an event whose path matches the
  row, no scan of the provider tree per event.

## 4. Approaches

| Approach | Outcome |
|---|---|
| **A. Ingestion-driven re-home** (chosen) | The provider is the source of truth. TwiCC compares what ingestion reads with the row and re-homes on a difference. Covers moves made outside TwiCC, with TwiCC stopped or running. |
| B. Display-only project | The session keeps its real directory; a second "display project" drives lists and costs. Rejected: every use of the session's project must then choose one of two meanings (launch directory, trust, file roots, slash commands on one side; lists and costs on the other), and a wrong choice launches an agent in the wrong directory or weakens trust. It also does not repair native moves. |
| C. Action-driven update | TwiCC updates its own rows when it performs the move. Rejected: it misses every move made outside TwiCC, which is the case that breaks sessions today. |

## 5. Design

### 5.1 Vocabulary

- **Move**: a provider-level change that puts a session in another project.
- **Re-home**: TwiCC's reaction to a move. It changes the session's project.
- **A** / **B**: the project before / after the move.
- **Root**: a session row of type `session`.
- **Re-homed rows**: the root and, for Claude Code, all its subagent rows at any
  depth. Codex subagent rows are never re-homed rows.
- **Recorded path**: `Session.file_path`.
- A cwd **encodes to** a project when the name that the project's id scheme
  gives to that cwd is the project id. Two schemes exist: `path_to_project_id`,
  and the Claude Code folder naming, which differs from it in the two cases of
  §2.1 (characters outside the BMP, names longer than 200 characters). The
  check accepts both.

### 5.2 Truth rule

The project of a session is a function of the provider's files only.

| Provider | Project of a root session |
|---|---|
| Claude Code | The project folder that holds its transcript. |
| Codex | `path_to_project_id` of its **current thread cwd**. The current thread cwd is the cwd of the latest `turn_context` or `thread_settings_applied` line of the thread, else `session_meta.cwd`. |

- Claude Code line `cwd` values are never a signal.
- Codex: only lines that belong to the thread itself count. Lines that a fork
  copied from its parent thread are never a cwd source. In a fork, a
  `thread_settings_applied` line counts when it carries the fork's id, and a
  `turn_context` line counts only after the first such line. Before it, the
  fork's cwd is its own `session_meta.cwd`.
- Codex: there is no containment exception. A thread cwd changed to a
  subdirectory of the project changes the project, as a session created there
  would get that project today.
- A Claude Code subagent row always has the project of its root. A new subagent
  row takes the project of its root row, not the project of its path.
- A Codex subagent row keeps the project of its own `session_meta.cwd`. It
  never follows its parent and is never re-homed.
- Between two moves, the row is the authority. For an existing Codex session,
  the watcher does not use the project of the first line any more: metadata
  refresh, registration and broadcasts use the row's project.
- A Codex rollout first ingested when its thread cwd already differs from its
  first line gets no special case: it is created as today, then re-homed.

Consequence: a database rebuilt from the provider files gives the same project
for every session.

### 5.3 Detection

Three detection points feed one operation (§5.4).

| # | Where | Condition |
|---|---|---|
| D1 | Claude Code live ingestion | An event arrives for a root transcript whose path differs from the recorded path of its session. |
| D2 | Claude Code boot sync | A root transcript on disk belongs to a session whose recorded path is another path. Evaluated before any stale marking. |
| D3 | Codex, wherever the current thread cwd of a root is derived (live slice and full compute) | The project of the current thread cwd is not the session's project. |

Rules for Claude Code (D1, D2):

- **Proof by the file system.** A re-home happens only when the recorded path no
  longer exists. Event order is never a proof.
- When the recorded path still exists, the other file is a copy, not a move.
  TwiCC keeps the recorded file and does not ingest the copy into the session.
- A subagent transcript never triggers a re-home. The recorded path of a
  subagent row follows its file under the same proof: when the recorded path no
  longer exists and the file is in the sidecar next to its root's transcript on
  disk, the path is updated. This is a path update, not a re-home; it can come before or after
  the re-home of the root.
- The delete event of the old path and the create event of the new path can
  arrive in any order, in one batch or two. The end state is the same. A short
  `stale` state between the two events is acceptable; the re-home clears it.
- The existing source-replacement detection (a file shorter than the ingested
  offset) still applies to the file at the new path.
- D2 needs a view across all project folders before the first stale marking.
  Boot sync does not have it today. The provider tree is still scanned once. A
  re-homed session is not read again from the start.

Rules for Codex (D3):

- The comparison is on the project, not on "the cwd changed". A session whose
  cwd changed before this feature is re-homed the next time its cwd is observed.
- `thread_settings_applied` becomes a source of the thread cwd, so a move
  without a turn is detected.

### 5.4 Re-home operation

One backend operation, used by D1, D2 and D3. Hide/unhide
(`core/services/session_visibility.py`) is its model for structure. Contract:

1. **Atomic.** Everything of class T in §5.5 commits in one transaction, or
   nothing. One exception: the move event (§5.5).
2. **Ordered with ingestion and with timeline writes.** The operation is
   serialized with the ingestion of the re-homed rows. After its commit, no line
   is ingested under A and no timeline event of a re-homed row is recorded with
   A, whatever the writer (ingestion, live agent, armed trigger).
3. **Convergent before the commit.** On a session that is already consistent,
   detection does nothing. If the backend stops before the commit, the next
   event or the next boot detects the move again.
4. **Convergent after the commit.** Class D data of §5.5 reaches its end state
   even if the backend stops right after the commit: at the latest after the
   next start. What makes this sure commits with the re-home.
5. **Repeatable.** A session can move A → B → A, any number of times, within one
   backend lifetime. State that the watcher keeps per path must not block a path
   that receives the file again.
6. **Best-effort.** Class E effects of §5.5 can fail, or be lost by a backend
   stop, without lasting harm (limitation 7 apart).

This is more than hide/unhide gives: hide/unhide leaves project counters and
search to a best-effort step.

### 5.5 What follows the session

History is retroactive: after a re-home, the re-homed rows are in B as if they
had always been there.

Classes: **T** = in the transaction; **D** = durable, converges after the commit
(§5.4.4); **E** = effect after the commit, best-effort.

| Data | Class | After the re-home |
|---|---|---|
| Root row | T | Project B. Recorded path = the new path (Claude Code). `stale` cleared. |
| Claude Code subagent rows | T | Project B. A row's recorded path becomes its path in the new folder when its file is there; else it does not change (§5.3 updates it when the file arrives). |
| Timeline events of the re-homed rows whose project is A | T | Project B. A deliberate exception to the append-only rule of `TimelineEvent`: only the `project` column changes. |
| Move event (§5.11) | T | Recorded in the transaction. As for hide/unhide, a failure to record it does not undo the re-home. |
| Artifact bookmarks of the session | T | Project B. |
| `plan_paths` | T | Each entry still designates the same file. |
| Daily and weekly activity, `Project.total_cost` | D | For A and for B, equal to what a computation from scratch gives. Global rows do not change. |
| `Project.sessions_count`, `mtime` of A and B | D | Equal to what a computation from scratch gives. |
| Search documents of the session | D | Project B. |
| Broadcasts to clients (§5.10) | E | Sent. |
| Live agent (§5.9) | E | Updated or stopped. |

`Session.cwd` follows ingestion, with two changes, in the live slice and in
the full compute:

- Claude Code: `relocatedCwd` of a `relocated` line is a cwd of the session, at
  its place in the file order. A `relocated` line with the same value as the
  previous `relocated` line of the file is a repeat (§2.1) and is not a cwd
  source. After a `set_cwd` without a turn, `Session.cwd` is the new directory,
  and it stays so at a recompute.
- Codex: `Session.cwd` is the current thread cwd of §5.2.

Not changed by a re-home:

- Rows of Codex subagents, their costs and their timeline events.
- Timeline events that are not attached to a re-homed row (peer-message events
  included), events of a re-homed row whose project is not A, and the `data`
  payload of every event.
- `Session.git_directory` and `git_branch`: they describe the last files the
  session touched, and change with new activity.
- Provider-side per-project state, project settings, workspace membership (it
  is per project), terminals already open.

### 5.6 Project B and the directory rule

- If B is unknown to TwiCC, it is created like any project that ingestion
  discovers.
- **Directory rule.** A session cwd can set or replace the directory of a
  project only when it encodes to that project (§5.1). Every site that sets a
  project directory from a session cwd obeys it: today's two sources (§2.2) and
  the new one below. The same guard covers what derives from the directory: git
  root, workspace auto-add, worktree link, color.
- **New source: the cwd of a move.** `relocatedCwd` (Claude Code) and the thread
  cwd that D3 acts on (Codex) set B's directory, under the directory rule, when
  they are ingested. For Claude Code this can be just after the re-home.
- Replacement of an existing directory by another cwd that also encodes to the
  project stays as today.
- The rule holds at every later recompute: lines written before the move never
  write A's path into B.

### 5.7 Stale

- A Claude Code session is stale when no transcript exists at its recorded path
  and no re-home applies. A move never leaves a session stale (the short state
  of §5.3 apart).
- Boot sync marks a session stale only after D2 ran for it.

### 5.8 Launch directory

- The working directory of an existing session is **the directory of its
  project, read from the database when the process starts**.
- Two paths change. The UI send path ignores, for an existing session, the
  project id sent by the client and uses the row, silently. The restart of a
  live Claude Code agent for pending settings reads the row instead of the
  agent's copy. Any other path that takes the directory from its caller does
  the same.
- The other paths of §2.2 already follow the rule.
- The cron restart is unchanged: it uses `Session.cwd`.
- New sessions and drafts are unchanged.
- Codex: this directory is the cwd of the app-server process. The thread's own
  cwd decides where a turn runs, because TwiCC resumes without `cwd`. After a
  re-home, both are B's directory.

### 5.9 Live process

A live TwiCC agent can be the process that moved the session, or a process left
behind by a move that another process made. A process left behind still works
in A, and its next turn would write at the old place.

When TwiCC holds a live agent for a re-homed session:

| Agent | Reaction |
|---|---|
| Hybrid CLI agent (the user's own CLI in tmux) | It is taken as the mover. Updated in place. |
| Any other agent that waits for the user's next message | Stopped. The next message starts a new process, in B's directory (§5.8). |
| Any other agent, in any other state (starting, turn in progress) | Updated in place. |

- **Updated in place**: the agent's project becomes B, and its cwd becomes B's
  directory as soon as B has one. Its notifications and process-state frames
  then carry B, and its process state is broadcast again. Its timeline events
  carry B from the commit, by §5.4.2, whether this update succeeded or not.
- **Stopped**: a deliberate stop. Nothing restarts the process before the next
  message. It is recorded and shown as a stop, not as a failure.
- An agent of the second or third row can in fact be in step with the move (a
  Codex agent whose own turn revealed an old cwd change). Both reactions are
  then harmless: a stop only costs a process start at the next message.
- The reaction adds no restriction of its own and does not undo the move.
  Existing runtime trust checks read the agent's project, so they follow B at
  once. The trust clamp resolved at start stays until the next start.
- The later action design will declare its own agent as the mover.

### 5.10 Clients

- Clients are told of the move with the session id, A and B, and receive the
  updated root and its subagent rows. They receive the counters and totals of A
  and of B again when class D data has converged.
- After that message, no frame built from the session row presents the session
  in A. Process-state frames carry B once the agent is updated (§5.9).
- A view already loaded reflects the move without a page reload: session lists,
  the open session view (its later requests use B), process state, bookmarks,
  and the views scoped by project (timeline feed, activity). A project-scoped
  view is loaded again; it does not wait for a tail to deliver rewritten
  events.
- A client that was disconnected during the move reaches the same state when it
  synchronizes again, for the root and for its subagent rows.
- Code comments stored in the browser stay attached to the session. This also
  holds for a browser that was closed during the move.
- A hidden session is re-homed the same way. What clients receive follows the
  existing visibility rules.
- A URL that names A still opens the session (already true: the project in the
  URL is the sidebar filter).

### 5.11 Move event

The re-home records one timeline event on the root, of a new kind, with A and B
in its payload. Its time is the time of the re-home, not the time of the move.
The timeline shows it as a move from A to B. It then follows the session like
any event of the root. A's timeline keeps no trace of the session.

## 6. Accepted limitations

1. **Manual file move to a project with no directory in TwiCC.** No `relocated`
   line states the new cwd, so B gets no directory from the move. TwiCC refuses
   to send to a session of a project without directory. The session stays
   blocked in TwiCC until B gets a directory from one of its sources (a session
   created there, or a later move with a stated cwd).
2. **Manual file move and cron restart.** `Session.cwd` keeps its last ingested
   value, in A. A cron restart uses it.
3. **Sidecar not moved.** A hand move of the transcript alone leaves subagent
   files in A's folder. Their rows are in B and keep their recorded path.
4. **Copy, then deletion of the original, while TwiCC runs.** The copy was
   dismissed (§5.3). The session is stale until the next event of the remaining
   file, or the next boot.
5. **Several files with one session id while the recorded path is absent.** The
   only guarantee: a session is never fed by two files.
6. **Claude Code session resumed from another directory without a move.** TwiCC
   shows the project of the transcript folder, as Claude Code does.
7. **Agent left in A.** Any agent updated in place that was not the mover
   (another process moved the session), and any agent whose update or stop
   failed. Its process still works in A until its next start. TwiCC does not
   stop it.
8. **Stopped agent.** What lived in the stopped process stops with it, as for
   any stop made by the user.
9. **Trust clamp of a live process updated in place.** It stays the one
   resolved at its start, until its next start.
10. **`git_directory` and open terminals** keep pointing into A until new
    activity. A terminal opened from the session before that opens there.
11. **Old Codex cwd changes** are picked up at the next observation of the cwd
    (new activity or a recompute), not by a backfill. A database rebuild records
    one move event per such session.
12. **A REST request addressed with A** after the re-home fails as not found.
    The client continues from the updated session.

## 7. Left to the plan

- How the statistics pipeline recomputes the old project (its queue cannot
  express it today), and how class D data is made durable.
- The exact hook sites for D1, D2, D3 and the cleanup of per-path watcher state.
- How the Claude Code folder naming is checked (reproduced in full, or its
  truncated form compared by prefix).
- How `plan_paths` entries are kept valid.
- The name of the timeline kind, the shape of the client message, the re-key of
  browser code comments.
- Tests.

## 8. Acceptance scenarios

"Re-homed to B" means: the session and its Claude Code subagent rows are in B
with their full history, the session is not stale, A's and B's activity rows,
totals and counters match a computation from scratch, and a message sent from
TwiCC runs the agent in B's directory.

| # | Scenario | Expected |
|---|---|---|
| 1 | Claude Code session with a subagent and costs, moved with `set_cwd` by a process outside TwiCC, TwiCC running, no live TwiCC agent | Re-homed to B. A move event is recorded. |
| 2 | Same move, TwiCC stopped, then started | Re-homed to B. The transcript is not read again in full. |
| 3 | Claude Code transcript and sidecar moved by hand to the folder of a project that has a directory in TwiCC | Re-homed to B. |
| 4 | Move A → B, then B → A, without a restart | After each move, re-homed to the target. At the end the session is in A with its full history. |
| 5 | Codex resume with another cwd and no turn, by a process outside TwiCC | Re-homed to B. |
| 6 | Codex turn with another cwd | Re-homed to B. |
| 7 | Codex fork created in another cwd than its parent | The fork is in the project of its own cwd. The parent does not move. |
| 8 | Full recompute of a session re-homed by a move that states its cwd (`set_cwd`, `/cd`, Codex) | B's directory and `Session.cwd` do not go back to A's path. |
| 9 | Transcript copied (not moved) to another folder | Nothing changes. |
| 10 | User types `/cd` in a hybrid CLI agent | Re-homed to B. The agent stays alive and is shown in B. |
| 11 | Non-hybrid TwiCC agent that waits for the user's next message, session moved by another process | Re-homed to B. The agent is stopped and nothing restarts it. The next message starts a process in B's directory. |
| 12 | Browser tab opened before the move sends a message | The agent runs in B's directory. |
| 13 | Client disconnected during the move, then reconnected | It shows the session in B. |
| 14 | Code comments written before the move | Still shown on the session. |
| 15 | Backend stopped right after the re-home commit, then started | Activity rows, counters and search reach the "re-homed to B" state. |
| 16 | Codex thread whose cwd changed before this feature; a message is sent from TwiCC | Re-homed to B during the turn. The turn is not interrupted. |
