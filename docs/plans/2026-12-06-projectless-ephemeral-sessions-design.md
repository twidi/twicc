# Ephemeral projectless sessions and ephemeral sessions created by agents

**Status:** adversarial review passed (rounds 7 and 8)
**Date:** 2026-12-06
**Builds on:**

- `docs/plans/2026-09-05-ephemeral-sessions-design.md` (ephemeral sessions, "the ephemeral design")
- `docs/plans/2026-12-05-projectless-sessions-design.md` (projectless sessions, "the projectless design")

## 1. Goal

Two features, one rule for the session folder.

1. **Ephemeral projectless session from the interface.** The user starts an
   ephemeral session without a project. The run works in a new, temporary
   session folder. TwiCC deletes this folder when the run ends.
2. **Ephemeral sessions created by an agent (CLI and MCP).** An agent of a
   recorded session can create an ephemeral session, as it creates a normal
   child session today. An agent of a projectless session can create an
   ephemeral session that works in its own session folder. That folder stays.

The folder rule: **TwiCC deletes a session folder only when an ephemeral run
created it and no other session used it.**

Changes to the base designs:

- Projectless design §4.4 refuses ephemeral projectless sessions (`invalid_project`). This design
  removes that refusal.
- Projectless design §4.2 says that TwiCC never deletes a session folder. This
  design adds one exception: a temporary folder (§4.2).
- Ephemeral design §3 limits ephemeral creation to the interface. This design
  adds the agent path (§4.4).
- Ephemeral design §4.2 keeps no content in the backend. This design keeps the
  result of an agent-created run in memory for a limited time (§4.4).
- Projectless design §4.3 gives a folder the global trust setting once. A
  temporary folder reads the setting at each check instead (§4.3).
- Projectless design §4.2 chooses a free name from the disk and the Claude Code
  project folders. A name is now also taken when a folder row, a session or a
  listed temporary folder has that path (§4.2).
- The approval-timeout spec (`docs/plans/2026-11-23-approval-timeout-setting-spec.md`)
  lets questions always wait for a person. An agent-created run declines them
  at once (§4.4).
- Existing ephemeral runs in projects can no longer call the TwiCC CLI (§4.4).

## 2. Vocabulary

| Term | Meaning |
|---|---|
| Ephemeral run | The live agent of an ephemeral session. No transcript, no `Session` row (ephemeral design §1). |
| Recorded session | A normal session: it has a transcript. TwiCC gives it a `Session` row when it reads that transcript. |
| Session folder | A direct child of the projectless root (projectless design §4.2). |
| Temporary folder | A session folder that an ephemeral run created for itself. It is a status of the folder. |
| Normal folder | Any other session folder. A temporary folder becomes normal when a recorded session uses it (§4.2). |
| Agent creation | A creation through `create-session` (CLI) or the `create_session` MCP tool, by any caller: an agent of a recorded session, a terminal, or an external MCP client. "Agent-created run" means an ephemeral run from such a creation. |

## 3. Verified facts

- **Claude Code leaves no project trace for an ephemeral call in a new folder,
  and starts with no trust entry.** Measured by the author: bundled CLI 2.1.337,
  `-p --no-session-persistence`, a call without tools, in a new empty folder with
  no trust entry. The call answered. Afterwards: no `projects["<folder>"]` entry
  in `~/.claude.json`, no `~/.claude/projects/<key>/` directory. The ephemeral
  design (§2.1) reported a `memory/` directory with CLI 2.1.259. That report no
  longer holds for this case. TwiCC does not start Claude Code with `-p`: the SDK
  uses `--input-format stream-json`. So this measurement is only an indication.
  The checks of §4.2 and §4.3 run through the SDK path that TwiCC uses.
- **Runs with tools in a new folder with no trust entry (SDK path, measured
  2026-12-07).** Claude Code CLI 2.1.337 (SDK 0.2.190) and codex-cli 0.174.0
  start and use their tools in every permission mode the trust allows, with
  the same result with and without a trust entry: neither needs one. Codex
  leaves nothing for the folder, subagent and review included. Claude Code
  writes no transcript and no config entry, but leaves an empty
  `projects/<key>/memory/` directory (auto-memory), and a subagent run also
  leaves `projects/<key>/<session id>/subagents/agent-<id>.meta.json` (it does
  not name the folder) and a link in the CLI's temp root
  (`<tmp>/claude-<uid>/<key>/<session id>/tasks/`).
- **Claude Code requires trust to move a session** (`set_cwd`), as the session
  move dialog design says (`docs/plans/2026-12-04-session-move-dialog-design.md`).
  A move is not part of this design.
- **The trust check of a projectless session needs no database row.**
  `project_is_untrusted` reads `folder_trusted(session_folder_of(cwd))`. A folder
  with no `ProjectlessFolder` row gets the global setting "Trust new projectless
  sessions" (`src/twicc/core/services/projectless_folders.py`).
- **`ProjectlessFolder` rows come from known events only:** a session creation,
  an agent start, a re-home, the creation of a projectless `Session` row by the
  watcher, and a human trust decision. No process scans the projectless root.
- **A session folder is any direct child of the root, whatever its name**
  (`session_folder_of`, `src/twicc/projectless.py`).
- **The CLI and MCP cannot create an ephemeral session today.** The MCP tool is
  generated from the CLI command.
- **Over the API (MCP), `create-session` requires a project value or
  `--projectless`.** The project value `projectless` joins the caller's own
  folder when the caller is a projectless session, else it creates a new folder
  (`src/twicc/cli/_drop_request/project.py`).
- **An ephemeral run is not a known caller.** It has no `ProcessRun`, so the CLI
  cannot find it as the calling session (`resolve_current_session`,
  `src/twicc/cli/_drop_request/whoami.py`). Its system-prompt addendum says it has
  no TwiCC tool access (`src/twicc/agent/system_prompt.py`).
- **The server refuses a spawned ephemeral session today**
  (`ephemeral_spawn_unsupported`, `src/twicc/core/services/session_creation.py`).
- **A hidden session requires a non-interactive permission mode and no question
  widget** (`hidden_requires_non_interactive`,
  `src/twicc/cli/_drop_request/validation.py`).
- **`--wait-reply` reads the answer from the transcript**
  (`src/twicc/cli/_wait_reply.py`). An ephemeral run has no transcript. Its final
  answer exists only in the backend memory, and only after the holds of the run
  end (ephemeral design §4.2).

## 4. Design

### 4.1 The cases

| # | Who creates | Where the run works | Folder status | After the run |
|---|---|---|---|---|
| A | The user, from the interface: "Projectless" + ephemeral | A new folder | Temporary | Deleted (§4.2) |
| B | An agent: `--projectless --ephemeral`, or `--project projectless` (or the projectless root path) `--ephemeral` from a caller that is not projectless | A new folder | Temporary | Deleted (§4.2) |
| C | An agent of a projectless session: `--ephemeral` with no project (CLI), or with `--project projectless` or the projectless root path (CLI and MCP) | The caller's folder | Normal | Stays |
| D | An agent: `--ephemeral` with a project, or with a path in a normal session folder | That project directory or that folder | Normal (if a folder) | Stays |

- Case C uses the existing rule for children (projectless design §4.4). The
  `--ephemeral` flag does not change where the session runs. It only changes
  what the run keeps.
- No creation can join a temporary folder (§4.2).
- The interface offers only case A in this version. An ephemeral session linked
  to an existing session, from the interface, is a later feature (§5).

### 4.2 Temporary folders

**Creation.** For case A and case B, TwiCC chooses the folder name with the
normal rule, where a name is also taken when TwiCC has a folder row, a
session or a listed temporary folder for that path. It adds the folder to the list of temporary folders (see
Restart), then creates it on disk, before the start. If the folder already
exists at that moment, it is not temporary: the creation is refused
(`projectless_folder_conflict`, as today) and the list entry is dropped, with no
deletion. A list entry whose folder was never created is dropped the same way. It writes no
`ProjectlessFolder` row and no provider trust entry. The name looks like any
other folder name.

**No creation joins it.**

- A creation that names a temporary folder, or a path in it, is refused
  (`projectless_folder_temporary`). This covers the CLI, the MCP and the
  interface.
- An ephemeral run cannot create sessions through TwiCC (§4.4), so it cannot
  add a session to its own folder.

**Deletion rule.** When the run of a temporary folder ends, TwiCC deletes the
folder, unless the folder was used by another session.

- "Used" means: a recorded session ran in the folder, or in any path inside
  it, at any time. Whatever the provider state (enabled or not), these also
  make it "used": a Claude Code directory for the folder (or a path inside it)
  that holds a session transcript, and a Codex session file created or changed
  since the folder was listed whose working directory is or was, at any point in
  the file, the folder or a path inside it. This includes a session that TwiCC found in the provider
  files (for example a provider started from the shell of the run) and a
  session whose working directory moved into the folder. A session that later
  moved out still counts.
- Before the decision, TwiCC waits until it has read the provider files written
  up to the end of the run, for each **enabled** provider. If it cannot confirm
  this within a bounded delay, it does not delete: the folder stays listed and
  the next startup decides.
- A folder becomes **normal** as soon as TwiCC sees that a recorded session uses
  it, even while its run is live. It leaves the list at once. From then on, the
  projectless design applies: a row, a trust decision, creations can join it,
  no deletion.
- A start that fails after the folder exists counts as the end of the run.
- The deletion does not follow symbolic links and does not cross into another
  file system.
- During the deletion, a creation that names the folder is refused. After it,
  the folder does not exist (`projectless_folder_not_found`).
- A failed deletion is logged. The folder stays in the list and stays refused
  to creations. TwiCC tries again at the end of any later ephemeral run, and at
  the next startup. The same applies to a folder kept after the bounded delay.
  A retry at a run end waits 600 s after the failed deletion or the timed-out
  check; the startup pass ignores this delay.

**Restart.** TwiCC keeps the list of temporary folders on disk, outside the
folders. A backend stop kills every ephemeral run (ephemeral design §4.7).

- At startup, the pass covers only the folders listed before this startup.
  A folder that a run of this startup creates is never part of it.
- The pass runs after TwiCC has read the provider files of the startup sync. It
  applies the deletion rule to each folder. A deleted or normal folder leaves
  the list. A failed deletion keeps its entry.
- TwiCC never deletes the folder of a live run.

**Safety.** TwiCC deletes only a session folder of the current projectless root
that is in the list. A listed path outside the current root (a moved data dir,
or a database copied into a development worktree) is never deleted. TwiCC
removes it from the list.

**Provider leftovers.** An ephemeral run must leave no provider-side directory
for a temporary folder. Section 3 verifies this for a Claude Code call without
tools. The implementation verifies it for runs with tools, for both providers.
A leftover is a provider directory for the folder path or a path inside it (the
provider's temporary files in the system temp directory excepted, see below), or
a provider configuration entry for such a path (for example `projects["<folder>"]` in
`~/.claude.json`). When TwiCC deletes the folder, it removes the leftovers that
hold no session transcript, only when it can prove that the leftover belongs to
the folder or a path inside it. A provider directory whose name could also
belong to another path (Claude Code builds the name by replacing separators) is
kept unless its content names the folder. A leftover that holds a transcript belongs to a
recorded session: the folder is "used" (see above).

Claude Code (§3): TwiCC turns off auto-memory for a run in a temporary folder,
so no `memory/` directory appears. The run's own directory
`projects/<key>/<session id>/` is proven by its name, the run's session id,
used only when it is a canonical UUID.
An empty directory needs no proof: TwiCC removes an empty `memory/` or `<key>/`
directory. The CLI's temp root is not a provider leftover: every Claude Code
session uses it the same way, and the system clears it. TwiCC does not touch it.

### 4.3 Trust

- **Temporary folder:** the global setting "Trust new projectless sessions",
  read at each check, because the folder has no row. A change of the setting
  during a run applies to that run (§6).
- **Normal folder or project, trust decision:** its decision, as for its other
  sessions.
- **No provider write in a temporary folder.** A run in a temporary folder
  writes no trust entry for Claude Code or Codex. The implementation verifies
  that each provider starts and uses its tools there with no trust entry, in each
  permission mode that the trust allows. If a provider needs an entry, TwiCC
  writes it at the start and removes it with the folder (a leftover, §4.2).
  This fallback never writes or removes an entry keyed on another path (for
  example the git root of an enclosing repository, for Codex).
- **Normal folder or project, provider entries:** an ephemeral run follows the
  existing start rules, trust entries included.
- The permission-mode limit of untrusted folders applies as today: on the
  agent path, a mode that the trust does not allow is changed to the untrusted
  default mode of the provider, then the non-interactive rule (§4.4) applies to
  the result.
- Trust stays a human action. No ephemeral run and no agent option changes it.

### 4.4 Creation by an agent

**Option.** `create-session` gets `--ephemeral`. The MCP tool `create_session`
gets the same option. Both accept it for any project and for the projectless
cases of §4.1. The project must exist: with `--ephemeral`, a directory that is
not a registered project is refused (`ephemeral_project_unregistered`), so an
ephemeral creation never registers a project. The rules of this section apply
to every caller of the CLI and the MCP (§2).

**Documentation.**

- The CLI help and the `twicc-create-session` skill describe `--ephemeral`:
  - the deletion of the folder in case B;
  - the non-interactive mode rule and the refused options;
  - the handling of permission requests;
  - the 1-hour retention of the result;
  - the limits of untrusted folders (§6): with the default rules, a run in an
    untrusted folder cannot write or run commands.
- The `twicc-session` and `twicc-sessions` skills describe `wait-reply` and
  `stop` on an ephemeral id.
- `SKILLS-AND-CLI.md` follows. The skill change bumps the plugin version.

**Interaction.** Nobody can answer a question or a permission request of an
agent-created ephemeral run: the interface does not show it. The rule of
`--hidden` applies: a non-interactive permission mode is required, and the
question widget is turned off by force (an explicit `--question-widget` is
refused, as for `--hidden`). The server checks this rule for every ephemeral
creation that does not come from the interface. The refusals use the existing codes
(`hidden_requires_non_interactive`, and the code of the question-widget
rule), with a message that names `--ephemeral`.

**Permission requests.** A non-interactive mode can still raise a request (for
example a risky command in Claude Code "bypass permissions" or Codex YOLO).
For an agent-created ephemeral run, TwiCC resolves each request **at once**:

- A request that the approval-timeout setting would approve automatically
  today is approved. In short: an action tool, in Claude Code "bypass
  permissions" or Codex YOLO, in a trusted folder or project at the time of the
  request, with the action "approve", and not excluded by the existing rules of
  that setting.
- Every other request is denied. A question-type request (a provider question
  or an MCP elicitation) is declined.

The run then goes on. No command can list or answer its requests.

**Options with no meaning for an ephemeral run** are refused
(`ephemeral_option_unsupported`, a message that names the option): `--hidden`, `--mute-on-user-turn`, `--tree-detached`, `--title`,
`--annotation`, `--annotations-file`. Attachments are allowed, with the
existing provider limits.

**Refusals kept from the ephemeral design.** Hybrid mode, worktree options, a
spawner, and a Codex hardcoded command as the prompt are refused, with the
existing codes.

**No parent link.** An ephemeral run has no `Session` row and records no
spawner. `create-session --ephemeral` sends no spawner. `sessions --spawned-by`
and the topology commands do not list ephemeral runs.

**An ephemeral run cannot use the TwiCC CLI.** TwiCC refuses every CLI command
that comes from an ephemeral run, or from any process that it started, at any
depth (`ephemeral_caller_unsupported`). This includes a recorded provider
session started from the shell of the run. This matches
its addendum (no TwiCC tool access) and its lack of a caller identity. So an
ephemeral run creates no session through TwiCC, and an agent-created run cannot
create others through TwiCC: the depth is one through TwiCC (see §6 for the
other ways).

**Answer.**

- `create-session --ephemeral --wait-reply` returns the final answer in the
  `reply` block. The reply has no line number: there is no transcript.
- `session <id> wait-reply` and `sessions wait-reply` return the same answer for
  an agent-created ephemeral id, while TwiCC keeps it.
- TwiCC keeps the result of the run (its outcome, with its final text or its
  error message when there is one) in the backend memory for **1 hour** after the run ends, and keeps at
  most **100** results: when a new result comes, the oldest one is dropped
  first. A later wait returns the kept outcome (`replied`, `ended` or
  `provider_error`). A backend restart loses them all. After that, a wait on
  the id gives the same result as for an unknown session.
- Outcomes, from the status of the run (ephemeral design §4.5):

  | Run status | Outcome |
  |---|---|
  | `done` with a final text | `replied` |
  | `done` with no text | `ended` |
  | `stopped` | `ended` |
  | `error` (provider error, crash, process timeout) | `provider_error`, with the error message |
  | Backend stop (`shutdown`) | the result is lost: unknown session |

  `timeout`, `backend_gone` and `wait_failed` keep their current meanings. `awaiting_user_input` never occurs: TwiCC
  resolves every request at once (see Permission requests).
- `create-session --ephemeral` returns no wait token. On an ephemeral id, a wait
  ignores the cursor and receipt parameters (`--wait-token`, `--from-line`, the
  logical-turn cursors): it returns the kept result.
- `--no-reply-text` keeps its meaning. Because the reply has no line number, a
  later `session <id> wait-reply` is the way to read the text, while TwiCC keeps
  it.
- `--wait-background` has no effect: the answer of an ephemeral run always comes
  after its background work ends.
- The interface-created runs (case A) keep their answer in the browser only, as
  today. The CLI and MCP do not know their ids.

**Other commands.** `session <id> stop` and `sessions stop` stop a live
agent-created ephemeral run. On an ended run whose result TwiCC still keeps,
they answer as for a session with no live agent. All other commands on an
agent-created ephemeral id answer as for an unknown session. An MCP event
subscription (`session.concluded`, `process.ended`) on an ephemeral id also
answers as for an unknown session. Every command on an
interface-created ephemeral id (case A, or in a project) answers as for an
unknown session: the interface stops it.

**Visibility.** The interface does not show an agent-created ephemeral run in
this version. The interface ignores the process frames of an ephemeral id that
it did not create.

### 4.5 Interface

- A projectless draft offers the ephemeral switch, as a project draft does
  (case A).
- A projectless draft that joins an existing folder (the "Implement in a new
  session" action of a Codex plan) does not offer it.
- Before the send, a projectless draft says it too: the tooltip of the
  ephemeral switch and the ephemeral explainer say that the folder is deleted
  when the run ends.
- The callout of a running ephemeral projectless entry adds one line: the files
  in its folder are deleted when the run ends, unless another session uses the
  folder.
- Everything else follows the ephemeral design §5 (single pane, no Files tab,
  Discard, Stop).
- Two existing texts become wrong for temporary folders and change: the hint of
  the Settings switch "Trust new projectless sessions" ("Applies to new
  sessions"), and the projectless help page (`frontend/public/help/*/projectless.md`:
  its trust section, and its files section, which must say that an ephemeral
  projectless session loses its folder).
- All new texts are in the 5 locales, the new backend refusal messages
  included.

### 4.6 Agent context

The system-prompt addendum of an ephemeral run (ephemeral design §4.6) says
where the files go:

- **Temporary folder:** the folder is temporary. TwiCC deletes it when the run
  ends, unless another session uses it. The final answer must contain the full
  result.
- **Normal folder or project directory:** the directory belongs to other
  sessions or to the project. Files stay after the run.

It keeps saying that the run has no TwiCC tool access, and adds that the TwiCC
CLI refuses its commands.

### 4.7 Summary of refusals

| Request | Result |
|---|---|
| Ephemeral + hybrid | Refused (`ephemeral_hybrid_conflict`), unchanged |
| Ephemeral + worktree options | Refused (`ephemeral_worktree_unsupported`), unchanged |
| Ephemeral + spawner | Refused (`ephemeral_spawn_unsupported`), unchanged |
| Ephemeral Codex + hardcoded command | Refused (`ephemeral_command_unsupported`), unchanged |
| Ephemeral + projectless | **Allowed**. Was refused (`invalid_project`, message `projectless_ephemeral`) |
| Ephemeral in a session folder that does not exist | Refused (`projectless_folder_not_found`). **New for ephemeral**: it was refused earlier with `invalid_project` (message `projectless_ephemeral`) |
| Any creation in a temporary folder | Refused (`projectless_folder_temporary`), **new** |
| Interface: ephemeral + a folder to join (`projectless_folder`) | Refused (`ephemeral_join_unsupported`), **new**: a later feature (§5) |
| Agent ephemeral + interactive permission mode or question widget | Refused with the `--hidden` codes, **new** |
| Agent ephemeral + `--hidden`, `--mute-on-user-turn`, `--tree-detached`, `--title`, annotations | Refused (`ephemeral_option_unsupported`), **new** |
| Any CLI command from an ephemeral run or a process it started | Refused (`ephemeral_caller_unsupported`), **new** |
| Agent ephemeral in an unregistered directory | Refused (`ephemeral_project_unregistered`), **new** |

## 5. Out of scope

- Creating, from the interface, an ephemeral session that joins the folder of an
  existing session.
- Showing agent-created ephemeral runs in the interface, or answering their
  questions.
- A parent link, or a cost total, for ephemeral runs.

## 6. Accepted limitations

- **No human view of agent-created runs.** They appear in no list, view or cost
  total. Limits: the depth is one through TwiCC (§4.4); `session <id> stop`
  stops them; the existing process timeouts apply; a backend restart stops them.
- **Permission requests of agent-created runs are decided by a rule, not by a
  person** (§4.4). With the action "approve", a risky action request in a
  trusted folder or project is approved.
- **Untrusted folders limit agent-created runs.** New session folders are
  untrusted by default (projectless design §4.3). An agent-created run in an
  untrusted folder (case C included) has only Claude Code "don't ask" or Codex
  "strict". Codex "strict" has a read-only sandbox, and Claude Code "don't ask"
  denies every tool that a permission rule does not pre-approve. With the
  default rules, such a run can read and answer, but cannot write files or run
  commands. The documentation says so (§4.4).
- **A moved data dir leaves its temporary folders.** The listed paths are then
  outside the current root: they leave the list (§4.2 Safety), and the folders
  that moved with the data dir are never cleaned.
- **Late or foreign writers.** A process of the run that survives it (for
  example a detached process) and starts a provider session after the decision,
  or writes files, loses its folder. Files written by other tools do not make a
  folder "used".
- **The CLI refusal is not a sandbox.** An ephemeral run with a shell can still
  reach TwiCC without the CLI (a raw request), or start a provider directly. The
  refusal keeps the normal path consistent. It does not contain a hostile run.
- In a temporary folder, a change of the global trust setting during a run
  applies to that run.
- Bypass permissions and YOLO in a new ephemeral projectless session from the
  interface require the global trust setting: a draft has no trust choice of its
  own.
- The answer of an agent-created ephemeral run is lost after 1 hour or after a
  backend restart.
- The files of a temporary folder are lost at the end of the run. The interface
  says so (§4.5) and the agent context says so (§4.6).

## 7. Acceptance scenarios

"NI mode" means a non-interactive permission mode that the applicable trust
allows: the global trust setting for a temporary folder, the decision of the
folder or project otherwise. When untrusted: Claude Code "don't ask", Codex
"strict".

| # | Scenario | Expected |
|---|---|---|
| 1 | Interface: Projectless + ephemeral, one message (Claude Code, Codex) | Answer shown. The folder is deleted after the run. No `ProjectlessFolder` row, no provider trust entry, no provider-side directory for the folder (outside the system temp directory, §4.2) |
| 2 | Same, with a task that writes files and uses tools | Same as 1 |
| 3 | Agent of a recorded projectless session: `create-session --ephemeral --wait-reply`, NI mode, no project (CLI) | The run works in the caller's folder. The answer comes back in `reply`. The folder and its files stay |
| 4 | Same as 3 through the MCP, with `project: "projectless"` | Same as 3 |
| 5 | Agent: `create-session --projectless --ephemeral`, NI mode | New folder, deleted after the run |
| 6 | MCP: `project: "projectless"`, `ephemeral`, NI mode, from a caller that is not projectless | Case B: new folder, deleted after the run |
| 7 | Agent: `create-session --ephemeral`, NI mode, with a project | The run works in the project directory. Files stay |
| 8 | Agent: `create-session --ephemeral`, NI mode, with a path in the normal folder of another session (case D) | The run works in that folder. The folder stays |
| 9 | Agent: a creation (ephemeral or not) that names a live temporary folder | Refused, `projectless_folder_temporary` |
| 10 | The run of case A, or an agent-created run, calls the TwiCC CLI (any command) | Refused, `ephemeral_caller_unsupported` |
| 11 | The run of case A starts a recorded Claude Code session from its shell, in its folder or in a subdirectory | The folder becomes normal at once, and stays after the run |
| 12 | Same as 11 with Codex | Same as 11 |
| 13 | A recorded Codex session whose working directory is moved into a temporary folder by a Codex client outside TwiCC, before the run ends | The folder becomes normal and stays |
| 14 | Backend restart during case A | At startup, the folder is deleted. The interface entry is `lost` |
| 15 | Backend restart, and the provider files show a recorded session in a listed folder | The folder stays, becomes normal, and leaves the list |
| 16 | Backend restart, and a case A run starts before the startup pass | The pass does not touch the folder of that run |
| 17 | The list holds a path outside the current projectless root | The path is not deleted. It leaves the list |
| 18 | The deletion at the end of a run fails | The folder stays listed and refused to creations. The end of a later ephemeral run, or the next startup, deletes it |
| 19 | Agent: `create-session --ephemeral` with an interactive permission mode, or with `--hidden`, `--title`, `--annotation`, `--annotations-file`, `--mute-on-user-turn` or `--tree-detached` | Refused |
| 20 | Agent: `create-session --ephemeral`, NI mode, no wait, then `session <id> wait-reply` | Answer returned |
| 21 | Same, more than 1 hour after the end, or after a restart | Same result as for an unknown session |
| 22 | `session <id> stop` or `sessions stop` on a live agent-created run | The run stops. A wait gives `ended` |
| 23 | An agent-created run whose provider fails | A wait gives `provider_error` |
| 24 | An agent-created run in "bypass permissions" (trusted) raises an action request | Approved at once when the approval-timeout action is "approve", else denied at once. The run goes on. The wait never gives `awaiting_user_input` |
| 25 | An agent-created run raises a question-type request | Declined at once. The run goes on |
| 26 | `session <id> wait-reply` or `session <id> stop` on the id of a case A run | Same result as for an unknown session |
| 27 | Global trust off: case A in Claude Code | Bypass permissions unavailable. Global trust on: available |
| 28 | "Implement in a new session" (Codex plan) in a projectless session, after a failed send | The remaining draft shows no ephemeral switch |
| 29 | `create-session --ephemeral` with worktree options, or with a Codex `/goal` prompt | Refused with the kept codes |
| 30 | A forged creation request (drop file) with ephemeral + hybrid, or ephemeral + a spawner | Refused with the kept codes |
| 31 | Codex disabled: the run of case A starts a recorded Codex session from its shell | The folder stays |
| 32 | Claude Code disabled: a recorded Claude Code session ran in a temporary folder | The folder stays and becomes normal |
| 33 | Agent-created run with "bypass permissions" in an untrusted folder | The mode is changed to the untrusted default. With the default settings (interactive), refused with `hidden_requires_non_interactive`. With a non-interactive untrusted default, the run starts with it |
| 34 | 101 agent-created runs end within 1 hour | The result of the oldest one is gone: a wait on it gives the unknown-session result |
| 35 | A temporary folder becomes normal (scenario 11 or 12), then a creation joins it | The creation succeeds |
| 36 | A Claude Code run with tools leaves a `projects["<folder>"]` entry | The entry is removed with the folder |
| 37 | MCP from an external client with no caller: `project: "projectless"`, `ephemeral`, NI mode | Case B: new folder, deleted after the run |
| 38 | The provider files of the run cannot be confirmed read within the bounded delay | The folder stays listed. The next startup decides |
| 39 | `create-session --ephemeral` with a path in a session folder that does not exist | Refused, `projectless_folder_not_found` |
| 40 | Agent-created run that stops or fails, then `session <id> wait-reply` within 1 hour | Returns `ended` or `provider_error` |
| 41 | A run of case A creates a symbolic link to a directory outside the folder, then ends | The folder is deleted. The target of the link is untouched |
| 42 | The start of case A fails after the folder exists | The folder is deleted |
| 43 | An agent-created run is live | The interface shows nothing for it |
| 44 | A new folder name matches a path that has a folder row or sessions, but no folder on disk | The name is not used |
| 45 | `create-session --ephemeral --wait-reply --wait-background` | Same result as without `--wait-background` |
| 46 | `create-session --ephemeral --wait-reply --no-reply-text`, then `session <id> wait-reply` | The first reply has no text. The second returns the text |
| 47 | A forged creation request (drop file) with ephemeral and an interactive mode | Refused with `hidden_requires_non_interactive` |
| 48 | `create-session --ephemeral` with a directory that is not a registered project | Refused, `ephemeral_project_unregistered`. No project is created |
| 49 | The run of case A starts a recorded Claude Code session that calls the TwiCC CLI | Refused, `ephemeral_caller_unsupported` |
| 50 | `session <id> stop` on an ended agent-created run, within 1 hour | Same answer as for a session with no live agent |
| 51 | An agent-created run killed by the process timeout | A wait gives `provider_error` |
| 52 | An agent-created run in Codex YOLO (trusted) raises an action request | Same as the Claude Code case: approved or denied at once by the rule |
| 53 | A recorded session ran in a temporary folder, then moved out, before the run ends | The folder stays and becomes normal |
| 54 | The global trust setting is turned off during a case A run in "bypass permissions", with the approval-timeout action "approve" | A later action request of the run is not approved automatically: the run is now untrusted |
| 55 | Case A in an interactive mode raises a permission request | The request waits in the interface, as for any interface ephemeral run |
| 56 | Case A, case C | The addendum says the folder is temporary (A), or that files stay (C) |
| 57 | A forged interface request: ephemeral + a folder to join | Refused, `ephemeral_join_unsupported` |
| 58 | A Claude Code leftover whose name also matches a sibling folder | Kept, unless its content names the temporary folder, or it is the run's own session directory, or it is empty |
| 59 | A projectless draft: hover the ephemeral switch, open the explainer, then run case A | The tooltip, the explainer and the running callout say that the folder is deleted |
| 60 | A creation names a temporary folder while TwiCC deletes it | Refused |
| 61 | `create-session --ephemeral --question-widget` | Refused, as for `--hidden` |
| 62 | Settings and help page in each locale | The trust hint and the help page match §4.5 |

